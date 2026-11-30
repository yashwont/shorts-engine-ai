"""Local web UI for the Shorts generator.

    python app.py            # then open http://127.0.0.1:5000

Runs the existing CLI (main.py) as a background job, streams its log to the
browser, and serves the finished clips. Bound to localhost only.
"""
import json
import os
import re
import signal
import shutil
# Process arguments stay as an argv list; shell parsing is never used.
import subprocess  # nosec B404
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, request, send_from_directory
from werkzeug.utils import secure_filename

from shorts_generator import config

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = (ROOT / config.LOCAL_OUTPUT_DIR).resolve()
JOBS_DIR = OUTPUT_DIR / "jobs"
UPLOAD_DIR = OUTPUT_DIR / "uploads"
WEB_DIR = ROOT / "webui"
for d in (JOBS_DIR, UPLOAD_DIR):
    d.mkdir(parents=True, exist_ok=True)

ASPECTS = {"9:16", "1:1", "4:5", "16:9"}
QUALITIES = {"360", "480", "720", "1080"}
MODES = {"local", "api"}
CAPTIONS = {"none", "pop", "classic", "minimal"}
FRAMINGS = {"fit", "crop"}
LANG_RE = re.compile(r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$")
VIDEO_SUFFIXES = {
    ".3gp", ".avi", ".flv", ".m4v", ".mkv", ".mov", ".mp4",
    ".mpeg", ".mpg", ".mts", ".m2ts", ".ts", ".webm", ".wmv",
}
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
MAX_LOG_LINES = 2000

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 ** 3  # allow large local uploads

_lock = threading.Lock()
_jobs: dict = {}          # id -> job dict (in memory, mirrored to job.json)
_procs: dict = {}         # id -> subprocess.Popen
_active_id = None         # only one job runs at a time (shared output/ names)


# --------------------------------------------------------------------------- #
# Job persistence
# --------------------------------------------------------------------------- #
def _job_dir(job_id: str) -> Path:
    return JOBS_DIR / job_id


def _save(job: dict) -> None:
    data = {k: v for k, v in job.items() if k != "log"}
    tmp = _job_dir(job["id"]) / "job.json.tmp"
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(_job_dir(job["id"]) / "job.json")


def _load_existing() -> None:
    for p in JOBS_DIR.glob("*/job.json"):
        try:
            job = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        job["log"] = []
        if "candidates" not in job:  # jobs saved before re-render existed
            try:
                res = json.loads((p.parent / "result.json").read_text(encoding="utf-8"))
                job["candidates"] = len(res.get("highlights", []))
            except (OSError, ValueError):
                job["candidates"] = 0
        if job.get("status") in ("queued", "running"):
            job["status"] = "failed"
            job["error"] = "Interrupted (the server was restarted)."
        _jobs[job["id"]] = job


_load_existing()


def _public(job: dict, since: int = 0) -> dict:
    out = {k: v for k, v in job.items() if k not in ("log", "source")}
    out["log"] = job["log"][since:]
    out["log_total"] = len(job["log"])
    return out


# --------------------------------------------------------------------------- #
# Running a job
# --------------------------------------------------------------------------- #
STAGE_RULES = [
    ("clip", re.compile(r"^\[(clip|pipeline)")),
    ("highlights", re.compile(r"^\[highlights\]|falling back")),
    ("transcribe", re.compile(r"^\[transcribe")),
    ("download", re.compile(r"^\[download")),
]
CLIP_PROGRESS = re.compile(r"^\[clip(?:/local)?\]\s+(\d+)/(\d+)")


def _update_stage(job: dict, line: str) -> None:
    for stage, rx in STAGE_RULES:
        if rx.search(line):
            job["stage"] = stage
            break
    m = CLIP_PROGRESS.match(line)
    if m:
        job["clip_progress"] = {"current": int(m.group(1)), "total": int(m.group(2))}


@app.before_request
def enforce_local_request_origin():
    """Reject DNS-rebinding hosts and cross-origin browser requests."""
    try:
        host_header = urlsplit(f"//{request.host}")
        host = host_header.hostname
        host_header.port
    except ValueError:
        abort(400)
    if (
        host not in LOCAL_HOSTS
        or host_header.username is not None
        or host_header.password is not None
    ):
        abort(400)
    origin = request.headers.get("Origin")
    if origin:
        try:
            parsed = urlsplit(origin)
            parsed.port
        except ValueError:
            abort(403)
        if (
            parsed.scheme != "http"
            or parsed.netloc.lower() != request.host.lower()
            or parsed.username is not None
            or parsed.password is not None
        ):
            abort(403)



def _kill_tree(proc: subprocess.Popen) -> None:
    """Terminate the active rendering process safely."""
    try:
        if proc.poll() is not None:
            return

        if os.name == "nt":
            system_root = Path(
                os.environ.get("SystemRoot", r"C:\Windows")
            )

            taskkill = system_root / "System32" / "taskkill.exe"

            if taskkill.is_absolute() and taskkill.is_file():
                # The system utility and each argument are resolved independently of user input.
                subprocess.run(  # nosec B603
                    [
                        str(taskkill),
                        "/PID",
                        str(proc.pid),
                        "/T",
                        "/F",
                    ],
                    capture_output=True,
                    shell=False,
                    timeout=15,
                    check=True,
                )
                proc.wait(timeout=15)
            else:
                proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)

    except (OSError, subprocess.SubprocessError):
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            proc.kill()
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.wait()



def _collect_results(job: dict, json_path: Path) -> None:
    """Read the CLI's result JSON and move the rendered clips into the job dir."""
    result = json.loads(json_path.read_text(encoding="utf-8"))
    jdir = _job_dir(job["id"])
    shorts = []
    fallback = False
    for i, s in enumerate(result.get("shorts", []), 1):
        clip = s.get("clip_url")
        entry = {
            "title": s.get("title") or f"Clip {i}",
            "start": s.get("start_time"),
            "end": s.get("end_time"),
            "score": s.get("score"),
            "hook": s.get("hook_sentence") or "",
            "description": s.get("description") or "",
            "hashtags": s.get("hashtags") or [],
            "reason": s.get("virality_reason") or s.get("reason") or "",
            "error": s.get("error"),
            "file": None,
            "remote_url": None,
        }
        if str(s.get("reason", "")).startswith("No speech detected"):
            fallback = True
        if clip and re.match(r"^https?://", str(clip)):
            entry["remote_url"] = clip
        elif clip:
            src = Path(clip)
            if not src.is_absolute():
                src = ROOT / src
            if src.is_file():
                dest = jdir / f"clip_{i:02d}.mp4"
                shutil.move(str(src), str(dest))
                entry["file"] = dest.name
        shorts.append(entry)
    job["shorts"] = shorts
    job["fallback"] = fallback
    job["candidates"] = len(result.get("highlights", []))


def _run_job(job_id: str) -> None:
    global _active_id
    job = _jobs[job_id]
    jdir = _job_dir(job_id)
    json_path = jdir / "result.json"
    opts = job["options"]

    interpreter = Path(sys.executable).resolve(strict=True)
    cmd = [
        str(interpreter), "-u", str(ROOT / "main.py"), job["source"],
        "--mode", opts["mode"],
        "--num-clips", str(opts["num_clips"]),
        "--aspect-ratio", opts["aspect_ratio"],
        "--format", opts["quality"],
        "--captions", opts.get("captions", "none"),
        "--framing", opts.get("framing", "crop"),
        "--output-json", str(json_path),
    ]
    if opts.get("language"):
        cmd += ["--language", opts["language"]]

    if job.get("highlights_from"):
        # Re-render: hand the previous job's highlights to the CLI.
        try:
            prev = json.loads(
                (_job_dir(job["highlights_from"]) / "result.json").read_text(encoding="utf-8")
            )
            hl_path = jdir / "highlights.json"
            hl_path.write_text(json.dumps(prev["highlights"]), encoding="utf-8")
            cmd += ["--highlights-json", str(hl_path)]
        except (OSError, ValueError, KeyError) as e:
            job.update(status="failed", error=f"Couldn't load the saved highlights: {e}",
                       finished=time.time())
            _save(job)
            with _lock:
                _active_id = None
            return

    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    try:
        # The CLI path, interpreter, and arguments are fixed or validated before process creation.
        proc = subprocess.Popen(  # nosec B603
            cmd, cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace", creationflags=flags,
            start_new_session=(os.name != "nt"), shell=False, close_fds=True,
        )
    except OSError as e:
        job.update(status="failed", error=f"Could not start the job: {e}",
                   finished=time.time())
        _save(job)
        with _lock:
            _active_id = None
        return

    _procs[job_id] = proc
    job.update(status="running", stage="download", started=time.time())
    _save(job)

    failure = None
    try:
        with proc.stdout:
            for raw in proc.stdout:
                line = raw.rstrip()
                if not line:
                    continue
                if line.startswith("FAILED:"):
                    failure = line[len("FAILED:"):].strip()
                job["log"].append(line)
                if len(job["log"]) > MAX_LOG_LINES:
                    del job["log"][: len(job["log"]) - MAX_LOG_LINES]
                _update_stage(job, line)
        code = proc.wait()
    finally:
        _procs.pop(job_id, None)

    if job.get("cancel_requested"):
        job.update(status="cancelled", error=None)
    elif code == 0 and json_path.is_file():
        try:
            _collect_results(job, json_path)
            job["status"] = "done"
            job["stage"] = "done"
        except Exception as e:  # noqa: BLE001
            job.update(status="failed", error=f"Could not read results: {e}")
    else:
        job.update(status="failed", error=failure or f"Exited with code {code}.")

    job["finished"] = time.time()
    _save(job)
    with _lock:
        _active_id = None


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
@app.get("/")
def index():
    return send_from_directory(WEB_DIR, "index.html")


@app.get("/static/<path:name>")
def static_files(name):
    return send_from_directory(WEB_DIR, name)


@app.get("/api/config")
def api_config():
    provider = config.LLM_PROVIDER
    local_key = config.GEMINI_API_KEY if provider == "gemini" else config.OPENAI_API_KEY
    return jsonify({
        "local_ready": bool(local_key),
        "api_ready": bool(config.MUAPI_API_KEY),
        "provider": provider,
        "whisper_model": config.LOCAL_WHISPER_MODEL,
        "active_job": _active_id,
    })


def _parse_options(f, base=None):
    """Validate user-supplied options, falling back to `base` then defaults.

    Returns (options, None) or (None, (message, status)).
    """
    b = base or {}
    mode = f.get("mode", b.get("mode", "local"))
    aspect = f.get("aspect_ratio", b.get("aspect_ratio", "9:16"))
    quality = f.get("quality", b.get("quality", "1080"))
    captions = f.get("captions", b.get("captions", "none")) or "none"
    framing = f.get("framing", b.get("framing", "fit")) or "fit"
    language = f.get("language", b.get("language") or "") or ""
    if not all(isinstance(value, str) for value in (mode, aspect, quality, captions, framing, language)):
        return None, ("Options must be text values.", 400)
    language = language.strip()
    try:
        raw_num_clips = f.get("num_clips", b.get("num_clips", 3))
        if isinstance(raw_num_clips, bool) or not re.fullmatch(r"\d{1,2}", str(raw_num_clips)):
            raise ValueError
        num_clips = int(raw_num_clips)
    except (TypeError, ValueError):
        return None, ("Number of clips must be a number.", 400)

    if mode not in MODES:
        return None, ("Unknown engine.", 400)
    if aspect not in ASPECTS:
        return None, ("Unsupported aspect ratio.", 400)
    if quality not in QUALITIES:
        return None, ("Unsupported quality.", 400)
    if captions not in CAPTIONS:
        return None, ("Unknown caption style.", 400)
    if framing not in FRAMINGS:
        return None, ("Unknown framing.", 400)
    if not 1 <= num_clips <= 10:
        return None, ("Clips must be between 1 and 10.", 400)
    if language and not LANG_RE.match(language):
        return None, ("Invalid language code.", 400)
    if mode == "local" and not (
        config.GEMINI_API_KEY if config.LLM_PROVIDER == "gemini" else config.OPENAI_API_KEY
    ):
        return None, (f"Local mode needs a {config.LLM_PROVIDER} API key in .env.", 400)
    if mode == "api" and not config.MUAPI_API_KEY:
        return None, ("Cloud API mode needs MUAPI_API_KEY in .env.", 400)
    if mode == "api":
        captions = "none"  # captions are rendered locally only
    return {"mode": mode, "num_clips": num_clips, "aspect_ratio": aspect,
            "quality": quality, "captions": captions, "framing": framing, "language": language or None}, None


def _start_job(source, label, opts, extra=None):
    """Register and launch a job. Returns (job_id, None) or (None, (msg, status))."""
    global _active_id
    with _lock:
        if _active_id:
            return None, ("Another job is still running. Wait for it or cancel it.", 409)
        job_id = uuid.uuid4().hex[:10]
        _job_dir(job_id).mkdir(parents=True)
        job = {
            "id": job_id, "source": source, "label": label, "options": opts,
            "status": "queued", "stage": "download", "created": time.time(),
            "shorts": [], "fallback": False, "error": None, "log": [],
            "clip_progress": None, "candidates": 0, **(extra or {}),
        }
        _jobs[job_id] = job
        _active_id = job_id
    _save(job)
    threading.Thread(target=_run_job, args=(job_id,), daemon=True).start()
    return job_id, None


@app.post("/api/jobs")
def create_job():
    f = request.form
    opts, err = _parse_options(f)
    if err:
        return jsonify(error=err[0]), err[1]
    mode = opts["mode"]

    upload = request.files.get("file")
    uploaded_path = None
    if upload and upload.filename:
        if mode == "api":
            return jsonify(error="Uploaded files need the Local engine."), 400
        safe_name = secure_filename(upload.filename) or "video.mp4"
        suffix = Path(safe_name).suffix.lower()
        if suffix not in VIDEO_SUFFIXES:
            return jsonify(error="Unsupported video file type."), 400
        name = f"{Path(safe_name).stem[:100]}{suffix}"
        dest = UPLOAD_DIR / f"{uuid.uuid4().hex}_{name}"
        try:
            upload.save(dest)
        except OSError:
            if dest.exists():
                dest.unlink()
            raise
        uploaded_path = dest
        source, label = str(dest.resolve()), name
    else:
        source = f.get("source") or ""
        if not isinstance(source, str):
            return jsonify(error="Source must be a URL or local video path."), 400
        source = source.strip().strip('"')
        label = source
        if not source:
            return jsonify(error="Paste a video link or choose a file."), 400
        try:
            parsed = urlsplit(source)
        except ValueError:
            return jsonify(error="Source URL is invalid."), 400
        if len(source) > 2048 or any(ord(char) < 32 for char in source):
            return jsonify(error="Source is too long or contains invalid characters."), 400
        if parsed.scheme.lower() in ("http", "https"):
            if (
                not parsed.hostname or parsed.username is not None
                or parsed.password is not None
            ):
                return jsonify(error="Source URL is invalid."), 400
            try:
                parsed.port
            except ValueError:
                return jsonify(error="Source URL is invalid."), 400
        elif parsed.scheme.lower() == "file":
            if mode == "api":
                return jsonify(error="Local files need the Local engine."), 400
            from shorts_generator.local.downloader import _resolve_local_path

            try:
                source = _resolve_local_path(source)
            except (OSError, RuntimeError, ValueError):
                source = None
            if not source:
                return jsonify(error="That local video file does not exist."), 400
            if Path(source).suffix.lower() not in VIDEO_SUFFIXES:
                return jsonify(error="Unsupported video file type."), 400
            label = Path(source).name
        else:
            if mode == "api":
                return jsonify(error="Local files need the Local engine."), 400
            try:
                local_path = Path(source).expanduser().resolve(strict=True)
            except (OSError, ValueError):
                return jsonify(error="That isn't a link and no such file exists."), 400
            if not local_path.is_file():
                return jsonify(error="Local source must be a video file."), 400
            if local_path.suffix.lower() not in VIDEO_SUFFIXES:
                return jsonify(error="Unsupported video file type."), 400
            source = str(local_path)
            label = local_path.name

    job_id, err = _start_job(source, label, opts)
    if err:
        if uploaded_path is not None and uploaded_path.exists():
            uploaded_path.unlink()
        return jsonify(error=err[0]), err[1]
    return jsonify(id=job_id), 201


@app.post("/api/jobs/<job_id>/rerun")
def rerun_job(job_id):
    """Re-render a finished Local job's clips with different settings.

    Reuses the same highlights (no new transcription or LLM call), so the
    clips are the same moments in a new format / caption style.
    """
    old = _jobs.get(job_id)
    if not old:
        abort(404)
    if old["status"] != "done" or old["options"]["mode"] != "local":
        return jsonify(error="Only finished Local jobs can be re-rendered."), 409
    if not (_job_dir(job_id) / "result.json").is_file():
        return jsonify(error="This job has no saved highlights to reuse."), 409

    body = request.get_json(silent=True) or request.form
    opts, err = _parse_options(body, base=old["options"])
    if err:
        return jsonify(error=err[0]), err[1]
    if opts["mode"] != "local":
        return jsonify(error="Re-rendering needs the Local engine."), 400
    if old.get("candidates"):
        opts["num_clips"] = min(opts["num_clips"], old["candidates"])

    new_id, err = _start_job(old["source"], old["label"], opts, extra={"highlights_from": job_id})
    if err:
        return jsonify(error=err[0]), err[1]
    return jsonify(id=new_id), 201


@app.get("/api/jobs")
def list_jobs():
    jobs = sorted(_jobs.values(), key=lambda j: j["created"], reverse=True)
    return jsonify([
        {k: j.get(k) for k in ("id", "label", "status", "created", "options", "fallback")}
        | {"clips": len(j.get("shorts", []))}
        for j in jobs
    ])


@app.get("/api/jobs/<job_id>")
def get_job(job_id):
    job = _jobs.get(job_id)
    if not job:
        abort(404)
    since = request.args.get("since", default=0, type=int)
    return jsonify(_public(job, max(0, since)))


@app.post("/api/jobs/<job_id>/cancel")
def cancel_job(job_id):
    job = _jobs.get(job_id)
    proc = _procs.get(job_id)
    if not job or not proc:
        return jsonify(error="That job isn't running."), 409
    job["cancel_requested"] = True
    _kill_tree(proc)
    return jsonify(ok=True)


@app.delete("/api/jobs/<job_id>")
def delete_job(job_id):
    job = _jobs.get(job_id)
    if not job:
        abort(404)
    if job["status"] in ("queued", "running"):
        return jsonify(error="Cancel the job before deleting it."), 409
    _jobs.pop(job_id, None)
    shutil.rmtree(_job_dir(job_id), ignore_errors=True)
    return jsonify(ok=True)


@app.get("/media/<job_id>/<name>")
def media(job_id, name):
    if job_id not in _jobs or not re.match(r"^clip_\d{2}\.mp4$", name):
        abort(404)
    resp = send_from_directory(_job_dir(job_id), name, conditional=True)
    if request.args.get("download"):
        title = next((s["title"] for s in _jobs[job_id]["shorts"] if s.get("file") == name), name)
        safe = re.sub(r"[^\w\- ]+", "", title).strip() or name[:-4]
        resp.headers["Content-Disposition"] = f'attachment; filename="{safe}.mp4"'
    return resp


def main() -> None:
    host, port = "127.0.0.1", int(os.getenv("UI_PORT", "5000"))
    url = f"http://{host}:{port}"
    print(f"Shorts Engine AI running at {url}  (Ctrl+C to stop)", flush=True)
    if os.getenv("UI_NO_BROWSER") != "1":
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host=host, port=port, threaded=True, debug=False)


if __name__ == "__main__":
    main()
