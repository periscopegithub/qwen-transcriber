"""Shared model choices for the UI, CLI, project settings and offline workers."""
import json
import platform
from pathlib import Path

CATALOG = json.loads(Path(__file__).with_name('model_catalog.json').read_text(encoding='utf-8'))
APPLE = platform.system() == 'Darwin' and platform.machine() == 'arm64'

DEFAULT_LANGUAGE = 'Cantonese'
AUTO = 'auto'
QWEN = 'qwen'
HK = 'cantonese-hk'
SMALL = 'qwen-0.6b'
WHISPER = 'whisper-large-v3'
MODEL_CHOICES = (AUTO, QWEN, HK, SMALL, WHISPER)
WINDOWS_REPOS = {
    QWEN: 'Qwen/Qwen3-ASR-1.7B',
    HK: 'koelony/Qwen3-ASR-1.7B-Cantonese-HK',
    SMALL: 'Qwen/Qwen3-ASR-0.6B',
    WHISPER: 'openai/whisper-large-v3',
}
MAC_REPOS = {
    QWEN: 'mlx-community/Qwen3-ASR-1.7B-8bit',
    HK: 'AFewWordsFromLeo/Qwen3-ASR-1.7B-Cantonese-HK-MLX-8bit',
    SMALL: 'mlx-community/Qwen3-ASR-0.6B-8bit',
    WHISPER: 'mlx-community/whisper-large-v3-mlx',
}
ASR_REPOS = MAC_REPOS if APPLE else WINDOWS_REPOS
ASR_NAMES = {QWEN: 'Qwen3-ASR-1.7B', HK: 'Cantonese-HK v2.1',
             SMALL: 'Qwen3-ASR-0.6B', WHISPER: 'Whisper large-v3'}
ALIGNER_REPO = 'mlx-community/Qwen3-ForcedAligner-0.6B-8bit' if APPLE else 'Qwen/Qwen3-ForcedAligner-0.6B'
SPEAKER_REPO = 'pyannote/speaker-diarization-community-1'
COMPONENTS = {**ASR_REPOS, 'aligner': ALIGNER_REPO, 'pyannote': SPEAKER_REPO}
LANG_CODES = dict(zip(
    'Cantonese Chinese English French German Italian Japanese Korean Portuguese Russian Spanish Arabic Indonesian '
    'Thai Vietnamese Turkish Hindi Malay Dutch Swedish Danish Finnish Polish Czech Filipino Persian Greek Hungarian '
    'Macedonian Romanian'.split(),
    'yue zh en fr de it ja ko pt ru es ar id th vi tr hi ms nl sv da fi pl cs tl fa el hu mk ro'.split()))
ALIGNABLE = tuple(LANG_CODES)[:11]
MEDIA = 'wav mp3 m4a mp4 mkv flac ogg wma aac mov opus avi webm m4v flv wmv ts'.split()


def canonical_language(value):
    if value is None or str(value).strip().lower() in ('auto', ''):
        return None
    names = {name.lower(): name for name in LANG_CODES}
    names.update({code: name for name, code in LANG_CODES.items()})
    names.update({'mandarin': 'Chinese', 'mandarin chinese': 'Chinese', 'fil': 'Filipino',
                  'tagalog': 'Filipino', 'yue-hk': 'Cantonese'})
    if str(value).strip().lower() not in names:
        raise ValueError('Choose a supported spoken language.')
    return names[str(value).strip().lower()]


def model_files(root, repo):
    data = CATALOG[repo]
    directory = root / 'models' / model_folder(repo)
    for name, attrs in data['files'].items():
        yield directory / name, attrs


def complete(root, repo):
    return all(p.is_file() and p.stat().st_size == a['bytes'] for p, a in model_files(root, repo))

# The v2.1 repository also contains a second 4 GB copy for ComfyUI.
HK_REVISION = '0b047e88d6f3b3521874a5ba7b76b963731d1516'
HK_WEIGHT_SHA256 = 'bc1815a0610a866273abcaa9c4fc0349472d26d1007e9fdbc89829a3cd4dd5b8'
HK_FILES = (
    'added_tokens.json', 'chat_template.jinja', 'chat_template.json', 'config.json',
    'generation_config.json', 'merges.txt', 'model.safetensors', 'preprocessor_config.json',
    'processor_config.json', 'special_tokens_map.json', 'tokenizer.json',
    'tokenizer_config.json', 'vocab.json',
)


def resolve_model(language, choice=AUTO):
    """Resolve once per recording. Auto-detect needs the multilingual recognizer."""
    if choice not in MODEL_CHOICES:
        raise ValueError('Choose a supported recognition model.')
    if choice == HK and language != 'Cantonese':
        raise ValueError('Cantonese-HK requires Cantonese as the spoken language.')
    if choice == AUTO:
        return HK if language == 'Cantonese' else QWEN
    return choice


def model_folder(repo):
    return repo.split('/')[-1]


class MissingCantoneseModel(RuntimeError):
    """The local upgrade needs the separate HK model download."""


def require_recognizer(root, key):
    """Catch missing HK files before copying a source or starting speaker detection."""
    directory = root / 'models' / model_folder(ASR_REPOS[key])
    if key == HK and not all((directory / f).is_file() for f in CATALOG[ASR_REPOS[key]]['files']):
        launcher = 'Download-Models.command' if APPLE else 'Download-Models.cmd'
        raise MissingCantoneseModel(f'Cantonese-HK is missing or incomplete. Run {launcher} '
                                    '--only cantonese-hk or choose Qwen3-ASR-1.7B.')
    if key in (SMALL, WHISPER) and not complete(root, ASR_REPOS[key]):
        raise RuntimeError(f'{ASR_NAMES[key]} is missing. Open Models or use download_models.py --only {key}.')
    return directory
