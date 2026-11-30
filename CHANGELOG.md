
# Changelog

All notable changes to Shorts Engine AI will be documented in this file.

The format is based on Keep a Changelog, and this project
follows Semantic Versioning.

## [Unreleased]

## [0.1.0] - 2026-11-30

### Added

- AI-powered short-form video generation.
- Local and cloud-based processing engines.
- OpenAI and Gemini integrations.
- Intelligent highlight ranking and virality scoring.
- Automatic titles, hooks, descriptions, and hashtags.
- Faster-whisper speech transcription.
- Face-aware video reframing using OpenCV.
- FFmpeg-powered video rendering.
- Multiple video aspect ratios and source resolutions.
- Pop, classic, and minimal caption styles.
- Flask-based web studio.
- Real-time processing progress and logs.
- Persistent job history and cancellation.
- Clip downloading and re-rendering.
- Video and transcript caching.
- Command-line interface and Python API.
- Custom application favicon.
- Cross-platform GitHub Actions CI.
- Automated dependency monitoring with Dependabot.
- 30 automated smoke and security regression tests.

### Changed

- Rebranded the application as Shorts Engine AI.
- Enhanced the local video processing pipeline.
- Improved Gemini retry and fallback handling.
- Improved application documentation and installation instructions.
- Added an application dashboard screenshot.
- Removed inherited promotional assets.

### Fixed

- Incorrect highlight timestamps across transcript chunks.
- Transient Gemini API error handling.
- Flask test response resource warnings.
- Invalid video duration handling.
- Subprocess timeout and temporary file cleanup.
- Runtime assertion-based exception handling.

### Security

- Hardened subprocess execution.
- Improved executable path resolution.
- Added input and numeric parameter validation.
- Improved file path and upload security.
- Added filename sanitization.
- Added cross-origin and untrusted host protection.
- Improved credential redaction.
- Added API response data protection.
- Implemented security regression testing.
- Completed dependency vulnerability scanning.
- Completed Git history and source code credential scanning.

[Unreleased]: https://github.com/yashwont/shorts-engine-ai/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/yashwont/shorts-engine-ai/releases/tag/v0.1.0
