"""Versioned project interchange. Archive file names never become filesystem paths."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import shutil
import stat
import tempfile
import zlib
import uuid
import wave
from pathlib import Path
from zipfile import ZIP_STORED, ZIP_DEFLATED, BadZipFile, ZipFile

from project_store import (
    ValidationError,
    ConflictError,
    _export_document,
    _name,
    _now,
    _write_exports,
    atomic_json,
    validate_options,
)

LIMIT = 128 * 1024 * 1024
AUDIO_LIMIT = 4 * 1024**3
FIELDS = (
    'text',
    'raw_text',
    'normalized_text',
    'duration_seconds',
    'languages',
    'models',
    'segments',
    'words',
    'speaker_turns',
    'provenance',
    'speaker_names',
    'alignment_status',
)


def _check(condition):
    if not condition:
        raise ValidationError('The portable project is invalid, damaged or incompatible.', 'bad_bundle')


def _source_digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def audio_digest(path, duration):
    """Hash decoded PCM, so changing a WAV header or container alone is harmless."""
    digest = hashlib.sha256()
    try:
        with wave.open(str(path), 'rb') as wavefile:
            _check(
                (wavefile.getnchannels(), wavefile.getframerate(), wavefile.getsampwidth()) == (1, 16000, 2)
            )
            left = wavefile.getnframes()
            _check(left and abs(left / 16000.0 - duration) <= 0.001)
            while left > 0:
                chunk = wavefile.readframes(min(left, 512000))
                _check(chunk and len(chunk) % 2 == 0)
                digest.update(chunk)
                left -= len(chunk) // 2
    except (wave.Error, EOFError):
        _check(False)
    return digest.hexdigest()


def _result(data):
    return {k: copy.deepcopy(data[k]) for k in FIELDS if k in data}


def pack(path, project, original, *, audio=False, hints=False, glossary=False):
    review = Path(project.get('review_path') or '')
    options = dict(project['options'])
    if not hints:
        options.pop('context', None)
    if not glossary:
        options.pop('glossary', None)
    if audio and not review.is_file():
        raise ValidationError('Relink the recording before including audio.', 'audio_missing')
    digest = project.get('audio_digest')
    decoded_duration = project.get('decoded_duration_seconds', project['duration_seconds'])
    source_digest = project.get('source_digest')
    if review.is_file():
        digest = audio_digest(review, decoded_duration)
        source = Path(project.get('source_path') or '')
        if source_digest is None and source.is_file() and source.resolve() != review.resolve():
            source_digest = _source_digest(source)
    bundle = dict(
        version=1,
        name=project['name'],
        origin=dict(id=project['id'], revision=project['revision']),
        audio_digest=digest,
        source_digest=source_digest,
        decoded_duration_seconds=decoded_duration,
        audio=bool(audio),
        options=options,
        original=_result(original),
        result=_result(project['result']),
        speaker_names=project['speaker_names'],
        needs_realign=project['needs_realign'],
        alignment_by_segment=project['alignment_by_segment'],
    )
    payload = json.dumps(bundle, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    _check(len(payload) <= LIMIT)
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as z:
        z.writestr('project.json', payload)
        z.writestr('project.sha256', hashlib.sha256(payload).hexdigest())
        if audio:
            z.write(review, 'review.wav', compress_type=ZIP_STORED)


WORD_KEYS = {'start', 'end', 'text', 'speaker', 'language', 'segment_id', 'speaker_name'}
ROW_KEYS = {'start', 'end', 'text', 'speaker', 'language', 'id', 'timing', 'speaker_name'}


def _validate_words(words, sections, sid=None):
    _check(isinstance(words, list))
    last = -1
    for word in words:
        _check(isinstance(word, dict) and set(word) <= WORD_KEYS)
        _check(all(isinstance(v, str) for k, v in word.items() if k not in ('start', 'end')))
        _check(all(type(word[k]) in (float, int) for k in ('start', 'end')))
        key = word.get('segment_id')
        if sid is not None:
            _check(key == sid)
        if key is not None:
            _check(key in sections)
            section = sections[key]
            _check(section['start'] - 0.001 <= word['start'] <= word['end'] <= section['end'] + 0.001)
        _check(word['start'] >= last - 0.001)
        last = word['start']


def _validated_result(store, raw, duration):
    _check(isinstance(raw, dict) and set(raw) <= set(FIELDS))
    data = _result(raw)
    _check(data['duration_seconds'] == duration)
    for k in ('text', 'raw_text', 'normalized_text'):
        _check(isinstance(data.get(k, ''), str))
    for k in ('models', 'languages'):
        _check(isinstance(data.get(k, []), list) and all(isinstance(s, str) for s in data.get(k, [])))
    if 'provenance' in data:
        info = data['provenance']
        _check(isinstance(info, dict) and set(info) <= {'model', 'revision', 'backend', 'quantization'})
        _check(all(isinstance(v, str) for v in info.values()))
    if 'speaker_names' in data:
        _check(isinstance(data['speaker_names'], dict))
        for value in data['speaker_names'].values():
            _name(value)
    for turn in data.get('speaker_turns', []):
        _check(set(turn) == {'start', 'end', 'speaker'} and isinstance(turn['speaker'], str))
        _check(0 <= turn['start'] <= turn['end'] <= duration + 0.1)
    for row in data['segments']:
        _check(set(row) <= ROW_KEYS and re.fullmatch(r'[A-Za-z0-9_-]{1,128}', row['id']))
        _check(all(type(row[k]) in (float, int) for k in ('start', 'end')))
    sections = store._segments(data['segments'], duration)
    for s in sections:
        _check(s.get('timing', 'aligned') in ('aligned', 'approximate'))
        _check(s['language'] is None or isinstance(s['language'], str))
    data['segments'] = sections
    if data.get('words') is not None:
        _validate_words(data['words'], {s['id']: s for s in sections})
        store._normalize_words(data['words'], sections, duration)
    return data


def _unpack(store, path):
    with ZipFile(path) as z:
        _check(2 <= len(z.infolist()) <= 3)
        for f in z.infolist():
            _check(f.filename in ('project.json', 'project.sha256', 'review.wav'))
            _check(f.compress_type in (ZIP_DEFLATED, ZIP_STORED) and not f.flag_bits & 1)
            _check(not stat.S_ISLNK(f.external_attr >> 16))
            _check(
                0
                < f.file_size
                <= (
                    AUDIO_LIMIT
                    if f.filename == 'review.wav'
                    else 64
                    if f.filename == 'project.sha256'
                    else LIMIT
                )
            )
        raw = z.read('project.json')
        _check(hashlib.sha256(raw).hexdigest().encode() == z.read('project.sha256'))
        body = json.loads(raw, parse_constant=lambda _: _check(False))
        _check(
            set(body) - {'source_digest', 'decoded_duration_seconds'}
            == {
                'version',
                'name',
                'origin',
                'audio_digest',
                'audio',
                'options',
                'original',
                'result',
                'speaker_names',
                'needs_realign',
                'alignment_by_segment',
            }
        )
        _check(
            set(body['options'])
            <= {'language', 'model', 'context', 'script', 'separate_speakers', 'speakers', 'glossary'}
        )
        _check(type(body['version']) is int and body['version'] == 1 and type(body['audio']) is bool)
        expected = ['project.json', 'project.sha256'] + (['review.wav'] if body['audio'] else [])
        _check(sorted(z.namelist()) == sorted(expected))
        duration = body['result']['duration_seconds']
        _check(type(duration) in (float, int) and math.isfinite(duration) and duration > 0)
        data = _validated_result(store, body['result'], duration)
        original = _validated_result(store, body['original'], duration)
        options = validate_options(body['options'])
        aliases = {k: _name(v) for k, v in body['speaker_names'].items()}
        sections = {s['id']: s for s in data['segments']}
        ids = set(sections)
        _check(all(s['speaker'] in aliases for s in data['segments']))
        dirty = body['needs_realign']
        _check(isinstance(dirty, list) and len(set(dirty)) == len(dirty) and set(dirty) <= ids)
        alignments = body['alignment_by_segment']
        _check(isinstance(alignments, dict) and set(alignments) <= ids)
        words = []
        for sid, items in alignments.items():
            _validate_words(items, sections, sid)
            _check(not (sid in dirty and items))
            words.extend(items)
        for sid, row in sections.items():
            _check(
                not row['text'].strip()
                or sid in dirty
                or row.get('timing') == 'approximate'
                or bool(alignments.get(sid))
            )
        if dirty or any(s.get('timing') == 'approximate' for s in sections.values()):
            _check(data.get('words') is None)
        alignments = store._normalize_words(words, data['segments'], duration)
        digest = body.get('audio_digest')
        _check(digest is None or re.fullmatch('[a-f0-9]{64}', digest))
        source_digest = body.get('source_digest')
        _check(source_digest is None or re.fullmatch('[a-f0-9]{64}', source_digest))
        decoded_duration = body.get('decoded_duration_seconds', duration)
        _check(
            type(decoded_duration) in (float, int)
            and decoded_duration > 0
            and abs(decoded_duration - duration) <= 0.025
        )
        origin = body['origin']
        _check(
            set(origin) == {'id', 'revision'}
            and re.fullmatch('[a-f0-9]{32}', origin['id'])
            and type(origin['revision']) is int
            and origin['revision'] > 0
        )
        pid = uuid.uuid4().hex
        final = store.project_dir(pid)
        with tempfile.TemporaryDirectory(dir=store.root) as tmp:
            staging = Path(tmp) / 'new'
            staging.mkdir()
            media_path = None
            if body['audio']:
                _check(z.getinfo('review.wav').compress_type == ZIP_STORED)
                _check(z.getinfo('review.wav').file_size + LIMIT < shutil.disk_usage(tmp).free)
                review = staging / 'review.wav'
                with z.open('review.wav') as source, review.open('xb') as target:
                    shutil.copyfileobj(source, target, 1024 * 1024)
                _check(audio_digest(review, decoded_duration) == digest)
                media_path = str(final / 'review.wav')
            now = _now()
            project = dict(
                id=pid,
                schema=2,
                name=_name(body['name']),
                revision=1,
                status='completed',
                source_name='review.wav',
                source_path=media_path,
                review_path=media_path,
                audio_digest=digest,
                source_digest=source_digest,
                decoded_duration_seconds=decoded_duration,
                duration_seconds=duration,
                created_at=now,
                updated_at=now,
                options=options,
                result=data,
                speaker_names=aliases,
                needs_realign=dirty,
                alignment_by_segment=alignments,
                origin={'id': origin['id'], 'revision': origin['revision']},
            )
            store._refresh_words(project)
            _write_exports(staging / 'original', original)
            _write_exports(staging, _export_document(project))
            atomic_json(staging / 'project.json', project)
            staging.rename(final)
        return project


def unpack(store, path):
    try:
        return _unpack(store, path)
    except ValidationError:
        raise
    except (
        BadZipFile,
        KeyError,
        ValueError,
        UnicodeError,
        TypeError,
        AttributeError,
        IndexError,
        RecursionError,
        RuntimeError,
        EOFError,
        OverflowError,
        zlib.error,
    ) as exc:
        raise ValidationError('Invalid portable project.', 'bad_bundle') from exc


def relink(store, pid, revision, source):
    from transcribe import decode_recording

    p = store.load(pid)
    if not p.get('audio_digest') or p.get('review_path') and Path(p['review_path']).is_file():
        raise ConflictError('Only a detached project with a recording checksum can be relinked.', 'no_link')
    folder = store.project_dir(pid)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / 'review.wav'
        decode_recording(source, path)
        with wave.open(str(path), 'rb') as wav:
            seconds = wav.getnframes() / wav.getframerate()
        digest = audio_digest(path, seconds)
        if digest != p['audio_digest']:
            # Different FFmpeg versions can trim AAC encoder padding differently.
            # Duration alone is insufficient. Require a byte-identical source.
            if (
                not p.get('source_digest')
                or abs(seconds - p['duration_seconds']) > 0.025
                or _source_digest(source) != p['source_digest']
            ):
                raise ValidationError(
                    'Select the same recording that created this transcript.', 'wrong_media'
                )
        with store._lock(pid):
            p = store._load(pid)
            store._check_revision(p, revision)
            store._check_editable(p)
            target = folder / 'review.wav'
            path.replace(target)
            p.update(
                source_path=str(target),
                review_path=str(target),
                revision=revision + 1,
                decoded_duration_seconds=seconds,
                audio_digest=digest,
            )
            return store._write(p)
