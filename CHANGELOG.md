# Changelog

## 1.0.0 (2026-11-27)

- Initial public release of `tiktok-to-youtube`.
- Added Flask + Waitress loopback server (`app.py`) with private fragment-key login (`/api/session`), strict `Host`/`Origin`/`X-Requested-With` CSRF protection (`protect`), and strict CSP/security headers (`headers`).
- Added SQLite persistent queue (`data/history.sqlite3`, `jobs` table) with duplicate URL and TikTok video ID protection, restart recovery (`worker`), and manual retry (`python app.py retry --id <n>`).
- Added TikTok link validation (`normalize_url`), redirect verification (`resolve_url`), Shorts duration/aspect-ratio filtering (`short_filter`), `yt-dlp` download, bundled `imageio-ffmpeg` H.264/AAC MP4 conversion, metadata/credit preservation (`metadata`), and resumable YouTube Data API v3 uploads (`upload`).
- Added cross-platform worker file lock (`worker_lock`: `msvcrt` on Windows, `fcntl` on macOS/Linux), configurable `--host` / `HOST`, `--port` / `PORT`, `DATA_DIR`, validated `allowed_origin` (plus backward-compatible `tailscale_origin`), `delete_after_upload`, optional `proxy` and `data/cookies.txt` support for VPS deployments, ready-to-open `Remote access link` output, and `--no-browser --oauth-port` SSH-tunneled OAuth flow.
- Added minimal responsive web UI (`static/index.html`, `static/style.css`, `static/app.js`, `static/favicon.svg`) displaying live backend upload settings, submission validation, and source-to-YouTube history.
- Added unit tests (`tests/test_app.py`) and Playwright UI checks (`tests/browser_check.py`).
