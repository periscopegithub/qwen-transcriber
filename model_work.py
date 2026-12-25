"""Short-lived model operations and one warm, local live-draft worker."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
import uuid

import psutil

from asr_models import (
    APPLE,
    ASR_NAMES,
    ASR_REPOS,
    CATALOG,
    COMPONENTS,
    WHISPER,
    canonical_language,
    complete,
    model_files,
    require_recognizer,
)
from project_store import atomic_json, ValidationError

ROOT = Path(__file__).resolve().parent


def read(path, default=None):
    try:
        return json.loads(path.read_text('utf-8'))
    except (ValueError, OSError):
        return default


def stamp(root, repo):
    return [[file.stat().st_size, file.stat().st_mtime_ns] for file, _ in model_files(root, repo)]


def inventory(root=ROOT):
    checked = read(root / 'runtime' / 'verified.json', {})
    result = []
    for key, repo in COMPONENTS.items():
        spec = CATALOG[repo]
        ready = complete(root, repo)
        result.append(
            dict(
                key=key,
                repo=repo,
                name=ASR_NAMES.get(key, repo.split('/')[-1]),
                revision=spec['revision'],
                installed=ready,
                verified=ready and checked.get(repo) == stamp(root, repo),
                bytes=sum(info['bytes'] for info in spec['files'].values()),
            )
        )
    return result


def do_work(action, key, folder, parent, created):
    from transcribe import available_cuda_bytes, gpu_session, load_speech_model, quiet_background
    from engines import alternate, infer
    from cantonese import traditional

    repo = COMPONENTS[key]

    def report(state, **fields):
        atomic_json(folder / 'status.json', dict(state=state, key=key, action=action, **fields))

    def emit(stage, **fields):
        report(stage, **fields)

    with gpu_session(emit):
        if action in ('download', 'repair', 'verify'):
            from download_models import main, verify, mark_verified

            if action != 'verify':
                report('downloading')
                # Only this child may go online, and only for the chosen component.
                option = 'asr' if key == 'qwen' else key
                sys.argv = ['download_models.py', '--only', option, '--download-only']
                if action == 'repair':
                    sys.argv.append('--force')
                main()
            else:
                report('verifying')
                verify(repo)
                mark_verified(repo)
            report('verified')
            return
        report('loading_models')
        import numpy as np
        import torch

        if not APPLE and not torch.cuda.is_available():
            raise RuntimeError('No CUDA device is available.')
        if APPLE or key == WHISPER:
            model = alternate(key, require_recognizer(ROOT, key))
            device = 'MLX' if APPLE else 'CUDA'
        else:
            model = load_speech_model('asr', emit, asr_key=key)
            device = model.local_memory_policy.get('device_map', 'auto')
        # mlx-whisper resolves weights lazily. Resolve them now for manual preloading.
        if APPLE and key == WHISPER:
            model.preload()
        status = dict(
            device=device,
            repo=repo,
            free_mib=int(
                (psutil.virtual_memory().available if APPLE else available_cuda_bytes(torch)) / (1024 * 1024)
            ),
        )
        report('ready', **status)
        file = folder / 'request.json'
        while not (folder / 'stop').exists():
            try:
                if abs(psutil.Process(parent).create_time() - created) > 0.05:
                    break
            except psutil.NoSuchProcess:
                break
            request = read(file)
            if not request:
                time.sleep(0.15)
                continue
            file.unlink(missing_ok=True)
            data = request['options']
            path = folder / 'chunk.pcm'
            samples = np.frombuffer(path.read_bytes(), dtype='<i2').astype('float32') / 32768
            path.unlink(missing_ok=True)
            rate = request['rate']
            if rate != 16000:
                from scipy.signal import resample_poly

                samples = resample_poly(samples, 16000, rate).astype('float32')
            if not quiet_background(samples):
                lang = canonical_language(data['language'])
                result = infer(model, samples, lang, data['context'])
                text = result.text
                if data.get('script', 'hk') == 'hk':
                    text = traditional(text, lang or result.language)
            else:
                text = ''
            atomic_json(folder / 'reply.json', dict(text=text, end=request['end']))
        report('idle')


class ModelTask:
    def __init__(self, base):
        self.base, self.process, self.folder = base / 'model-work', None, None
        self.last = dict(state='idle')
        self.used = 0

    def snapshot(self):
        if self.process is not None:
            code = self.process.poll()
            self.last = read(self.folder / 'status.json', self.last)
            if code is not None:
                if code and self.last.get('state') != 'failed':
                    self.last.update(
                        state='failed', error='The model process exited. Check setup and available memory.'
                    )
                self.process = None
        return dict(self.last, busy=self.process is not None)

    def start(self, action, key):
        if key not in COMPONENTS or action not in ('verify', 'load', 'download', 'repair'):
            raise ValidationError('Unknown model action.', 'invalid_model')
        status = self.snapshot()
        if self.process:
            if status.get('action') != 'load':
                raise ValidationError('Wait for the model operation to finish.', 'busy')
            if action == 'load' and status.get('key') == key:
                self.used = time.monotonic()
                return
            self.stop()
        if action == 'load' and (key not in ASR_REPOS or not complete(ROOT, COMPONENTS[key])):
            raise ValidationError('Download or repair the selected model.', 'model_missing')
        self.folder = self.base / uuid.uuid4().hex
        self.folder.mkdir(parents=True)
        self.last = dict(state='starting', action=action, key=key)
        self.used = time.monotonic()
        command = [
            sys.executable,
            '-u',
            str(ROOT / 'model_work.py'),
            action,
            key,
            str(self.folder),
            str(os.getpid()),
            str(psutil.Process().create_time()),
        ]
        with (self.folder / 'model.log').open('wb') as log:
            self.process = subprocess.Popen(
                command,
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                env={**os.environ, 'PYTHONUTF8': '1'},
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
            )

    def stop(self):
        if self.process is not None:
            (self.folder / 'stop').touch()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(timeout=8)
            self.process = None
        if self.folder:
            for name in ('request.json', 'reply.json', 'chunk.pcm'):
                (self.folder / name).unlink(missing_ok=True)
        self.last = dict(state='idle')


if __name__ == '__main__':
    action, key, directory, parent, created = sys.argv[1:]
    try:
        do_work(action, key, Path(directory), int(parent), float(created))
    except BaseException as exc:
        traceback.print_exc()
        atomic_json(
            Path(directory) / 'status.json',
            dict(state='failed', error=str(exc)[-640:], action=action, key=key),
        )
        raise SystemExit(1)
