"""Offline diagnosis for the Windows CUDA release and Apple Silicon preview."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
from pathlib import Path
import platform
import shutil
import sys

from asr_models import APPLE, ASR_REPOS, HK, QWEN, SPEAKER_REPO, WHISPER, model_folder
from local_runtime import configure
from model_work import inventory
from pdf_font import FONT
from project_store import atomic_json

ROOT = Path(__file__).resolve().parent
configure()


def check_acceleration(report):
    if APPLE:
        import mlx.core as mx

        if int(platform.mac_ver()[0].split('.')[0]) < 15:
            raise RuntimeError('The Apple Silicon preview requires macOS 15 or later.')
        import psutil

        memory = psutil.virtual_memory().total
        report.update(gpu=platform.machine(), unified_memory_gib=round(memory / 2**30, 1))
        if memory < 16 * 1024**3:
            raise RuntimeError('The Apple Silicon preview requires at least 16 GB of unified memory.')
        with mx.stream(mx.gpu):
            values = mx.ones((32, 32))
            report['gpu_computation_ok'] = mx.mean(values @ values).item() == 32
    else:
        if sys.platform != 'win32':
            raise RuntimeError('Use Windows with NVIDIA CUDA or native Apple Silicon Python.')
        import torch

        report['cuda_available'] = torch.cuda.is_available()
        if not report['cuda_available']:
            raise RuntimeError('CUDA is unavailable. Check your NVIDIA driver and CUDA PyTorch installation.')
        report['gpu'] = torch.cuda.get_device_name(0)
        report['gpu_memory_gib'] = round(torch.cuda.get_device_properties(0).total_memory / 2**30, 1)
        values = torch.ones((32, 32), device='cuda')
        report['gpu_computation_ok'] = (values @ values).mean().item() == 32
    if not report['gpu_computation_ok']:
        raise RuntimeError('The GPU computation check failed.')


def load_one(key):
    """Use the production loaders. Release each model before trying another."""
    from transcribe import load_forced_aligner, load_speech_model
    from engines import alternate

    if key == 'pyannote':
        from pyannote.audio import Pipeline
        import torch

        model = Pipeline.from_pretrained(ROOT / 'models' / model_folder(SPEAKER_REPO))
        model.to(torch.device('cpu' if APPLE else 'cuda'))
    elif key == 'aligner':
        model = load_forced_aligner()
    elif APPLE or key == WHISPER:
        model = alternate(key, ROOT / 'models' / model_folder(ASR_REPOS[key]))
        if APPLE and key == WHISPER:
            model.preload()
    else:
        model = load_speech_model('asr', asr_key=key)
    if model is None:
        raise RuntimeError(f'Could not load {key}.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--load-models', action='store_true', help='Try all installed models offline')
    parser.add_argument(
        '--verify', action='store_true', help='Verify installed files against the pinned catalog'
    )
    args = parser.parse_args()
    packages = [
        'torch',
        'torchaudio',
        'torchcodec',
        'pyannote.audio',
        'gradio',
        'opencc',
        'pycantonese',
        'openpyxl',
        'python-docx',
        'fpdf2',
    ]
    packages += ['mlx', 'mlx-audio', 'mlx-whisper'] if APPLE else ['qwen-asr', 'transformers']
    report = dict(
        platform='Apple Silicon preview' if APPLE else 'Windows CUDA',
        python=platform.python_version(),
        versions={},
        ffmpeg=shutil.which('ffmpeg'),
        ffprobe=shutil.which('ffprobe'),
        pdf_font=FONT.is_file(),
        application_audio_decoding='Local FFmpeg with in-memory waveforms',
        errors=[],
        warnings=[],
    )
    for package in packages:
        try:
            report['versions'][package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            report['errors'].append('Missing package ' + package)
    if not report['ffmpeg'] or not report['ffprobe']:
        report['errors'].append('Install FFmpeg with ffprobe and reopen this terminal.')
    if not report['pdf_font']:
        report['warnings'].append('PDF needs the local font. Run pdf_font.py during setup.')
    rows = inventory()
    report['models'] = {model_folder(m['repo']): m['installed'] for m in rows}
    for item in rows:
        key = item['key']
        if not item['installed'] and key in (HK, QWEN, 'aligner', 'pyannote'):
            group = 'warnings' if key == 'pyannote' else 'errors'
            report[group].append(
                'Missing ' + item['name'] + '. Download it in Models or use Download-Models.'
            )
    try:
        from transcribe import gpu_session, free_gpu
        from download_models import mark_verified, verify

        with gpu_session():
            check_acceleration(report)
            if args.load_models:
                report['offline_model_loading_ok'] = False
            for item in rows:
                if not item['installed']:
                    continue
                try:
                    if args.verify:
                        verify(item['repo'])
                        mark_verified(item['repo'])
                    if args.load_models:
                        print('Loading offline', item['repo'], flush=True)
                        load_one(item['key'])
                except Exception as exc:
                    report['errors'].append(item['name'] + ' · ' + str(exc)[:400])
                finally:
                    if args.load_models:
                        free_gpu()
            if args.load_models:
                report['offline_model_loading_ok'] = not report['errors']
    except Exception as exc:
        report['errors'].append(str(exc)[:600])
    report['ready'] = not report['errors']
    atomic_json(ROOT / 'setup-status.json', report)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report['ready']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
