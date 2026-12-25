"""Offline adapters. Imports are deferred so opening a transcript needs no model runtime."""

from types import SimpleNamespace
import re
from pathlib import Path

from asr_models import (
    ALIGNER_REPO,
    APPLE,
    ASR_REPOS,
    CATALOG,
    LANG_CODES,
    WHISPER,
    canonical_language,
    model_folder,
)

ROOT = Path(__file__).resolve().parent


def provenance(key):
    repo = ASR_REPOS[key]
    return dict(
        model=repo,
        revision=CATALOG[repo]['revision'],
        backend=('mlx-whisper' if key == WHISPER else 'mlx-audio') if APPLE else 'transformers',
        quantization='8-bit' if APPLE and key != WHISPER else 'native',
    )


def check_context(key, context):
    if not isinstance(context, str):
        raise ValueError('Recognition hints must be text.')
    # Never silently cut a prompt, especially when it contains names in Chinese.
    if len(context) > (220 if key == WHISPER else 4096):
        raise ValueError('Shorten the recognition hints for the selected model.')


def language_of(value):
    if isinstance(value, (tuple, list)):
        value = next((v for v in value if v), '')
    try:
        return canonical_language(value) or 'Unknown'
    except ValueError:
        return str(value or 'Unknown')


def output(text, language, truncated=False):
    return [SimpleNamespace(text=text, language=language_of(language), truncated=truncated)]


class MlxQwen:
    alignment_deferred = True
    forced_aligner = None

    def __init__(self, path):
        from mlx_audio.stt.utils import load_model

        self.model = load_model(str(path))

    def transcribe(self, *, audio, language, context, **unused):
        result = self.model.generate(
            audio=audio[0],
            language=language,
            system_prompt=context,
            temperature=0.0,
            max_tokens=4096,
            verbose=False,
        )
        return output(
            result.text, language or result.language, (getattr(result, 'generation_tokens', 0) or 0) >= 4096
        )


class MlxAligner:
    def __init__(self):
        from mlx_audio.stt.utils import load_model

        self.model = load_model(str(ROOT / 'models' / model_folder(ALIGNER_REPO)))

    def align(self, *, audio, language, text):
        result = self.model.generate(audio=audio[0], language=language, text=text)
        return [result.items]


class MlxWhisper:
    alignment_deferred = True
    forced_aligner = None

    def __init__(self, path):
        import mlx_whisper

        self.library = mlx_whisper
        self.path = str(path)

    def preload(self):
        # The library otherwise resolves the selected weights on the first clip.
        from mlx_whisper.transcribe import ModelHolder
        import mlx.core as mx

        ModelHolder.get_model(self.path, mx.float16)

    def transcribe(self, *, audio, language, context, **unused):
        code = LANG_CODES.get(language)
        if context:
            from mlx_whisper.tokenizer import get_tokenizer

            tokenizer = get_tokenizer(
                multilingual=True, num_languages=100, language=code or 'en', task='transcribe'
            )
            if len(tokenizer.encode(' ' + context.strip())) > 192:
                raise ValueError('Whisper hints exceed 192 tokens. Shorten the hints and try again.')
        result = self.library.transcribe(
            audio[0],
            path_or_hf_repo=self.path,
            language=code,
            task='transcribe',
            initial_prompt=context or None,
            temperature=0.0,
            condition_on_previous_text=False,
            verbose=None,
        )
        return output(
            result['text'],
            language or result.get('language'),
            any(len(s.get('tokens', [])) >= 222 for s in result.get('segments', [])),
        )


class WindowsWhisper:
    alignment_deferred = True
    forced_aligner = None

    def __init__(self, path, cpu=False):
        import torch
        from transformers import WhisperForConditionalGeneration, WhisperProcessor

        self.processor = WhisperProcessor.from_pretrained(str(path), local_files_only=True)
        self.model = WhisperForConditionalGeneration.from_pretrained(
            str(path),
            local_files_only=True,
            use_safetensors=True,
            dtype=torch.float32 if cpu else torch.float16,
            device_map='cpu' if cpu else 'cuda:0',
        )
        self.model.eval()

    def transcribe(self, *, audio, language, context, **unused):
        import torch

        model, processor = self.model, self.processor
        features = processor(audio[0], sampling_rate=audio[1], return_tensors='pt').input_features
        features = features.to(model.device, dtype=model.dtype)
        args = dict(task='transcribe', do_sample=False, return_timestamps=False)
        if language:
            args['language'] = LANG_CODES[language]
        if context:
            prompt = processor.get_prompt_ids(context, return_tensors='pt')
            if len(prompt) > 192:
                raise ValueError('Whisper hints exceed 192 tokens. Shorten the hints and try again.')
            args['prompt_ids'] = prompt.to(model.device)
        budget = model.config.max_target_positions - len(args.get('prompt_ids', [])) - 6
        with torch.inference_mode():
            if not language:
                detected_id = int(model.detect_language(input_features=features)[0])
                language = next(
                    (
                        k.strip('<|>')
                        for k, v in model.generation_config.lang_to_id.items()
                        if v == detected_id
                    ),
                    'Unknown',
                )
            tokens = model.generate(input_features=features, max_new_tokens=budget, **args)
        text = processor.batch_decode(tokens, skip_special_tokens=True)[0].strip()
        return output(text, language, tokens.shape[-1] >= budget - 1)


def alternate(key, path, cpu=False):
    if key == WHISPER:
        return MlxWhisper(path) if APPLE else WindowsWhisper(path, cpu)
    if APPLE:
        return MlxQwen(path)
    raise ValueError('Use the Windows Qwen model loader.')


def split(samples, rate, max_chunk_sec, search_expand_sec):
    """Cover every sample once, choosing a quiet boundary inside each maximum."""
    import numpy as np

    step, window = int(rate * max_chunk_sec), int(rate * search_expand_sec)
    start, chunks = 0, []
    while start < len(samples):
        stop = min(start + step, len(samples))
        if stop < len(samples):
            left = max(start + step // 2, stop - window)
            frame = rate // 50
            n = (stop - left) // frame
            if n:
                energy = np.abs(samples[left : left + n * frame].reshape(n, frame)).mean(axis=1)
                stop = left + int(np.argmin(energy)) * frame + frame // 2
        chunks.append((samples[start:stop], start / rate))
        start = stop
    return chunks


def infer(model, chunk, language, context, depth=0):
    """On a generation limit, retry both halves and never publish a clipped tail."""
    result = model.transcribe(
        audio=(chunk, 16000), language=language, context=context, return_time_stamps=False
    )[0]
    tokenizer = getattr(getattr(model, 'processor', None), 'tokenizer', None)
    capped = getattr(result, 'truncated', False)
    if tokenizer is not None and len(result.text) >= 1000:
        capped = capped or len(tokenizer.encode(result.text, add_special_tokens=False)) >= 4090
    if not capped:
        return result
    if depth >= 3 or len(chunk) <= 16000:
        raise RuntimeError(
            'A section hit the generation limit repeatedly. Try another model or shorter hints.'
        )
    mid = len(chunk) // 2
    a = infer(model, chunk[:mid], language, context, depth + 1)
    b = infer(model, chunk[mid:], language, context, depth + 1)
    sep = ' ' if re.search(r'[a-z0-9]$', a.text, re.I) and re.match(r'[a-z0-9]', b.text, re.I) else ''
    return output(a.text + sep + b.text, language or (a.language if a.language == b.language else 'Mixed'))[0]
