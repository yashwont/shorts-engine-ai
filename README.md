# Shorts Engine AI

Turn a long video into several vertical, viral-ready short clips. This project supports a hosted MuAPI workflow and a self-hosted local workflow, plus a localhost web interface.

[![CI](https://github.com/yashwont/shorts-engine-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/yashwont/shorts-engine-ai/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/yashwont/shorts-engine-ai)](https://github.com/yashwont/shorts-engine-ai/releases)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Flask](https://img.shields.io/badge/Flask-Web_Framework-000000?logo=flask)](https://flask.palletsprojects.com/)
[![FFmpeg](https://img.shields.io/badge/FFmpeg-Video_Processing-007808?logo=ffmpeg)](https://ffmpeg.org/)
[![OpenCV](https://img.shields.io/badge/OpenCV-Computer_Vision-5C3EE8?logo=opencv)](https://opencv.org/)
[![Gemini](https://img.shields.io/badge/AI-Gemini-4285F4?logo=googlegemini)](https://ai.google.dev/)
[![OpenAI](https://img.shields.io/badge/AI-OpenAI-412991)](https://openai.com/)
[![Dependabot](https://img.shields.io/badge/Dependabot-Enabled-025E8C?logo=dependabot)](https://github.com/yashwont/shorts-engine-ai/pulls)
[![Platform](https://img.shields.io/badge/Platform-Cross_Platform-blue)](https://github.com/yashwont/shorts-engine-ai)


## Application Preview

![Shorts Engine AI Dashboard](docs/dashboard.png)

The web studio provides an intuitive interface for AI-powered video clipping, configurable aspect ratios, customizable captions, intelligent highlight selection, and local or cloud-based processing.

## Highlights

- **Two engines:** cloud processing with MuAPI or local processing with `yt-dlp`, faster-whisper, OpenAI/Gemini, FFmpeg, and OpenCV
- **YouTube and local media:** API mode downloads YouTube content; local mode accepts YouTube, `file://` URLs, local video paths, and links supported by `yt-dlp`
- **AI highlight ranking:** scores moments from 0–100 and returns a title, hook, reason, hashtags, and description
- **Short-video framing:** 9:16, 1:1, 4:5, 16:9, fit with black bars, or face-aware crop
- **Burned-in captions:** pop, classic, and minimal styles in local mode
- **Web studio:** upload or paste a source, monitor live progress, browse history, cancel jobs, download clips, and re-render saved highlights
- **Caching:** downloaded videos and local transcripts are reused when possible
- **No-speech fallback:** local mode can divide a silent or speech-free source into evenly spaced clips
- **CLI and Python API:** automate generation or integrate it into another application

## How It Works

1. Download or open the source video.
2. Transcribe it with MuAPI Whisper or local faster-whisper.
3. Split long transcripts into overlapping chunks.
4. Rank the transcript for hooks, emotion, opinion moments, revelations, conflict, quotable lines, stories, and practical value.
5. Remove overlapping highlights and keep the best clips.
6. Cut, reframe, and optionally burn in captions.
7. Return clip paths or hosted URLs, along with metadata and the full result as JSON.

## Engines

| Step | Cloud API mode | Local mode |
|---|---|---|
| Download | MuAPI YouTube download | `yt-dlp` or a local file |
| Transcription | MuAPI OpenAI Whisper | faster-whisper |
| Highlight ranking | MuAPI LLM | OpenAI or Gemini |
| Rendering | MuAPI auto-crop | FFmpeg and optional OpenCV face tracking |
| Captions | Not supported | Pop, classic, or minimal |
| Output | Hosted MP4 URLs | Local MP4 files |
| Typical requirements | `MUAPI_API_KEY` | `ffmpeg`, `ffprobe`, and an LLM API key |

## Requirements

### All modes

- Python 3.10 or newer
- Internet access for remote sources and API calls

### Cloud API mode

- A MuAPI API key

### Local mode

- FFmpeg and FFprobe on `PATH`
- The local Python dependencies
- `OPENAI_API_KEY` or `GEMINI_API_KEY`, based on `LLM_PROVIDER`
- Optional CUDA support for faster-whisper

## Installation

### 1. Clone and enter the repository

```bash
git clone https://github.com/yashwont/shorts-engine-ai.git
cd shorts-engine-ai
```

### 2. Create a virtual environment

Windows (PowerShell):

```powershell
py -3.10 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```

Linux/macOS:

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
```

### 3. Install dependencies

Cloud API mode:

```bash
pip install -r requirements.txt
```

Local mode or the web studio:

```bash
pip install -r requirements-local.txt
```

`requirements-local.txt` includes the web dependencies and all optional local engine packages.

### 4. Install FFmpeg

Windows:

```powershell
winget install --id Gyan.FFmpeg -e
```

Then open a new terminal and verify:

```powershell
ffmpeg -version
ffprobe -version
```

Ubuntu/Debian:

```bash
sudo apt update
sudo apt install ffmpeg
```

macOS with Homebrew:

```bash
brew install ffmpeg
```

### 5. Configure environment variables

Copy the example file:

```bash
# Windows PowerShell
Copy-Item .env.example .env

# Linux/macOS
cp .env.example .env
```

Minimum cloud setup:

```dotenv
MUAPI_API_KEY=your_muapi_key
```

Minimum local setup with OpenAI:

```dotenv
LLM_PROVIDER=openai
OPENAI_API_KEY=your_openai_key
```

Minimum local setup with Gemini:

```dotenv
LLM_PROVIDER=gemini
GEMINI_API_KEY=your_gemini_key
GEMINI_MODEL=gemini-2.5-flash
GEMINI_FALLBACK_MODEL=gemini-3.5-flash-lite
```

Environment variables can also be exported in the shell instead of using `.env`.

## Quick Start

### Cloud API mode

```bash
python main.py "https://www.youtube.com/watch?v=VIDEO_ID"
```

### Local mode

```bash
python main.py "https://www.youtube.com/watch?v=VIDEO_ID" --mode local
```

The default output directory is `output/`. Generated clips are named `short_01.mp4`, `short_02.mp4`, and so on.

### Local file

```bash
python main.py "C:\Videos\interview.mp4" --mode local
python main.py "file:///C:/Videos/interview.mp4" --mode local
```

On Linux/macOS:

```bash
python main.py "/home/user/Videos/interview.mp4" --mode local
python main.py "file:///home/user/Videos/interview.mp4" --mode local
```

### Add captions and change framing

```bash
python main.py "source.mp4" --mode local \
  --num-clips 5 \
  --aspect-ratio 9:16 \
  --framing crop \
  --captions pop \
  --language en
```

Available caption styles:

- `none` — no burned-in captions
- `pop` — bold, a few words at a time, current word highlighted
- `classic` — standard white text with a dark outline
- `minimal` — smaller, quieter text

### Save the complete JSON result

```bash
python main.py "https://www.youtube.com/watch?v=VIDEO_ID" \
  --num-clips 5 \
  --output-json result.json
```

The JSON includes the source, transcript, all ranked highlights, and generated clips.

### Re-render saved highlights

The local re-render workflow skips downloading, transcription, and AI ranking, but it still opens or reuses the source for the new cut:

```bash
python main.py "source.mp4" \
  --mode local \
  --highlights-json result.json \
  --aspect-ratio 1:1 \
  --framing fit \
  --captions classic
```

`--highlights-json` accepts either:

- a top-level list of highlight objects
- a result JSON object containing a `highlights` key

## CLI Options

| Option | Default | Description |
|---|---:|---|
| `url` | required | YouTube URL, supported remote URL, `file://` URL, or local path |
| `--mode` | `api` | `api` or `local` |
| `--num-clips` | `3` | Number of clips to render, from 1 upward |
| `--aspect-ratio` | `9:16` | Any `width:height`, including `9:16`, `1:1`, `4:5`, and `16:9` |
| `--format` | `720` | Source quality: `360`, `480`, `720`, or `1080` |
| `--language` | auto-detect | ISO language code such as `en`, `es`, `hi`, or `ja` |
| `--captions` | `none` | Local captions: `none`, `pop`, `classic`, or `minimal` |
| `--framing` | `fit` | Local framing: `fit` or `crop` |
| `--highlights-json` | unset | Re-render a saved highlight list |
| `--output-json` | unset | Write the complete structured result to a file |

The CLI prints the ranked highlight count, selected clip times, titles, hooks, descriptions, hashtags, and generated clip locations or URLs.

## Web Studio

Start the local browser UI:

```bash
python app.py
```

It opens `http://127.0.0.1:5000` by default.

The studio supports:

- YouTube and other `yt-dlp`-supported links
- Local file uploads
- Local and cloud engines
- 9:16, 1:1, 4:5, and 16:9 output
- Fit or face-aware crop framing
- Caption styles
- One to ten clips
- Live progress and logs
- Job history mirrored to persistent `job.json` files
- Job cancellation
- Clip download
- Tweak-and-re-render for completed local jobs

The server remains bound to localhost. Only one rendering job runs at a time.

To change the port or browser behavior:

```dotenv
UI_PORT=5000
UI_NO_BROWSER=1
```

Set `UI_NO_BROWSER=1` to avoid automatically opening a browser.

## Python API

```python
from shorts_generator import generate_shorts

result = generate_shorts(
    "C:/Videos/podcast.mp4",
    num_clips=5,
    aspect_ratio="9:16",
    download_format="1080",
    language="en",
    mode="local",
    caption_style="pop",
    framing="crop",
)

print(result["source_video_url"])

for clip in result["shorts"]:
    print(
        clip["score"],
        clip["start_time"],
        clip["end_time"],
        clip["title"],
        clip["clip_url"],
    )
```

The function returns:

```text
{
  mode,
  source_video_url,
  transcript,
  highlights,
  shorts
}
```

Each short generally contains `title`, `start_time`, `end_time`, `score`, `hook_sentence`, `virality_reason`, `description`, `hashtags`, and `clip_url`. Individual clip failures may include an `error` field and a null `clip_url`.

## Output Example

```text
========================================================================
Highlights:    7 candidates → kept top 3
========================================================================

#1  score=92  124.3s → 187.6s
     title:  The one mistake that cost me $50K
     hook:   Nobody talks about this, but it killed my first startup...
     clip:   output/short_01.mp4

#2  score=88  730.1s → 781.4s
     title:  The framework I use for every decision
     hook:   Here is the simple rule...
     clip:   output/short_02.mp4
```

## Configuration Reference

### MuAPI

```dotenv
MUAPI_API_KEY=your_key
MUAPI_BASE_URL=https://api.muapi.ai/api/v1
MUAPI_POLL_INTERVAL=5
MUAPI_POLL_TIMEOUT=600
```

### OpenAI

```dotenv
LLM_PROVIDER=openai
OPENAI_API_KEY=your_key
OPENAI_MODEL=gpt-4o-mini
```

### Gemini

```dotenv
LLM_PROVIDER=gemini
GEMINI_API_KEY=your_key
GEMINI_MODEL=gemini-2.5-flash
GEMINI_FALLBACK_MODEL=gemini-3.5-flash-lite
```

### Local Whisper

```dotenv
LOCAL_WHISPER_MODEL=base
LOCAL_WHISPER_DEVICE=auto
LOCAL_WHISPER_VAD_FILTER=false
```

Whisper model examples: `tiny`, `base`, `small`, `medium`, or `large-v3`. Device values: `auto`, `cpu`, or `cuda`.

For custom Voice Activity Detection parameters:

```dotenv
LOCAL_WHISPER_VAD_PARAMETERS={"threshold":0.5,"min_speech_duration_ms":250,"max_speech_duration_s":inf,"min_silence_duration_ms":2000,"speech_pad_ms":400}
```

### Local rendering

```dotenv
LOCAL_OUTPUT_DIR=output
LOCAL_OUTPUT_SHORT_SIDE=1080
LOCAL_OUTPUT_CRF=18
LOCAL_OUTPUT_PRESET=veryfast
LOCAL_DETECT_EVERY=3
```

- `LOCAL_OUTPUT_SHORT_SIDE` controls the short side of the final frame. It becomes 1080x1920 for 9:16.
- Lower `LOCAL_OUTPUT_CRF` improves quality but produces larger files.
- `LOCAL_OUTPUT_PRESET` controls encode speed.
- `LOCAL_DETECT_EVERY` controls face-detection frequency during crop framing.

### Web UI

```dotenv
UI_PORT=5000
UI_NO_BROWSER=1
```

## Cache and Re-use Behavior

Local YouTube downloads are cached in `LOCAL_OUTPUT_DIR` using the YouTube video ID and requested quality.

Local transcripts are cached beside the source output as SRT files named from the source and quality. The transcript is reused when it is newer than the source video.

The web studio saves:

- uploaded source files
- clips
- result JSON
- saved highlights
- job metadata
- live log lines

The web server loads previous jobs from `job.json` files on startup. Jobs interrupted by server restart are marked failed.

## Project Structure

```text
Shorts-Engine-AI/
├── main.py                      CLI entry point
├── app.py                       Flask web studio
├── requirements.txt             Cloud/core dependencies
├── requirements-local.txt       Local + web dependencies
├── .env.example                 Environment variable template
├── webui/
│   ├── index.html               Studio interface
│   ├── app.js                   Job and upload UI
│   └── style.css                Studio styles
├── assets/
│   └── video-demo-thumb.png
└── shorts_generator/
    ├── __init__.py
    ├── config.py                Environment settings
    ├── pipeline.py              Engine orchestration
    ├── downloader.py            MuAPI downloader
    ├── transcriber.py           MuAPI transcription
    ├── highlights.py            Virality ranking and dedupe
    ├── clipper.py               MuAPI clip rendering
    ├── muapi.py                 MuAPI HTTP and polling
    └── local/
        ├── downloader.py         yt-dlp/local source handling
        ├── transcriber.py         faster-whisper and SRT cache
        ├── llm.py                OpenAI/Gemini selection
        ├── clipper.py            FFmpeg/OpenCV rendering
        └── captions.py            ASS burned-in captions
```

## Troubleshooting

### `MUAPI_API_KEY is not set`

Add the key to `.env` or export it in the shell. Verify that the web process was started after the `.env` change.

### `OPENAI_API_KEY is not set` or Gemini key error

Set `LLM_PROVIDER` to `openai` or `gemini`, then set the matching API key.

### `ffmpeg` or `ffprobe` was not found

Install FFmpeg, reopen the terminal, and verify both commands are available:

```bash
ffmpeg -version
ffprobe -version
```

### Whisper produced no segments

The source may contain no detectable speech. Local mode creates evenly spaced fallback clips; API mode currently stops with a no-speech error.

Try an explicit language code:

```bash
python main.py "video.mp4" --mode local --language en
```

### Faster-whisper is slow

Start with `tiny` or `base`, or use `LOCAL_WHISPER_DEVICE=cuda` with a CUDA-compatible PyTorch and faster-whisper setup.

### Uploaded files are not accepted

Uploaded files require local mode. Cloud API mode is intended for remote YouTube URLs.

### A port is already in use

Set another localhost port:

```dotenv
UI_PORT=5001
```

## Contributing

Contributions are welcome:

1. Fork the repository.
2. Create a focused feature or fix branch.
3. Install the relevant dependencies.
4. Test the CLI and, for UI changes, run `python app.py`.
5. Open a pull request with setup and verification details.

## License

This project is licensed under the [MIT License](LICENSE).
## Acknowledgements

This project builds upon the original
[AI YouTube Shorts Generator](https://github.com/Anil-matcha/AI-Youtube-Shorts-Generator)
by Anil-matcha, with additional development, features,
and technical enhancements.

The original MIT license and copyright notices are preserved.