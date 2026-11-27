import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import imageio_ffmpeg
import requests
import yt_dlp
from flask import Flask, abort, jsonify, request, send_from_directory, session
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from waitress import serve

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get('DATA_DIR', ROOT / 'data')).resolve()
DATABASE = DATA / 'history.sqlite3'
SCOPES = ['https://www.googleapis.com/auth/youtube.upload']
HOSTS = {'www.tiktok.com', 'tiktok.com', 'm.tiktok.com', 'vm.tiktok.com', 'vt.tiktok.com'}
VISIBILITIES = {'public', 'unlisted', 'private'}
PROXY_SCHEMES = {'http', 'https', 'socks5', 'socks5h'}
DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 8765
app = Flask(__name__, static_folder='static')
app.config.update(MAX_CONTENT_LENGTH=8192, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE='Strict', SESSION_COOKIE_NAME='shorts_session')
settings = {}
server_port = DEFAULT_PORT


class JobError(ValueError):
    pass


def now():
    return datetime.now(UTC).isoformat(timespec='seconds')


def allowed_origin():
    return (settings.get('allowed_origin') or settings.get('tailscale_origin') or '').strip().rstrip('/')


def proxy_url():
    return (settings.get('proxy') or '').strip()


@contextmanager
def database():
    db = sqlite3.connect(DATABASE)
    try:
        with db:
            yield db
    finally:
        db.close()


@contextmanager
def worker_lock():
    with (DATA / 'worker.lock').open('a+b') as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise SystemExit('Another app worker is already running.') from None
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise SystemExit('Another app worker is already running.') from None
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def initialize():
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / 'videos').mkdir(exist_ok=True)
    config = DATA / 'settings.json'
    if not config.exists():
        config.write_text(json.dumps({
            'access_key': secrets.token_urlsafe(32),
            'session_secret': secrets.token_hex(32),
            'visibility': 'public', 'made_for_kids': False,
            'allowed_origin': '', 'delete_after_upload': False, 'proxy': '',
        }, indent=2), encoding='utf-8')
    loaded = json.loads(config.read_text(encoding='utf-8'))
    if loaded.get('visibility') not in VISIBILITIES:
        raise ValueError("settings.json 'visibility' must be 'public', 'unlisted', or 'private'.")
    if not isinstance(loaded.get('made_for_kids'), bool):
        raise TypeError("settings.json 'made_for_kids' must be true or false.")
    if not isinstance(loaded.get('delete_after_upload', False), bool):
        raise TypeError("settings.json 'delete_after_upload' must be true or false.")
    origin = (loaded.get('allowed_origin') or loaded.get('tailscale_origin') or '').strip().rstrip('/')
    if origin:
        parsed_origin = urlsplit(origin)
        if parsed_origin.scheme not in {'http', 'https'} or not parsed_origin.netloc or parsed_origin.path not in {'', '/'}:
            raise ValueError("settings.json 'allowed_origin' must be an http:// or https:// origin with no path.")
    proxy = (loaded.get('proxy') or '').strip()
    if proxy:
        parsed_proxy = urlsplit(proxy)
        if parsed_proxy.scheme not in PROXY_SCHEMES or not parsed_proxy.netloc:
            raise ValueError("settings.json 'proxy' must be an http://, https://, socks5://, or socks5h:// URL.")
    settings.clear()
    settings.update(loaded)
    app.secret_key = settings['session_secret']
    with database() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY, source_url TEXT NOT NULL UNIQUE,
            video_id TEXT UNIQUE, status TEXT NOT NULL DEFAULT 'queued',
            title TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
            creator TEXT NOT NULL DEFAULT '', youtube_url TEXT NOT NULL DEFAULT '',
            visibility TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')


def rows():
    with database() as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 200')]


def update(job_id, **fields):
    fields['updated_at'] = now()
    with database() as db:
        db.execute(f"UPDATE jobs SET {', '.join(key + ' = ?' for key in fields)} WHERE id = ?",
                   [*fields.values(), job_id])


def normalize_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError('Paste a single TikTok video link.')
    parsed = urlsplit(value.strip())
    if (parsed.scheme != 'https' or parsed.hostname not in HOSTS or parsed.username
            or parsed.password or parsed.port not in (None, 443)):
        raise ValueError('Use an HTTPS video link from tiktok.com, vm.tiktok.com, or vt.tiktok.com.')
    if parsed.hostname in {'vm.tiktok.com', 'vt.tiktok.com'}:
        if not re.fullmatch(r'/[A-Za-z0-9]+/?', parsed.path):
            raise ValueError('That is not a TikTok share link.')
    elif not re.fullmatch(r'/@[^/]+/video/\d+/?|/t/[A-Za-z0-9]+/?', parsed.path):
        raise ValueError('Use a video link, not a TikTok profile or playlist.')
    return urlunsplit(('https', parsed.hostname, parsed.path.rstrip('/'), '', ''))


def resolve_url(url):
    proxy = proxy_url()
    proxies = {'https': proxy} if proxy else None
    for _ in range(6):
        parsed = urlsplit(url)
        if re.fullmatch(r'/@[^/]+/video/\d+', parsed.path):
            return urlunsplit(('https', 'www.tiktok.com', parsed.path, '', ''))
        response = requests.get(url, allow_redirects=False, timeout=20, stream=True,
                                proxies=proxies, headers={'User-Agent': 'Mozilla/5.0'})
        with response:
            if response.status_code not in (301, 302, 303, 307, 308):
                raise JobError('TikTok did not resolve this share link. Try the full video URL.')
            url = normalize_url(response.headers['Location'])
    raise JobError('Too many TikTok redirects. Try the full video URL.')


def metadata(info, source_url):
    caption = (info.get('description') or '').strip()
    creator = (info.get('uploader') or '').strip()
    handle = (info.get('uploader_id') or '').strip().lstrip('@')
    title = (info.get('title') or caption.split('\n')[0] or 'TikTok video').strip()
    title = re.sub(r'[<>\x00-\x1f]', '', title)[:100].strip() or 'TikTok video'
    profile = f'https://www.tiktok.com/@{handle}' if re.fullmatch(r'[\w.]+', handle) else ''
    credit = f'Original creator: {creator}' if creator else 'Original TikTok video'
    if handle:
        credit += f' (@{handle})'
    footer = '\n\n'.join(filter(None, [credit, profile, f'Original video: {source_url}', '#Shorts']))
    caption = caption.replace('<', '').replace('>', '')
    description = f'{caption[:4500]}\n\n{footer}'.strip()
    while len(description.encode('utf-8')) > 4900:
        caption = caption[:-100]
        description = f'{caption}\n\n{footer}'.strip()
    tags = list(dict.fromkeys(re.findall(r'#([\w]+)', caption)))[:15]
    tags = [tag[:30] for tag in tags]
    return {'title': title, 'description': description, 'creator': creator, 'tags': tags}


def credentials():
    token = DATA / 'youtube-token.json'
    if not token.exists():
        raise JobError('YouTube is not connected. Run: python app.py authorize')
    creds = Credentials.from_authorized_user_file(str(token), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token.write_text(creds.to_json(), encoding='utf-8')
    if not creds.valid:
        raise JobError('YouTube authorization expired. Run: python app.py authorize')
    return creds


def upload(job_id, path, details):
    youtube = build('youtube', 'v3', credentials=credentials(), cache_discovery=False)
    try:
        operation = youtube.videos().insert(
            part='snippet,status', notifySubscribers=False,
            body={'snippet': {'title': details['title'], 'description': details['description'],
                              'tags': details['tags'], 'categoryId': '22'},
                  'status': {'privacyStatus': settings['visibility'],
                             'selfDeclaredMadeForKids': settings['made_for_kids']}},
            media_body=MediaFileUpload(str(path), mimetype='video/mp4', resumable=True,
                                       chunksize=8 * 1024 * 1024))
        update(job_id, status='uploading')
        result = None
        while result is None:
            _, result = operation.next_chunk(num_retries=3)
        update(job_id, status='uploaded', youtube_url=f"https://www.youtube.com/watch?v={result['id']}",
               visibility=result['status']['privacyStatus'], error='')
    finally:
        youtube.close()


def process(job):
    job_id = job['id']
    update(job_id, status='downloading', error='')
    source = resolve_url(job['source_url'])
    video_id = source.rsplit('/', 1)[1]
    with database() as db:
        duplicate = db.execute('SELECT id FROM jobs WHERE video_id = ? AND id != ?',
                               (video_id, job_id)).fetchone()
    if duplicate:
        raise JobError(f'This video is already in history as submission #{duplicate[0]}.')
    update(job_id, video_id=video_id)
    folder = DATA / 'videos' / str(job_id)
    folder.mkdir(exist_ok=True)
    output = folder / 'video.mp4'
    rejected = []

    def filter_short(info, *, incomplete):
        reason = short_filter(info, incomplete=incomplete)
        if reason:
            rejected.append(reason)
        return reason

    ydl_options = {
        'outtmpl': str(folder / 'source.%(ext)s'), 'format': 'best[ext=mp4]/best', 'noplaylist': True,
        'socket_timeout': 30, 'retries': 3, 'max_filesize': 500 * 1024 * 1024,
        'http_headers': {'User-Agent': 'Mozilla/5.0'},
        'match_filter': filter_short,
    }
    cookies = DATA / 'cookies.txt'
    if cookies.exists():
        ydl_options['cookiefile'] = str(cookies)
    if proxy_url():
        ydl_options['proxy'] = proxy_url()
    with yt_dlp.YoutubeDL(ydl_options) as downloader:
        info = downloader.extract_info(source, download=True, ie_key='TikTok')
    raw = next((path for path in sorted(folder.glob('source.*')) if path.is_file()), None)
    if not info or raw is None:
        raise JobError(rejected[0] if rejected else 'TikTok did not provide a downloadable video.')
    details = metadata(info, source)
    update(job_id, title=details['title'], description=details['description'], creator=details['creator'],
           status='converting')
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([ffmpeg, '-nostdin', '-y', '-i', str(raw), '-map', '0:v:0', '-map', '0:a:0?',
                    '-c:v', 'libx264', '-preset', 'fast', '-crf', '20', '-pix_fmt', 'yuv420p',
                    '-vf', 'scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1',
                    '-c:a', 'aac', '-movflags', '+faststart', str(output)],
                   capture_output=True, check=True, timeout=900)
    reader = imageio_ffmpeg.read_frames(str(output))
    try:
        probe = next(reader)
    finally:
        reader.close()
    width, height = probe['size']
    if not 0 < probe['duration'] <= 180 or width > height:
        raise JobError('The converted video must be square or vertical and at most 3 minutes for Shorts.')
    upload(job_id, output, details)
    if settings.get('delete_after_upload'):
        shutil.rmtree(folder, ignore_errors=True)


def short_filter(info, *, incomplete):
    duration = info.get('duration')
    if duration and duration > 180:
        return 'Video is longer than 3 minutes; it cannot be uploaded by this Shorts-only app.'
    width, height = info.get('width'), info.get('height')
    if width and height and width > height:
        return 'Landscape video is not eligible for Shorts. Submit a square or vertical video.'
    return None


def worker():
    with database() as db:
        db.execute("UPDATE jobs SET status = 'queued' WHERE status IN ('downloading', 'converting')")
        db.execute("UPDATE jobs SET status = 'check_required', error = ? WHERE status = 'uploading'",
                   ('Upload interrupted. Check YouTube Studio before retrying to avoid duplicates.',))
    while True:
        if (DATA / 'youtube-token.json').exists():
            with database() as db:
                db.row_factory = sqlite3.Row
                job = db.execute("SELECT * FROM jobs WHERE status = 'queued' ORDER BY id LIMIT 1").fetchone()
            if job:
                try:
                    process(dict(job))
                except Exception as error:  # noqa: BLE001 - isolate each persistent queue job
                    with database() as db:
                        state = db.execute('SELECT status FROM jobs WHERE id = ?', (job['id'],)).fetchone()[0]
                    ambiguous = state == 'uploading'
                    if ambiguous:
                        message = 'Upload outcome uncertain. Check YouTube Studio before retrying.'
                    elif isinstance(error, JobError):
                        message = str(error)
                    else:
                        message = f'Processing failed ({type(error).__name__}). See the backend terminal for details.'
                    print(f"Submission #{job['id']}: {type(error).__name__}: {error}", flush=True)
                    update(job['id'], status='check_required' if ambiguous else 'failed', error=message)
        time.sleep(2)


@app.before_request
def protect():
    origin_cfg = allowed_origin()
    allowed_hosts = {f'127.0.0.1:{server_port}', f'localhost:{server_port}', 'localhost'}
    if origin_cfg:
        allowed_hosts.add(urlsplit(origin_cfg).netloc)
    if request.host not in allowed_hosts:
        abort(403)
    if request.method == 'POST':
        if request.headers.get('X-Requested-With') != 'shorts-app':
            abort(403)
        origin = (request.headers.get('Origin') or '').rstrip('/')
        # Allow only the explicitly configured reverse-proxy origin, never arbitrary forwarded hosts.
        if origin and urlsplit(origin).netloc != request.host and origin != origin_cfg:
            abort(403)
    if request.path.startswith('/api/') and request.path != '/api/session' and not session.get('authorized'):
        return jsonify(error='Open the private access link printed by: python app.py link'), 401


@app.after_request
def headers(response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    return response


@app.get('/')
def index():
    return send_from_directory(app.static_folder, 'index.html')


@app.post('/api/session')
def login():
    body = request.get_json()
    if not isinstance(body, dict):
        return jsonify(error='Send a JSON object.'), 400
    supplied = str(body.get('key', ''))
    if not hmac.compare_digest(hashlib.sha256(supplied.encode()).digest(),
                               hashlib.sha256(settings['access_key'].encode()).digest()):
        return jsonify(error='Invalid access link. Run python app.py link for your private link.'), 403
    session.clear()
    session['authorized'] = True
    session.permanent = True
    return jsonify(ok=True)


@app.get('/api/jobs')
def history():
    return jsonify(jobs=rows(), connected=(DATA / 'youtube-token.json').exists(),
                   visibility=settings['visibility'], made_for_kids=settings['made_for_kids'])


@app.post('/api/jobs')
def submit():
    body = request.get_json()
    if not isinstance(body, dict):
        return jsonify(error='Send a JSON object.'), 400
    try:
        url = normalize_url(body.get('url'))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    with database() as db:
        try:
            cursor = db.execute('INSERT INTO jobs (source_url, created_at, updated_at) VALUES (?, ?, ?)',
                                (url, now(), now()))
        except sqlite3.IntegrityError:
            return jsonify(error='This TikTok link is already in your history.'), 409
    return jsonify(id=cursor.lastrowid), 201


def main():
    global server_port
    parser = argparse.ArgumentParser(description='Local TikTok to YouTube queue')
    parser.add_argument('command', nargs='?', default='serve', choices=['serve', 'authorize', 'link', 'retry'])
    parser.add_argument('--id', type=int, help='Submission ID for retry after checking YouTube Studio')
    parser.add_argument('--host', default=os.environ.get('HOST', DEFAULT_HOST),
                        help='Bind address (default: 127.0.0.1 or HOST env var)')
    parser.add_argument('--port', type=int, default=int(os.environ.get('PORT', DEFAULT_PORT)),
                        help='Port to bind (default: 8765 or PORT env var)')
    parser.add_argument('--no-browser', action='store_true',
                        help='Print the Google OAuth URL instead of opening a local browser')
    parser.add_argument('--oauth-port', type=int, default=0,
                        help='Fixed localhost port for OAuth callback (useful with SSH port forwarding)')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        raise SystemExit('Port must be between 1 and 65535.')
    if not 0 <= args.oauth_port <= 65535:
        raise SystemExit('OAuth port must be between 0 and 65535.')
    server_port = args.port
    initialize()
    if args.command == 'authorize':
        client = DATA / 'google-client.json'
        if not client.exists():
            raise SystemExit('Place Google Desktop OAuth JSON at data/google-client.json first. See SETUP.md.')
        flow = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES)
        creds = flow.run_local_server(host='localhost', port=args.oauth_port, access_type='offline',
                                      prompt='consent', open_browser=not args.no_browser)
        (DATA / 'youtube-token.json').write_text(creds.to_json(), encoding='utf-8')
        print('YouTube connected. Queued submissions will now process when the server is running.')
    elif args.command == 'retry':
        if args.id is None:
            raise SystemExit('Pass --id <number>, for example: python app.py retry --id 1')
        with database() as db:
            result = db.execute("UPDATE jobs SET status = 'queued', error = '' WHERE id = ? AND status IN ('failed', 'check_required')", (args.id,))
        print('Submission requeued.' if result.rowcount else 'No failed submission found for that ID.')
    else:
        print(f"Private access link: http://localhost:{server_port}/#key={settings['access_key']}", flush=True)
        if allowed_origin():
            print(f"Remote access link:  {allowed_origin()}/#key={settings['access_key']}", flush=True)
        if args.command == 'serve':
            with worker_lock():
                threading.Thread(target=worker, daemon=True).start()
                serve(app, host=args.host, port=server_port, threads=4)


if __name__ == '__main__':
    main()
