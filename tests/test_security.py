"""Focused regression tests for security-sensitive inputs and subprocess handling."""

import os
import subprocess
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import app as web_app
from main import _redact_secrets
from shorts_generator import config, generate_shorts
from shorts_generator.local import clipper, llm
from shorts_generator.local.downloader import _resolve_local_path
from shorts_generator.pipeline import _probe_duration


class RenderingValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.source = self.root / "source.mp4"
        self.source.write_bytes(b"test video placeholder")
        self.output = self.root / "result.mp4"

    def test_invalid_aspect_ratios_are_rejected(self):
        for ratio in ("0:16", "9:0", "nan:1", "9999:1", "9/16"):
            with self.subTest(ratio=ratio):
                with self.assertRaises(ValueError):
                    clipper._ratio(ratio)
                with self.assertRaises(ValueError):
                    generate_shorts(
                        "https://example.test/video.mp4", aspect_ratio=ratio
                    )

    def test_invalid_numeric_parameters_are_rejected(self):
        for count in (0, -1, 11, 1.5, True):
            with self.subTest(count=count):
                with self.assertRaises(ValueError):
                    generate_shorts("https://example.test/video.mp4", num_clips=count)

        for start, end in ((-1, 2), (1, 1), (0, float("nan")), (0, float("inf")), (0, 601)):
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    clipper._validate_times(start, end)

        for times in (
            {"start_time": float("nan"), "end_time": 2},
            {"start_time": 0, "end_time": float("inf")},
            {"start_time": 0, "end_time": 601},
        ):
            with self.subTest(times=times):
                with self.assertRaises(ValueError):
                    generate_shorts(
                        "https://example.test/video.mp4",
                        mode="local",
                        highlights=[times],
                    )
        for invalid in ("720p", "12000"):
            with self.subTest(quality=invalid):
                with self.assertRaises(ValueError):
                    generate_shorts("https://example.test/video.mp4", download_format=invalid)
        with self.assertRaises(ValueError):
            generate_shorts("https://example.test/video.mp4", language="../en")

    def test_missing_ffmpeg_fails_explicitly(self):
        with patch.object(clipper.shutil, "which", return_value=None):
            with self.assertRaisesRegex(FileNotFoundError, "FFmpeg"):
                clipper.crop_clip_local(
                    str(self.source), 0, 5, "9:16", str(self.output)
                )

    def test_missing_ffprobe_uses_duration_fallback(self):
        with patch("shutil.which", return_value=None):
            self.assertEqual(_probe_duration(str(self.source)), 0.0)

    def test_invalid_video_paths_are_rejected(self):
        with self.assertRaises(ValueError):
            clipper.crop_clip_local(
                str(self.root / "missing.mp4"), 0, 5, "9:16", str(self.output)
            )
        with self.assertRaises(ValueError):
            clipper.crop_clip_local(
                str(self.root), 0, 5, "9:16", str(self.output)
            )
        with self.assertRaises(ValueError):
            clipper.crop_clip_local(
                str(self.source), 0, 5, "9:16", str(self.source)
            )

    def test_unsafe_caption_filter_inputs_are_rejected(self):
        self.assertEqual(
            clipper._subtitle_filter(str(self.root / "captions.ass")),
            ",subtitles=captions.ass",
        )
        for path in (
            str(self.root / "captions';drawtext=text=owned.ass"),
            str(self.root / "captions,overlay.ass"),
            str(self.root / "captions]evil.ass"),
        ):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    clipper._subtitle_filter(path)

    def test_subprocess_failure_is_propagated(self):
        executable = self.root / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        executable.write_bytes(b"placeholder")
        with (
            patch.object(clipper.shutil, "which", return_value=str(executable)),
            patch.object(
                clipper.subprocess,
                "run",
                side_effect=subprocess.CalledProcessError(1, ["ffmpeg"]),
            ) as run,
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                clipper._cut_subclip(str(self.source), 0, 5, str(self.output))
        self.assertFalse(run.call_args.kwargs["shell"])
        self.assertTrue(Path(run.call_args.args[0][0]).is_absolute())

    def test_subprocess_timeout_cleans_temporary_work_files(self):
        executable = self.root / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        executable.write_bytes(b"placeholder")
        with (
            patch.object(clipper, "_ffmpeg_path", return_value=str(executable)),
            patch.object(
                clipper.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired("ffmpeg", 900),
            ),
        ):
            with self.assertRaises(subprocess.TimeoutExpired):
                clipper.crop_clip_local(
                    str(self.source), 0, 5, "9:16", str(self.output)
                )
        self.assertEqual(list(self.root.glob("shorts-*")), [])

    def test_valid_video_duration_is_detected(self):
        executable = self.root / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
        executable.write_bytes(b"placeholder")
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="12.5\n")
        with (
            patch("shutil.which", return_value=str(executable)),
            patch("subprocess.run", return_value=completed) as run,
        ):
            self.assertEqual(_probe_duration(str(self.source)), 12.5)
        self.assertFalse(run.call_args.kwargs["shell"])
        self.assertEqual(run.call_args.kwargs["timeout"], 30)


class WebInputSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        web_app.app.config["TESTING"] = True
        cls.client = web_app.app.test_client()

    def test_unsafe_options_are_rejected(self):
        response = self.client.post(
            "/api/jobs",
            data={"aspect_ratio": "0:16"},
        )
        self.assertEqual(response.status_code, 400)

    def test_cross_origin_and_untrusted_host_requests_are_rejected(self):
        cross_origin = self.client.get(
            "/api/config", headers={"Origin": "http://attacker.example"}
        )
        self.assertEqual(cross_origin.status_code, 403)
        untrusted_host = self.client.get(
            "/api/config", headers={"Host": "attacker.example"}
        )
        self.assertEqual(untrusted_host.status_code, 400)

    def test_api_responses_do_not_expose_keys_or_local_source_paths(self):
        with (
            patch.object(config, "OPENAI_API_KEY", "openai-test-secret"),
            patch.object(config, "MUAPI_API_KEY", "muapi-test-secret"),
        ):
            response = self.client.get("/api/config")
        self.assertNotIn(b"openai-test-secret", response.data)
        self.assertNotIn(b"muapi-test-secret", response.data)
        public = web_app._public(
            {"id": "job", "source": "C:\\private\\video.mp4", "log": []}
        )
        self.assertNotIn("source", public)

    def test_unsupported_upload_type_is_rejected(self):
        with (
            patch.object(config, "OPENAI_API_KEY", "test-key"),
            patch.object(config, "LLM_PROVIDER", "openai"),
        ):
            response = self.client.post(
                "/api/jobs",
                data={
                    "mode": "local",
                    "file": (BytesIO(b"not a video"), "payload.exe"),
                },
                content_type="multipart/form-data",
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Unsupported video file type", response.data)

    def test_uploaded_video_uses_a_sanitized_isolated_name(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            upload_dir = Path(temp_dir)
            with (
                patch.object(web_app, "UPLOAD_DIR", upload_dir),
                patch.object(config, "OPENAI_API_KEY", "test-key"),
                patch.object(config, "LLM_PROVIDER", "openai"),
                patch.object(web_app, "_start_job", return_value=("upload-job", None)) as start,
            ):
                response = self.client.post(
                    "/api/jobs",
                    data={
                        "mode": "local",
                        "file": (BytesIO(b"video"), "../../unsafe/name.mp4"),
                    },
                    content_type="multipart/form-data",
                )
            self.assertEqual(response.status_code, 201)
            saved_path = Path(start.call_args.args[0])
            self.assertEqual(saved_path.parent, upload_dir.resolve())
            self.assertEqual(saved_path.suffix, ".mp4")
            self.assertNotIn("..", saved_path.name)
            self.assertTrue(saved_path.is_file())

    def test_legitimate_local_files_and_remote_urls_remain_supported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            local_video = Path(temp_dir) / "interview.mp4"
            local_video.write_bytes(b"placeholder")
            self.assertEqual(
                _resolve_local_path(local_video.as_uri()),
                str(local_video.resolve()),
            )
            with (
                patch.object(config, "OPENAI_API_KEY", "test-key"),
                patch.object(config, "LLM_PROVIDER", "openai"),
                patch.object(web_app, "_start_job", return_value=("local-job", None)) as start,
            ):
                local_response = self.client.post(
                    "/api/jobs",
                    data={"mode": "local", "source": str(local_video)},
                )
            self.assertEqual(local_response.status_code, 201)
            self.assertEqual(start.call_args.args[0], str(local_video.resolve()))

        with (
            patch.object(config, "OPENAI_API_KEY", "test-key"),
            patch.object(config, "LLM_PROVIDER", "openai"),
            patch.object(web_app, "_start_job", return_value=("remote-job", None)) as start,
        ):
            remote_response = self.client.post(
                "/api/jobs",
                data={
                    "mode": "local",
                    "source": "https://www.youtube.com/watch?v=example",
                },
            )
        self.assertEqual(remote_response.status_code, 201)
        self.assertEqual(
            start.call_args.args[0], "https://www.youtube.com/watch?v=example"
        )

    def test_unsupported_source_scheme_is_rejected(self):
        with (
            patch.object(config, "OPENAI_API_KEY", "test-key"),
            patch.object(config, "LLM_PROVIDER", "openai"),
            patch.object(web_app, "_start_job") as start,
        ):
            response = self.client.post(
                "/api/jobs",
                data={"mode": "local", "source": "ftp://example.test/video.mp4"},
            )
        self.assertEqual(response.status_code, 400)
        start.assert_not_called()


class SecretHandlingTests(unittest.TestCase):
    def test_local_llm_module_loads_without_api_requests(self):
        self.assertTrue(callable(llm.call_local_llm))

    def test_cli_errors_redact_configured_credentials(self):
        with patch.object(config, "MUAPI_API_KEY", "must-not-appear"):
            self.assertEqual(
                _redact_secrets("provider rejected must-not-appear"),
                "provider rejected [REDACTED]",
            )


class CancellationTests(unittest.TestCase):
    def test_process_cancellation_terminates_and_reaps_process(self):
        class FakeProcess:
            pid = 12345

            def __init__(self):
                self.terminated = False
                self.waited = False

            def poll(self):
                return None

            def terminate(self):
                self.terminated = True

            def wait(self, timeout=None):
                self.waited = True
                return 0

        process = FakeProcess()
        if os.name == "nt":
            with patch.object(web_app.subprocess, "run") as run:
                web_app._kill_tree(process)
            if run.called:
                self.assertTrue(run.call_args.kwargs["shell"] is False)
            else:
                self.assertTrue(process.terminated)
        else:
            with patch.object(web_app.os, "killpg") as killpg:
                web_app._kill_tree(process)
            killpg.assert_called_once_with(process.pid, web_app.signal.SIGTERM)
        self.assertTrue(process.waited)


if __name__ == "__main__":
    unittest.main(verbosity=2)
