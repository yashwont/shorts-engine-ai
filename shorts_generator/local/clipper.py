"""Local clipping: ffmpeg subclip + OpenCV face-aware crop + H.264 encode.

Two stages per highlight:
  1. Cut the source video to [start, end] with ffmpeg (near-lossless
     intermediate, audio kept).
  2. Reframe the cut to the target aspect ratio. For 9:16 we slide a vertical
     window horizontally across the frame to keep faces centred (Haar
     cascade — same approach as the original repo, no external models).
     Cropped frames are piped straight into ffmpeg, which scales them to a
     standard output size, optionally burns in captions, and encodes H.264
     (one lossy encode) while muxing the audio back in.
"""
import math
import os
import re
import shutil
# FFmpeg always receives an absolute executable and an argument vector.
import subprocess  # nosec B404
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..config import LOCAL_OUTPUT_DIR
from .captions import build_ass

def _bounded_int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer.") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}.")
    return value


# The shorter side of the final video. 1080 gives 1080x1920 for 9:16.
OUTPUT_SHORT_SIDE = _bounded_int_env("LOCAL_OUTPUT_SHORT_SIDE", 1080, 320, 2160)
OUTPUT_CRF = _bounded_int_env("LOCAL_OUTPUT_CRF", 18, 0, 51)
# x264 preset: veryfast is ~4x quicker than medium at nearly the same size.
OUTPUT_PRESET = os.getenv("LOCAL_OUTPUT_PRESET", "veryfast")
if OUTPUT_PRESET not in {
    "ultrafast", "superfast", "veryfast", "faster", "fast",
    "medium", "slow", "slower", "veryslow", "placebo",
}:
    raise ValueError("LOCAL_OUTPUT_PRESET is not a supported FFmpeg preset.")

# Face tracking: detect on a downscaled frame, every Nth frame. The crop window
# eases toward the latest detection on every frame, so motion stays smooth.
DETECT_EVERY = _bounded_int_env("LOCAL_DETECT_EVERY", 3, 1, 60)
DETECT_WIDTH = 480
MAX_CLIP_SECONDS = 600.0
MAX_SEEK_SECONDS = 86_400.0
MAX_RENDER_SECONDS = 900
MAX_FRAME_PIXELS = 33_177_600
MAX_FPS = 240.0


def _ratio(aspect_ratio: str) -> float:
    """Parse '9:16' → 9/16, '1:1' → 1.0."""
    if not isinstance(aspect_ratio, str) or not re.fullmatch(r"\d{1,4}:\d{1,4}", aspect_ratio):
        raise ValueError("Aspect ratio must be written as positive integers, e.g. '9:16'.")
    w, h = (int(value) for value in aspect_ratio.split(":"))
    if w <= 0 or h <= 0:
        raise ValueError("Aspect ratio dimensions must be positive.")
    ratio = w / h
    if not math.isfinite(ratio) or not 0.25 <= ratio <= 4.0:
        raise ValueError("Aspect ratio must be between 1:4 and 4:1.")
    return ratio


def _ffmpeg_path() -> str:
    """Resolve FFmpeg through PATH once per call and pass only its absolute path."""
    found = shutil.which("ffmpeg")
    if not found:
        raise FileNotFoundError("FFmpeg was not found on PATH.")
    executable = Path(found).resolve(strict=True)
    if not executable.is_file():
        raise FileNotFoundError("The discovered FFmpeg executable is not a file.")
    return str(executable)


def _video_path(path: str) -> Path:
    try:
        video = Path(path).expanduser().resolve(strict=True)
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError("The input video path is invalid or does not exist.") from exc
    if not video.is_file():
        raise ValueError("The input video path must refer to a file.")
    return video


def _output_path(path: str, source: Path) -> Path:
    try:
        requested = Path(path).expanduser()
        if requested.is_symlink():
            raise ValueError("Output path must not be a symbolic link.")
        parent = requested.parent.resolve(strict=True)
        output = parent / requested.name
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError("The output path is invalid.") from exc
    if not parent.is_dir() or output.suffix.lower() != ".mp4" or output.is_dir():
        raise ValueError("Output must be an MP4 file in an existing directory.")
    if output.resolve(strict=False) == source:
        raise ValueError("The output path must not overwrite the source video.")
    return output


def _validate_times(start: float, end: float) -> Tuple[float, float]:
    try:
        start_value, end_value = float(start), float(end)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Clip start and end times must be finite numbers.") from exc
    if (
        not math.isfinite(start_value)
        or not math.isfinite(end_value)
        or start_value < 0
        or start_value > MAX_SEEK_SECONDS
        or end_value > MAX_SEEK_SECONDS
        or end_value <= start_value
        or end_value - start_value > MAX_CLIP_SECONDS
    ):
        raise ValueError(
            f"Clip times must be finite, within {MAX_SEEK_SECONDS:g} seconds of the start, "
            f"ordered, and no more than {MAX_CLIP_SECONDS:g} seconds apart."
        )
    return start_value, end_value


def _subtitle_filter(ass_path: str) -> str:
    """Only allow a simple basename in the FFmpeg filtergraph, never user text."""
    name = Path(ass_path).name
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.ass", name, re.IGNORECASE):
        raise ValueError("Caption file name contains characters unsafe for FFmpeg filters.")
    return f",subtitles={name}"


def _output_size(target_ratio: float) -> Tuple[int, int]:
    """Final (width, height), even numbers, with the short side = OUTPUT_SHORT_SIDE."""
    short = OUTPUT_SHORT_SIDE - (OUTPUT_SHORT_SIDE % 2)
    if target_ratio < 1.0:
        w, h = short, round(short / target_ratio)
    else:
        w, h = round(short * target_ratio), short
    size = (w - (w % 2), h - (h % 2))
    if max(size) > 8192:
        raise ValueError("Requested output dimensions exceed 8192 pixels.")
    return size


def _cut_subclip(source_path: str, start: float, end: float, out_path: str) -> str:
    """ffmpeg -ss start -to end → near-lossless intermediate mp4 with audio.

    This file is re-encoded again after cropping, so keep it high quality to
    avoid compounding compression loss.
    """
    cmd = [
        _ffmpeg_path(), "-y", "-loglevel", "error",
        "-i", source_path,
        "-ss", f"{start:.3f}",
        "-to", f"{end:.3f}",
        # ultrafast + low CRF: ~3x quicker than veryfast, near-lossless. The file
        # is big but temporary (deleted right after the reframe step).
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "14",
        "-c:a", "aac", "-b:a", "192k",
        out_path,
    ]
    # The executable is discovered once and every FFmpeg option is a separate argument.
    subprocess.run(  # nosec B603
        cmd, check=True, shell=False, timeout=MAX_RENDER_SECONDS
    )
    return out_path


def _reframe_fit(
    in_path: str,
    out_path: str,
    aspect_ratio: str,
    ass_path: Optional[str] = None,
) -> str:
    """Fit the whole frame inside the target ratio, padding the rest with black.

    No cropping: a 16:9 source in a 9:16 canvas sits in the middle with black
    bars above and below. Pure ffmpeg, so it is also much faster than cropping.
    """
    out_w, out_h = _output_size(_ratio(aspect_ratio))
    print(
        f"[clip/local] fit (black bars) -> output {out_w}x{out_h} "
        f"(H.264, crf {OUTPUT_CRF}{', captions' if ass_path else ''})",
        flush=True,
    )
    vf = (
        f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    )
    run_dir = None
    if ass_path:
        run_dir = os.path.dirname(os.path.abspath(ass_path))
        vf += _subtitle_filter(ass_path)
    cmd = [
        _ffmpeg_path(), "-y", "-loglevel", "error",
        "-i", os.path.abspath(in_path),
        "-vf", vf,
        "-c:v", "libx264", "-preset", OUTPUT_PRESET, "-crf", str(OUTPUT_CRF),
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "192k",
        os.path.abspath(out_path),
    ]
    try:
        # The filtergraph contains only generated values and an allowlisted subtitle basename.
        subprocess.run(  # nosec B603
            cmd, check=True, cwd=run_dir, shell=False, timeout=MAX_RENDER_SECONDS
        )
    except BaseException:
        if os.path.exists(out_path):
            try:
                os.remove(out_path)
            except OSError:
                pass
        raise
    return out_path


def _reframe_vertical(
    in_path: str,
    out_path: str,
    aspect_ratio: str,
    ass_path: Optional[str] = None,
) -> str:
    """Crop the cut clip to the target aspect ratio, tracking faces if possible."""
    try:
        import cv2  # type: ignore
    except ImportError as e:
        raise RuntimeError(
            "opencv-python is required for --mode local. Install it with:\n"
            "    pip install -r requirements-local.txt"
        ) from e

    target_ratio = _ratio(aspect_ratio)
    cap = cv2.VideoCapture(in_path)
    proc = None
    try:
        if not cap.isOpened():
            raise RuntimeError("Could not open the input video.")

        src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if (
            src_w <= 0 or src_h <= 0
            or src_w * src_h > MAX_FRAME_PIXELS
            or not math.isfinite(fps) or not 0 < fps <= MAX_FPS
        ):
            raise ValueError("Video dimensions or frame rate are outside supported limits.")

        # Compute the largest crop that fits inside the frame at the target ratio.
        if target_ratio < src_w / src_h:
            crop_h = src_h
            crop_w = int(crop_h * target_ratio)
        else:
            crop_w = src_w
            crop_h = int(crop_w / target_ratio)
        crop_w = max(2, crop_w - (crop_w % 2))
        crop_h = max(2, crop_h - (crop_h % 2))

        out_w, out_h = _output_size(target_ratio)
        print(
            f"[clip/local] crop {crop_w}x{crop_h} -> output {out_w}x{out_h} "
            f"(H.264, crf {OUTPUT_CRF}{', captions' if ass_path else ''})",
            flush=True,
        )

        vf = f"scale={out_w}:{out_h}:flags=lanczos,setsar=1"
        run_dir = None
        if ass_path:
            # Referenced by bare filename + cwd: avoids Windows drive-letter
            # colons, which the subtitles filter would treat as separators.
            run_dir = os.path.dirname(os.path.abspath(ass_path))
            vf += _subtitle_filter(ass_path)

        # Raw BGR frames in on stdin; audio comes from the cut clip.
        cmd = [
            _ffmpeg_path(), "-y", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{crop_w}x{crop_h}", "-r", f"{fps:.5f}", "-i", "-",
            "-i", os.path.abspath(in_path),
            "-map", "0:v:0", "-map", "1:a:0?",
            "-vf", vf,
            "-c:v", "libx264", "-preset", OUTPUT_PRESET, "-crf", str(OUTPUT_CRF),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            os.path.abspath(out_path),
        ]
        # Raw frames are streamed to the resolved FFmpeg binary; shell parsing is disabled.
        proc = subprocess.Popen(  # nosec B603
            cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            cwd=run_dir, shell=False, close_fds=True,
        )

        face_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
        scale = min(1.0, DETECT_WIDTH / float(src_w))
        min_face = max(16, int(40 * scale))

        center = [src_w / 2.0, src_h / 2.0]   # where the crop window is now
        target = [src_w / 2.0, src_h / 2.0]   # latest face position
        have_face = False
        smoothing = 0.15  # how aggressively to chase the target each frame
        idx = 0
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            if idx % DETECT_EVERY == 0:
                small = frame if scale >= 1.0 else cv2.resize(
                    frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA
                )
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                faces = face_cascade.detectMultiScale(
                    gray, scaleFactor=1.1, minNeighbors=5, minSize=(min_face, min_face)
                )
                if len(faces) > 0:
                    # Pick the largest face — usually the speaker.
                    x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
                    target = [(x + w / 2.0) / scale, (y + h / 2.0) / scale]
                    if not have_face:
                        center = list(target)  # first sighting: jump, don't glide
                        have_face = True
            idx += 1

            center[0] += (target[0] - center[0]) * smoothing
            center[1] += (target[1] - center[1]) * smoothing
            x0 = max(0, min(src_w - crop_w, int(center[0]) - crop_w // 2))
            y0 = max(0, min(src_h - crop_h, int(center[1]) - crop_h // 2))
            cropped = frame[y0:y0 + crop_h, x0:x0 + crop_w]
            try:
                proc.stdin.write(cropped.tobytes())
            except (BrokenPipeError, OSError):
                break  # ffmpeg exited early; its return code is checked below

        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            return_code = proc.wait(timeout=MAX_RENDER_SECONDS)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.wait()
            raise TimeoutError("FFmpeg exceeded the rendering time limit.") from exc
        if return_code != 0:
            raise RuntimeError("ffmpeg failed while encoding the cropped clip")
    except BaseException:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()
        if os.path.exists(out_path):
            try:
                os.remove(out_path)
            except OSError:
                pass
        raise
    finally:
        if proc is not None and proc.stdin is not None and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except OSError:
                pass
        cap.release()
    return out_path


def crop_clip_local(
    source_path: str,
    start_time: float,
    end_time: float,
    aspect_ratio: str,
    out_path: str,
    segments: Optional[List[Dict]] = None,
    caption_style: str = "none",
    framing: str = "fit",
) -> str:
    """Cut + reframe (+ caption) one highlight, returning the local mp4 path.

    framing: "fit" keeps the whole frame with black bars; "crop" fills the frame
    and tracks faces (cuts off the sides of a wider source).
    """
    source = _video_path(source_path)
    start_time, end_time = _validate_times(start_time, end_time)
    _ratio(aspect_ratio)
    if caption_style not in ("none", "pop", "classic", "minimal"):
        raise ValueError(f"Unknown caption style: {caption_style!r}.")
    if framing not in ("fit", "crop"):
        raise ValueError(f"Unknown framing: {framing!r}.")
    output = _output_path(out_path, source)

    with tempfile.TemporaryDirectory(prefix="shorts-", dir=str(output.parent)) as work_dir:
        cut_path = str(Path(work_dir) / "cut.mp4")
        staged_output = str(Path(work_dir) / "render.mp4")
        ass_used: Optional[str] = None
        if segments and caption_style != "none":
            out_w, out_h = _output_size(_ratio(aspect_ratio))
            ass_text = build_ass(segments, start_time, end_time, out_w, out_h, caption_style)
            if ass_text:
                ass_used = str(Path(work_dir) / "captions.ass")
                with open(ass_used, "w", encoding="utf-8", newline="\n") as f:
                    f.write(ass_text)
            else:
                print("[clip/local] no speech in this clip; skipping captions", flush=True)

        _cut_subclip(str(source), start_time, end_time, cut_path)
        reframe = _reframe_fit if framing == "fit" else _reframe_vertical
        reframe(cut_path, staged_output, aspect_ratio, ass_path=ass_used)
        if not Path(staged_output).is_file() or Path(staged_output).stat().st_size == 0:
            raise RuntimeError("FFmpeg did not produce a valid output video.")
        os.replace(staged_output, output)
    return out_path


def crop_highlights_local(
    source_path: str,
    highlights: List[Dict],
    aspect_ratio: str = "9:16",
    out_dir: Optional[str] = None,
    segments: Optional[List[Dict]] = None,
    caption_style: str = "none",
    framing: str = "fit",
) -> List[Dict]:
    out_dir = out_dir or LOCAL_OUTPUT_DIR
    os.makedirs(out_dir, exist_ok=True)
    if len(highlights) > 100:
        raise ValueError("At most 100 highlight candidates can be rendered.")
    results: List[Dict] = []
    for i, h in enumerate(highlights, 1):
        out_path = os.path.join(out_dir, f"short_{i:02d}.mp4")
        print(f"[clip/local] {i}/{len(highlights)}: {h.get('title', '(untitled)')}", flush=True)
        try:
            crop_clip_local(
                source_path,
                float(h["start_time"]),
                float(h["end_time"]),
                aspect_ratio,
                out_path,
                segments=segments,
                caption_style=caption_style,
                framing=framing,
            )
            results.append({**h, "clip_url": out_path})
        except Exception as e:
            print(f"[clip/local] {i} failed: {e}", flush=True)
            results.append({**h, "clip_url": None, "error": str(e)})
    return results
