"""Integration contracts tested without loaded weights or external network access."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import test_project_store as fixture
import test_jobs_backend as jobs_fixture
from asr_models import (
    ALIGNABLE,
    ASR_REPOS,
    CATALOG,
    HK,
    LANG_CODES,
    MAC_REPOS,
    MEDIA,
    QWEN,
    SMALL,
    WHISPER,
    canonical_language,
    resolve_model,
)
from cantonese import glossary_entries, suggestions, traditional
from capture import Recorder
from editing import editor_document, save_revision
import engines
from project_store import ConflictError, ValidationError, atomic_json, validate_options
import transcribe
import workspace


class Adapters(unittest.TestCase):
    def test_languages_models_and_exact_hints_in_every_chunk(self):
        hint = ' 陳美玲 & Co.\n  ID-29\n'
        self.assertEqual(len(LANG_CODES), 30)
        self.assertEqual(set(ALIGNABLE), set(transcribe.ALIGNMENT_LANGUAGES))
        self.assertEqual(len(MEDIA), 17)
        self.assertEqual(resolve_model('Cantonese'), HK)
        self.assertEqual(canonical_language('Mandarin Chinese'), 'Chinese')
        self.assertEqual(canonical_language('auto'), None)
        for key in (HK, QWEN, SMALL, WHISPER):
            for repo in [ASR_REPOS[key], MAC_REPOS[key]]:
                self.assertEqual(len(CATALOG[repo]['revision']), 40)
                self.assertGreater(sum(f['bytes'] for f in CATALOG[repo]['files'].values()), 0)
        with (
            tempfile.TemporaryDirectory() as t,
            patch.object(transcribe, 'quiet_background', return_value=False),
        ):
            for name in ['auto', *LANG_CODES]:
                with self.subTest(name=name):
                    self.assertEqual(validate_options({'language': name})['language'], name)
                    if name != 'auto':
                        self.assertEqual(canonical_language(LANG_CODES[name]), name)
                    self.assertEqual(resolve_model(name), HK if name == 'Cantonese' else QWEN)
                    model = jobs_fixture.FakeASR()
                    split = lambda x, *a, **k: [(x[:16000], 0), (x[16000:], 1)]
                    job = {}
                    _, _, words = transcribe.recognize(
                        np.ones(32000), name, t, context=hint, model=model, splitter=split, job=job
                    )
                    self.assertEqual([x['context'] for x in model.calls], [hint] * 2)
                    self.assertTrue(
                        all(x['language'] == (None if name == 'auto' else name) for x in model.calls)
                    )
                    self.assertEqual(bool(words), name in ('auto', *ALIGNABLE))
                    if not words:
                        self.assertEqual(job['warnings'][0]['reason'], 'unsupported_alignment')
                        self.assertTrue(job['parts'][0]['approximate'])

    def test_mlx_uses_supported_prompt_and_array(self):
        m = engines.MlxQwen.__new__(engines.MlxQwen)
        m.model = Mock()
        m.model.generate.return_value = types.SimpleNamespace(
            text='香港', language='yue', generation_tokens=4
        )
        buf = np.ones(64000)
        actual = engines.infer(m, buf, None, '  exact\n陳先生 ')
        args = m.model.generate.call_args.kwargs
        self.assertEqual(args['system_prompt'], '  exact\n陳先生 ')
        self.assertNotIn('context', args)
        self.assertIs(args['audio'], buf)
        self.assertEqual(actual.language, 'Cantonese')
        self.assertFalse(actual.truncated)

    def test_mlx_pipeline_uses_hk_hints_and_recording_wide_offsets(self):
        # Exercise the actual dispatch and adapters. Only the MLX runtime and
        # model weights are replaced, so this test also runs on Windows.
        qwen = Mock()
        qwen.generate.return_value = types.SimpleNamespace(
            text='香港', language='Cantonese', generation_tokens=2
        )
        aligner = Mock()
        aligner.generate.return_value = types.SimpleNamespace(
            items=[
                types.SimpleNamespace(text='香', start_time=0.1, end_time=0.3),
                types.SimpleNamespace(text='港', start_time=0.3, end_time=0.5),
            ]
        )
        loader = Mock(side_effect=[qwen, aligner])
        module = types.SimpleNamespace(load_model=loader)
        hints = '  港鐵\nHKEX  '
        align_repo = 'mlx-community/Qwen3-ForcedAligner-0.6B-8bit'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            model_path = path / 'models' / MAC_REPOS[HK].split('/')[-1]
            with (
                patch.dict(sys.modules, {'mlx_audio.stt.utils': module}),
                patch.object(transcribe, 'APPLE', True),
                patch.object(transcribe, 'ASR_REPOS', MAC_REPOS),
                patch.object(engines, 'APPLE', True),
                patch.object(engines, 'ALIGNER_REPO', align_repo),
                patch.object(engines, 'ROOT', path),
                patch.object(transcribe, 'require_recognizer', return_value=model_path) as choose,
                patch.object(transcribe, 'free_gpu'),
            ):
                samples = np.ones(33 * 16000, dtype=np.float32)
                result, languages, words = transcribe.recognize(samples, 'Cantonese', path, context=hints)
                choose.assert_called_once_with(transcribe.ROOT, HK)
                self.assertEqual(
                    [x.args[0] for x in loader.call_args_list],
                    [str(model_path), str(path / 'models' / align_repo.split('/')[-1])],
                )
                self.assertEqual(result, '香港\n香港')
                self.assertEqual(languages, ['Cantonese', 'Cantonese'])
                self.assertEqual(
                    [x.kwargs['system_prompt'] for x in qwen.generate.call_args_list], [hints, hints]
                )
                self.assertEqual(
                    [x.kwargs['text'] for x in aligner.generate.call_args_list], ['香港', '香港']
                )
                self.assertEqual(len(words), 4)
                self.assertGreater(words[2]['start'], 28)
                self.assertLessEqual(words[-1]['end'], 33)

    def test_mlx_whisper_prompt_and_language(self):
        w = engines.MlxWhisper.__new__(engines.MlxWhisper)
        w.path = '/models/whisper'
        w.library = Mock()
        w.library.transcribe.return_value = {'text': '香港', 'language': 'yue'}
        tokenizer = Mock()
        tokenizer.encode.return_value = [1]
        mod = types.SimpleNamespace(get_tokenizer=Mock(return_value=tokenizer))
        with patch.dict(sys.modules, {'mlx_whisper.tokenizer': mod}):
            self.assertEqual(engines.infer(w, np.ones(10), 'Cantonese', '  香港 ').text, '香港')
            args = w.library.transcribe.call_args.kwargs
            self.assertEqual(
                (args['language'], args['initial_prompt'], args['task']), ('yue', '  香港 ', 'transcribe')
            )
            tokenizer.encode.return_value = [0] * 193
            with self.assertRaises(ValueError):
                engines.infer(w, np.ones(10), 'English', 'long')

    def test_windows_whisper_auto_and_budget(self):
        w = engines.WindowsWhisper.__new__(engines.WindowsWhisper)
        w.model, w.processor = Mock(), Mock()
        w.model.config.max_target_positions = 448
        w.model.generate.return_value = np.zeros((1, 10))
        w.model.generation_config.lang_to_id = {'<|en|>': 42}
        w.model.detect_language.return_value = [42]
        w.processor.batch_decode.return_value = ['Hello']

        class Prompt(list):
            def to(self, device):
                return self

        w.processor.get_prompt_ids.return_value = Prompt([2, 4, 8])
        torch = types.SimpleNamespace(inference_mode=contextlib.nullcontext)
        with patch.dict(sys.modules, {'torch': torch}):
            actual = engines.infer(w, np.ones(10), None, '  FKP\n')
            self.assertEqual((actual.language, actual.text), ('English', 'Hello'))
            w.processor.get_prompt_ids.assert_called_once_with('  FKP\n', return_tensors='pt')
            self.assertEqual(w.model.generate.call_args.kwargs['max_new_tokens'], 439)
            engines.infer(w, np.ones(10), 'Cantonese', '')
            self.assertEqual(w.model.generate.call_args.kwargs['language'], 'yue')
            with self.assertRaises(ValueError):
                engines.check_context(WHISPER, 'a' * 221)

    def test_quiet_boundary_chunks_and_retry_on_truncation(self):
        values = np.arange(60 * 16000 + 94)
        parts = engines.split(values, 16000, 25, 2)
        np.testing.assert_array_equal(np.concatenate([c for c, _ in parts]), values)
        self.assertTrue(all(len(c) <= 25 * 16000 and c[0] == round(t * 16000) for c, t in parts))
        model = Mock(processor=None)
        model.transcribe.side_effect = [
            engines.output('cut', 'English', True),
            engines.output('full', 'English'),
            engines.output('tail', 'English'),
        ]
        actual = engines.infer(model, values, 'English', 'Exact')
        self.assertEqual(actual.text, 'full tail')
        self.assertTrue(all(c.kwargs['context'] == 'Exact' for c in model.transcribe.call_args_list))
        model.transcribe.side_effect = None
        model.transcribe.return_value = engines.output('cut', 'English', True)
        with self.assertRaisesRegex(RuntimeError, 'generation limit'):
            engines.infer(model, values, None, '')

    def test_resume_reuses_only_compatible_previously_completed_parts(self):
        model = jobs_fixture.FakeASR()
        old = model.transcribe

        def fail_second(**kwargs):
            if model.calls:
                raise KeyboardInterrupt
            return old(**kwargs)

        model.transcribe = fail_second
        split = lambda x, *a, **k: [(x[:16000], 0), (x[16000:], 1)]
        with tempfile.TemporaryDirectory() as t:
            args = (np.ones(32000), 'English', t)
            with self.assertRaises(KeyboardInterrupt):
                transcribe.recognize(*args, model=model, splitter=split, job={'signature': 'v1'})
            self.assertEqual(json.loads((Path(t) / 'progress.json').read_text('utf-8'))['completed_parts'], 1)
            retry = jobs_fixture.FakeASR()
            text, _, words = transcribe.recognize(*args, model=retry, splitter=split, job={'signature': 'v1'})
            self.assertEqual(len(retry.calls), 1)
            self.assertEqual(len(words), 2)
            self.assertGreater(words[-1]['start'], 1)
            fresh = jobs_fixture.FakeASR()
            transcribe.recognize(*args, model=fresh, splitter=split, job={'signature': 'v2'})
            self.assertEqual(len(fresh.calls), 2)

    def test_script_is_not_a_rewrite_and_rules_are_opt_in(self):
        value = '我们明天不能出席。  ABC\n'
        self.assertEqual(traditional(value, 'Chinese'), value)
        text = traditional(value, 'Cantonese')
        self.assertEqual(text, '我們明天不能出席。  ABC\n')
        self.assertEqual(suggestions(text, 'Chinese'), [])
        rows = suggestions(text, 'Cantonese', 'ABC => XYZ')
        self.assertTrue({'我哋', '聽日', '唔可以', 'XYZ'} <= {s['after'] for s in rows})
        for row in rows:
            self.assertTrue(text.startswith(row['before'], row['index']))
        self.assertEqual(glossary_entries('ABC => XYZ\n香港'), [('ABC', 'XYZ'), ('香港', '香港')])
        with self.assertRaises(ValueError):
            glossary_entries('X\n' * 501)

    def test_jyutping_tone_and_review_only_candidates(self):
        text = '去九龍彎，了解港交鎖。經你講。'
        results = suggestions(text, 'Cantonese', '九龍灣\n港交所\n經理')
        rows = {r['after']: r for r in results}
        self.assertEqual(rows['九龍灣']['before'], '九龍彎')
        self.assertEqual(rows['九龍灣']['jyutping'], 'gau2 lung4 waan1')
        self.assertEqual(rows['港交所']['reason'], 'homophone')
        self.assertEqual(rows['經理']['reason'], 'pronunciation')
        self.assertEqual(rows['經理']['jyutping'], 'ging1 nei5')
        self.assertEqual(rows['經理']['preferred_jyutping'], 'ging1 lei5')
        self.assertEqual(suggestions(text, 'Chinese', '九龍灣\n港交所\n經理'), [])
        self.assertTrue(all(text.startswith(r['before'], r['index']) for r in results))


class Recovery(unittest.TestCase):
    def setUp(self):
        fixture.Projects.setUp(self)
        self.task = Mock()
        self.rec = Recorder(self.base, self.task)
        with wave.open(str(self.source)) as wav:
            self.packet = wav.readframes(16000)

    def test_sequence_replay_gap_and_interrupted_capture(self):
        rid = self.rec.begin(fixture.OPTIONS, 16000)
        self.assertEqual(self.rec.append(rid, 0, self.packet), 1)
        self.assertEqual(self.rec.append(rid, 0, self.packet), 1)
        with self.assertRaises(ValidationError):
            self.rec.append(rid, 2, self.packet)
        self.assertTrue(self.rec.state()['gaps'])
        self.assertEqual(self.rec.state()['duration'], 1)
        self.rec.last -= 26
        self.rec.poll()
        self.assertIsNone(self.rec.current)
        again = Recorder(self.base, self.task)
        self.assertEqual(again.recoverable()[0]['seconds'], 1)
        pid = again.finish(rid, self.store)
        project = self.store.load(pid)
        self.assertTrue(project['capture_interrupted'])
        with wave.open(project['source_path']) as wav:
            self.assertEqual(wav.getnframes(), 16000)
        self.assertEqual(again.recoverable(), [])

    def test_draft_delay_does_not_block_recording(self):
        rid = self.rec.begin(fixture.OPTIONS, 16000)
        self.task.snapshot.return_value = {'state': 'ready'}
        self.task.folder = self.base
        self.rec.append(rid, 0, self.packet)
        self.rec.poll()
        self.assertTrue((self.base / 'request.json').is_file())
        for i in range(1, 5):
            self.rec.append(rid, i, self.packet)
            self.rec.poll()
        self.assertEqual(self.rec.state()['delay'], 5)
        atomic_json(self.base / 'reply.json', {'text': 'draft', 'end': 16000})
        self.rec.poll()
        self.assertEqual(self.rec.state()['draft'], 'draft\n')
        self.assertEqual(self.rec.state()['delay'], 4)
        self.rec.finish(rid, self.store, discard=True)
        self.assertEqual(self.rec.recoverable(), [])

    def test_queue_reopens_paused_removes_only_waiting_jobs(self):
        base = self.base / 'ui'
        ws = workspace.Workspace(base)
        ids = [ws.store.create(self.source, fixture.OPTIONS)['id'] for _ in range(2)]
        ws._enqueue(ids)
        ws.queue_action('up', ids[1])
        ws.shutdown()
        again = workspace.Workspace(base)
        self.addCleanup(again.shutdown)
        self.assertEqual(again.queue, ids[::-1])
        self.assertTrue(again.paused)
        again.tick()
        self.assertIsNone(again.running)
        again.queue_action('remove', ids[0])
        self.assertEqual(again.store.load(ids[0])['status'], 'cancelled')
        with self.assertRaises(ConflictError):
            again.queue_action('remove', ids[0])
        with (
            patch.object(workspace, 'preflight'),
            patch.object(again.jobs, 'resume', return_value=ids[1]) as resume,
        ):
            again.queue_action('continue')
            again.tick()
            resume.assert_called_once_with(ids[1])
            self.assertEqual(again.queue, [])

    def test_partial_realignment_survives_failure_then_commits_atomically(self):
        self.store.finish_transcription(self.pid, self.result)
        d = editor_document(self.store, self.pid)
        for row in d['segments']:
            row['text'] += ' corrected'
        save_revision(self.store, self.pid, 1, d['segments'], d['speaker_names'])
        first, retry = jobs_fixture.FakeAligner(), jobs_fixture.FakeAligner()

        def fail(**kw):
            if first.calls:
                raise RuntimeError('interrupted')
            return jobs_fixture.FakeAligner.align(first, **kw)

        first.align = fail
        torch = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True))
        with (
            patch.dict(sys.modules, {'torch': torch}),
            patch.object(transcribe, 'free_gpu'),
            patch.object(transcribe, 'gpu_session', lambda *a: contextlib.nullcontext()),
            patch.object(transcribe, 'load_forced_aligner', side_effect=[first, retry]),
        ):
            with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                transcribe.realign_project(self.store, self.pid, 2)
            interim = editor_document(self.store, self.pid)
            self.assertEqual(interim['revision'], 2)
            self.assertEqual(len(interim['needs_realign']), 2)
            self.assertIsNone(interim['words'])
            transcribe.realign_project(self.store, self.pid, 2)
        self.assertEqual(len(retry.calls), 1)
        self.assertEqual(editor_document(self.store, self.pid)['alignment_status'], 'current')
        self.assertFalse((self.store.project_dir(self.pid) / 'realign-progress.json').exists())
