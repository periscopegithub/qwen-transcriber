"""Revision-checked, model-free edits. The browser never supplies alignments."""

import re
from pathlib import Path

from asr_models import ALIGNABLE
from project_store import ValidationError, _export_document, _name, _read_json, _write_exports


def revisions(store, pid):
    store.load(pid)
    paths = (store.project_dir(pid) / 'history').glob('*.json')
    return sorted((int(p.stem) for p in paths if p.stem.isdigit()), reverse=True)


def _commit(store, project):
    project['revision'] += 1
    project['status'] = 'completed'
    project['error'] = None
    store._refresh_words(project)
    saved = store._write(project)
    _write_exports(store.project_dir(project['id']), _export_document(saved))
    return saved


def restore(store, pid, revision, previous):
    with store._lock(pid):
        project = store._load(pid)
        store._check_revision(project, revision)
        store._check_editable(project)
        if type(previous) is not int or not 1 <= previous < revision:
            raise ValidationError('Choose an earlier saved revision.', 'invalid_revision')
        old = _read_json(store.project_dir(pid) / 'history' / f'{previous}.json')
        if old.get('id') != pid or old.get('revision') != previous:
            raise ValidationError('This revision cannot be restored.', 'invalid_revision')
        for field in ('speaker_names', 'result', 'alignment_by_segment', 'needs_realign'):
            project[field] = old[field]
        return _commit(store, project)


def save_revision(store, pid, revision, rows, names, plain=None, *, realign=False):
    """Split/merge parents cover the previous sequence in order, even after undo."""
    with store._lock(pid):
        p = store._load(pid)
        store._check_revision(p, revision)
        store._check_editable(p)
        result = p['result']
        old = {s['id']: s for s in result['segments']}
        if not old:
            if rows or not isinstance(plain, str) or not plain.strip():
                raise ValidationError('Enter transcript text.', 'invalid_text')
            if result['text'] == plain:
                return p
            result['text'] = plain
            return _commit(store, p)
        if not isinstance(names, dict) or not isinstance(rows, list) or not rows:
            raise ValidationError('Choose a speaker for each section.', 'invalid_speaker')
        known = p.get('speaker_names', {})
        aliases = {}
        for key, name in names.items():
            if key not in known and not re.fullmatch(r'spk_[0-9a-f]{32}', key):
                raise ValidationError('Invalid speaker identifier.', 'invalid_speaker')
            aliases[key] = _name(name)
        rows = store._segments(rows, p['duration_seconds'])
        aligned, dirty, clean = {}, [], []
        positions = {key: i for i, key in enumerate(old)}
        first = last = -1
        before = set(p.get('needs_realign', []))
        for row in rows:
            if row['speaker'] not in aliases:
                raise ValidationError('Choose a speaker.', 'invalid_speaker')
            sid = row['id']
            if sid in old:
                parents = [sid]
            else:
                parents = row.get('parents')
                if not re.fullmatch(r's_[0-9a-f]{32}', sid) or not isinstance(parents, list) or not parents:
                    raise ValidationError('Invalid split or merge.', 'invalid_sections')
            if any(not isinstance(parent, str) or parent not in old for parent in parents):
                raise ValidationError('Reload the original sections.', 'invalid_sections')
            # A split can repeat an entire adjacent parent span after a merge.
            left, right = positions[parents[0]], positions[parents[-1]]
            if (
                left < first
                or right < last
                or left > last + 1
                or [positions[k] for k in parents] != list(range(left, right + 1))
            ):
                raise ValidationError('Keep all sections in order.', 'invalid_sections')
            first, last = left, right
            base = old[parents[0]]
            language = base.get('language')
            if any(old[key].get('language') != language for key in parents):
                raise ValidationError('Merge only sections of the same language.', 'mixed_languages')
            segment = {key: row[key] for key in ('id', 'start', 'end', 'speaker', 'text')}
            segment['language'] = language
            changed = sid not in old or any(row[key] != base[key] for key in ('text', 'start', 'end'))
            timing = (
                'approximate'
                if any(old[k].get('timing') == 'approximate' for k in parents)
                else base.get('timing', 'aligned')
            )
            if timing == 'approximate' or language not in ALIGNABLE:
                segment['timing'] = 'approximate'
            elif 'timing' in base:
                segment['timing'] = timing
            if (changed or sid in before or (realign and timing == 'approximate')) and language in ALIGNABLE:
                dirty.append(sid)
            aligned[sid] = [] if changed else p['alignment_by_segment'].get(sid, [])
            clean.append(segment)
        if last != len(old) - 1:
            raise ValidationError('Splits and merges must retain all sections in order.', 'invalid_sections')
        if result['segments'] == clean and aliases == known and dirty == p.get('needs_realign', []):
            return p
        if [s['text'] for s in result['segments']] != [s['text'] for s in clean]:
            result['text'] = '\n'.join(s['text'] for s in clean if s['text'].strip())
        result['segments'] = clean
        p.update(speaker_names=aliases, alignment_by_segment=aligned, needs_realign=dirty)
        return _commit(store, p)


def editor_document(store, pid):
    with store._lock(pid):
        p = store._load(pid)
        if not p.get('result'):
            raise ValidationError('This project has no completed transcript yet.', 'no_transcript')
        data = _export_document(p)
        original = store.project_dir(pid) / 'original' / 'transcript.json'
        initial = _read_json(original) if original.is_file() else {}
        data.update(
            name=p['name'],
            status=p['status'],
            raw_text=initial.get('raw_text', initial.get('text', '')),
            normalized_text=initial.get('normalized_text', initial.get('text', '')),
            media=bool(p.get('review_path') and Path(p['review_path']).is_file()),
            capture_interrupted=p.get('capture_interrupted', False),
            can_relink=bool(p.get('audio_digest')),
            history=sorted(
                (
                    int(x.stem)
                    for x in (store.project_dir(pid) / 'history').glob('*.json')
                    if x.stem.isdigit() and int(x.stem) < p['revision']
                ),
                reverse=True,
            ),
        )
        data.pop('source', None)
        data.pop('speaker_turns', None)
        return data
