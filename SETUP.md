# TikTok to YouTube: Setup Guide

## Install

Python 3.11+ is required. A project-local virtual environment isolates dependencies, and FFmpeg is bundled through `imageio-ffmpeg`.

### macOS / Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Start the Server

```sh
# macOS / Linux
.venv/bin/python app.py

# Windows
.\.venv\Scripts\python.exe app.py
```

Open the private access link printed in the terminal (`http://localhost:8765/#key=...`). Keep that link private: it grants submission access to your YouTube channel. Its `#key=...` fragment is exchanged for an `HttpOnly` session cookie and immediately removed from the address bar.

The server listens only on `127.0.0.1` (default port `8765`, configurable via `--port` or `PORT`). Leave the terminal and computer running while jobs process. Closing the browser does not stop queued jobs. Nothing uploads before YouTube authorization completes.

Do not serve the project directory or the `data/` directory with an external web server; only `static/` is served by the Python app.

## Connect YouTube Once

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable **YouTube Data API v3**.
2. Configure the **Google Auth Platform** consent screen. If the app stays in **Testing** mode, add your own Google account under **Audience -> Test users**.
3. Create an OAuth client with application type **Desktop app**. Download the JSON file and save it locally as `data/google-client.json`.
4. Run the authorization command, then sign in and select the Google/YouTube channel (or Brand Account) that should receive uploads:

```sh
# macOS / Linux
.venv/bin/python app.py authorize

# Windows
.\.venv\Scripts\python.exe app.py authorize
```

For headless or SSH machines (such as a Linux VPS), Google's Desktop OAuth flow still redirects your browser to `localhost`. Either:

1. **SSH port forward (recommended on a VPS):** connect from your desktop with `ssh -L 8080:127.0.0.1:8080 user@your-vps`, then run `.venv/bin/python app.py authorize --no-browser --oauth-port 8080` on the VPS and open the printed Google URL in your desktop browser.
2. **Copy token from local:** run `authorize` on your local machine first, then copy `data/youtube-token.json` securely (for example via `scp`) into `data/` on the VPS.

Authorization uses a localhost callback and requests only the `youtube.upload` scope. Tokens are stored locally in `data/youtube-token.json` (treat this file as sensitive). Google's Testing mode may issue refresh tokens that expire after seven days for this scope; move the consent screen to Production when ready, or re-run `authorize` if access expires or is revoked.

**Queued links start processing automatically after authorization while the server is running.** Defaults in `data/settings.json` are `"visibility": "public"` and `"made_for_kids": false`. Edit `data/settings.json` only with the server stopped, then restart it. History always displays the actual visibility returned by YouTube.

## Use from Your Phone Through Tailscale

With Tailscale installed and connected on both devices, run on the host computer:

```sh
tailscale serve --bg http://127.0.0.1:8765
```

1. Copy the private HTTPS origin printed by Tailscale (for example `https://your-host.tail12345.ts.net`).
2. Stop `app.py`, set `"allowed_origin"` in `data/settings.json` to that HTTPS origin, and restart `app.py`. (Existing configs using `"tailscale_origin"` continue to work.)
3. Run `python app.py link` to display both the local link and your ready-to-open `Remote access link: https://your-host.tail12345.ts.net/#key=...`.
4. Open the remote access link on your phone, then bookmark the page or add it to your home screen. Each new browser needs the access link once.

Do not enable Tailscale Funnel: this app is intended for your private tailnet, not the public internet.

## Running on a VPS (Linux)

Keep `app.py` bound to `127.0.0.1:8765` behind an HTTPS reverse proxy (or Tailscale Serve). Never expose the plain HTTP Waitress port directly to the public internet.

### 1. Run as a `systemd` Service

Create `/etc/systemd/system/tiktok-to-youtube.service` (adjust `User`, `WorkingDirectory`, and paths):

```ini
[Unit]
Description=TikTok to YouTube Queue
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/tiktok-to-youtube
ExecStart=/opt/tiktok-to-youtube/.venv/bin/python /opt/tiktok-to-youtube/app.py serve
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Enable and start it:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now tiktok-to-youtube
```

Optional environment overrides: `PORT` (default `8765`), `HOST` (default `127.0.0.1`; set `0.0.0.0` only inside isolated Docker networks), and `DATA_DIR` (store SQLite, settings, tokens, and videos outside the repo folder).

### 2. Reverse Proxy with HTTPS

**Caddy** (`/etc/caddy/Caddyfile`):

```caddy
shorts.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

**Nginx** (inside your HTTPS `server` block):

```nginx
location / {
    proxy_pass http://127.0.0.1:8765;
    proxy_set_header Host $host;
}
```

Then stop the service, set `"allowed_origin": "https://shorts.example.com"` (and optionally `"delete_after_upload": true` to save disk space) in `data/settings.json`, restart the service, and run `.venv/bin/python app.py link` to print your private `Remote access link`.

### 3. TikTok Datacenter IP Limits

Cloud VPS IP ranges are frequently rate-limited or challenged by TikTok. If downloads fail on a VPS while working locally:

- Export TikTok cookies in Netscape format and place them at `data/cookies.txt` (detected automatically by `app.py` and passed to `yt-dlp`).
- Or configure an outbound proxy in `data/settings.json` via `"proxy": "socks5h://user:pass@host:port"` (supports `http://`, `https://`, `socks5://`, `socks5h://`), used for both short-link resolution and `yt-dlp` downloads.

## Processing, Disk Usage, and Recovery

- The SQLite queue (`data/history.sqlite3`) survives restarts.
- TikTok's canonical video ID and normalized source URL prevent duplicate submissions.
- Interrupted downloads/conversions automatically resume as `queued`; interrupted uploads are marked **Check YouTube Studio** (`check_required`) because the server cannot safely assume whether YouTube accepted them. Failed jobs never auto-retry.
- After checking YouTube Studio and confirming a failed or interrupted job did not upload, requeue it by submission ID:

```sh
python app.py retry --id 1
```

- Video duration and dimensions are checked both before download (when provided by TikTok) and after MP4 conversion. Landscape videos and videos longer than 3 minutes are rejected, not cropped or trimmed.
- By default, downloaded and converted videos stay in `data/videos/<id>/`. Set `"delete_after_upload": true` in `data/settings.json` if you want each job folder deleted automatically after YouTube confirms the upload.
- TikTok can rate-limit or block datacenter IPs (common on cloud VPS hosts) or require authentication for restricted posts. On a VPS, optionally add `data/cookies.txt` or set `"proxy"` in `data/settings.json`.

## Updating `yt-dlp`

When TikTok site changes break extraction, stop the server and upgrade `yt-dlp`:

```sh
# macOS / Linux
.venv/bin/python -m pip install --upgrade yt-dlp

# Windows
.\.venv\Scripts\python.exe -m pip install --upgrade yt-dlp
```

## Running Tests

Install dev dependencies (`ruff` and `playwright`):

```sh
# macOS / Linux
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m ruff check app.py tests

# Windows
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m ruff check app.py tests
```

With the server running on port `8765`, run the Playwright UI check (uses mocked `/api/jobs` responses and never contacts TikTok or YouTube):

```sh
python tests/browser_check.py
```
