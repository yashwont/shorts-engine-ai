
"""Automated smoke tests for Shorts Engine AI."""

import subprocess
import sys
import unittest
from pathlib import Path

from flask import Flask
from app import app


ROOT_DIR = Path(__file__).resolve().parents[1]



class WebApplicationTests(unittest.TestCase):
    """Verify core Flask application functionality."""

    @classmethod
    def setUpClass(cls):
        app.config["TESTING"] = True
        cls.client = app.test_client()

    def get_response(self, path):
        """Make a test request and ensure resources are closed."""
        response = self.client.get(path)
        self.addCleanup(response.close)
        return response

    def test_flask_application(self):
        self.assertIsInstance(app, Flask)

    def test_homepage(self):
        response = self.get_response("/")
        self.assertEqual(response.status_code, 200)

    def test_application_branding(self):
        response = self.get_response("/")
        self.assertIn(b"Shorts Engine AI", response.data)

    def test_stylesheet(self):
        response = self.get_response("/static/style.css")
        self.assertEqual(response.status_code, 200)

    def test_javascript(self):
        response = self.get_response("/static/app.js")
        self.assertEqual(response.status_code, 200)

    def test_favicon(self):
        response = self.get_response("/static/favicon.svg")
        self.assertEqual(response.status_code, 200)

    def test_api_configuration(self):
        response = self.get_response("/api/config")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.is_json)

    def test_invalid_route(self):
        response = self.get_response("/nonexistent-test-route")
        self.assertEqual(response.status_code, 404)



class CLITests(unittest.TestCase):
    """Verify command-line interface functionality."""

    def test_cli_help(self):
        result = subprocess.run(
            [sys.executable, str(ROOT_DIR / "main.py"), "--help"],
            capture_output=True,
            text=True,
            cwd=ROOT_DIR,
            timeout=60,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Shorts Engine AI", result.stdout)

    def test_cli_arguments(self):
        result = subprocess.run(
            [sys.executable, str(ROOT_DIR / "main.py"), "--help"],
            capture_output=True,
            text=True,
            cwd=ROOT_DIR,
            timeout=60,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

        expected_arguments = [
            "--mode",
            "--num-clips",
            "--aspect-ratio",
            "--format",
            "--language",
            "--captions",
            "--framing",
            "--highlights-json",
            "--output-json",
        ]

        for argument in expected_arguments:
            with self.subTest(argument=argument):
                self.assertIn(argument, result.stdout)


class ProjectStructureTests(unittest.TestCase):
    """Verify essential project files are available."""

    def test_required_files(self):
        required_files = [
            "app.py",
            "main.py",
            "README.md",
            "LICENSE",
            "requirements.txt",
            "requirements-local.txt",
            ".env.example",
            "webui/index.html",
            "webui/style.css",
            "webui/app.js",
            "webui/favicon.svg",
            "docs/dashboard.png",
        ]

        for filename in required_files:
            with self.subTest(filename=filename):
                self.assertTrue(
                    (ROOT_DIR / filename).is_file(),
                    f"Missing required file: {filename}",
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
