"""End-to-end orchestrator.

Two modes:
  * mode="api"   (default) — MuAPI does download / transcribe / LLM / autocrop.
                              Fast, no local deps, pay-per-call.
  * mode="local"            — yt-dlp + faster-whisper + OpenAI or Gemini + ffmpeg/opencv.
                              Self-hosted, LLM_PROVIDER selects OpenAI or Gemini.
"""
import math
import re
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from .clipper import crop_highlights
from .downloader import download_youtube
from .highlights import call_muapi_llm, get_highlights
from .transcriber import transcribe


MAX_FALLBACK_CLIP_SECONDS = 45.0
MIN_FALLBACK_CLIP_SECONDS = 5.0
MAX_CLIPS = 10
MAX_HIGHLIGHTS = 100
MAX_SOURCE_LENGTH = 2048
MAX_CLIP_SECONDS = 600.0
SUPPORTED_QUALITIES = {"360", "480", "720", "1080"}
_LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$")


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
    """Safely retrieve the duration of a local video file."""
    import math
    import shutil
    # ffprobe is resolved from PATH and always invoked with an argument vector.
    import subprocess  # nosec B404
    from pathlib import Path

    try:
        source = Path(path).resolve(strict=True)

        if not source.is_file():
            return 0.0

        ffprobe = shutil.which("ffprobe")

        if not ffprobe:
            return 0.0

        executable = Path(ffprobe).resolve(strict=True)
        if not executable.is_file():
            return 0.0

        # This fixed probe invocation receives only an absolute executable and source file path.
        # FFprobe receives validated arguments without shell execution.
        out = subprocess.run(  # nosec B603
            [
                str(executable),
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=nw=1:nk=1",
                str(source),
            ],
            capture_output=True,
            text=True,
            check=True,
            shell=False,
            timeout=30,
        ).stdout.strip()

        duration = float(out)

        if not math.isfinite(duration) or duration <= 0:
            return 0.0

        return duration

    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def _validate_url(value: str) -> None:
    if not value or len(value) > MAX_SOURCE_LENGTH or any(ord(char) < 32 for char in value):
        raise ValueError("Source URL is empty, too long, or contains control characters.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Source URL is invalid.") from exc
    if (
        parsed.scheme.lower() not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise ValueError("Source must be a valid HTTP or HTTPS video URL.")


def _validate_aspect_ratio(value: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,4}:\d{1,4}", value):
        raise ValueError("Aspect ratio must be written as positive integers, e.g. '9:16'.")
    width, height = (int(part) for part in value.split(":"))
    if width <= 0 or height <= 0 or not 0.25 <= width / height <= 4.0:
        raise ValueError("Aspect ratio must be positive and between 1:4 and 4:1.")


def _validate_highlights(highlights: List[Dict]) -> None:
    if not isinstance(highlights, list) or not highlights or len(highlights) > MAX_HIGHLIGHTS:
        raise ValueError(f"Highlights must be a list containing 1 to {MAX_HIGHLIGHTS} items.")
    for item in highlights:
        if not isinstance(item, dict):
            raise ValueError("Each highlight must be an object.")
        try:
            start = float(item["start_time"])
            end = float(item["end_time"])
            raw_score = item.get("score", 0)
            if isinstance(raw_score, bool):
                raise ValueError
            score = float(raw_score)
            score_int = int(raw_score)
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Highlight times and scores must be valid numbers.") from exc
        if (
            not math.isfinite(start) or not math.isfinite(end) or not math.isfinite(score)
            or score != score_int or score < 0 or score > 100
            or start < 0 or end <= start or end - start > MAX_CLIP_SECONDS
            or end > 86_400
        ):
            raise ValueError(
                f"Highlight times must be finite, ordered, non-negative, within 86400 seconds, "
                f"and no more than {MAX_CLIP_SECONDS:g} seconds apart."
            )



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
    if not isinstance(mode, str):
        raise ValueError("Mode must be 'api' or 'local'.")
    mode = (mode or "api").strip().lower()
    if mode not in ("api", "local"):
        raise ValueError(f"Unknown mode: {mode!r}. Use 'api' or 'local'.")
    if not isinstance(num_clips, int) or isinstance(num_clips, bool) or not 1 <= num_clips <= MAX_CLIPS:
        raise ValueError(f"Number of clips must be an integer between 1 and {MAX_CLIPS}.")
    if not isinstance(download_format, str) or download_format not in SUPPORTED_QUALITIES:
        raise ValueError("Unsupported source quality.")
    _validate_aspect_ratio(aspect_ratio)
    if language is not None and (
        not isinstance(language, str) or not _LANGUAGE_RE.fullmatch(language)
    ):
        raise ValueError("Invalid language code.")
    if caption_style not in ("none", "pop", "classic", "minimal"):
        raise ValueError(f"Unknown caption style: {caption_style!r}.")
    if framing not in ("fit", "crop"):
        raise ValueError(f"Unknown framing: {framing!r}. Use 'fit' or 'crop'.")
    if highlights is not None:
        if mode != "local":
            raise ValueError("Saved highlights can only be used in local mode.")
        _validate_highlights(highlights)

    if not isinstance(youtube_url, str):
        raise ValueError("Source must be a URL or local video path.")
    youtube_url = youtube_url.strip()
    try:
        parsed_source = urlsplit(youtube_url)
    except ValueError as exc:
        raise ValueError("Source URL is invalid.") from exc
    if parsed_source.scheme.lower() in ("http", "https"):
        _validate_url(youtube_url)
    elif mode == "api":
        raise ValueError("API mode requires an HTTP or HTTPS video URL.")
    elif parsed_source.scheme.lower() == "file":
        from .local.downloader import _resolve_local_path

        try:
            if not _resolve_local_path(youtube_url):
                raise ValueError("Local video path does not exist.")
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError("Local video path is invalid or does not exist.") from exc
    else:
        try:
            local_source = Path(youtube_url).expanduser().resolve(strict=True)
        except (OSError, TypeError, ValueError) as exc:
            raise ValueError("Local video path is invalid or does not exist.") from exc
        if not local_source.is_file():
            raise ValueError("Local video path must refer to a file.")

    if mode == "local":
        return _run_local(
            youtube_url, num_clips, aspect_ratio, download_format, language,
            caption_style=caption_style, highlights=highlights, framing=framing,
        )
    if mode == "api":
        return _run_api(youtube_url, num_clips, aspect_ratio, download_format, language)
    raise ValueError(f"Unknown mode: {mode!r}. Use 'api' or 'local'.")
