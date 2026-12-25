"""A recoverable, ordered PCM recording independent of draft transcription."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import uuid
import wave

from model_work import read
from project_store import ValidationError, atomic_json, validate_options

ID = re.compile('[0-9a-f]{32}')


class Recorder:
    """All control methods run under the workspace lock. Never await inference here."""

    def __init__(self, base, task):
        self.base = base / 'recordings'
        self.base.mkdir(parents=True, exist_ok=True)
        self.task = task
        self.current = None
        self.pending = False
        self.sent = 0
        self.last = 0
        self.paused = False
        self.draft = ''
        self.quiet = 0

    def _folder(self, rid):
        if not isinstance(rid, str) or not ID.fullmatch(rid):
            raise ValidationError('Invalid recording.', 'recording_required')
        path = (self.base / rid).resolve()
        if path.parent != self.base.resolve():
            raise ValidationError('Invalid recording folder.', 'unsafe_path')
        return path

    def recoverable(self):
        items = []
        for f in self.base.glob('*/capture.json'):
            if not ID.fullmatch(f.parent.name) or (self.current and f.parent.name == self.current['id']):
                continue
            doc = read(f)
            if doc:
                items.append(
                    dict(
                        id=doc['id'],
                        created=doc['created'],
                        seconds=doc['frames'] / doc['rate'],
                        gaps=doc.get('gaps', False),
                    )
                )
        return items

    def begin(self, options, rate):
        if self.current:
            raise ValidationError('A recording is in progress.', 'busy')
        if type(rate) is not int or rate < 8000 or rate > 192000:
            raise ValidationError('Unsupported microphone sample rate.', 'invalid_rate')
        options = validate_options(options)
        rid = uuid.uuid4().hex
        folder = self._folder(rid)
        folder.mkdir()
        doc = dict(id=rid, created=time.time(), options=options, rate=rate, frames=0, seq=0, gaps=False)
        (folder / 'frames.pcm').touch()
        atomic_json(folder / 'capture.json', doc)
        self.current, self.pending, self.paused = doc, False, False
        self.sent = self.quiet = 0
        self.last = time.monotonic()
        self.draft = ''
        return rid

    def append(self, rid, seq, data):
        import numpy as np

        d = self.current
        if not d or rid != d['id']:
            raise ValidationError('Recording ended. Check recovered audio.', 'capture_stopped')
        folder = self._folder(rid)
        if seq == d['seq'] - 1 and seq >= 0:
            return d['seq']  # A previous ACK was lost.
        if seq != d['seq'] or not 0 < len(data) <= d['rate'] * 4 or len(data) % 2:
            d['gaps'] = True
            atomic_json(folder / 'capture.json', d)
            raise ValidationError('Unexpected packet order. Check the recording.', 'packet_gap')
        if (
            shutil.disk_usage(folder).free < (d['frames'] * 2 + 32 * 1024**2) * 3
            or d['frames'] * 2 > 4_200_000_000
        ):
            raise ValidationError('Stop recording and check disk space.', 'disk_space')
        with (folder / 'frames.pcm').open('r+b') as out:
            out.seek(d['frames'] * 2)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        d = dict(d, seq=seq + 1, frames=d['frames'] + len(data) // 2)
        atomic_json(folder / 'capture.json', d)
        self.current = d
        self.last = time.monotonic()
        samples = np.frombuffer(data, dtype='<i2').astype('float32')
        self.quiet = self.quiet + len(samples) if float(np.mean(samples * samples)) < 240**2 else 0
        return d['seq']

    def heartbeat(self, rid, paused):
        if self.current and self.current['id'] == rid:
            self.last = time.monotonic()
            self.paused = bool(paused)

    def poll(self):
        d = self.current
        if not d:
            return
        if time.monotonic() - self.last > 25:
            self.interrupt()
            return
        state = self.task.snapshot()
        if state['state'] != 'ready':
            return
        folder = self.task.folder
        reply = folder / 'reply.json'
        if self.pending and reply.exists():
            result = read(reply)
            if not result:
                return
            reply.unlink()
            self.sent = result['end']
            if result['text']:
                self.draft += result['text'] + '\n'
            self.pending = False
        rate = d['rate']
        length = d['frames'] - self.sent
        if (
            self.pending
            or length < rate
            or (length < rate * 10 and self.quiet < rate * 0.55 and not self.paused)
        ):
            return
        end = self.sent + min(length, rate * 10)
        with (self._folder(d['id']) / 'frames.pcm').open('rb') as f:
            f.seek(self.sent * 2)
            payload = f.read((end - self.sent) * 2)
        (folder / 'chunk.pcm').write_bytes(payload)
        atomic_json(folder / 'request.json', dict(options=d['options'], rate=rate, end=end))
        self.pending = True

    def state(self):
        d = self.current
        if not d:
            return None
        return dict(
            id=d['id'],
            draft=self.draft,
            duration=d['frames'] / d['rate'],
            delay=(d['frames'] - self.sent) / d['rate'],
            paused=self.paused,
            gaps=d['gaps'],
        )

    def interrupt(self):
        if self.current:
            self.current['gaps'] = True
            atomic_json(self._folder(self.current['id']) / 'capture.json', self.current)
            self.current = None
            self.task.stop()

    def finish(self, rid, store, *, discard=False, interrupted=False):
        folder = self._folder(rid)
        active = self.current and self.current['id'] == rid
        if active:
            self.task.stop()
        d = read(folder / 'capture.json')
        if not d or d['id'] != rid:
            raise ValidationError('Recording not found.', 'recording_required')
        if active:
            self.current = None
        if discard:
            shutil.rmtree(folder)
            return None
        if d['frames'] == 0:
            raise ValidationError('No audio was received. Discard this empty recording.', 'empty_audio')
        name = time.strftime('Recording %Y-%m-%d %H-%M-%S.wav', time.localtime(d['created']))
        with tempfile.TemporaryDirectory(dir=self.base) as tmp:
            out = Path(tmp) / name
            with wave.open(str(out), 'wb') as wav, (folder / 'frames.pcm').open('rb') as f:
                wav.setparams((1, 2, d['rate'], 0, 'NONE', 'not compressed'))
                remaining = d['frames'] * 2
                while remaining:
                    data = f.read(min(remaining, 1024**2))
                    if not data:
                        raise ValidationError('Recording is incomplete.', 'packet_gap')
                    wav.writeframesraw(data)
                    remaining -= len(data)
            p = store.create(out, d['options'])
            store.update_status(
                p['id'], 'ready', capture_interrupted=bool(interrupted or d['gaps'] or not active)
            )
        shutil.rmtree(folder)
        return p['id']
