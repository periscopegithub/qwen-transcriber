"""Same-origin access, playback ranges and saved-revision API tests."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from httpx import ASGITransport, AsyncClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
os.environ['GRADIO_ANALYTICS_ENABLED'] = 'False'
import test_project_store as fixture
from server import application
from workspace import Workspace


class HttpWorkspace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ws = Workspace(Path(cls.tmp.name))
        cls.stop = Mock()

        async def build():
            return application(cls.ws, 7899, cls.stop)

        cls.runner = asyncio.Runner()
        cls.app = cls.runner.run(build())
        cls.client = AsyncClient(
            transport=ASGITransport(app=cls.app),
            base_url="http://127.0.0.1:7899",
            headers={'X-Transcriber': '2'},
        )

    @classmethod
    def tearDownClass(cls):
        cls.runner.run(cls.client.aclose())
        cls.runner.close()
        cls.ws.shutdown()
        cls.tmp.cleanup()

    def get(self, url, **kwargs):
        return self.runner.run(self.client.request('GET', url, **kwargs))

    def post(self, url, **kwargs):
        return self.runner.run(self.client.request('POST', url, **kwargs))

    def test_only_local_origins_and_explicit_json_actions(self):
        for headers in (
            {'Origin': 'https://example.org'},
            {'Host': 'localhost:7899'},
            {'Sec-Fetch-Site': 'cross-site'},
            {'Origin': 'null'},
        ):
            with self.subTest(headers=headers):
                self.assertEqual(self.get('/api/state', headers=headers).status_code, 403)
        self.assertEqual(
            self.post('/api/quit', json={'confirm': True}, headers={'X-Transcriber': ''}).status_code,
            403,
        )
        self.assertEqual(self.post('/api/quit', json={}).status_code, 400)
        self.stop.assert_not_called()
        self.assertTrue(self.post('/api/quit', json={'confirm': True}).json()['ok'])
        self.stop.assert_called_once()

    def test_whitelisted_assets_and_no_generic_file_server(self):
        for path in (
            '/workspace/workspace.css',
            '/workspace/editor.js',
            '/workspace/pcm.js',
            '/workspace/workspace.html',
        ):
            response = self.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(response.headers['x-frame-options'], 'DENY')
        for path in (
            '/workspace/sign_in.py',
            '/workspace/token',
            '/api/download/invalid',
            '/gradio_api/file=README.md',
            '/file=runtime/huggingface/token',
        ):
            self.assertEqual(self.get(path).status_code, 404)
        self.assertEqual(self.get('/api/ping').json()['app'], 'qwen-transcriber-2')
        self.assertEqual(len(self.get('/api/config').json()['languages']), 30)

    def test_invalid_uploads_do_not_publish_resources(self):
        def send(name, data, mode='media'):
            return self.post('/api/upload', params={'name': name, 'mode': mode}, content=data)

        self.assertEqual(send('x.wav', b'').json()['code'], 'empty_audio')
        self.assertEqual(send('x.exe', b'bad').json()['code'], 'unsupported_file')
        self.assertEqual(send('x.qwenproj', b'invalid', 'import').json()['code'], 'bad_bundle')
        self.assertEqual(list(self.ws.uploads.iterdir()), [])

    def test_edit_export_range_and_stale_tab(self):
        fixture.Projects.setUp(self)
        s = self.ws.store
        pid = s.create(self.source, fixture.OPTIONS)['id']
        s.set_audio(pid, self.source, 5)
        s.finish_transcription(pid, self.result)
        response = self.get('/api/audio/' + pid, headers={'Range': 'bytes=0-31'})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, self.source_bytes[:32])
        self.assertGreater(len(self.get('/api/peaks/' + pid).json()), 10)
        path = '/api/project/' + pid
        doc = self.get(path).json()
        self.assertNotIn('source', doc)
        self.assertNotIn('context', self.get('/api/projects').json()[0]['options'])
        again = self.post(path, json={'action': 'reuse', 'revision': 1}).json()
        self.assertEqual(again['options']['context'], fixture.OPTIONS['context'])
        self.assertEqual(self.get('/api/listen/' + again['id']).content, self.source_bytes)
        with patch.object(__import__('workspace'), 'preflight', side_effect=lambda o: o):
            second = self.ws.enqueue([{'id': again['id'], 'options': again['options']}])[0]
        self.assertNotEqual(second, pid)
        self.ws.queue_action('remove', second)
        self.assertEqual(s.load(pid)['revision'], 1)
        doc['segments'][0]['text'] = 'New text'
        payload = dict(action='save', revision=1, names=doc['speaker_names'], segments=doc['segments'])
        response = self.post(path, json=payload)
        self.assertEqual(response.json()['revision'], 2)
        self.assertEqual(self.post(path, json=payload).status_code, 409)
        # A failed realignment request must leave the saved revision editable.
        with patch.object(__import__('workspace'), 'complete', return_value=False):
            retry = self.post(path, json={**payload, 'action': 'realign', 'revision': 2})
            self.assertEqual(retry.json()['code'], 'aligner_missing')
        self.assertEqual(self.get(path).json()['revision'], 2)
        out = self.post(path, json=dict(action='export', revision=2, formats=['json'])).json()
        result = self.get(out['url']).json()
        self.assertIsNone(result['words'])
        self.assertNotIn('context', result['options'])
        self.assertEqual(self.post(path, json=dict(action='delete', revision=2)).status_code, 409)
        self.assertEqual(
            self.post(path, json=dict(action='delete', revision=1, confirm=True)).status_code, 409
        )
        self.assertEqual(
            self.post(path, json=dict(action='delete', revision=2, confirm=True)).status_code, 200
        )
        self.assertTrue(self.source.exists())
