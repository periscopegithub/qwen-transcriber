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
from asr_models import APPLE, CATALOG, SMALL, WHISPER, model_files
from project_store import atomic_json


def download_plan(only):
    models = []
    if only in ('qwen', 'asr', 'all', 'core'):
        models.append(ASR_REPOS[QWEN])
    if only in (SMALL, WHISPER):
        models.append(ASR_REPOS[only])
    if only in (HK, 'all', 'core'):
        models.append(ASR_REPOS[HK])
    if only in ('qwen', 'aligner', 'all', 'core'):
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


def verify(repo, root=None):
    root = root or ROOT
    for file, attrs in model_files(root, repo):
        if not file.is_file() or file.stat().st_size != attrs['bytes']:
            raise RuntimeError(f'{repo} is missing {file.name} or the file size is wrong.')
        if attrs.get('sha256'):
            with file.open('rb') as data:
                if hashlib.file_digest(data, 'sha256').hexdigest() != attrs['sha256']:
                    raise RuntimeError(f'{repo} failed verification. Repair {file.name}.')
        elif attrs.get('git_blob'):
            # Hugging Face publishes a Git object ID for non-LFS metadata.
            # The object ID covers the Git header and the exact file bytes.
            value = hashlib.sha1(f"blob {attrs['bytes']}\0".encode(), usedforsecurity=False)
            with file.open('rb') as data:
                for block in iter(lambda: data.read(1048576), b''):
                    value.update(block)
            if value.hexdigest() != attrs['git_blob']:
                raise RuntimeError(f'{repo} failed verification. Repair {file.name}.')
    return True


def mark_verified(repo):
    from filelock import FileLock
    from model_work import stamp, read
    path = ROOT / 'runtime' / 'verified.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path)+'.lock'):
        atomic_json(path, {**read(path, {}), repo: stamp(ROOT, repo)})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--only', choices=['core', 'qwen', 'asr', HK, SMALL, WHISPER, 'aligner', 'pyannote', 'all'], default='all')
    parser.add_argument('--verify', action='store_true', help='Check files offline without downloading')
    parser.add_argument('--download-only', action='store_true', help='Fetch files without loading pyannote dependencies')
    parser.add_argument('--force', action='store_true', help='Redownload the selected model files even if cached')
    args = parser.parse_args()
    configure(offline=args.verify)
    from filelock import FileLock
    if not args.verify:
        os.environ['HF_HUB_DISABLE_XET'] = '1'
        os.environ.setdefault('HF_HUB_DOWNLOAD_TIMEOUT', '120')
        from huggingface_hub import snapshot_download
    manifest_path = ROOT / 'models' / 'revisions.json'
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    for repo in download_plan(args.only):
        token = None if repo == SPEAKER_REPO else False
        if args.verify:
            verify(repo)
            mark_verified(repo)
            print(f'Verified: {repo}')
            continue
        is_hk = not APPLE and repo == ASR_REPOS[HK]
        revision = HK_REVISION if is_hk else CATALOG[repo]['revision']
        target = ROOT / 'models' / model_folder(repo)
        print(f'Downloading {repo} at revision {revision}', flush=True)
        snapshot_download(repo, revision=revision, local_dir=target, token=token, max_workers=4,
                          allow_patterns=list(HK_FILES) if is_hk else list(CATALOG[repo]['files']),
                          force_download=args.force)
        verify(repo)
        mark_verified(repo)
        with FileLock(str(manifest_path) + '.lock'):
            manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
            manifest[repo] = revision
            atomic_json(manifest_path, manifest)
        print(f'Ready: {target}', flush=True)
    if args.only in ['pyannote', 'all'] and not args.download_only and not args.verify:
        print('Loading pyannote once to cache any dependent models...', flush=True)
        from pyannote.audio import Pipeline
        pipeline = Pipeline.from_pretrained(ROOT / 'models' / 'speaker-diarization-community-1')
        del pipeline
        print('Pyannote model and dependencies are ready.', flush=True)

if __name__ == '__main__':
    # CLI downloads and repairs must never replace files during inference.
    from transcribe import gpu_session
    with gpu_session():
        main()
