"""Drive the real UI in Chrome and save screenshots plus a machine-readable audit."""
import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', default='http://127.0.0.1:8000')
    parser.add_argument('--chrome', default=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    parser.add_argument('--out', type=Path, default=Path('results/browser_audit.json'))
    parser.add_argument('--screenshots', type=Path, default=Path('results/screenshots'))
    args = parser.parse_args()
    password = os.environ.get('OJ_BENCH_PASSWORD', '')
    if not password:
        raise SystemExit('OJ_BENCH_PASSWORD is required')
    args.screenshots.mkdir(parents=True, exist_ok=True)

    console_errors = []
    page_errors = []
    failed_requests = []
    bad_responses = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=args.chrome, headless=True,
            args=['--disable-gpu'],
        )
        page = browser.new_page(viewport={'width': 1440, 'height': 1000}, device_scale_factor=1)
        page.on('console', lambda message: console_errors.append(message.text)
                if message.type == 'error' else None)
        page.on('pageerror', lambda error: page_errors.append(str(error)))
        page.on('requestfailed', lambda request: failed_requests.append({
            'url': request.url, 'failure': request.failure,
        }))
        page.on('response', lambda response: bad_responses.append({
            'url': response.url, 'status': response.status,
        }) if response.status >= 400 else None)

        page.goto(args.base, wait_until='networkidle')
        page.wait_for_selector('.problem')
        problem_count = page.locator('.problem').count()
        page.screenshot(path=str(args.screenshots / '01-problem-library.png'), full_page=True)

        page.click('#login-open')
        page.fill('#username', 'admin')
        page.fill('#password', password)
        page.click('#login-form button.primary')
        page.wait_for_function("document.querySelector('#identity').textContent.includes('admin')")
        identity = page.locator('#identity').inner_text()

        page.locator('.problem').filter(has_text='sum-two').click()
        page.wait_for_function("document.querySelector('#problem-title').textContent.includes('A + B')")
        page.fill('#code', 'a,b=map(int,input().split());print(a+b)')
        page.click('#submit')
        page.wait_for_function(
            "document.querySelector('#result').textContent.includes('Accepted')",
            timeout=90_000,
        )
        result_text = page.locator('#result').inner_text()
        page.screenshot(path=str(args.screenshots / '02-accepted-submission.png'), full_page=True)

        page.click('#nav-history')
        page.wait_for_selector('#history-body tr')
        page.wait_for_function("document.querySelector('#history-body').textContent.includes('Accepted')")
        history_text = page.locator('#history-body').inner_text()
        first_detail = page.locator('#history-body button').first
        first_detail.click()
        page.wait_for_selector('#history-detail pre')
        page.wait_for_function("document.querySelector('#history-detail').textContent.includes('created')")
        detail_text = page.locator('#history-detail').inner_text()
        page.screenshot(path=str(args.screenshots / '03-history-detail.png'), full_page=True)

        report = {
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'base_url': args.base,
            'browser': browser.version,
            'viewport': {'width': 1440, 'height': 1000},
            'title': page.title(),
            'problem_count': problem_count,
            'logged_in_identity': identity,
            'result_text': result_text,
            'history_text': history_text,
            'history_detail_text': detail_text,
            'screenshots': [
                str(args.screenshots / '01-problem-library.png'),
                str(args.screenshots / '02-accepted-submission.png'),
                str(args.screenshots / '03-history-detail.png'),
            ],
            'console_errors': console_errors,
            'page_errors': page_errors,
            'failed_requests': failed_requests,
            'bad_responses': bad_responses,
        }
        browser.close()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2, ensure_ascii=False))
    assert 'Accepted' in report['result_text']
    assert not console_errors and not page_errors and not failed_requests and not bad_responses


if __name__ == '__main__':
    main()
