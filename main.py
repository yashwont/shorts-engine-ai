"""CLI entry point.

Usage:
    python main.py "https://www.youtube.com/watch?v=..." \
        --num-clips 3 --aspect-ratio 9:16
"""
import argparse
import json
import sys

# Windows uses 'charmap' by default, which can't encode Unicode characters
# like →. Reconfigure stdout/stderr to UTF-8 so output works on all platforms.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from shorts_generator import config, generate_shorts


def _redact_secrets(message: str) -> str:
    for secret in (
        config.MUAPI_API_KEY,
        config.OPENAI_API_KEY,
        config.GEMINI_API_KEY,
    ):
        if secret:
            message = message.replace(secret, "[REDACTED]")
    return message


def main() -> int:
    parser = argparse.ArgumentParser(description="Shorts Engine AI")
    parser.add_argument("url", help="YouTube URL, file:// URL, or local file path")
    parser.add_argument(
        "--mode",
        choices=["api", "local"],
        default="api",
        help="api (default, MuAPI) or local (remote URL, file://, or local path + faster-whisper + LLM provider + ffmpeg).",
    )
    parser.add_argument("--num-clips", type=int, default=3, help="How many shorts to render (default: 3)")
    parser.add_argument("--aspect-ratio", default="9:16", help="Output aspect ratio (default: 9:16)")
    parser.add_argument("--format", default="720", help="Source download resolution: 360 / 480 / 720 / 1080 (default: 720)")
    parser.add_argument("--language", default=None, help="Force Whisper language code, e.g. 'en' (default: auto-detect)")
    parser.add_argument(
        "--captions",
        choices=["none", "pop", "classic", "minimal"],
        default="none",
        help="Burn in captions (local mode only; default: none)",
    )
    parser.add_argument(
        "--framing",
        choices=["fit", "crop"],
        default="fit",
        help="fit = whole frame with black bars (default); crop = fill the frame, tracking faces (local mode only)",
    )
    parser.add_argument(
        "--highlights-json",
        default=None,
        help="Re-render highlights from a JSON file (a list, or a result file with a 'highlights' key) "
             "instead of transcribing and asking the LLM again (local mode only)",
    )
    parser.add_argument("--output-json", default=None, help="Write the full result JSON to this path")
    args = parser.parse_args()

    saved_highlights = None
    if args.highlights_json:
        try:
            with open(args.highlights_json, encoding="utf-8") as f:
                data = json.load(f)
            saved_highlights = data["highlights"] if isinstance(data, dict) else data
            if not saved_highlights or not all(
                isinstance(h, dict) and "start_time" in h and "end_time" in h for h in saved_highlights
            ):
                raise ValueError("expected a non-empty list of highlights with start_time and end_time")
        except (OSError, ValueError, KeyError) as e:
            print(f"\nFAILED: could not read --highlights-json: {e}", file=sys.stderr)
            return 1

    try:
        result = generate_shorts(
            youtube_url=args.url,
            num_clips=args.num_clips,
            aspect_ratio=args.aspect_ratio,
            download_format=args.format,
            language=args.language,
            mode=args.mode,
            caption_style=args.captions,
            framing=args.framing,
            highlights=saved_highlights,
        )
    except Exception as e:
        print(f"\nFAILED: {_redact_secrets(str(e))}", file=sys.stderr)
        return 1

    print("\n" + "=" * 72)
    print(f"Mode:          {result.get('mode', args.mode)}")
    print(f"Source video:  {result['source_video_url']}")
    print(f"Highlights:    {len(result['highlights'])} candidates → kept top {len(result['shorts'])}")
    print("=" * 72)
    for i, s in enumerate(result["shorts"], 1):
        print(f"\n#{i}  score={s.get('score')}  {s.get('start_time'):.1f}s → {s.get('end_time'):.1f}s")
        print(f"     title:  {s.get('title')}")
        print(f"     hook:   {s.get('hook_sentence')}")
        if s.get("description"):
            print(f"     desc:   {s['description']}")
        if s.get("hashtags"):
            print(f"     tags:   {' '.join(s['hashtags'])}")
        if s.get("clip_url"):
            print(f"     clip:   {s['clip_url']}")
        else:
            print(f"     clip:   FAILED ({s.get('error')})")

    if args.output_json:
        with open(args.output_json, "w") as f:
            json.dump(result, f, indent=2)
        print(f"\nFull JSON written to {args.output_json}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
