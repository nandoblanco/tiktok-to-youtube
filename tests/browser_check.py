import json
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SCREENSHOTS = ROOT / '.screenshots'
SCREENSHOTS.mkdir(exist_ok=True)
errors = []
jobs = []


def reply(route):
    if route.request.method == 'POST':
        route.fulfill(status=400, json={'error': 'Use a video link, not a TikTok profile or playlist.'})
    else:
        route.fulfill(json={'connected': False, 'visibility': 'unlisted', 'made_for_kids': False, 'jobs': jobs})


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda message: errors.append(message.text) if message.type == 'error' and '400' not in message.text else None)
    page.route('**/api/jobs', reply)
    page.goto('http://localhost:8765', wait_until='networkidle')
    page.get_by_text('No videos yet.', exact=False).wait_for()
    assert 'Uploads automatically as unlisted' in page.locator('#url-help').text_content()
    page.screenshot(path=str(SCREENSHOTS / 'empty-1440.png'), full_page=True)
    page.locator('#url').fill('https://www.tiktok.com/@creator')
    page.get_by_role('button', name='Send to YouTube').click()
    page.locator('#feedback.error').wait_for()
    page.screenshot(path=str(SCREENSHOTS / 'validation-1440.png'), full_page=True)
    for index, status in enumerate(['uploaded', 'queued', 'downloading', 'converting', 'uploading', 'failed', 'check_required']):
        jobs.append({'id': index + 1, 'title': 'Synthetic test: ' + ('Long title ' * 10 if index == 0 else status),
                     'source_url': 'https://www.tiktok.com/@example/video/123456789',
                     'status': status, 'creator': 'Example creator',
                     'youtube_url': 'https://www.youtube.com/watch?v=example' if status == 'uploaded' else '',
                     'visibility': 'public' if status == 'uploaded' else '',
                     'error': 'Check YouTube Studio before retrying to avoid duplicates.' if status in ['failed', 'check_required'] else '',
                     'description': 'Synthetic caption #example\n\nOriginal creator: Example creator\nOriginal video: https://www.tiktok.com/@example/video/123456789',
                     'created_at': '2026-11-18T12:00:00+00:00'})
    page.reload(wait_until='networkidle')
    page.locator('.job').nth(6).wait_for()
    for width in [1440, 768, 390]:
        page.set_viewport_size({'width': width, 'height': 1000})
        page.screenshot(path=str(SCREENSHOTS / f'history-{width}.png'), full_page=True)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), f'Overflow at {width}'
        assert page.locator('a[href^="https://www.youtube.com"]').count() == 1
    page.set_viewport_size({'width': 390, 'height': 844})
    page.locator('#url').focus()
    page.keyboard.press('Tab')
    assert page.locator('#submit-button').evaluate('(node) => node === document.activeElement')
    page.screenshot(path=str(SCREENSHOTS / 'keyboard-390.png'), full_page=True)
    browser.close()
assert not errors, json.dumps(errors)
print('Browser checks passed: empty, validation, all queue states, attribution, links, keyboard, 1440/768/390, no overflow or unexpected console errors. History is synthetic.')
