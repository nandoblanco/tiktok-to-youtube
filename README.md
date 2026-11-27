# tiktok-to-youtube

**Self-hosted web queue (local machine or VPS) that turns TikTok video links into YouTube Shorts**: paste a TikTok URL from your desktop or phone, download and convert it to MP4 with bundled FFmpeg, preserve captions and creator credit, and upload automatically via the YouTube Data API v3.

![tiktok-to-youtube preview](./assets/screenshot.png)

## Personal Background

I'm on TikTok a lot, like too much sometimes but we all have our vices lol Sometimes I find vids I want to share with my friends or family but some of them do NOT use TikTok! I end up downloading the vids and then sending them as a text or whatsapp message. This little tool app, removes all that - everyone has YouTube!

## Background

Cross-posting your own short-form videos from TikTok to YouTube manually gets tedious fast, especially from a phone:

1. Downloading each clip, checking aspect ratio and length, and re-encoding to a YouTube-friendly MP4 adds repetitive manual steps for every post.
2. Copying captions, creator attribution, hashtags, and source links into YouTube Studio by hand is error-prone on mobile.
3. Cloud relay services require handing over YouTube OAuth tokens to a third party or exposing a public webhook.

`tiktok-to-youtube` moves that entire workflow onto your own machine or VPS:

1. **Minimal frontend, backend-only credentials:** the browser page contains only a URL input and a live TikTok-to-YouTube history list, while OAuth client files, refresh tokens, and settings stay strictly on disk inside `data/`.
2. **Persistent SQLite queue and bundled FFmpeg:** submissions survive restarts, deduplicate by normalized URL and TikTok video ID, convert locally via `imageio-ffmpeg`, and isolate failures without double-uploading.
3. **Private access from desktop, phone, or VPS:** the server binds to `127.0.0.1` by default, exchanges a private `#key=...` link fragment for an `HttpOnly` `SameSite=Strict` session cookie, and works cleanly behind Tailscale Serve, Caddy, or Nginx.

## Features

| Feature                          | Details                                                                                                                                                                                                                                                             |
| :------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Persistent SQLite queue          | Stores submissions in `data/history.sqlite3` (`jobs` table), resumes interrupted downloads/conversions on restart, and flags interrupted uploads as `check_required` instead of double-posting.                                                                     |
| Shorts eligibility checks        | Validates TikTok video links (`normalize_url`, `resolve_url`) and rejects landscape clips or videos over 3 minutes before download (`short_filter`) and again after FFmpeg conversion.                                                                              |
| Metadata and credit preservation | Carries the available title (<= 100 chars), caption, creator name and `@handle`, TikTok profile URL, original video URL, up to 15 caption hashtags, and `#Shorts` within YouTube's byte limits without fabricating missing fields.                                  |
| Bundled MP4 conversion           | Downloads with `yt-dlp` and encodes H.264 (`yuv420p`, even dimensions, `setsar=1`) + AAC with `+faststart` using `imageio-ffmpeg` (no separate system FFmpeg install required).                                                                                     |
| Resumable YouTube uploads        | Uploads in 8 MB chunks via YouTube Data API v3 (`youtube.upload` scope only), applies `visibility` and `made_for_kids` from `data/settings.json`, and records the actual privacy status returned by YouTube.                                                        |
| Cross-platform and VPS ready     | Runs on Windows, macOS, and Linux (`msvcrt` / `fcntl` worker lock on `data/worker.lock`), supports `HOST`, `PORT`, and `DATA_DIR` overrides, SSH-tunneled headless OAuth (`--no-browser --oauth-port`), optional `data/cookies.txt`, and optional outbound `proxy`. |
| Private web security             | Loopback-only default binding (`127.0.0.1`), fragment-key login (`/api/session`), strict `Host`, `Origin`, and `X-Requested-With` checks (`protect`), `no-store` caching, and a strict Content Security Policy.                                                     |
| Optional disk cleanup            | Retains downloaded and converted MP4 files in `data/videos/<id>/` by default, or deletes each job folder after a confirmed upload when `delete_after_upload` is set to `true`.                                                                                      |

## Installation

Requires **Python 3.11+**.

### macOS and Linux

```sh
git clone https://github.com/nandoblanco/tiktok-to-youtube.git
cd tiktok-to-youtube
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### Windows (PowerShell)

```powershell
git clone https://github.com/nandoblanco/tiktok-to-youtube.git
cd tiktok-to-youtube
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Connect YouTube (One-Time Google OAuth Setup)

1. Open [Google Cloud Console](https://console.cloud.google.com/), create a project, and enable **YouTube Data API v3**.
2. Configure the **Google Auth Platform** consent screen. While the app is in **Testing** mode, add your own Google account under **Audience -> Test users**.
3. Create an OAuth client with application type **Desktop app**, download the JSON file, and save it to `data/google-client.json`.
4. Run the authorization command and sign in with the Google/YouTube channel (or Brand Account) that should receive uploads:

```sh
# macOS / Linux
.venv/bin/python app.py authorize

# Windows
.\.venv\Scripts\python.exe app.py authorize
```

On a headless VPS, forward a fixed localhost callback port over SSH (`ssh -L 8080:127.0.0.1:8080 user@your-vps`) and run `.venv/bin/python app.py authorize --no-browser --oauth-port 8080`, or authorize on a desktop machine and copy `data/youtube-token.json` to the VPS. Only the `https://www.googleapis.com/auth/youtube.upload` scope is requested. See [SETUP.md](./SETUP.md) for Testing-mode token expiration notes, `systemd`, Caddy/Nginx reverse proxy, and datacenter IP guidance.

## Usage

### Starting the Server

```sh
# macOS / Linux
.venv/bin/python app.py

# Windows
.\.venv\Scripts\python.exe app.py
```

On first run, `app.py` creates `data/settings.json` with a random `access_key` and `session_secret`, initializes `data/history.sqlite3`, and prints your private access link:

```text
Private access link: http://localhost:8765/#key=<your-private-key>
```

Open that link in your browser. `static/app.js` immediately strips `#key=...` from the address bar, exchanges it at `POST /api/session` for an `HttpOnly` session cookie, and polls `GET /api/jobs` every 4 seconds. Closing the browser tab does not stop queued jobs.

### Submitting from a Phone or VPS (Tailscale, Caddy, or Nginx)

To submit links remotely without exposing the Waitress HTTP port directly to the public internet:

1. Put `http://127.0.0.1:8765` behind private HTTPS with Tailscale Serve (or Caddy/Nginx on a VPS):

   ```sh
   tailscale serve --bg http://127.0.0.1:8765
   ```

2. Stop `app.py`, set `"allowed_origin"` in `data/settings.json` to your exact HTTPS origin (for example `"https://your-host.tail12345.ts.net"` or `"https://shorts.example.com"`), and restart `app.py`.
3. Run `python app.py link` to print both your local link and your ready-to-open `Remote access link: https://.../#key=<your-private-key>`, then open it once on your phone and bookmark or add it to your home screen.

See [SETUP.md](./SETUP.md) for full Linux VPS instructions (`systemd`, Caddy, Nginx, `data/cookies.txt`, and `proxy`). Do not enable Tailscale Funnel; keep access limited to your own devices.

### Retrying Failed or Interrupted Jobs

If an upload is interrupted mid-transfer, the worker marks it **Check YouTube Studio** (`check_required`) rather than automatically re-uploading a duplicate. After verifying in YouTube Studio that the clip did not land, requeue it by submission ID:

```sh
.venv/bin/python app.py retry --id 1
```

## How It Works (Architecture & Internals)

### 1. Initialization & Config Validation (`initialize` & `allowed_origin`)

`initialize()` ensures `data/` and `data/videos/` exist, writes default `data/settings.json` on first run, validates `visibility` (`public`, `unlisted`, `private`), `made_for_kids` (boolean), and `delete_after_upload` (boolean), loads `app.secret_key`, and creates the SQLite `jobs` table (`id`, `source_url`, `video_id`, `status`, `title`, `description`, `creator`, `youtube_url`, `visibility`, `error`, `created_at`, `updated_at`). `allowed_origin()` normalizes `allowed_origin` (or legacy `tailscale_origin`) by trimming whitespace and trailing slashes.

### 2. Request Protection & Session Auth (`protect`, `headers`, `login`)

Every request passes through `protect()`:

- Validates `request.host` against `127.0.0.1:<port>`, `localhost:<port>`, `localhost`, and the configured `allowed_origin` hostname.
- Requires `X-Requested-With: shorts-app` and a same-host or explicitly configured `Origin` on all `POST` requests (arbitrary `X-Forwarded-Host` headers are never trusted).
- Protects `/api/jobs` behind an `HttpOnly`, `SameSite=Strict` Flask session cookie created by `POST /api/session` using constant-time SHA-256 comparison (`hmac.compare_digest`).
- `headers()` attaches `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and a strict `Content-Security-Policy` with `frame-ancestors 'none'`.

### 3. URL Validation & Safe Redirect Resolution (`normalize_url` & `resolve_url`)

`normalize_url()` allows only `https://` links on `www.tiktok.com`, `tiktok.com`, `m.tiktok.com`, `vm.tiktok.com`, and `vt.tiktok.com` matching `/@<creator>/video/<id>`, `/t/<code>`, or short share paths, stripping query parameters and credentials. `resolve_url()` follows up to 6 manual redirects (`allow_redirects=False`) and re-validates every `Location` header through `normalize_url()` so redirects can never leave TikTok.

### 4. Download, Conversion & Metadata (`process`, `short_filter`, `metadata`)

1. Checks SQLite for an existing `video_id` before downloading so resolved short links cannot duplicate an existing job.
2. Runs `yt_dlp.YoutubeDL` with `ie_key='TikTok'`, `noplaylist=True`, `max_filesize=500MB`, and `short_filter` (rejects duration > 180s or width > height).
3. Formats title, caption, creator credit (`Original creator: ... (@handle)`), profile link, original video URL, `#Shorts`, and up to 15 unique hashtags within YouTube's UTF-8 limits via `metadata()`.
4. Re-encodes to MP4 (`libx264`, `yuv420p`, even dimensions, `setsar=1`, `aac`, `+faststart`) via `imageio_ffmpeg`, probes the output stream with `imageio_ffmpeg.read_frames`, and re-checks duration and aspect ratio.

### 5. Resumable Upload & Worker Recovery (`upload`, `worker`, `worker_lock`)

`worker_lock()` acquires a non-blocking 1-byte lock on `data/worker.lock` (`msvcrt.locking` on Windows, `fcntl.flock` on POSIX) so duplicate server processes exit cleanly. On startup, `worker()` resets interrupted `downloading`/`converting` rows back to `queued` and marks interrupted `uploading` rows as `check_required`. Each job uploads via `googleapiclient` `MediaFileUpload` in 8 MB resumable chunks (`num_retries=3`), saves the returned YouTube watch URL and actual `privacyStatus`, and optionally removes `data/videos/<id>/` when `delete_after_upload` is enabled.

### 6. Frontend UI (`static/index.html`, `static/style.css`, `static/app.js`)

The frontend uses vanilla JavaScript with strict DOM construction (`createElement` and `textContent`, zero `innerHTML`), validates rendered `href` origins (`https:` + allowed TikTok/YouTube hosts), reflects the backend `visibility` and `made_for_kids` settings under the URL field, and polls `/api/jobs` every 4 seconds without re-rendering when the serialized history is unchanged.

## Directory Structure

```text
tiktok-to-youtube/
├── app.py                   # Flask/Waitress server, SQLite queue, worker, CLI
├── requirements.txt         # Runtime Python dependencies
├── requirements-dev.txt     # Lint and browser test dependencies (ruff, playwright)
├── SETUP.md                 # Detailed setup, OAuth, Tailscale, and recovery guide
├── static/
│   ├── index.html           # Submission form and history page
│   ├── style.css            # Responsive stylesheet (desktop and mobile)
│   ├── app.js               # Fragment login, polling, safe DOM rendering
│   └── favicon.svg          # App icon
├── tests/
│   ├── test_app.py          # Backend unit tests (auth, CSRF, metadata, ffmpeg, lock)
│   └── browser_check.py     # Playwright UI, layout, and keyboard checks
└── data/                    # Created at runtime (gitignored, never commit)
    ├── settings.json        # Access key, session secret, upload defaults, origin
    ├── google-client.json   # Google Desktop OAuth client JSON (user-provided)
    ├── youtube-token.json   # OAuth refresh/access token (created by authorize)
    ├── history.sqlite3      # Persistent SQLite queue and upload history
    ├── worker.lock          # Single-worker process lock file
    ├── cookies.txt          # Optional Netscape cookies for yt-dlp on VPS IPs
    └── videos/<job-id>/     # Downloaded source and converted video.mp4
```

Example `data/settings.json` (generated automatically on first run):

```json
{
	"access_key": "<generated-on-first-run>",
	"session_secret": "<generated-on-first-run>",
	"visibility": "public",
	"made_for_kids": false,
	"allowed_origin": "",
	"delete_after_upload": false,
	"proxy": ""
}
```

## CLI Commands

```sh
# Start the server and background worker on 127.0.0.1:8765
python app.py serve

# Bind a different host/port (or set HOST / PORT / DATA_DIR env vars)
python app.py serve --host 127.0.0.1 --port 8770

# Connect a YouTube channel using data/google-client.json
python app.py authorize

# Headless VPS OAuth over an SSH tunnel (ssh -L 8080:127.0.0.1:8080 user@vps)
python app.py authorize --no-browser --oauth-port 8080

# Print your private local (and configured remote) access links again
python app.py link

# Requeue a failed or check_required submission after checking YouTube Studio
python app.py retry --id 1
```

## Configuration Options

Edit `data/settings.json` only while `app.py` is stopped, then restart the server.

| Option                | Env Variable | Default                       | Description                                                                                                                                                        |
| :-------------------- | :----------- | :---------------------------- | :----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `access_key`          | None         | Random 32-byte URL-safe token | Secret fragment required once per browser to create an authenticated session.                                                                                      |
| `session_secret`      | None         | Random 64-char hex string     | Flask signing key for the `shorts_session` cookie.                                                                                                                 |
| `visibility`          | None         | `"public"`                    | Requested YouTube privacy status: `"public"`, `"unlisted"`, or `"private"`.                                                                                        |
| `made_for_kids`       | None         | `false`                       | Sets `selfDeclaredMadeForKids` on uploaded videos (`true` or `false`).                                                                                             |
| `allowed_origin`      | None         | `""`                          | Optional HTTPS reverse-proxy origin (for example `"https://host.tail12345.ts.net"` or `"https://shorts.example.com"`). Legacy `tailscale_origin` is also accepted. |
| `delete_after_upload` | None         | `false`                       | When `true`, deletes `data/videos/<job-id>/` after YouTube confirms the upload.                                                                                    |
| `proxy`               | None         | `""`                          | Optional outbound proxy URL (`http://`, `https://`, `socks5://`, or `socks5h://`) for TikTok link resolution and `yt-dlp` downloads on VPS hosts.                  |
| `--host` (CLI flag)   | `HOST`       | `127.0.0.1`                   | Bind address (`0.0.0.0` only behind an isolated container/reverse proxy).                                                                                          |
| `--port` (CLI flag)   | `PORT`       | `8765`                        | Server port (must be `1` to `65535`).                                                                                                                              |
| Data directory        | `DATA_DIR`   | `./data`                      | Override location for SQLite, settings, OAuth tokens, cookies, and videos.                                                                                         |

## Rights and Limitations

- Only submit videos you own or have explicit permission to republish.
- TikTok music licenses do not automatically transfer to YouTube; Shorts over 1 minute with active Content ID claims may be blocked by YouTube.
- YouTube makes the final Shorts classification (square or vertical videos up to 3 minutes).
- TikTok extraction relies on `yt-dlp`. If TikTok changes its site format, stop the server and run `pip install --upgrade yt-dlp`.

## License

MIT
