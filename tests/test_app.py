import importlib.util
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SPEC = importlib.util.spec_from_file_location('shorts', Path(__file__).parents[1] / 'app.py')
backend = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backend)


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parents[1])
        backend.DATA = Path(self.temp.name)
        backend.DATABASE = backend.DATA / 'history.sqlite3'
        backend.server_port = backend.DEFAULT_PORT
        backend.initialize()
        self.client = backend.app.test_client()
        self.headers = {'X-Requested-With': 'shorts-app'}

    def tearDown(self):
        self.temp.cleanup()

    def login(self):
        return self.client.post('/api/session', json={'key': backend.settings['access_key']}, headers=self.headers)

    def test_auth_and_csrf(self):
        self.assertEqual(self.client.get('/api/jobs').status_code, 401)
        self.assertEqual(self.client.post('/api/session', json={'key': 'bad'}, headers=self.headers).status_code, 403)
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(self.client.get('/api/jobs').status_code, 200)
        self.assertEqual(self.client.post('/api/jobs', json={'url': 'x'}).status_code, 403)
        self.assertEqual(self.client.post('/api/jobs', json={'url': 'x'}, headers={**self.headers, 'Origin': 'https://evil.example'}).status_code, 403)
        self.assertEqual(self.client.get('/', headers={'Host': 'evil.example'}).status_code, 403)

    def test_queue_and_duplicate(self):
        self.login()
        url = 'https://www.tiktok.com/@example/video/123456789?share=tracking'
        self.assertEqual(self.client.post('/api/jobs', json={'url': url}, headers=self.headers).status_code, 201)
        self.assertEqual(self.client.post('/api/jobs', json={'url': url}, headers=self.headers).status_code, 409)
        history = self.client.get('/api/jobs').json
        self.assertFalse(history['connected'])
        self.assertEqual(history['jobs'][0]['status'], 'queued')
        self.assertNotIn('?', history['jobs'][0]['source_url'])
        with backend.database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 1)

    def test_url_restrictions(self):
        for url in ['http://www.tiktok.com/@a/video/123', 'https://evil.tiktok.com/@a/video/123',
                    'https://www.tiktok.com.evil.example/@a/video/123',
                    'https://www.tiktok.com/@creator', 'file:///etc/passwd',
                    'https://user@www.tiktok.com/@a/video/123', 'https://127.0.0.1/video/123',
                    'https://www.tiktok.com:abc/@a/video/123']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                backend.normalize_url(url)
        self.assertEqual(backend.normalize_url('https://vm.tiktok.com/AbC123/?x=1'), 'https://vm.tiktok.com/AbC123')

    def test_metadata(self):
        details = backend.metadata({'title': '<A title>', 'description': 'Caption #travel',
                                    'uploader': 'Creator', 'uploader_id': 'creator'},
                                   'https://www.tiktok.com/@creator/video/123')
        self.assertEqual(details['title'], 'A title')
        self.assertIn('Original creator: Creator (@creator)', details['description'])
        self.assertIn('https://www.tiktok.com/@creator', details['description'])
        self.assertEqual(details['tags'], ['travel'])
        long = backend.metadata({'description': '🎬' * 6000}, 'https://www.tiktok.com/@a/video/123')
        self.assertLessEqual(len(long['description'].encode('utf-8')), 4900)
        self.assertIsNotNone(backend.short_filter({'duration': 181}, incomplete=False))
        self.assertIsNotNone(backend.short_filter({'width': 1920, 'height': 1080}, incomplete=False))
        self.assertIsNone(backend.short_filter({'duration': 180, 'width': 1080, 'height': 1920}, incomplete=False))

    def test_static_boundary(self):
        self.assertEqual(self.client.get('/data/settings.json').status_code, 404)
        self.assertEqual(self.client.get('/app.py').status_code, 404)
        with self.client.get('/') as response:
            self.assertIn("frame-ancestors 'none'", response.headers['Content-Security-Policy'])

    def test_redirect_rejects_external_destination(self):
        response = MagicMock(status_code=302, headers={'Location': 'https://example.com/video'})
        response.__enter__.return_value = response
        with patch.object(backend.requests, 'get', return_value=response), self.assertRaises(ValueError):
            backend.resolve_url('https://vm.tiktok.com/AbC123')

    def test_json_shape(self):
        self.assertEqual(self.client.post('/api/session', json=[], headers=self.headers).status_code, 400)
        self.login()
        self.assertEqual(self.client.post('/api/jobs', json=[], headers=self.headers).status_code, 400)

    def test_tailscale_origin(self):
        backend.settings['tailscale_origin'] = 'https://shorts.example.ts.net'
        headers = {**self.headers, 'Host': 'shorts.example.ts.net', 'Origin': 'https://shorts.example.ts.net'}
        self.assertEqual(self.client.post('/api/session', json={'key': backend.settings['access_key']}, headers=headers).status_code, 200)
        self.assertEqual(self.client.get('/api/jobs', headers={'Host': 'shorts.example.ts.net'}).status_code, 200)
        headers['Origin'] = 'https://evil.example'
        self.assertEqual(self.client.post('/api/jobs', json={'url': 'x'}, headers=headers).status_code, 403)

    def test_real_mp4_conversion_with_synthetic_input(self):
        self.login()
        self.client.post('/api/jobs', json={'url': 'https://www.tiktok.com/@a/video/123'}, headers=self.headers)
        source = backend.DATA / 'synthetic.mp4'
        subprocess.run([backend.imageio_ffmpeg.get_ffmpeg_exe(), '-nostdin', '-y', '-f', 'lavfi',
                        '-i', 'color=c=blue:s=180x320:d=1', '-c:v', 'libx264', str(source)],
                       capture_output=True, check=True, timeout=30)
        downloader = MagicMock()
        downloader.__enter__.return_value = downloader

        def download(*args, **kwargs):
            shutil.copyfile(source, backend.DATA / 'videos' / '1' / 'source.mp4')
            return {'title': 'Synthetic test', 'description': 'Synthetic caption', 'uploader': 'Test creator'}

        downloader.extract_info.side_effect = download
        with patch.object(backend.yt_dlp, 'YoutubeDL', return_value=downloader), patch.object(backend, 'upload') as upload:
            backend.process(backend.rows()[0])
        output = upload.call_args.args[1]
        self.assertTrue(output.exists())
        self.assertGreater(output.stat().st_size, 0)
        self.assertEqual(upload.call_args.args[2]['title'], 'Synthetic test')
        self.assertEqual(backend.rows()[0]['status'], 'converting')

    def test_upload_metadata_and_returned_visibility(self):
        self.login()
        self.client.post('/api/jobs', json={'url': 'https://www.tiktok.com/@a/video/123'}, headers=self.headers)
        youtube = MagicMock()
        operation = youtube.videos.return_value.insert.return_value
        operation.next_chunk.return_value = (None, {'id': 'test-video', 'status': {'privacyStatus': 'private'}})
        details = backend.metadata({'title': 'Example', 'description': 'A caption #example'}, 'https://www.tiktok.com/@a/video/123')
        with patch.object(backend, 'credentials'), patch.object(backend, 'build', return_value=youtube), patch.object(backend, 'MediaFileUpload'):
            backend.upload(1, Path('synthetic.mp4'), details)
        body = youtube.videos.return_value.insert.call_args.kwargs['body']
        self.assertEqual(body['status']['privacyStatus'], 'public')
        self.assertFalse(body['status']['selfDeclaredMadeForKids'])
        self.assertIn('Original video:', body['snippet']['description'])
        job = backend.rows()[0]
        self.assertEqual(job['status'], 'uploaded')
        self.assertEqual(job['visibility'], 'private')
        self.assertEqual(job['youtube_url'], 'https://www.youtube.com/watch?v=test-video')

    def test_allowed_origin_normalization_and_settings_validation(self):
        backend.settings['allowed_origin'] = 'https://shorts.example.ts.net/'
        headers = {**self.headers, 'Host': 'shorts.example.ts.net', 'Origin': 'https://shorts.example.ts.net'}
        self.assertEqual(self.client.post('/api/session', json={'key': backend.settings['access_key']}, headers=headers).status_code, 200)
        history = self.client.get('/api/jobs', headers={'Host': 'shorts.example.ts.net'}).json
        self.assertEqual(history['visibility'], 'public')
        self.assertFalse(history['made_for_kids'])
        config = backend.DATA / 'settings.json'
        config.write_text('{"access_key":"a","session_secret":"b","visibility":"invalid","made_for_kids":false}', encoding='utf-8')
        with self.assertRaises(ValueError):
            backend.initialize()
        config.write_text('{"access_key":"a","session_secret":"b","visibility":"public","made_for_kids":false,"allowed_origin":"shorts.example.com"}', encoding='utf-8')
        with self.assertRaises(ValueError):
            backend.initialize()
        config.write_text('{"access_key":"a","session_secret":"b","visibility":"public","made_for_kids":false,"proxy":"ftp://proxy.example:8080"}', encoding='utf-8')
        with self.assertRaises(ValueError):
            backend.initialize()

    def test_vps_proxy_and_cookies_passed_to_download_and_redirect(self):
        self.login()
        self.client.post('/api/jobs', json={'url': 'https://www.tiktok.com/@a/video/987'}, headers=self.headers)
        backend.settings['proxy'] = 'socks5h://127.0.0.1:1080'
        cookies = backend.DATA / 'cookies.txt'
        cookies.write_text('# Netscape HTTP Cookie File\n', encoding='utf-8')

        response = MagicMock(status_code=302, headers={'Location': 'https://www.tiktok.com/@a/video/987'})
        response.__enter__.return_value = response
        with patch.object(backend.requests, 'get', return_value=response) as req_mock:
            resolved = backend.resolve_url('https://vm.tiktok.com/AbC123')
        self.assertEqual(resolved, 'https://www.tiktok.com/@a/video/987')
        self.assertEqual(req_mock.call_args.kwargs['proxies'], {'https': 'socks5h://127.0.0.1:1080'})

        downloader = MagicMock()
        downloader.__enter__.return_value = downloader
        downloader.extract_info.return_value = None
        with patch.object(backend.yt_dlp, 'YoutubeDL', return_value=downloader) as ydl_mock, self.assertRaises(backend.JobError):
            backend.process(backend.rows()[0])
        ydl_opts = ydl_mock.call_args.args[0]
        self.assertEqual(ydl_opts['cookiefile'], str(cookies))
        self.assertEqual(ydl_opts['proxy'], 'socks5h://127.0.0.1:1080')

    def test_worker_lock_blocks_second_instance_and_keeps_one_byte(self):
        with backend.worker_lock(), self.assertRaises(SystemExit), backend.worker_lock():
            pass
        with backend.worker_lock():
            pass
        self.assertEqual((backend.DATA / 'worker.lock').stat().st_size, 1)

    def test_short_filter_reason_and_delete_after_upload(self):
        self.login()
        self.client.post('/api/jobs', json={'url': 'https://www.tiktok.com/@a/video/456'}, headers=self.headers)
        downloader = MagicMock()
        downloader.__enter__.return_value = downloader

        def reject(*args, **kwargs):
            opts = ydl_mock.call_args.args[0]
            opts['match_filter']({'width': 1920, 'height': 1080}, incomplete=False)

        downloader.extract_info.side_effect = reject
        with patch.object(backend.yt_dlp, 'YoutubeDL', return_value=downloader) as ydl_mock, self.assertRaises(backend.JobError) as ctx:
            backend.process(backend.rows()[0])
        self.assertIn('Landscape video', str(ctx.exception))

        backend.settings['delete_after_upload'] = True
        self.client.post('/api/jobs', json={'url': 'https://www.tiktok.com/@a/video/789'}, headers=self.headers)
        source = backend.DATA / 'synthetic2.mp4'
        subprocess.run([backend.imageio_ffmpeg.get_ffmpeg_exe(), '-nostdin', '-y', '-f', 'lavfi',
                        '-i', 'color=c=blue:s=180x320:d=1', '-c:v', 'libx264', str(source)],
                       capture_output=True, check=True, timeout=30)
        downloader2 = MagicMock()
        downloader2.__enter__.return_value = downloader2

        def copy_video(*args, **kwargs):
            shutil.copyfile(source, backend.DATA / 'videos' / '2' / 'source.mp4')
            return {'title': 'Cleanup test', 'description': 'Desc', 'uploader': 'Creator'}

        downloader2.extract_info.side_effect = copy_video
        with patch.object(backend.yt_dlp, 'YoutubeDL', return_value=downloader2), patch.object(backend, 'upload'):
            backend.process(backend.rows()[0])
        self.assertFalse((backend.DATA / 'videos' / '2').exists())


if __name__ == '__main__':
    unittest.main()
