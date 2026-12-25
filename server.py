"""Gradio workspace with loopback-only, same-origin streaming and revision APIs."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import urllib.request
import uuid
import webbrowser

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from filelock import FileLock, Timeout

from asr_models import MEDIA
from cantonese import glossary_entries, suggestions
from capture import ID
from editing import editor_document, restore, save_revision
from exports import export, safe_stem
from portable import unpack, relink
from project_store import ConflictError, ValidationError, atomic_json
from workspace import Workspace, check_space

ROOT = Path(__file__).resolve().parent
ASSETS = {
    'workspace.js',
    'workspace.css',
    'workspace.html',
    'editor.js',
    'recorder.js',
    'pcm.js',
    'labels.js',
}
APP_ID = 'qwen-transcriber-2'


def as_error(exc):
    if isinstance(exc, ConflictError):
        return JSONResponse({'code': exc.code, 'error': str(exc)}, 409)
    if isinstance(exc, ValidationError):
        return JSONResponse({'code': exc.code, 'error': str(exc)}, 400)
    if isinstance(exc, (KeyError, TypeError, AttributeError, IndexError)):
        return JSONResponse({'code': 'invalid_request', 'error': 'Invalid request.'}, 400)
    return JSONResponse({'code': 'operation_failed', 'error': str(exc)[:650]}, 400)


def peak_data(path):
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(path) as audio:
        size = max(32, (len(audio) + 49999) // 50000)
        peaks = []
        for batch in audio.blocks(blocksize=size * 400, dtype='float32'):
            padded = np.pad(batch, (0, (-len(batch)) % size))
            peaks.extend(np.max(np.abs(padded.reshape(-1, size)), axis=1).round(4).tolist())
    return peaks


class LoopbackGuard:
    """Check requests directly, including range playback and cancelled downloads.

    Streaming responses must not be wrapped in a second response iterator.
    A browser can cancel a range request whenever playback seeks or stops.
    """

    def __init__(self, app, host):
        self.app, self.host = app, host

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'websocket':
            await send({'type': 'websocket.close', 'code': 1008})
            return
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        from starlette.datastructures import Headers, MutableHeaders

        headers = Headers(scope=scope)
        origin = headers.get('origin')
        path = scope['path']
        if (
            headers.get('host') != self.host
            or (origin and origin != 'http://' + self.host)
            or headers.get('sec-fetch-site') == 'cross-site'
        ):
            return await JSONResponse({'error': 'Local workspace only.'}, 403)(scope, receive, send)
        if scope['method'] not in ('HEAD', 'GET') and (
            not path.startswith('/api/') or headers.get('x-transcriber') != '2'
        ):
            return await JSONResponse({'error': 'Workspace request required.'}, 403)(scope, receive, send)
        if path.lower().startswith(
            ('/gradio_api/file', '/gradio_api/proxy', '/gradio_api/upload', '/file=', '/proxy=')
        ):
            return await JSONResponse({'error': 'Unavailable.'}, 404)(scope, receive, send)

        async def secure(message):
            if message['type'] == 'http.response.start':
                MutableHeaders(scope=message).update(
                    {
                        'X-Content-Type-Options': 'nosniff',
                        'X-Frame-Options': 'DENY',
                        'Referrer-Policy': 'no-referrer',
                        'Cache-Control': 'no-store',
                        'Permissions-Policy': 'microphone=(self),camera=()',
                        'Content-Security-Policy': "connect-src 'self' blob: data:; media-src 'self' blob: data:; "
                        "font-src 'self' data:; frame-ancestors 'none'; base-uri 'self'",
                    }
                )
            await send(message)

        return await self.app(scope, receive, secure)


def application(ws, port, quit_server):
    import gradio as gr

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    store = ws.store
    host = f'127.0.0.1:{port}'

    app.add_middleware(LoopbackGuard, host=host)

    for exc in (
        ConflictError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
        Timeout,
    ):
        app.add_exception_handler(exc, lambda req, e: as_error(e))

    @app.get('/api/ping')
    def ping():
        return dict(app=APP_ID)

    @app.get('/workspace/{asset}')
    def asset(asset: str):
        if asset not in ASSETS:
            return JSONResponse({}, 404)
        return FileResponse(
            ROOT / 'web' / asset,
            media_type={'.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html'}[
                Path(asset).suffix
            ],
        )

    @app.get('/api/state')
    def state():
        return ws.state()

    @app.get('/api/config')
    def config():
        return ws.configuration()

    @app.get('/api/projects')
    def projects():
        items = store.list_projects()
        for item in items:
            item['options'] = {
                key: value for key, value in item['options'].items() if key in ('model', 'language')
            }
        return items

    @app.get('/api/project/{pid}')
    def project(pid: str):
        return editor_document(store, pid)

    @app.get('/api/log/{pid}')
    def diagnostics(pid: str):
        store.load(pid)
        return ws.jobs.snapshot(pid)

    def media_path(pid):
        p = store.load(pid)
        review = store.project_dir(pid) / 'review.wav'
        if (
            not p.get('review_path')
            or not review.is_file()
            or review.is_symlink()
            or review.resolve() != Path(p['review_path']).resolve()
        ):
            raise ValidationError('Review audio is missing.', 'audio_missing')
        return review

    @app.get('/api/peaks/{pid}')
    def waveform(pid: str):
        return peak_data(media_path(pid))

    @app.get('/api/audio/{pid}')
    def audio(pid: str):
        return FileResponse(media_path(pid), media_type='audio/wav')

    @app.get('/api/listen/{uid}')
    def listen(uid: str):
        path, _ = ws._upload(uid)
        return FileResponse(path.parent.parent / 'listen.wav', media_type='audio/wav')

    @app.get('/api/download/{uid}')
    def download(uid: str):
        if not ID.fullmatch(uid):
            return JSONResponse({}, 404)
        directory = (ws.exports / uid).resolve()
        file = next(directory.glob('*'), None)
        if not file or file.is_symlink() or directory.parent != ws.exports.resolve() or not file.is_file():
            return JSONResponse({}, 404)
        return FileResponse(file, filename=file.name, media_type='application/octet-stream')

    @app.post('/api/upload')
    async def upload(request: Request, name: str, mode: str = 'media', pid: str = '', revision: int = 0):
        suffix = Path(name).suffix.lower()
        if mode not in ('media', 'import', 'relink') or (
            suffix != '.qwenproj' if mode == 'import' else suffix[1:] not in MEDIA
        ):
            raise ValidationError('Unsupported file.', 'unsupported_file')
        size = int(request.headers.get('content-length', '0'))
        if size < 1:
            raise ValidationError('Empty file.', 'empty_audio')
        check_space(ws.uploads, size * 2)
        directory = ws.uploads / uuid.uuid4().hex
        (directory / 'input').mkdir(parents=True)
        path = directory / 'input' / (safe_stem(Path(name).stem) + suffix)
        keep = False
        try:
            received = 0
            with path.open('xb') as f:
                async for data in request.stream():
                    received += len(data)
                    if received > size:
                        raise ValidationError('Upload size changed.', 'bad_media')
                    f.write(data)
            if received != size:
                raise ValidationError('Incomplete upload.', 'bad_media')
            if mode == 'import':
                result = await run_in_threadpool(unpack, store, path)
                return dict(id=result['id'])
            if mode == 'relink':
                await run_in_threadpool(relink, store, pid, revision, path)
                return dict(id=pid)
            result = await run_in_threadpool(ws.stage, directory, path)
            keep = True
            return result
        finally:
            if not keep:
                shutil.rmtree(directory, ignore_errors=True)

    @app.post('/api/queue')
    def queue(body: dict):
        if body['action'] == 'add':
            return dict(ids=ws.enqueue(body['items']))
        if body['action'] == 'discard':
            path, _ = ws._upload(body['id'])
            shutil.rmtree(path.parent.parent)
        else:
            ws.queue_action(body['action'], body.get('id'))
        return ws.state()

    @app.post('/api/record/{rid}/{seq}')
    async def packet(rid: str, seq: int, request: Request):
        if int(request.headers.get('content-length', '0')) not in range(1, 768001):
            raise ValidationError('Invalid audio packet.', 'packet_gap')
        data = await request.body()

        def append():
            with ws.lock:
                return dict(next=ws.rec.append(rid, seq, data))

        return await run_in_threadpool(append)

    @app.post('/api/record')
    def record(body: dict):
        if body['action'] == 'start':
            return dict(id=ws.begin(body['options'], body['rate']))
        if body['action'] == 'heartbeat':
            with ws.lock:
                ws.rec.heartbeat(body['id'], body.get('paused'))
            return {}
        if body['action'] not in ('finish', 'discard'):
            raise ValidationError('Unknown recording action.')
        return dict(id=ws.finish(body['id'], body['action'] == 'discard', body.get('gaps', False)))

    @app.post('/api/model')
    def model(body: dict):
        return ws.model(body['action'], body.get('key'))

    @app.post('/api/preset')
    def preset(body: dict):
        action = body['action']
        if action == 'save':
            return ws.presets.save(body['name'], body['options'], body.get('id') or None)
        if action == 'rename':
            ws.presets.rename(body['id'], body['name'])
        elif action == 'delete':
            ws.presets.delete(body['id'])
        else:
            raise ValidationError('Unknown preset action.')
        return {}

    @app.post('/api/glossary')
    def glossary(body: dict):
        glossary_entries(body['text'])
        atomic_json(ws.glossary, body['text'])
        return {}

    @app.post('/api/suggestions')
    def suggest(body: dict):
        return suggestions(body['text'], body['language'], body.get('glossary', ''))

    @app.post('/api/project/{pid}')
    def edit(pid: str, body: dict):
        revision = body['revision']
        action = body['action']
        if type(revision) is not int:
            raise ValidationError('Invalid revision.')

        def save():
            return save_revision(
                store,
                pid,
                revision,
                body['segments'],
                body['names'],
                body.get('plain'),
                realign=action == 'realign',
            )

        if action == 'save':
            save()
        elif action == 'realign':
            return {'started': ws.realign(pid, save)}
        elif action == 'restore':
            restore(store, pid, revision, body['previous'])
        elif action == 'rename':
            store.rename(pid, body['name'], revision)
        elif action == 'delete':
            with ws.lock:
                if pid in ws.queue or ws.running == pid or body.get('confirm') is not True:
                    raise ConflictError('Remove this job from the queue first.', 'busy')
                store.delete(pid, revision)
            return {}
        elif action == 'reuse':
            return ws.stage_project(pid, revision)
        elif action == 'export':
            uid = uuid.uuid4().hex
            path = export(
                store,
                pid,
                revision,
                body['formats'],
                ws.exports / uid,
                **{
                    k: body[k]
                    for k in (
                        'title',
                        'filename',
                        'locale',
                        'speakers',
                        'times',
                        'audio',
                        'hints',
                        'glossary',
                    )
                    if k in body
                },
            )
            return dict(url='/api/download/' + uid, filename=path.name)
        else:
            raise ValidationError('Unknown project action.')
        return editor_document(store, pid)

    @app.post('/api/quit')
    def quit_app(body: dict):
        if body.get('confirm') is not True:
            raise ValidationError('Confirm quitting the app.')
        quit_server()
        return dict(ok=True)

    with gr.Blocks(analytics_enabled=False, title='Qwen Transcriber', fill_width=True) as shell:
        gr.HTML(
            '<div id="qt-host" role="application" aria-label="Qwen Transcriber"></div>',
            container=False,
            padding=False,
        )
    head = """<script>
    (() => {
      const init = async () => {
        const host = document.getElementById('qt-host');
        if (!host || host.shadowRoot) return;
        observer.disconnect();
        try { await (await import('/workspace/workspace.js')).start(host); }
        catch(e) {
          console.error(e);
          (host.shadowRoot || host).textContent = 'Workspace could not load. ' + e.message;
        }
      };
      const observer = new MutationObserver(init);
      observer.observe(document.documentElement, {subtree:true, childList:true});
      init();
    })();
    </script>"""
    return gr.mount_gradio_app(
        app,
        shell,
        path='/',
        server_name='127.0.0.1',
        server_port=port,
        footer_links=[],
        allowed_paths=[],
        blocked_paths=[str(ROOT)],
        enable_monitoring=False,
        ssr_mode=False,
        show_error=False,
        css='#qt-host{position:fixed;inset:0;z-index:5;overflow:auto} footer{display:none!important}',
        head=head,
        theme=gr.themes.Base(font=['system-ui', 'sans-serif'], font_mono=['monospace']),
    )


def serve(port, browser):
    import asyncio
    import uvicorn

    url = f'http://127.0.0.1:{port}'

    def present():
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(url + '/api/ping', timeout=0.5) as response:
                return json.loads(response.read(256)).get('app') == APP_ID
        except (ValueError, OSError, AttributeError):
            return False

    if present():
        if browser:
            webbrowser.open(url)
        return
    (ROOT / 'runtime').mkdir(exist_ok=True)
    lock = FileLock(str(ROOT / 'runtime' / 'workspace.lock'), timeout=0)
    try:
        lock.acquire()
    except Timeout:
        raise SystemExit('Another Qwen Transcriber workspace is already running.')

    async def run_workspace():
        ws = Workspace()
        try:
            await run(ws)
        finally:
            ws.shutdown()

    async def run(ws):
        # Build Gradio inside the running loop so its queue and locks share the
        # server lifetime, including on Windows where media ranges reset often.
        def stop():
            ws.closed.set()
            server.should_exit = True

        app = application(ws, port, stop)
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host='127.0.0.1',
                port=port,
                log_level='warning',
                access_log=False,
                proxy_headers=False,
                timeout_keep_alive=3,
                timeout_graceful_shutdown=5,
            )
        )

        def launch():
            for _ in range(100):
                if present():
                    webbrowser.open(url)
                    return
                time.sleep(0.15)

        print(f'Qwen Transcriber 2.0  |  {url}  |  Quit in the app or press Ctrl+C.', flush=True)
        ws.start()
        if browser:
            threading.Thread(target=launch, daemon=True).start()
        await server.serve()

    try:
        # The Windows Proactor transport can miss connection_lost after a
        # cancelled audio range, keeping a dead connection open at shutdown.
        factory = asyncio.SelectorEventLoop if os.name == 'nt' else None
        with asyncio.Runner(loop_factory=factory) as runner:
            runner.run(run_workspace())
    finally:
        lock.release()
