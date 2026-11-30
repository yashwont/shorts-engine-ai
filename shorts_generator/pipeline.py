"""End-to-end orchestrator.

Two modes:
  * mode="api"   (default) — MuAPI does download / transcribe / LLM / autocrop.
                              Fast, no local deps, pay-per-call.
  * mode="local"            — yt-dlp + faster-whisper + OpenAI or Gemini + ffmpeg/opencv.
                              Self-hosted, LLM_PROVIDER selects OpenAI or Gemini.
"""
from typing import Dict, List, Optional

from .clipper import crop_highlights
from .downloader import download_youtube
from .highlights import call_muapi_llm, get_highlights
from .transcriber import transcribe


MAX_FALLBACK_CLIP_SECONDS = 45.0
MIN_FALLBACK_CLIP_SECONDS = 5.0


def _even_split_highlights(duration: float, num_clips: int) -> List[Dict]:
    """Fallback when there is no speech: evenly spaced clips across the video.

    Each clip is at most MAX_FALLBACK_CLIP_SECONDS long. Very short videos get
    fewer clips so none falls under MIN_FALLBACK_CLIP_SECONDS.
    """
    if duration < MIN_FALLBACK_CLIP_SECONDS:
        return []
    n = max(1, min(num_clips, int(duration // MIN_FALLBACK_CLIP_SECONDS)))
    clip_len = min(MAX_FALLBACK_CLIP_SECONDS, duration / n)
    stride = duration / n
    highlights: List[Dict] = []
    for i in range(n):
        start = i * stride
        highlights.append({
            "start_time": round(start, 2),
            "end_time": round(min(duration, start + clip_len), 2),
            "title": f"Segment {i + 1}",
            "score": 0,
            "reason": "No speech detected; evenly spaced fallback clip.",
        })
    return highlights


def _probe_duration(path: str) -> float:
    import subprocess
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        return float(out)
    except (OSError, ValueError, subprocess.CalledProcessError):
        return 0.0


def _run_local(
    youtube_url: str,
    num_clips: int,
    aspect_ratio: str,
    download_format: str,
    language: Optional[str],
    caption_style: str = "none",
    highlights: Optional[List[Dict]] = None,
    framing: str = "fit",
) -> Dict:
    from .local.clipper import crop_highlights_local
    from .local.downloader import download_youtube_local
    from .local.llm import call_local_llm
    from .local.transcriber import transcribe_local

    source_path = download_youtube_local(youtube_url, fmt=download_format)

    # Re-rendering existing highlights only needs the transcript for captions
    # (it comes from the .srt cache, so it is quick).
    transcript: Dict = {"duration": 0.0, "segments": []}
    if highlights is None or caption_style != "none":
        transcript = transcribe_local(source_path, language=language)

    if highlights is not None:
        print(f"[pipeline/local] re-rendering {len(highlights)} saved highlights", flush=True)
        all_highlights: List[Dict] = highlights
    elif not transcript["segments"]:
        duration = float(transcript.get("duration") or 0.0) or _probe_duration(source_path)
        print(
            "[pipeline/local] no speech detected; falling back to evenly spaced clips "
            "(not ranked by virality)",
            flush=True,
        )
        all_highlights = _even_split_highlights(duration, num_clips)
        if not all_highlights:
            raise RuntimeError(
                f"No speech detected and the video is too short ({duration:.1f}s) to split into clips."
            )
    else:
        highlights_result = get_highlights(transcript, num_clips=num_clips, llm_fn=call_local_llm)
        all_highlights = highlights_result.get("highlights", [])
        if not all_highlights:
            raise RuntimeError("Highlight generator returned zero clips.")

    # Keep the best N by score, then lay them out in source-video order so clip 1
    # is the earliest moment and the last clip is the latest.
    top = sorted(all_highlights, key=lambda h: int(h.get("score", 0)), reverse=True)[:num_clips]
    top.sort(key=lambda h: float(h["start_time"]))
    print(f"[pipeline/local] cropping {len(top)} of {len(all_highlights)} candidates", flush=True)

    shorts = crop_highlights_local(
        source_path,
        top,
        aspect_ratio=aspect_ratio,
        segments=transcript["segments"],
        caption_style=caption_style,
        framing=framing,
    )

    return {
        "mode": "local",
        "source_video_url": source_path,
        "transcript": transcript,
        "highlights": all_highlights,
        "shorts": shorts,
    }


def _run_api(
    youtube_url: str,
    num_clips: int,
    aspect_ratio: str,
    download_format: str,
    language: Optional[str],
) -> Dict:
    source_url = download_youtube(youtube_url, fmt=download_format)

    transcript = transcribe(source_url, language=language)
    if not transcript["segments"]:
        raise RuntimeError(
            "Whisper produced no segments. The video may have no detectable speech."
        )

    highlights_result = get_highlights(transcript, num_clips=num_clips, llm_fn=call_muapi_llm)
    all_highlights: List[Dict] = highlights_result.get("highlights", [])
    if not all_highlights:
        raise RuntimeError("Highlight generator returned zero clips.")

    # Keep the best N by score, then lay them out in source-video order so clip 1
    # is the earliest moment and the last clip is the latest.
    top = sorted(all_highlights, key=lambda h: int(h.get("score", 0)), reverse=True)[:num_clips]
    top.sort(key=lambda h: float(h["start_time"]))
    print(f"[pipeline] cropping {len(top)} of {len(all_highlights)} candidates", flush=True)

    shorts = crop_highlights(source_url, top, aspect_ratio=aspect_ratio)

    return {
        "mode": "api",
        "source_video_url": source_url,
        "transcript": transcript,
        "highlights": all_highlights,
        "shorts": shorts,
    }


def generate_shorts(
    youtube_url: str,
    num_clips: int = 3,
    aspect_ratio: str = "9:16",
    download_format: str = "720",
    language: Optional[str] = None,
    mode: str = "api",
    caption_style: str = "none",
    highlights: Optional[List[Dict]] = None,
    framing: str = "fit",
) -> Dict:
    """Run the full pipeline and return a structured result.

    Args:
        youtube_url: source URL.
        num_clips: how many shorts to render.
        aspect_ratio: e.g. "9:16", "1:1".
        download_format: source resolution ("360" / "480" / "720" / "1080").
        language: ISO-639-1 to force Whisper language detection.
        mode: "api" (default, MuAPI) or "local" (yt-dlp + faster-whisper +
            OpenAI or Gemini + ffmpeg).
        caption_style: local mode only — "none", "pop", "classic" or "minimal".
        framing: local mode only — "fit" (whole frame, black bars) or "crop"
            (fill the frame, face-tracking crop).
        highlights: local mode only — render these saved highlights instead of
            transcribing and asking the LLM again (used for quick re-renders).

    Returns:
        {
          "mode": "api" | "local",
          "source_video_url": str,   # hosted URL (api) or local path (local)
          "transcript": {...},
          "highlights": [...],       # all candidates ranked
          "shorts": [...],           # top `num_clips` with clip_url / local path
        }
    """
    mode = (mode or "api").lower()
    if caption_style not in ("none", "pop", "classic", "minimal"):
        raise ValueError(f"Unknown caption style: {caption_style!r}.")
    if framing not in ("fit", "crop"):
        raise ValueError(f"Unknown framing: {framing!r}. Use 'fit' or 'crop'.")
    if mode == "local":
        return _run_local(
            youtube_url, num_clips, aspect_ratio, download_format, language,
            caption_style=caption_style, highlights=highlights, framing=framing,
        )
    if mode == "api":
        return _run_api(youtube_url, num_clips, aspect_ratio, download_format, language)
    raise ValueError(f"Unknown mode: {mode!r}. Use 'api' or 'local'.")
