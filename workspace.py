"""Local acquisition, durable queue and coordination of owned workers."""

from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import subprocess
import threading
import time
import uuid

import psutil

from asr_models import (
    APPLE,
    ASR_REPOS,
    CATALOG,
    COMPONENTS,
    LANG_CODES,
    MEDIA,
    SPEAKER_REPO,
    complete,
    resolve_model,
)
from capture import Recorder, ID
from engines import check_context
from jobs import JobManager
from model_work import ModelTask, inventory, read
from project_store import (
    ACTIVE_STATUSES,
    PresetStore,
    ProjectStore,
    ValidationError,
    ConflictError,
    atomic_json,
    validate_options,
)
from transcribe import decode_recording, _fingerprint

ROOT = Path(__file__).resolve().parent


def probe(path):
    if path.suffix.lower().lstrip('.') not in MEDIA or not path.is_file():
        raise ValidationError('Choose a supported recording.', 'unsupported_file')
    probe_exe = shutil.which('ffprobe')
    if not probe_exe:
        raise ValidationError('Install FFmpeg and ffprobe first.', 'ffmpeg_missing')
    result = subprocess.run(
        [
            probe_exe,
            '-v',
            'error',
            '-protocol_whitelist',
            'file,pipe',
            '-select_streams',
            'a:0',
            '-show_entries',
            'stream=codec_name,duration:format=duration',
            '-of',
            'json',
            str(path.resolve()),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=60,
    )
    if result.returncode:
        raise ValidationError('The recording is damaged or unreadable.', 'bad_media')
    info = json.loads(result.stdout)
    if not info.get('streams'):
        raise ValidationError('The video has no audio track.', 'no_audio')
    seconds = float(info.get('format', {}).get('duration') or info['streams'][0].get('duration') or 0)
    if not math.isfinite(seconds) or seconds < 0:
        raise ValidationError('Invalid recording duration.', 'bad_media')
    return seconds


def check_space(folder, size):
    if shutil.disk_usage(folder).free < size + 64 * 1024**2:
        raise ValidationError('Insufficient disk space for the recording.', 'disk_space')


def preflight(options):
    data = validate_options(options)
    key = resolve_model(data['language'], data['model'])
    check_context(key, data['context'])
    if not complete(ROOT, ASR_REPOS[key]):
        raise ValidationError('Download or repair the selected model.', 'model_missing')
    if data['separate_speakers'] and not complete(ROOT, SPEAKER_REPO):
        raise ValidationError('Install Community-1 or turn off speaker separation.', 'speakers_missing')
    return data


class Workspace:
    def __init__(self, base=None):
        self.base = Path(base or ROOT / 'runtime' / 'workspace')
        self.base.mkdir(exist_ok=True, parents=True)
        self.store = ProjectStore() if not base else ProjectStore(self.base / 'projects')
        self.jobs = JobManager(self.store, None if not base else self.base / 'jobs')
        self.presets = PresetStore() if not base else PresetStore(self.base / 'presets.json')
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.task = ModelTask(self.base)
        self.rec = Recorder(self.base, self.task)
        self.file = self.base / 'queue.json'
        self.glossary = self.base / 'glossary.json'
        self.queue = read(self.file, [])
        if not isinstance(self.queue, list):
            self.queue = []
        self.queue = list(
            dict.fromkeys(
                pid
                for pid in self.queue
                if isinstance(pid, str)
                and ID.fullmatch(pid)
                and (self.store.root / pid / 'project.json').is_file()
            )
        )
        self.paused = bool(self.queue)
        self.running = self.jobs.active_project_id()
        self.started = time.monotonic()
        self.last = None
        self.error = None
        self.uploads = self.base / 'uploads'
        self.exports = self.base / 'exports'
        for root in (self.uploads, self.exports):
            root.mkdir(exist_ok=True)
            for path in root.iterdir():
                if (
                    ID.fullmatch(path.name)
                    and not path.is_symlink()
                    and path.resolve().parent == root.resolve()
                ):
                    shutil.rmtree(path, ignore_errors=True)
        self.thread = threading.Thread(target=self._loop, name='Project queue', daemon=True)

    def start(self):
        self.thread.start()

    def _loop(self):
        while not self.closed.wait(0.35):
            try:
                self.tick()
            except Exception as exc:
                with self.lock:
                    self.paused = True
                    self.error = str(exc)

    def shutdown(self):
        self.closed.set()
        if self.thread.is_alive():
            self.thread.join(timeout=3)
        with self.lock:
            self.rec.interrupt()
            self.task.stop()
            self.jobs.shutdown()

    def tick(self):
        with self.lock:
            if self.closed.is_set():
                return
            if self.rec.current:
                self.rec.poll()
                return
            state = self.task.snapshot()
            if state['busy'] and state.get('action') == 'load' and time.monotonic() - self.task.used > 300:
                self.task.stop()
            if self.running:
                job = self.jobs.snapshot(self.running)
                if job['state'] in ('completed', 'cancelled', 'failed', 'interrupted', 'idle'):
                    self.last = {'id': self.running, 'state': job['state'], 'error': job.get('error')}
                    self.running = None
                else:
                    return
            if self.paused or not self.queue:
                return
            if state['busy']:
                if state['action'] != 'load':
                    return
                self.task.stop()
            pid = self.queue[0]
            try:
                p = self.store.load(pid)
            except ValidationError as exc:
                self.queue.pop(0)
                atomic_json(self.file, self.queue)
                self.error = str(exc)
                return
            if p.get('result') or p['status'] in ACTIVE_STATUSES:
                # The last launch may have succeeded before queue.json was replaced.
                self.queue.pop(0)
                atomic_json(self.file, self.queue)
                return
            try:
                preflight(p['options'])
                self.running = self.jobs.resume(pid)
                self.started = time.monotonic()
            except Exception as exc:
                self.last = {'id': pid, 'state': 'failed', 'error': str(exc)}
                latest = self.store.load(pid)
                if latest['status'] not in ACTIVE_STATUSES:
                    self.store.update_status(pid, 'failed', error=str(exc))
            self.queue.pop(0)
            atomic_json(self.file, self.queue)

    def stage(self, directory, path):
        # A browser can preview any decoder-supported format, including WMA and TS.
        duration = probe(path)
        check_space(directory, int(duration * 64000) + path.stat().st_size)
        review = directory / 'listen.wav'
        decode_recording(path, review)
        import soundfile as sf

        info = sf.info(review)
        if info.frames < 1:
            raise ValidationError('Recording has no audio.', 'empty_audio')
        data = dict(id=directory.name, name=path.name, seconds=info.duration, bytes=path.stat().st_size)
        atomic_json(directory / 'info.json', data)
        return data

    def stage_project(self, pid, revision):
        """Start another setup from an owned recording, never from a browser path."""
        from exports import safe_stem

        with self.store._lock(pid):
            project = self.store._load(pid)
            self.store._check_revision(project, revision)
            self.store._check_editable(project)
            base = self.store.project_dir(pid)
            review = base / 'review.wav'
            if not review.is_file() or review.is_symlink() or review.resolve().parent != base:
                raise ValidationError('Relink audio first.', 'audio_missing')
            source = Path(project.get('source_path') or '')
            if (
                not source.is_file()
                or source.is_symlink()
                or source.resolve().parent != base
                or source.suffix.lower().lstrip('.') not in MEDIA
            ):
                source = review
            size = source.stat().st_size
            check_space(self.uploads, size + review.stat().st_size)
            directory = self.uploads / uuid.uuid4().hex
            path = directory / 'input' / (safe_stem(project['name']) + source.suffix.lower())
            try:
                path.parent.mkdir(parents=True)
                shutil.copyfile(source, path)
                shutil.copyfile(review, directory / 'listen.wav')
                data = dict(
                    id=directory.name,
                    name=path.name,
                    bytes=size,
                    seconds=project.get('decoded_duration_seconds', project['duration_seconds']),
                )
                atomic_json(directory / 'info.json', data)
                return dict(data, options=project['options'])
            except Exception:
                shutil.rmtree(directory, ignore_errors=True)
                raise

    def _upload(self, uid):
        if not isinstance(uid, str) or not ID.fullmatch(uid):
            raise ValidationError('Choose a recording.', 'recording_required')
        directory = (self.uploads / uid).resolve()
        data = read(directory / 'info.json')
        if not data or directory.parent != self.uploads.resolve():
            raise ValidationError('Choose the recording again.', 'recording_required')
        path = (directory / 'input' / data['name']).resolve()
        if path.parent != directory / 'input' or not path.is_file():
            raise ValidationError('Choose the recording again.', 'recording_required')
        return path, data

    def enqueue(self, items):
        if not isinstance(items, list) or not items:
            raise ValidationError('Choose at least one recording.', 'recording_required')
        prepared = [(*self._upload(item['id']), preflight(item['options'])) for item in items]
        check_space(
            self.store.root, sum(info['bytes'] + int(info['seconds'] * 32000) for _, info, _ in prepared)
        )
        created = []
        try:
            for path, data, options in prepared:
                pid = self.store.create(path, options)['id']
                created.append(pid)
                # Staging already decoded an approved file for playback. Retain
                # that exact waveform for the worker and subsequent comparisons.
                folder = self.store.project_dir(pid)
                listening = path.parent.parent / 'listen.wav'
                if listening.is_file() and not listening.is_symlink():
                    review = folder / 'review.wav'
                    shutil.copyfile(listening, review)
                    atomic_json(
                        folder / 'decoded.json', dict(source=_fingerprint(path), audio=_fingerprint(review))
                    )
                self.store.update_status(pid, 'ready', estimated_seconds=data['seconds'])
            with self.lock:
                self._enqueue(created)
        except Exception:
            for pid in created:
                self.store.delete(pid)
            raise
        for path, _, _ in prepared:
            shutil.rmtree(path.parent.parent, ignore_errors=True)
        return created

    def _enqueue(self, ids):
        waiting = self.queue + ids
        atomic_json(self.file, waiting)
        self.queue = waiting
        self.error = None

    def queue_action(self, action, pid=None):
        with self.lock:
            self.error = None
            if action in ('pause', 'continue'):
                self.paused = action == 'pause'
                return
            if action == 'stop':
                if self.running == pid:
                    self.jobs.stop(pid)
                return
            if action == 'retry':
                project = self.store.load(pid)
                if project.get('result') or pid == self.running or pid in self.queue:
                    raise ConflictError('Choose an interrupted job.', 'busy')
                preflight(project['options'])
                self._enqueue([pid])
                return
            if pid not in self.queue:
                raise ConflictError('That item has already left the queue.', 'busy')
            i = self.queue.index(pid)
            if action == 'remove':
                self.queue.pop(i)
                self.store.update_status(pid, 'cancelled')
            elif action in ('up', 'down'):
                j = i + (-1 if action == 'up' else 1)
                if 0 <= j < len(self.queue):
                    self.queue[i], self.queue[j] = self.queue[j], self.queue[i]
            else:
                raise ValidationError('Unknown queue action.')
            atomic_json(self.file, self.queue)

    def exclusive(self):
        status = self.task.snapshot()
        if self.running or self.rec.current or (status['busy'] and status.get('action') != 'load'):
            raise ConflictError('Wait for the other job to finish.', 'busy')

    def realign(self, pid, save):
        with self.lock:
            self.exclusive()
            # The editor saves user corrections before making this request.
            # Do not mark an approximate row stale or create a new revision
            # just because a missing aligner cannot start.
            if not complete(ROOT, COMPONENTS['aligner']):
                raise ValidationError('Install the aligner first.', 'aligner_missing')
            self.task.stop()
            p = save()
            if not p.get('needs_realign'):
                return False
            if not p.get('review_path') or not Path(p['review_path']).is_file():
                raise ValidationError('Relink audio to update timings.', 'audio_missing')
            self.running = self.jobs.start_realignment(pid, p['revision'])
            self.started = time.monotonic()
            return True

    def model(self, action, key):
        with self.lock:
            if self.running or self.rec.current:
                raise ConflictError('Wait for the active job to finish.', 'busy')
            if action == 'unload':
                self.task.stop()
            else:
                if action in ('download', 'repair') and key in COMPONENTS:
                    size = sum(f['bytes'] for f in CATALOG[COMPONENTS[key]]['files'].values())
                    check_space(self.base, size)
                self.task.start(action, key)
            return self.task.snapshot()

    def begin(self, options, rate):
        with self.lock:
            self.exclusive()
            options = preflight(options)
            check_space(self.base, 64 * 1024**2)
            self.task.start('load', resolve_model(options['language'], options['model']))
            return self.rec.begin(options, rate)

    def finish(self, rid, discard=False, interrupted=False):
        with self.lock:
            pid = self.rec.finish(rid, self.store, discard=discard, interrupted=interrupted)
            if pid:
                # Final-pass work gets the next free inference slot.
                self.queue.insert(0, pid)
                atomic_json(self.file, self.queue)
            return pid

    def state(self):
        with self.lock:
            active = self.jobs.snapshot(self.running) if self.running else None
            if active:
                active.pop('log_tail', None)
                active.update(elapsed=round(time.monotonic() - self.started))
            return dict(
                active=active,
                last=self.last,
                paused=self.paused,
                queue=self.queue.copy(),
                error=self.error,
                model=self.task.snapshot(),
                recording=self.rec.state(),
            )

    def configuration(self):
        return dict(
            models=inventory(),
            platform='mac' if APPLE else 'windows',
            languages=list(LANG_CODES),
            extensions=MEDIA,
            presets=self.presets.list_presets(),
            recover=self.rec.recoverable(),
            glossary=read(self.glossary, ''),
            free_disk=shutil.disk_usage(self.base).free,
            free_ram=psutil.virtual_memory().available,
        )
