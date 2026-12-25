"""Model-free coverage for the v2 project, export, recording and recovery contracts."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch
import uuid
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import test_project_store as fixture
from editing import editor_document, restore, save_revision
from exports import export
from portable import unpack, relink
from project_store import ConflictError, ValidationError, atomic_json
import transcribe


class ProjectTests(unittest.TestCase):
    def setUp(self):
        options = dict(fixture.OPTIONS, context='HINT-secret', glossary='GLOSS-secret')
        with patch.object(fixture, 'OPTIONS', options):
            fixture.Projects.setUp(self)
        self.directory = self.store.project_dir(self.pid)
        self.result.update(
            raw_text='我们明天不能出席。', normalized_text='我們明天不能出席。', source=str(self.source)
        )
        self.result['segments'][0]['text'] = '我們明天不能出席。'
        self.result['segments'][1]['text'] = 'Ready.'
        self.result['text'] = '我們明天不能出席。\nReady.'
        self.store.finish_transcription(self.pid, self.result)
        self.initial = self.doc()
        self.names = self.initial['speaker_names']
        self.rows = self.initial['segments']

    def doc(self, pid=None):
        return editor_document(self.store, pid or self.pid)

    def save(self, revision=1):
        return save_revision(self.store, self.pid, revision, self.rows, self.names)

    def output(self, *formats, **opts):
        return export(
            self.store, self.pid, self.doc()['revision'], list(formats), self.base / 'exports', **opts
        )

    def test_edit_lifecycle_revision_conflicts_and_immutable_original(self):
        original = self.directory / 'original' / 'transcript.json'
        before = original.read_bytes()
        self.names['Speaker 1'] = '陳先生'
        self.save()
        self.assertEqual(self.doc()['words'][0]['speaker_name'], '陳先生')
        self.rows[0].update(text='甲', start=0.1)
        with self.assertRaises(ConflictError):
            self.save()
        self.save(2)
        d = self.doc()
        self.assertIsNone(d['words'])
        self.assertEqual(d['needs_realign'], [self.rows[0]['id']])
        self.assertEqual(d['history'], [2, 1])
        restore(self.store, self.pid, 3, 1)
        self.assertEqual(self.doc()['words'][0]['speaker_name'], 'Speaker 1')
        self.assertEqual(self.doc()['revision'], 4)
        self.assertEqual(self.doc()['raw_text'], '我们明天不能出席。')
        self.assertEqual(self.doc()['normalized_text'], '我們明天不能出席。')
        self.assertEqual(original.read_bytes(), before)
        with self.assertRaises(ConflictError):
            self.store.delete(self.pid, expected_revision=3)
        with self.assertRaises(ConflictError):
            self.store.rename(self.pid, 'new', expected_revision=1)

    def test_split_merge_and_repeated_parent_spans(self):
        parents = [r['id'] for r in self.rows]
        for r in self.rows:
            r.update(id='s_' + uuid.uuid4().hex, parents=parents)
        self.save()
        changed = [r['id'] for r in self.rows]
        self.assertEqual(self.doc()['needs_realign'], changed)
        self.rows = [dict(self.rows[0], parents=changed, id='s_' + uuid.uuid4().hex, text='合併', end=4.5)]
        self.save(2)
        self.assertEqual(self.doc()['needs_realign'], [self.rows[0]['id']])
        self.assertEqual(self.doc()['text'], '合併')
        self.assertIsNone(self.doc()['words'])

    def test_speakers_added_reassigned_and_merged_without_stale_words(self):
        key = 'spk_' + uuid.uuid4().hex
        self.names = {key: '同一人'}
        for row in self.rows:
            row['speaker'] = key
        self.save()
        self.assertTrue(all(w['speaker_name'] == '同一人' for w in self.doc()['words']))
        self.assertEqual(self.doc()['needs_realign'], [])
        self.assertEqual(self.doc()['speaker_names'], {key: '同一人'})
        with self.assertRaises(ValidationError):
            save_revision(self.store, self.pid, 2, self.rows, {})

    def test_neither_deletion_nor_client_alignment_injection(self):
        with self.assertRaises(ValidationError):
            save_revision(self.store, self.pid, 1, self.rows[1:], self.names)
        with self.assertRaises(ValidationError):
            save_revision(self.store, self.pid, 1, [], self.names)
        self.rows[0].update(words=[{'text': 'injected'}], timing='approximate', language='Arabic')
        self.save()
        self.assertEqual(self.initial['words'], self.doc()['words'])
        self.assertNotIn('words', self.doc()['segments'][0])
        self.assertEqual(self.doc()['segments'][0]['language'], 'English')

    def test_migration_backs_up_before_first_write_and_refuses_future_schema(self):
        path = self.directory / 'project.json'
        old = self.store.load(self.pid)
        old['schema'] = 1
        atomic_json(path, old)
        self.doc()
        backup = self.directory / 'project.v1.json'
        self.assertFalse(backup.exists())
        self.rows[0]['text'] = 'Correction'
        self.save()
        self.assertEqual(json.loads(backup.read_text('utf-8')), old)
        self.assertEqual(self.store.load(self.pid)['schema'], 2)
        old['schema'] = 555
        atomic_json(path, old)
        with self.assertRaises(ValidationError):
            self.doc()

    def test_plain_text_project_and_no_misleading_subtitles(self):
        p = self.store.create(self.source, {})
        pid = p['id']
        self.store.finish_transcription(
            pid, dict(segments=[], words=None, duration_seconds=5, text='原文', languages=['Arabic'])
        )
        saved = save_revision(self.store, pid, 1, [], {}, '經修訂的文字')
        self.assertEqual(saved['result']['text'], '經修訂的文字')
        self.assertEqual(self.doc(pid)['alignment_status'], 'unaligned')
        self.assertIsNone(self.doc(pid)['words'])
        with self.assertRaises(ValidationError):
            export(self.store, pid, 2, ['vtt'], self.base)
        bundle = export(self.store, pid, 2, ['qwenproj'], self.base)
        imported = unpack(self.store, bundle)
        self.assertEqual(self.doc(imported['id'])['raw_text'], '原文')
        self.assertEqual(self.doc(imported['id'])['text'], '經修訂的文字')

    def test_approximate_timings_survive_merge_and_portability(self):
        pid = self.store.create(self.source, {})['id']
        data = copy.deepcopy(self.result)
        data['words'] = data['words'][:2]
        self.store.finish_transcription(pid, data)
        d = self.doc(pid)
        self.assertEqual(d['alignment_status'], 'approximate')
        self.assertFalse((self.store.project_dir(pid) / 'subtitles.srt').exists())
        row = dict(
            d['segments'][0],
            id='s_' + uuid.uuid4().hex,
            end=4.5,
            text='Merged',
            parents=[s['id'] for s in d['segments']],
        )
        save_revision(self.store, pid, 1, [row], d['speaker_names'])
        self.assertEqual(self.doc(pid)['segments'][0]['timing'], 'approximate')
        with self.assertRaises(ValidationError):
            export(self.store, pid, 2, ['srt'], self.base)

    def test_office_subtitle_and_json_are_the_saved_revision(self):
        from docx import Document
        from openpyxl import load_workbook

        self.names['Speaker 1'] = '=name'
        self.rows[0]['text'] = '=1+2 & <b>香港</b>'
        self.save()
        path = self.output(
            'txt',
            'speakers',
            'docx',
            'xlsx',
            'srt',
            'vtt',
            'json',
            locale='zh-Hant',
            title='逐字稿',
            filename='A/B',
        )
        second = self.output('txt', 'json', filename='A/B')
        self.assertNotEqual(path, second)
        with ZipFile(path) as z:
            self.assertEqual(len(z.namelist()), 7)

            def read(ext):
                return z.read('A_B' + ext)

            doc = Document(io.BytesIO(read('.docx')))
            self.assertIn(self.rows[0]['text'], [p.text for p in doc.paragraphs])
            self.assertEqual(doc.core_properties.title, '逐字稿')
            book = load_workbook(io.BytesIO(read('.xlsx')))
            self.assertEqual(book.active['E2'].data_type, 's')
            self.assertEqual(book.active['D2'].data_type, 's')
            self.assertEqual(book.active['E2'].value, self.rows[0]['text'])
            self.assertIn('香港', read('.txt').decode('utf-8-sig'))
            self.assertIn(b'=name', read('-speakers.txt'))
            self.assertIn(b'00:00:00,200', read('.srt'))
            self.assertIn(b'&lt;b&gt;', read('.vtt'))
            self.assertIn(b'00:00:00.200', read('.vtt'))
            self.assertNotIn(b'secret', read('.json'))
            d = json.loads(read('.json'))
            self.assertNotIn('source', d)
            self.assertIsNone(d['words'])
            self.assertEqual(d['revision'], 2)
        with self.assertRaises(ConflictError):
            export(self.store, self.pid, 1, ['txt'], self.base)

    @unittest.skipUnless(
        importlib.util.find_spec('pypdf') and (ROOT / 'runtime/fonts/NotoSansHK.ttf').exists(),
        'optional PDF extraction test requires the offline HK font and pypdf',
    )
    def test_pdf_searchable_embedded_hong_kong_text_and_page_breaks(self):
        from pypdf import PdfReader

        self.rows[0]['text'] = '我哋聽日唔可以出席。Testing <test> ABC2 成功！\n' * 120
        self.save()
        doc = PdfReader(str(self.output('pdf', locale='zh-Hant')))
        self.assertGreater(len(doc.pages), 1)
        text = ''.join(p.extract_text() for p in doc.pages)
        self.assertIn('我哋聽日唔可以出席。', text)
        self.assertIn('Testing <test>', text)
        self.assertIn(
            '/FontFile2',
            str(
                doc.pages[0]['/Resources']['/Font']['/F1']
                .get_object()['/DescendantFonts'][0]
                .get_object()['/FontDescriptor']
                .get_object()
            ),
        )

    def test_private_transfer_defaults_opt_in_and_matching_audio(self):
        self.rows[0]['text'] = '改動'
        self.save()
        path = self.output('qwenproj')
        with ZipFile(path) as z:
            self.assertEqual(set(z.namelist()), {'project.json', 'project.sha256'})
            raw = z.read('project.json')
            self.assertNotIn(b'secret', raw)
            self.assertNotIn(str(self.base).encode(), raw)
            self.assertNotIn(b'source_path', raw)
        imported = unpack(self.store, path)
        self.assertNotEqual(imported['id'], self.pid)
        self.assertIsNone(imported['review_path'])
        self.assertEqual(imported['needs_realign'], self.doc()['needs_realign'])
        self.assertEqual(self.doc(imported['id'])['raw_text'], '我们明天不能出席。')
        with patch.object(transcribe, 'decode_recording', shutil.copyfile):
            relink(self.store, imported['id'], 1, self.source)
        self.assertTrue(self.doc(imported['id'])['media'])
        path = self.output('qwenproj', audio=True, hints=True, glossary=True)
        other = unpack(self.store, path)
        self.assertEqual(other['options']['context'], 'HINT-secret')
        self.assertEqual(other['options']['glossary'], 'GLOSS-secret')
        self.assertEqual(Path(other['review_path']).read_bytes(), self.source_bytes)
        self.assertTrue(Path(other['review_path']).is_relative_to(self.store.project_dir(other['id'])))

    def test_speaker_overlap_preserves_exact_spelling_and_round_trips(self):
        pid = self.store.create(self.source, fixture.OPTIONS)['id']
        self.store.set_audio(pid, self.source, 5)
        words = [
            dict(start=0.0, end=1.2, text='yes', speaker='A', language='English'),
            dict(start=1.0, end=2.0, text='ok', speaker='B', language='English'),
        ]
        text = '“Yes!” OK?'
        part = dict(words=words, language='English', offset_seconds=0.0, samples=80000, text=text)
        sections = transcribe.build_sections([part], words, 5, [])
        self.assertEqual([row['text'] for row in sections], ['“Yes!”', 'OK?'])
        self.assertEqual(words[1]['start'], sections[1]['start'])
        self.assertEqual(sections[0]['end'], sections[1]['start'])
        self.store.finish_transcription(
            pid, dict(segments=sections, text=text, languages=['English'], words=words, duration_seconds=5)
        )
        path = export(self.store, pid, 1, ['qwenproj'], self.base)
        imported = unpack(self.store, path)
        self.assertEqual(imported['result']['words'], words)
        self.assertEqual(imported['result']['segments'], sections)

    def test_bad_aligner_tokens_never_replace_recognized_text(self):
        words = [
            dict(start=0.0, end=1.0, text='good', speaker='A', language='English'),
            dict(start=1.0, end=2.0, text='unrelated', speaker='B', language='English'),
        ]
        part = dict(
            words=words, language='English', offset_seconds=0.0, samples=80000, text='Good morning, Mary!'
        )
        sections = transcribe.build_sections([part], words, 5, [])
        self.assertEqual(len(sections), 1)
        self.assertEqual(sections[0]['text'], part['text'])
        self.assertEqual(sections[0]['timing'], 'approximate')
        self.assertFalse(any(w.get('segment_id') for w in words))

    def test_wrong_relink_same_length_is_rejected(self):
        detached = unpack(self.store, self.output('qwenproj'))
        wrong = self.base / 'other.wav'
        wrong.write_bytes(self.source_bytes[:-1] + b'\1')
        with (
            patch.object(transcribe, 'decode_recording', shutil.copyfile),
            self.assertRaises(ValidationError),
        ):
            relink(self.store, detached['id'], 1, wrong)
        self.assertFalse(self.doc(detached['id'])['media'])

    def test_malformed_bundles_never_publish_an_incomplete_project(self):
        with ZipFile(self.output('qwenproj')) as archive:
            pristine = json.loads(archive.read('project.json'))
        bad = self.base / 'invalid.qwenproj'
        for case in (
            'tampered',
            'path',
            'version',
            'bad_word',
            'duration',
            'timing',
            'overlap',
            'foreign',
            'duplicate',
        ):
            body = copy.deepcopy(pristine)
            if case == 'version':
                body['version'] = 777
            if case == 'duration':
                body['result']['duration_seconds'] = float('inf')
            if case == 'bad_word':
                next(iter(body['alignment_by_segment'].values()))[0]['end'] = 3.9
            if case == 'timing':
                body['result']['segments'][0]['start'] = -1
            if case == 'overlap':
                body['result']['segments'][1]['start'] = 0.3
            if case == 'foreign':
                body['result']['segments'][0]['source_path'] = 'external'
            if case == 'duplicate':
                body['result']['segments'][1]['id'] = body['result']['segments'][0]['id']
            raw = json.dumps(body).encode()
            with ZipFile(bad, 'w') as archive:
                archive.writestr('project.json', raw)
                archive.writestr(
                    'project.sha256', '0' * 64 if case == 'tampered' else hashlib.sha256(raw).hexdigest()
                )
                if case == 'path':
                    archive.writestr('../outside', 'no')
            with self.subTest(case=case), self.assertRaises(ValidationError):
                unpack(self.store, bad)
        self.assertEqual(len(self.store.list_projects()), 1)
        self.assertFalse((self.base / 'outside').exists())
