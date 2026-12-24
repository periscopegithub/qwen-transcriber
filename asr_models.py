"""Shared model choices for the UI, CLI, project settings and offline workers."""

DEFAULT_LANGUAGE = 'Cantonese'
AUTO = 'auto'
QWEN = 'qwen'
HK = 'cantonese-hk'
MODEL_CHOICES = (AUTO, QWEN, HK)
ASR_REPOS = {
    QWEN: 'Qwen/Qwen3-ASR-1.7B',
    HK: 'koelony/Qwen3-ASR-1.7B-Cantonese-HK',
}
ASR_NAMES = {QWEN: 'Qwen3-ASR-1.7B', HK: 'Cantonese-HK v2.1'}
ALIGNER_REPO = 'Qwen/Qwen3-ForcedAligner-0.6B'
SPEAKER_REPO = 'pyannote/speaker-diarization-community-1'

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
        raise ValueError('Choose Automatic, Qwen3-ASR-1.7B or Cantonese-HK.')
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
    if key == HK and not all((directory / f).is_file() for f in HK_FILES):
        raise MissingCantoneseModel('Cantonese-HK is missing or incomplete. Run Download-Models.cmd '
                                    '--only cantonese-hk or choose Qwen3-ASR-1.7B.')
    return directory
