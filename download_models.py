"""Download local models without sending any recordings to a service."""
import argparse
import hashlib
import json
import os
from pathlib import Path

from asr_models import (ALIGNER_REPO, ASR_REPOS, HK, HK_FILES, HK_REVISION, HK_WEIGHT_SHA256,
                        QWEN, SPEAKER_REPO, model_folder)

ROOT = Path(__file__).resolve().parent
from local_runtime import configure


def download_plan(only):
    models = []
    if only in ('qwen', 'asr', 'all'):
        models.append(ASR_REPOS[QWEN])
    if only in (HK, 'all'):
        models.append(ASR_REPOS[HK])
    if only in ('qwen', 'aligner', 'all'):
        models.append(ALIGNER_REPO)
    if only in ('pyannote', 'all'):
        models.append(SPEAKER_REPO)
    return models


def verify_hk(target):
    if any(not (target / file).is_file() for file in HK_FILES):
        raise RuntimeError('Cantonese-HK is incomplete. Run Download-Models.cmd again.')
    with (target / 'model.safetensors').open('rb') as weights:
        if hashlib.file_digest(weights, 'sha256').hexdigest() != HK_WEIGHT_SHA256:
            raise RuntimeError('Cantonese-HK failed verification. Run Download-Models.cmd --only cantonese-hk --force to repair it.')


def main():
    configure(offline=False)
    os.environ['HF_HUB_DISABLE_XET'] = '1'
    os.environ.setdefault('HF_HUB_DOWNLOAD_TIMEOUT', '120')
    from huggingface_hub import HfApi, snapshot_download
    from filelock import FileLock
    parser = argparse.ArgumentParser()
    parser.add_argument('--only', choices=['qwen', 'asr', HK, 'aligner', 'pyannote', 'all'], default='all')
    parser.add_argument('--download-only', action='store_true', help='Fetch files without loading pyannote dependencies')
    parser.add_argument('--force', action='store_true', help='Redownload the selected model files even if cached')
    args = parser.parse_args()
    manifest_path = ROOT / 'models' / 'revisions.json'
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    for repo in download_plan(args.only):
        token = None if repo == SPEAKER_REPO else False
        is_hk = repo == ASR_REPOS[HK]
        revision = HK_REVISION if is_hk else HfApi().model_info(repo, token=token).sha
        target = ROOT / 'models' / model_folder(repo)
        print(f'Downloading {repo} at revision {revision}', flush=True)
        snapshot_download(repo, revision=revision, local_dir=target, token=token, max_workers=4,
                          allow_patterns=list(HK_FILES) if is_hk else None, force_download=args.force)
        if is_hk:
            verify_hk(target)
        with FileLock(str(manifest_path) + '.lock'):
            manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
            manifest[repo] = revision
            manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
        print(f'Ready: {target}', flush=True)
    if args.only in ['pyannote', 'all'] and not args.download_only:
        print('Loading pyannote once to cache any dependent models...', flush=True)
        from pyannote.audio import Pipeline
        pipeline = Pipeline.from_pretrained(ROOT / 'models' / 'speaker-diarization-community-1')
        del pipeline
        print('Pyannote model and dependencies are ready.', flush=True)

if __name__ == '__main__':
    main()
