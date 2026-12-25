"""Model-free callback regressions for the bilingual editing workspace."""
import asyncio
import copy
import inspect
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ui
from project_store import PresetStore, ProjectStore
from asr_models import ASR_NAMES, ASR_REPOS, AUTO, HK, QWEN, resolve_model
from ui_i18n import STRINGS, language_choices, model_choices


class DummyManager:
    def __init__(self, store):
        self.store = store
        self.active_id = None
        self.started = []
        self.realigned = []
        self.states = {}

    def active_project_id(self):
        return self.active_id

    def start_transcription(self, source, options):
        self.started.append((source, copy.deepcopy(options)))
        project = self.store.create(source, options)
        self.active_id = project['id']
        self.store.update_status(project['id'], 'queued')
        self.states[project['id']] = {'state': 'running', 'stage': 'preparing'}
        return project['id']

    def start_realignment(self, project_id, revision):
        self.realigned.append((project_id, revision))
        self.active_id = project_id
        self.states[project_id] = {'state': 'running', 'stage': 'aligning'}
        return project_id

    def snapshot(self, project_id):
        return dict(self.states.get(project_id, {'state': self.store.load(project_id)['status'],
                                                 'stage': self.store.load(project_id)['status']}), log_tail='')

    def stop(self, project_id):
        self.active_id = None
        self.states[project_id] = {'state': 'cancelled', 'stage': 'cancelled'}
        self.store.update_status(project_id, 'cancelled')

    def shutdown(self):
        pass


def callback(app, name):
    """Find exposed callbacks, or the same callback registered with Gradio."""
    exposed = getattr(app, '_qm_callbacks', {})
    if name in exposed:
        return exposed[name]
    candidates = [block.fn for block in app.fns.values() if block.fn is not None]
    for function in candidates:
        if getattr(function, '__name__', '') == name:
            return function
        if inspect.isfunction(function):
            for value in inspect.getclosurevars(function).nonlocals.values():
                if callable(value) and getattr(value, '__name__', '') == name:
                    return value
    raise AssertionError('Callback not registered: ' + name)


def component(app, *, label=None, elem_id=None):
    for item in app.blocks.values():
        if label is not None and getattr(item, 'label', None) == label:
            return item
        if elem_id is not None and getattr(item, 'elem_id', None) == elem_id:
            return item
    raise AssertionError(f'Component not found: {label or elem_id}')


def errors(outputs):
    return [value for value in outputs.values()
            if isinstance(value, str) and 'role="alert"' in value]


class OptionTests(unittest.TestCase):
    def test_bilingual_model_choices_follow_spoken_language_only(self):
        for locale in ['en', 'zh-Hant']:
            for _, lang in language_choices(locale):
                choices = model_choices(lang, locale)
                expected = HK if lang == 'Cantonese' else QWEN
                self.assertEqual(resolve_model(lang), expected)
                self.assertEqual(choices[0][1], AUTO)
                self.assertIn(ASR_NAMES[expected], choices[0][0])
                self.assertEqual([key for _,key in choices], [AUTO,QWEN,HK] if expected == HK else [AUTO,QWEN])
                self.assertEqual(resolve_model(lang, QWEN), QWEN)
        with self.assertRaises(ui.FormError):
            ui.make_options('English', 'test', False, 'auto', None, HK)
        for pair in STRINGS.values():
            for label in pair:
                self.assertNotRegex(label.lower(), 'meeting|會議|会议')

    def test_legacy_projects_never_attribute_old_transcripts_to_hk(self):
        old = {'options': {'language':'Cantonese'}, 'result':{'text':'你好'}}
        self.assertEqual(ui.project_model_name(old), ASR_NAMES[QWEN])
        old['result']['models'] = [ASR_REPOS[QWEN]]
        old['options']['model'] = AUTO
        self.assertEqual(ui.project_model_name(old), ASR_NAMES[QWEN])
        old['result']['models'] = [ASR_REPOS[HK]]
        self.assertEqual(ui.project_model_name(old), ASR_NAMES[HK])

    def test_translated_choices_keep_canonical_values_and_common_order(self):
        english, chinese = language_choices('en'), language_choices('zh-Hant')
        self.assertEqual([value for _, value in english], [value for _, value in chinese])
        self.assertEqual([value for _, value in chinese[:4]], ['auto', 'Cantonese', 'Chinese', 'English'])
        self.assertEqual(dict((value, label) for label, value in chinese)['Chinese'], '普通話')
        self.assertEqual(len(english), 12)

    def test_options_preserve_exact_hints_and_independent_speaker_setting(self):
        hints = '  Names: Chan Wai Ming\n術語：HVAC；A 座。  '
        for language in ['auto', 'Cantonese', 'Chinese', 'English']:
            options = ui.make_options(language, hints, True, 'fixed', 3)
            self.assertEqual(options['language'], language)
            self.assertEqual(options['context'], hints)
            self.assertEqual(options['speakers'], 3)
        self.assertIsNone(ui.make_options('auto', hints, False, 'fixed', 3)['speakers'])
        self.assertIsNone(ui.make_options('auto', hints, True, 'auto', 3)['speakers'])

    def test_time_fields_reject_invalid_values_without_inventing_a_time(self):
        self.assertEqual(ui.parse_time('01:02:03.456'), 3723.456)
        self.assertEqual(ui.parse_time('2.75'), 2.75)
        for value in ['nan', 'inf', '-1', '00:60:00', '00:00:60', 'invalid']:
            with self.subTest(value=value), self.assertRaises(ui.FormError):
                ui.parse_time(value)


class CallbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / '錄音 sample.wav'
        with wave.open(str(self.source), 'wb') as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(b'\0\0' * 16000 * 4)
        self.store = ProjectStore(self.base / 'projects')
        self.presets = PresetStore(self.base / 'presets.json')
        self.manager = DummyManager(self.store)
        self.project = self.fixture_project()
        async def build():
            return ui.build_app(self.store, self.manager, self.presets)
        self.app = asyncio.run(build())
        self.session = ui.initial_session()
        opened = callback(self.app, 'open')(self.session, '', '', '', '', self.project['id'], False)
        self.assertFalse(errors(opened), opened)

    def fixture_project(self):
        project = self.store.create(self.source, {'language': 'English', 'context': 'Names: Qwen\n陳先生',
                                                'separate_speakers': True, 'speakers': 2})
        self.store.set_audio(project['id'], self.source, 4)
        return self.store.finish_transcription(project['id'], {
            'text': 'First sentence. Second sentence.', 'duration_seconds': 4, 'languages': ['English'],
            'segments': [dict(id='s1', start=.2, end=1.4, speaker='Speaker 1', text='First sentence', language='English'),
                         dict(id='s2', start=1.8, end=3.6, speaker='Speaker 2', text='Second sentence', language='English')],
            'words': [dict(segment_id='s1', start=.2, end=1.4, speaker='Speaker 1', text='First sentence'),
                      dict(segment_id='s2', start=1.8, end=3.6, speaker='Speaker 2', text='Second sentence')],
        })

    def fixture_paginated_project(self):
        project = self.store.create(self.source, {'language': 'English', 'context': '',
                                                'separate_speakers': True, 'speakers': 2})
        self.store.set_audio(project['id'], self.source, 200)
        sections = [dict(id=f'page-{index + 1:03d}', start=index * 1.9, end=index * 1.9 + 1,
                         speaker=f'Speaker {index % 2 + 1}', text=f'Section {index + 1}', language='English')
                    for index in range(101)]
        return self.store.finish_transcription(project['id'], {
            'text': ' '.join(section['text'] for section in sections),
            'duration_seconds': 200, 'languages': ['English'], 'segments': sections,
            'words': [dict(segment_id=section['id'], start=section['start'], end=section['end'],
                           speaker=section['speaker'], text=section['text']) for section in sections],
        })

    def open_paginated_project(self):
        project = self.fixture_paginated_project()
        outputs = callback(self.app, 'open')(self.session, *self.row_fields(), project['id'], False)
        self.assertFalse(errors(outputs), outputs)
        return project, outputs

    def aliases(self):
        return [[key, value] for key, value in self.session['speaker_names'].items()]

    def row_fields(self):
        row = next(row for row in self.session['segments'] if row['id'] == self.session['selected_id'])
        return [ui.time_text(row['start']), ui.time_text(row['end']), row['speaker'], row['text']]

    def test_refresh_reads_current_projects_and_presets_and_identifies_comparisons(self):
        init = callback(self.app, 'initialize')
        projects = component(self.app, label='Saved project')
        presets = component(self.app, label='Preset')
        preset = self.presets.save('廣東話', {'language':'Cantonese', 'model':AUTO})
        sample = self.store.create(self.source, {'language':'Cantonese', 'model':AUTO})
        third = self.store.create(self.source, {'language':'Cantonese', 'model':QWEN})
        outputs = init(ui.initial_session())
        self.assertEqual(outputs[presets]['choices'], [('廣東話', preset['id'])])
        options = {value: name for name, value in outputs[projects]['choices']}
        self.assertIn(ASR_NAMES[HK], options[sample['id']])
        self.assertIn(ASR_NAMES[QWEN], options[third['id']])
        self.assertIn(ASR_NAMES[QWEN], options[self.project['id']])
        self.assertEqual(len(set(options.values())), 3)
        self.store.rename(self.project['id'], 'Renamed')
        self.presets.rename(preset['id'], 'Updated')
        refreshed = init(ui.initial_session())
        self.assertIn(('Renamed', self.project['id']), refreshed[projects]['choices'])
        self.assertEqual(refreshed[presets]['choices'], [('Updated', preset['id'])])
        self.assertEqual(self.store.load(sample['id'])['name'], self.source.stem)

    def test_default_and_manual_selection_in_ui_and_worker(self):
        lang = component(self.app, elem_id='qm-language')
        model = component(self.app, elem_id='qm-model')
        self.assertEqual((lang.value,model.value), ('Cantonese',AUTO))
        self.assertEqual(self.app.title, 'Local Transcriber')
        self.assertIn(ASR_NAMES[HK],model.choices[0][0])
        update = callback(self.app,'language_changed')
        self.assertEqual(update('English',HK,'en')['value'], AUTO)
        self.assertEqual(update('Cantonese',QWEN,'zh-Hant')['value'], QWEN)
        self.assertIn(ASR_NAMES[QWEN],update('auto',AUTO,'en')['choices'][0][0])
        for key, expected in [(AUTO,HK),(QWEN,QWEN),(HK,HK)]:
            s = ui.initial_session()
            out = callback(self.app,'start')(s,str(self.source),lang.value,'港鐵',False,'auto',2,key)
            self.assertFalse(errors(out),out)
            self.assertEqual(self.manager.started[-1][1]['model'],key)
            self.assertIn(ASR_NAMES[expected],out[component(self.app,elem_id='qm-project-model')])
            self.assertFalse(callback(self.app,'poll')(s)[model]['interactive'])
            self.manager.stop(s['project_id'])
            self.assertTrue(callback(self.app,'poll')(s)[model]['interactive'])

    def test_missing_model_alert_is_translated_and_clearable_without_resetting_fields(self):
        state = ui.initial_session()
        with patch.object(self.manager, 'start_transcription', side_effect=ui.MissingCantoneseModel()):
            out = callback(self.app,'start')(state,str(self.source),'Cantonese','港鐵',False,'auto',2,AUTO)
        self.assertIn('Cantonese-HK is missing',errors(out)[0])
        self.assertNotIn(component(self.app,elem_id='qm-context'),out)
        localized = callback(self.app,'translate')(state,'zh-Hant')
        self.assertIn('缺少 Cantonese-HK',errors(localized)[0])
        _, cleared = callback(self.app,'clear_model_error')(state)
        self.assertEqual(cleared,'')
        self.assertNotIn('model_error',state)
        self.assertIsNone(state['project_id'])

    def test_legacy_preset_uses_automatic_without_changing_saved_hints(self):
        preset = {'id':'old','name':'舊設定','options':{'language':'Cantonese','context':'  文字\nMTR  '}}
        self.presets.path.write_text(json.dumps([preset]),encoding='utf-8')
        out = callback(self.app,'preset_action')(self.session,'old','',False,'English','',False,'auto',2,QWEN,'load')
        self.assertFalse(errors(out))
        self.assertEqual(out[component(self.app,elem_id='qm-model')]['value'],AUTO)
        self.assertIn(ASR_NAMES[HK],out[component(self.app,elem_id='qm-model')]['choices'][0][0])
        self.assertEqual(out[component(self.app,elem_id='qm-context')]['value'],preset['options']['context'])
        self.assertEqual(self.presets.list_presets(),[preset])

    def test_locale_switch_updates_labels_without_replacing_draft_values(self):
        self.session['row_dirty'] = True
        self.session['dirty'] = True
        before = copy.deepcopy(self.session)
        outputs = callback(self.app, 'translate')(self.session, 'zh-Hant')
        expected = copy.deepcopy(before)
        expected['locale'] = 'zh-Hant'
        self.assertEqual(self.session, expected)
        context = component(self.app, label='Recognition hints (optional)')
        row_text = component(self.app, label='Text')
        language = component(self.app, label='Spoken language')
        model = component(self.app, label='Transcription model')
        self.assertNotIn('value', outputs[model])
        self.assertEqual(outputs[model]['label'], '轉寫模型')
        self.assertNotIn('value', outputs[context])
        self.assertNotIn('value', outputs[row_text])
        self.assertNotIn('value', outputs[language])
        self.assertEqual([value for _, value in outputs[language]['choices']],
                         [value for _, value in language_choices('en')])
        self.assertEqual(outputs[context]['label'], '辨識提示（選填）')

    def test_101_sections_render_as_50_50_and_one_row_pages(self):
        _, outputs = self.open_paginated_project()
        table = component(self.app, elem_id='qm-segments')
        previous = next(item for item in self.app.blocks.values() if getattr(item, 'value', None) == 'Previous')
        next_page = next(item for item in self.app.blocks.values() if getattr(item, 'value', None) == 'Next')
        rendered_ids = []
        for page, expected_count in enumerate([50, 50, 1]):
            with self.subTest(page=page + 1):
                rows = outputs[table]['value']['data']
                self.assertEqual(len(rows), expected_count)
                self.assertEqual(self.session['page'], page)
                self.assertEqual(rows[0][0], f'page-{page * 50 + 1:03d}')
                self.assertEqual(self.session['selected_id'], rows[0][0])
                self.assertEqual(outputs[previous]['interactive'], page > 0)
                self.assertEqual(outputs[next_page]['interactive'], page < 2)
                self.assertIn(f'Page {page + 1} of 3 · 101 segments', outputs.values())
                rendered_ids.extend(row[0] for row in rows)
            if page < 2:
                outputs = callback(self.app, 'page')(self.session, *self.row_fields(), 1)
                self.assertFalse(errors(outputs), outputs)
        self.assertEqual(rendered_ids, [f'page-{index + 1:03d}' for index in range(101)])
        outputs = callback(self.app, 'page')(self.session, *self.row_fields(), -1)
        self.assertFalse(errors(outputs), outputs)
        self.assertEqual(self.session['page'], 1)
        self.assertEqual(len(outputs[table]['value']['data']), 50)

    def test_next_page_keeps_unapplied_row_changes_and_restores_them_on_return(self):
        project, _ = self.open_paginated_project()
        self.session['row_dirty'] = True
        correction = 'Unapplied page-one correction\n尚未儲存的修改。'
        outputs = callback(self.app, 'page')(self.session, '.1', '1.2', 'Speaker 2', correction, 1)
        self.assertFalse(errors(outputs), outputs)
        self.assertEqual(self.session['page'], 1)
        self.assertEqual(self.session['selected_id'], 'page-051')
        first = self.session['segments'][0]
        self.assertEqual((first['start'], first['end'], first['speaker'], first['text']),
                         (.1, 1.2, 'Speaker 2', correction))
        self.assertTrue(self.session['dirty'])
        self.assertFalse(self.session['row_dirty'])
        saved = self.store.load(project['id'])
        self.assertEqual(saved['revision'], 1)
        self.assertEqual(saved['result']['segments'][0]['text'], 'Section 1')
        outputs = callback(self.app, 'page')(self.session, *self.row_fields(), -1)
        self.assertFalse(errors(outputs), outputs)
        self.assertEqual(self.session['selected_id'], 'page-001')
        self.assertEqual(outputs[component(self.app, label='Text')]['value'], correction)
        self.assertEqual(outputs[component(self.app, label='Start time')]['value'], '00:00:00.100')
        self.assertEqual(outputs[component(self.app, label='End time')]['value'], '00:00:01.200')
        self.assertEqual(outputs[component(self.app, label='Speaker')]['value'], 'Speaker 2')
        self.assertTrue(self.session['dirty'])

    def test_translation_updates_embedded_dataframe_headers_and_preserves_current_page(self):
        self.open_paginated_project()
        callback(self.app, 'page')(self.session, *self.row_fields(), 1)
        table = component(self.app, elem_id='qm-segments')
        aliases = next(item for item in self.app.blocks.values()
                       if getattr(item, 'headers', None) == ['Speaker ID', 'Display name'])
        before = copy.deepcopy(self.session)
        for locale, table_headers, alias_headers, page_text in [
            ('zh-Hant', ['段落', '開始時間', '結束時間', '講者', '文字'], ['講者代號', '顯示名稱'],
             '第 2 頁，共 3 頁 · 101 個段落'),
            ('en', ['Segment', 'Start time', 'End time', 'Speaker', 'Text'], ['Speaker ID', 'Display name'],
             'Page 2 of 3 · 101 segments'),
        ]:
            with self.subTest(locale=locale):
                outputs = callback(self.app, 'translate')(self.session, locale)
                self.assertEqual(outputs[table]['headers'], table_headers)
                self.assertEqual(outputs[table]['value']['headers'], table_headers)
                self.assertEqual(outputs[aliases]['value']['headers'], alias_headers)
                self.assertEqual(len(outputs[table]['value']['data']), 50)
                self.assertEqual(outputs[table]['value']['data'][0][0], 'page-051')
                self.assertIn(page_text, outputs.values())
                expected = copy.deepcopy(before)
                expected['locale'] = locale
                self.assertEqual(self.session, expected)

    def test_start_callback_passes_actual_options_to_worker_manager(self):
        fresh = ui.initial_session()
        hints = '  Project background\n講者：陳先生。  '
        outputs = callback(self.app, 'start_clicked')(fresh, str(self.source), 'Chinese', hints, True, 'fixed', 4)
        self.assertFalse(errors(outputs), outputs)
        _, options = self.manager.started[-1]
        self.assertEqual(options, {'language': 'Chinese', 'context': hints, 'separate_speakers': True, 'speakers': 4,
                                   'model': 'auto'})
        self.assertEqual(self.store.load(fresh['project_id'])['options']['context'], hints)

    def test_save_flushes_unapplied_visible_row_text_and_timing(self):
        self.session['row_dirty'] = True
        correction = '修正後的文字。\nHVAC project.'
        original_path = self.store.project_dir(self.project['id']) / 'original/transcript.json'
        original_bytes = original_path.read_bytes()
        outputs = callback(self.app, 'save')(self.session, '00:00:00.300', '00:00:01.500',
                                            'Speaker 1', correction, self.aliases())
        self.assertFalse(errors(outputs), outputs)
        saved = self.store.load(self.project['id'])
        self.assertEqual(saved['revision'], 2)
        self.assertEqual(saved['result']['segments'][0]['text'], correction)
        self.assertEqual(saved['result']['segments'][0]['start'], .3)
        self.assertEqual(saved['needs_realign'], ['s1'])
        self.assertIsNone(saved['result']['words'])
        self.assertFalse(self.session['dirty'])
        self.assertFalse(self.session['row_dirty'])
        self.assertEqual(original_path.read_bytes(), original_bytes)
        self.assertTrue(any('Word timestamps need realignment' in value for value in outputs.values() if isinstance(value, str)))

    def test_alias_only_save_keeps_alignment_current_and_updates_exports(self):
        outputs = callback(self.app, 'save')(self.session, *self.row_fields(),
                                            [['Speaker 1', '陳先生'], ['Speaker 2', 'Alice']])
        self.assertFalse(errors(outputs), outputs)
        saved = self.store.load(self.project['id'])
        self.assertEqual(saved['needs_realign'], [])
        self.assertIsNotNone(saved['result']['words'])
        self.assertEqual(saved['result']['words'][0]['speaker'], 'Speaker 1')
        exported = Path(self.store.export_paths(saved['id'])['speakers']).read_text(encoding='utf-8-sig')
        self.assertIn('陳先生: First sentence', exported)

    def test_conflicting_tab_save_keeps_visible_correction_and_latest_saved_data(self):
        newer = copy.deepcopy(self.project['result']['segments'])
        newer[0]['text'] = 'Saved in another tab'
        self.store.save_edits(self.project['id'], 1, newer, self.project['speaker_names'])
        outputs = callback(self.app, 'save')(self.session, *self.row_fields()[:3], 'My unsaved correction', self.aliases())
        self.assertTrue(errors(outputs), outputs)
        self.assertEqual(self.store.load(self.project['id'])['result']['segments'][0]['text'], 'Saved in another tab')
        self.assertEqual(self.session['segments'][0]['text'], 'My unsaved correction')
        self.assertTrue(self.session['dirty'])
        self.assertNotIn(component(self.app, label='Text'), outputs)

    def test_invalid_overlap_does_not_modify_saved_project_or_clear_draft(self):
        outputs = callback(self.app, 'save')(self.session, '.2', '2.0', 'Speaker 1', 'Draft text', self.aliases())
        self.assertTrue(errors(outputs), outputs)
        saved = self.store.load(self.project['id'])
        self.assertEqual(saved['revision'], 1)
        self.assertEqual(saved['result']['segments'][0]['text'], 'First sentence')
        self.assertEqual(self.session['segments'][0]['text'], 'Draft text')
        self.assertTrue(self.session['dirty'])

    def test_realignment_saves_visible_correction_before_starting_job(self):
        outputs = callback(self.app, 'realign')(self.session, *self.row_fields()[:3], 'Corrected wording', self.aliases())
        self.assertFalse(errors(outputs), outputs)
        self.assertEqual(self.manager.realigned, [(self.project['id'], 2)])
        saved = self.store.load(self.project['id'])
        self.assertEqual(saved['result']['segments'][0]['text'], 'Corrected wording')
        self.assertEqual(saved['needs_realign'], ['s1'])

    def test_editor_tracks_actual_changes_and_clears_flag_on_revert(self):
        on_change = callback(self.app, 'input_changed')
        status = component(self.app, elem_id='qm-dirty')
        values = list(self.row_fields())
        self.assertIn('data-unsaved="false"', on_change(self.session, *values)[status])
        for field, value in [(0,'0.30'),(1,'1.25'),(2,'Speaker 2'),(3,'廣東話修訂'),(3,'')]:
            edited = values.copy()
            edited[field] = value
            self.assertIn('data-unsaved="true"', on_change(self.session, *edited)[status])
            self.assertIn('data-unsaved="false"', on_change(self.session, *values)[status])

    def test_first_poll_after_open_never_replaces_the_editor_value(self):
        poll = callback(self.app, 'poll')
        editor = component(self.app, elem_id='qm-editor-text')
        self.assertNotIn('value', poll(self.session)[editor])
        project_id = self.project['id']
        self.manager.start_realignment(project_id, self.project['revision'])
        self.assertFalse(poll(self.session)[editor]['interactive'])
        self.manager.active_id = None
        self.manager.states[project_id] = {'state':'completed', 'stage':'completed'}
        self.assertIn('value', poll(self.session)[editor])
        self.assertNotIn('value', poll(self.session)[editor])

    def test_poll_retains_unsaved_row_when_another_job_finishes(self):
        self.session['row_dirty'] = True
        self.manager.states[self.project['id']] = {'state': 'failed', 'stage': 'failed', 'error': 'test failure'}
        before = copy.deepcopy(self.session['segments'])
        outputs = callback(self.app, 'poll')(self.session)
        self.assertTrue(self.session['row_dirty'])
        self.assertEqual(self.session['segments'], before)
        row_text = component(self.app, label='Text')
        if row_text in outputs:
            self.assertNotIn('value', outputs[row_text])
        self.assertTrue(errors(outputs), outputs)

    def test_project_rename_preserves_saved_stale_alignment_and_unsaved_row(self):
        callback(self.app, 'save')(self.session, *self.row_fields()[:3], 'Saved correction', self.aliases())
        self.store.update_status(self.project['id'], 'failed', error='previous alignment failure')
        self.session['project']['status'] = 'failed'
        self.session['row_dirty'] = True
        outputs = callback(self.app, 'project_action')(self.session, 'Renamed project', False, 'rename')
        self.assertFalse(errors(outputs), outputs)
        saved = self.store.load(self.project['id'])
        self.assertEqual(saved['name'], 'Renamed project')
        self.assertEqual(saved['needs_realign'], ['s1'])
        self.assertEqual(saved['revision'], 2)
        self.assertEqual(saved['status'], 'failed')
        self.assertEqual(self.session['project']['status'], 'failed')
        self.assertTrue(self.session['row_dirty'])
        for label in ['Text', 'Start time', 'End time']:
            field = component(self.app, label=label)
            if field in outputs:
                self.assertNotIn('value', outputs[field], 'Rename must not replace an unapplied visible row draft')

    def test_explicit_preset_callbacks_preserve_hints_and_require_delete_confirmation(self):
        action = callback(self.app, 'preset_action')
        hints = '  Names: Qwen\n提示：陳先生；HVAC。  '
        outputs = action(self.session, None, '每週節目', False, 'Cantonese', hints, True, 'fixed', 3, 'qwen', 'save')
        self.assertFalse(errors(outputs), outputs)
        preset = self.presets.list_presets()[0]
        self.assertEqual(preset['options']['context'], hints)
        self.assertEqual(preset['options']['language'], 'Cantonese')
        loaded = action(self.session, preset['id'], '', False, 'English', 'discarded input', False, 'auto', 2, 'auto', 'load')
        self.assertFalse(errors(loaded), loaded)
        self.assertEqual(loaded[component(self.app, label='Recognition hints (optional)')]['value'], hints)
        self.assertEqual(loaded[component(self.app, label='Spoken language')]['value'], 'Cantonese')
        self.assertEqual(loaded[component(self.app, label='Transcription model')]['value'], 'qwen')
        action(self.session, preset['id'], '新名稱', False, 'English', '', False, 'auto', 2, 'auto', 'rename')
        self.assertEqual(self.presets.list_presets()[0]['name'], '新名稱')
        self.assertEqual(self.presets.list_presets()[0]['options']['context'], hints)
        rejected = action(self.session, preset['id'], '', False, 'English', '', False, 'auto', 2, 'auto', 'delete')
        self.assertTrue(errors(rejected), rejected)
        self.assertEqual(len(self.presets.list_presets()), 1)
        removed = action(self.session, preset['id'], '', True, 'English', '', False, 'auto', 2, 'auto', 'delete')
        self.assertFalse(errors(removed), removed)
        self.assertEqual(self.presets.list_presets(), [])

    def test_switching_projects_requires_explicit_discard_of_visible_draft(self):
        other = self.fixture_project()
        outputs = callback(self.app, 'open')(self.session, *self.row_fields()[:3], 'Unapplied draft', other['id'], False)
        self.assertTrue(errors(outputs), outputs)
        self.assertEqual(self.session['project_id'], self.project['id'])
        outputs = callback(self.app, 'open')(self.session, *self.row_fields()[:3], 'Unapplied draft', other['id'], True)
        self.assertFalse(errors(outputs), outputs)
        self.assertEqual(self.session['project_id'], other['id'])
        self.assertFalse(self.session['dirty'])


if __name__ == '__main__':
    unittest.main()
