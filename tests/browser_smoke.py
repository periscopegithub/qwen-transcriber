"""Optional end-to-end browser checks in an isolated workspace with no inference.

Run with a Python environment containing Playwright. The local .venv hosts the
server. This script touches no saved projects, real microphone or user browser.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
APP_PYTHON = ROOT / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


async def serve_test(ready):
    sys.path.insert(0, str(ROOT))
    os.environ['GRADIO_ANALYTICS_ENABLED'] = 'False'
    from server import application
    from workspace import Workspace
    import test_project_store as fixture
    import uvicorn

    case = fixture.Projects()
    case.setUp()
    ws = Workspace(case.base / 'workspace')
    try:
        # Use the store's silent recording and two example speaker turns.
        case.result['segments'][0]['language'] = 'Cantonese'
        pid = ws.store.create(case.source, {**fixture.OPTIONS, 'glossary': '九龍灣'})['id']
        ws.store.set_audio(pid, case.source, 5)
        ws.store.finish_transcription(pid, case.result)

        def stop():
            server.should_exit = True

        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
            app = application(ws, port, stop)
            server = uvicorn.Server(
                uvicorn.Config(
                    app, log_level='error', access_log=False, proxy_headers=False, timeout_graceful_shutdown=3
                )
            )
            task = asyncio.create_task(server.serve(sockets=[sock]))
            while not server.started and not task.done():
                await asyncio.sleep(0.05)
            if task.done():
                return await task
            ready.with_suffix('.tmp').write_text(json.dumps([port, pid]), encoding='utf-8')
            ready.with_suffix('.tmp').replace(ready)
            await task
    finally:
        ws.shutdown()
        case.doCleanups()


def exercise(channel, port, pid):
    from playwright.sync_api import sync_playwright, expect

    url = f'http://127.0.0.1:{port}/'
    errors = []

    def local_only(route):
        if route.request.url.startswith((url, 'data:', 'blob:')):
            route.continue_()
        else:
            errors.append('Unexpected external request')
            route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel, headless=True, args=['--mute-audio'])
        try:
            page = browser.new_page(viewport=dict(width=1366, height=920), reduced_motion='reduce')
            page.set_default_timeout(12000)
            page.route('**/*', local_only)
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(url, wait_until='domcontentloaded')
            field = page.locator
            expect(field('#language')).to_have_value('Cantonese')
            expect(field('#language option')).to_have_count(31)
            expect(field('#modelInfo')).to_contain_text('Cantonese-HK')
            page.keyboard.press('Tab')
            assert field('#qt-host').evaluate(
                'h=>getComputedStyle(h.shadowRoot.activeElement).outlineStyle !== "none"'
            )
            field('#hints').fill('鑽石山\n Hong Kong  ')
            field('#hints').evaluate("""e => {
                e.dispatchEvent(new CompositionEvent('compositionstart',{data:'粵'}))
                e.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,isComposing:true}))
                e.dispatchEvent(new CompositionEvent('compositionend',{data:'粵'}))
            }""")
            field('#hints').press('Enter')
            expected = field('#hints').input_value()
            assert expected.endswith('\n')

            def fits():
                assert field('#qt-host').evaluate("""h => {
                    const a=h.shadowRoot.getElementById('app')
                    return h.scrollWidth<=h.clientWidth && a.scrollWidth<=a.clientWidth
                }"""), page.viewport_size

            for w, h in ((1366, 920), (683, 460), (375, 828), (320, 620)):
                page.set_viewport_size(dict(width=w, height=h))
                for locale, theme in (('zh-Hant', 'dark'), ('en', 'light')):
                    field('#locale').select_option(locale)
                    field('#theme').select_option(theme)
                    assert field('#hints').input_value() == expected
                    expect(field('#language')).to_have_value('Cantonese')
                    fits()
            page.set_viewport_size(dict(width=1366, height=920))
            field('nav [data-go="projects"]').click()
            field('#library').get_by_text('Open', exact=True).click()
            expect(field('#words')).to_have_value('Hello everyone')
            expect(field('#reviewTerms')).to_have_value('saved')
            field('#words').fill('去九龍彎')
            field('#suggest').click()
            expect(field('#suggestions')).to_contain_text('gau2 lung4 waan1', timeout=20000)
            field('#locale').select_option('zh-Hant')
            field('#suggestions').get_by_text('略過', exact=True).click()
            expect(field('#words')).to_have_value('去九龍彎')
            field('#reviewTerms').select_option('local')
            field('#suggest').click()
            expect(field('#suggestions')).to_contain_text('沒有建議')
            field('#reviewTerms').select_option('saved')
            field('#suggest').click()
            field('#suggestions').get_by_text('接受', exact=True).click()
            expect(field('#words')).to_have_value('去九龍灣')
            field('#undo').click()
            expect(field('#words')).to_have_value('去九龍彎')
            field('#locale').select_option('en')
            field('#words').fill('大家好，Hello!')
            field('#locale').select_option('zh-Hant')
            field('#theme').select_option('dark')
            expect(field('#words')).to_have_value('大家好，Hello!')
            for w in (683, 375, 320, 1366):
                page.set_viewport_size(dict(width=w, height=700))
                fits()
            field('#locale').select_option('en')
            with page.expect_response(url + 'api/project/' + pid) as saving:
                field('#save').click()
            result = saving.value.json()
            assert result['words'] is None and len(result['needs_realign']) == 1
            assert result['raw_text'] == 'Hello, everyone. The budget is ready.'
            field('#export').click()
            boxes = field('#modalBody .gridOptions').first.locator('input')
            expect(boxes).to_have_count(9)
            # JSON is a lightweight check that doesn't require a font or GPU.
            for i, box in enumerate(boxes.all()):
                box.set_checked(i == 7)
            with page.expect_download() as downloaded:
                field('#actions .primary').click()
            data = json.loads(downloaded.value.path().read_bytes().decode('utf-8-sig'))
            assert data['words'] is None and data['needs_realign'] == result['needs_realign']
            assert '大家好，Hello!' in data['text'] and not data['options'].get('context')
            field('#quit').click()
            field('#actions .stop').click()
            expect(field('#app')).to_contain_text('Qwen Transcriber closed')
            assert not errors, errors
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-python', type=Path, default=APP_PYTHON)
    parser.add_argument('--channel', help='Installed Chrome channel, e.g. chrome or msedge')
    parser.add_argument('--serve-test', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve_test:
        factory = asyncio.SelectorEventLoop if os.name == 'nt' else None
        with asyncio.Runner(loop_factory=factory) as runner:
            runner.run(serve_test(args.serve_test))
        return
    with tempfile.TemporaryDirectory() as test:
        ready = Path(test) / 'ready.json'
        command = [str(args.app_python), '-B', str(Path(__file__).resolve()), '--serve-test', str(ready)]
        process = subprocess.Popen(command, cwd=ROOT, env={**os.environ, 'PYTHONUTF8': '1'})
        try:
            deadline = time.monotonic() + 60
            while not ready.exists():
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError('Test workspace failed to start.')
                time.sleep(0.1)
            exercise(args.channel, *json.loads(ready.read_text(encoding='utf-8')))
            if process.wait(timeout=15):
                raise RuntimeError('Test workspace did not shut down cleanly.')
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)
    print('Browser smoke test passed.')


if __name__ == '__main__':
    main()
