"""Transcribe local audio or video with Qwen3-ASR, word timestamps and optional speaker labels."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import gc
import hashlib
import engines
from asr_models import APPLE, WHISPER, CATALOG, MEDIA, canonical_language
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from asr_models import (ALIGNER_REPO, ASR_NAMES, ASR_REPOS, AUTO, DEFAULT_LANGUAGE,
                        HK, MODEL_CHOICES, QWEN, SPEAKER_REPO, model_folder, require_recognizer, resolve_model)

ROOT = Path(__file__).resolve().parent
from local_runtime import configure
configure()
os.environ['HF_HOME'] = str(ROOT / 'runtime' / 'huggingface')
os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'
os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
os.environ['PYANNOTE_METRICS_ENABLED'] = '0'
os.environ['DO_NOT_TRACK'] = '1'
os.environ['TOKENIZERS_PARALLELISM'] = 'false'
GPU_LOCK_PATH = ROOT / 'runtime' / 'gpu.lock'
ALIGNMENT_LANGUAGES = ('Chinese', 'Cantonese', 'English', 'German', 'Spanish', 'French', 'Italian', 'Portuguese', 'Russian', 'Korean', 'Japanese')
GIB = 1024 ** 3


class UnsupportedAlignmentError(ValueError):
    """Recognition was retained, but the detected language cannot be aligned."""


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, suffix='.tmp', delete=False) as output:
        json.dump(value, output, ensure_ascii=False, indent=2)
        temporary = Path(output.name)
    try:
        for attempt in range(8):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(.02 * (attempt + 1))
    finally:
        temporary.unlink(missing_ok=True)


def normalize_language(language):
    if language is None or str(language).strip().lower() in ('', 'auto'):
        return None
    aliases = {name.lower(): name for name in ALIGNMENT_LANGUAGES}
    aliases['mandarin'] = 'Chinese'
    aliases['mandarin chinese'] = 'Chinese'
    result = aliases.get(str(language).strip().lower())
    if result is None:
        raise ValueError('Choose Auto or one of the eleven supported alignment languages.')
    return result


def emit_progress(emit, stage, **fields):
    if emit is not None:
        emit(stage, **fields)
    else:
        log(fields.get('message') or stage.replace('_', ' ').capitalize())


@contextmanager
def gpu_session(emit=None):
    """One OS-backed lock shared by the browser workers and command-line runs."""
    from filelock import FileLock, Timeout
    GPU_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(GPU_LOCK_PATH))
    announced = False
    while True:
        try:
            lock.acquire(timeout=0)
            break
        except Timeout:
            if not announced:
                emit_progress(emit, 'waiting_gpu', message='Waiting for GPU')
                announced = True
            time.sleep(0.25)
    try:
        yield
    finally:
        lock.release()


def free_gpu():
    gc.collect()
    if APPLE and 'mlx.core' in sys.modules:
        sys.modules['mlx.core'].clear_cache()
    torch = sys.modules.get('torch')
    if torch is not None and torch.cuda.is_available():
        try:
            torch.cuda.empty_cache()
        except RuntimeError:
            # CUDA initialization itself can fail when another app occupies VRAM.
            pass


def available_cuda_bytes(torch):
    """Use the conservative available-memory reading, including other applications."""
    if not hasattr(torch.cuda, 'mem_get_info') or not torch.cuda.is_available():
        return 0
    try:
        free, _ = torch.cuda.mem_get_info(0)
        values = [int(free)]
    except (RuntimeError, OSError):
        return 0
    executable = shutil.which('nvidia-smi')
    if executable:
        try:
            result = subprocess.run([executable, '--query-gpu=memory.free', '--format=csv,noheader,nounits'],
                        capture_output=True, text=True, timeout=3,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            if result.returncode == 0:
                values.append(int(float(result.stdout.splitlines()[0].strip()) * 1024 ** 2))
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            pass
    return max(0, min(values))


def choose_memory_policy(kind, free_bytes, available_ram, *, force_cpu=False, reserve_bytes=None,
                         prefer_bfloat16=False):
    """Pure policy, so constrained-memory behavior can be tested without a GPU.

    Very small GPU budgets are counterproductive for token-at-a-time offload.
    Use CPU float32 when RAM permits, compact CPU BF16 under RAM pressure,
    BF16/Accelerate offload for moderate GPU budgets, and full CUDA when it fits.
    """
    if kind not in ('asr', 'aligner'):
        raise ValueError('Unknown speech model kind.')
    required = int((4.5 if kind == 'asr' else 1.75) * GIB)
    reserve = int((1.5 if kind == 'asr' else .75) * GIB) if reserve_bytes is None else int(reserve_bytes)
    cpu_threshold = int((3.0 if kind == 'asr' else 2.5) * GIB)
    if force_cpu or free_bytes < cpu_threshold:
        compact = prefer_bfloat16 or available_ram < (16 if kind == 'asr' else 5) * GIB
        required_ram = required * (1 if compact else 2) + reserve
        if available_ram < required_ram:
            raise RuntimeError('There is not enough free RAM for CPU processing while GPU memory is occupied. Free some memory and try again.')
        return {'device_map': 'cpu', 'dtype': 'bfloat16' if compact else 'float32', 'mode': 'cpu'}
    if free_bytes >= required + reserve:
        return {'device_map': 'cuda:0', 'dtype': 'bfloat16', 'mode': 'gpu'}
    return {'device_map': 'auto', 'dtype': 'bfloat16', 'mode': 'offload',
            'max_memory': {0: max(256 * 1024 ** 2, int(free_bytes) - reserve),
                           'cpu': max(512 * 1024 ** 2, int(available_ram * .85))}}


def is_cuda_oom(error):
    return isinstance(error, RuntimeError) and 'out of memory' in str(error).lower() and 'cuda' in str(error).lower()


def model_load_kwargs(torch, policy):
    kwargs = {'dtype': getattr(torch, policy['dtype']), 'device_map': policy['device_map'],
              'attn_implementation': 'sdpa', 'low_cpu_mem_usage': True}
    if policy.get('max_memory'):
        offload = ROOT / 'runtime' / 'model-offload'
        offload.mkdir(parents=True, exist_ok=True)
        kwargs.update(max_memory=policy['max_memory'], offload_folder=str(offload), offload_state_dict=True)
    if policy['mode'] == 'cpu' and hasattr(torch, 'set_num_threads'):
        torch.set_num_threads(min(16, max(4, (os.cpu_count() or 8) // 2)))
    return kwargs


def report_memory_policy(emit, kind, policy, free_bytes, available_ram=None):
    mode = policy['mode']
    descriptions = {'gpu': 'Using the NVIDIA GPU', 'offload': 'GPU memory is in use; sharing model memory with RAM',
                    'cpu': 'GPU memory is in use; processing this model on the CPU'}
    message = descriptions[mode]
    ram_detail = f', {available_ram / GIB:.2f} GiB RAM available' if available_ram is not None else ''
    log(f'{kind}: {message} ({policy["dtype"]}, {free_bytes / GIB:.2f} GiB GPU memory available{ram_detail}).')
    emit_progress(emit, 'loading_models', message=message, device_mode=mode, model_kind=kind,
                  gpu_free_mib=round(free_bytes / 1024 ** 2), model_dtype=policy['dtype'])


def log(message):
    print(message, flush=True)


def join_units(units):
    text = ''
    for unit in units:
        unit = unit.strip()
        if not unit:
            continue
        if text and re.search(r'[A-Za-z0-9]$', text) and re.match(r'[A-Za-z0-9]', unit):
            text += ' '
        text += unit
    return text


def label_words(words, turns):
    """Use greatest duration overlap; keep distant unmatched words unassigned."""
    turns = sorted(turns, key=lambda x: x['start'])
    cursor = 0
    for word in words:
        start, end = word['start'], word['end']
        while cursor < len(turns) and turns[cursor]['end'] < start - 1.0:
            cursor += 1
        candidates = []
        pos = cursor
        while pos < len(turns) and turns[pos]['start'] <= end + 1.0:
            candidates.append(turns[pos])
            pos += 1
        if not candidates:
            word['speaker'] = 'UNKNOWN'
            continue
        def score(turn):
            overlap = max(0.0, min(end, turn['end']) - max(start, turn['start']))
            distance = max(turn['start'] - end, start - turn['end'], 0.0)
            return overlap, -distance
        best = max(candidates, key=score)
        word['speaker'] = best['speaker']
    return words


def group_words(words):
    groups = []
    current = None
    for word in words:
        if (current is None or word['speaker'] != current['speaker']
                or word['start'] - current['end'] > 1.0
                or word['end'] - current['start'] > 6.0
                or len(join_units(current['_units'] + [word['text']])) > 90):
            if current:
                current['text'] = join_units(current.pop('_units'))
                groups.append(current)
            current = {'start': word['start'], 'end': word['end'],
                       'speaker': word['speaker'], '_units': [word['text']]}
        else:
            current['end'] = max(current['end'], word['end'])
            current['_units'].append(word['text'])
    if current:
        current['text'] = join_units(current.pop('_units'))
        groups.append(current)
    return groups


def timestamp(seconds, srt=False):
    milliseconds = max(0, round(seconds * 1000))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    secs, milliseconds = divmod(milliseconds, 1000)
    return f'{hours:02}:{minutes:02}:{secs:02}' + (f',{milliseconds:03}' if srt else '')


def save_results(folder, data):
    (folder / 'transcript.txt').write_text(data['text'] + '\n', encoding='utf-8-sig')
    lines, captions = [], []
    for index, segment in enumerate(data['segments'], 1):
        label = segment['speaker']
        lines.append(f"[{timestamp(segment['start'])}] {label}: {segment['text']}")
        end = max(segment['end'], segment['start'] + 0.1)
        captions.append(f"{index}\n{timestamp(segment['start'], True)} --> {timestamp(end, True)}\n{label}: {segment['text']}\n")
    (folder / 'speakers.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8-sig')
    (folder / 'subtitles.srt').write_text('\n'.join(captions), encoding='utf-8-sig')
    (folder / 'transcript.json').write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def new_output_folder(media, requested):
    parent = Path(requested).resolve() if requested else ROOT / 'Transcripts'
    parent.mkdir(parents=True, exist_ok=True)
    stem = f"{media.stem}_{datetime.now():%Y%m%d_%H%M%S}"
    for index in range(1000):
        folder = parent / (stem if not index else f'{stem}_{index}')
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            continue
    raise RuntimeError('Could not create a unique output folder.')


def diarize(samples, speakers):
    import torch
    from pyannote.audio import Pipeline
    from pyannote.audio.pipelines.utils.hook import ProgressHook
    model_path = ROOT / 'models' / model_folder(SPEAKER_REPO)
    if not (model_path / 'config.yaml').exists():
        raise RuntimeError('Community-1 is missing. Sign in with HuggingFace-Login and install it from Models.')
    device = 'cuda' if available_cuda_bytes(torch) >= 2 * GIB else 'cpu'
    log(f'Finding speakers on your {"GPU" if device == "cuda" else "CPU"}...')
    pipeline = Pipeline.from_pretrained(model_path)
    kwargs = {'num_speakers': speakers} if speakers else {}
    def apply_pipeline(pipeline):
        pipeline.to(torch.device(device))
        with ProgressHook() as hook:
            return pipeline({'waveform': torch.from_numpy(samples).unsqueeze(0), 'sample_rate': 16000}, hook=hook, **kwargs)
    try:
        output = apply_pipeline(pipeline)
    except RuntimeError as error:
        if device != 'cuda' or not is_cuda_oom(error):
            raise
        log('GPU memory changed while finding speakers; retrying on CPU.')
        retry_on_cpu = True
    else:
        retry_on_cpu = False
    if retry_on_cpu:
        del pipeline
        free_gpu()
        device = 'cpu'
        pipeline = Pipeline.from_pretrained(model_path)
        output = apply_pipeline(pipeline)
    annotation = output.exclusive_speaker_diarization
    turns = [{'start': float(turn.start), 'end': float(turn.end), 'speaker': str(speaker)}
             for turn, speaker in annotation]
    original_labels = sorted({turn['speaker'] for turn in turns},
                             key=lambda label: min(x['start'] for x in turns if x['speaker'] == label))
    labels = {label: f'Speaker {i + 1}' for i, label in enumerate(original_labels)}
    for turn in turns:
        turn['speaker'] = labels[turn['speaker']]
    del output, pipeline
    gc.collect()
    free_gpu()
    log(f'Found {len(labels)} speakers.')
    return turns


def diarize_isolated(review_path, speakers, folder):
    """Release pyannote imports and CPU allocators before starting recognition.

    The parent worker keeps the GPU lock while this owned child runs. Its stdout
    remains diagnostics only; control data is read from the atomic JSON result.
    """
    folder = Path(folder)
    request_path = folder / '_speaker_request.json'
    result_path = folder / '_speaker_result.json'
    result_path.unlink(missing_ok=True)
    atomic_json(request_path, {'review_path': str(Path(review_path).resolve()), 'speakers': speakers,
                               'result_path': str(result_path.resolve())})
    completed = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--diarize-request', str(request_path)],
                              stdin=subprocess.DEVNULL, env=dict(os.environ, PYTHONUTF8='1'),
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    if not result_path.is_file():
        raise RuntimeError('Speaker detection stopped before saving results. Check diagnostics and try again.')
    result = json.loads(result_path.read_text(encoding='utf-8'))
    if completed.returncode != 0 or result.get('state') != 'completed':
        raise RuntimeError(result.get('error') or 'Speaker detection failed. Check diagnostics and try again.')
    turns = result.get('turns')
    if not isinstance(turns, list):
        raise RuntimeError('Speaker detection returned an invalid result. Try again.')
    request_path.unlink(missing_ok=True)
    result_path.unlink(missing_ok=True)
    return turns


def diarization_worker(request_path):
    """Private subprocess entry point; never obtains the parent's GPU lock."""
    import soundfile as sf
    request = json.loads(Path(request_path).read_text(encoding='utf-8'))
    try:
        samples, sample_rate = sf.read(request['review_path'], dtype='float32')
        if sample_rate != 16000:
            raise ValueError('Speaker detection requires the normalized review audio.')
        turns = diarize(samples, request.get('speakers'))
        atomic_json(request['result_path'], {'state': 'completed', 'turns': turns})
        return 0
    except BaseException as error:
        import traceback
        traceback.print_exc()
        atomic_json(request['result_path'], {'state': 'failed', 'error': str(error),
                                            'error_type': type(error).__name__})
        return 1


def load_speech_model(kind, emit=None, *, force_cpu=False, reserve_bytes=None, prefer_bfloat16=False,
                      asr_key=QWEN):
    """Budget against currently free VRAM, rather than the GPU's total capacity."""
    directory = require_recognizer(ROOT, asr_key) if kind == 'asr' else ROOT / 'models' / model_folder(ALIGNER_REPO)
    import torch
    import psutil
    import qwen_asr
    free_bytes = 0 if force_cpu else available_cuda_bytes(torch)
    available_ram = psutil.virtual_memory().available
    policy = choose_memory_policy(kind, free_bytes, available_ram, force_cpu=force_cpu,
                                  reserve_bytes=reserve_bytes, prefer_bfloat16=prefer_bfloat16)
    report_memory_policy(emit, kind, policy, free_bytes, available_ram)
    factory = qwen_asr.Qwen3ASRModel if kind == 'asr' else qwen_asr.Qwen3ForcedAligner
    kwargs = model_load_kwargs(torch, policy)
    if kind == 'asr':
        kwargs.update(max_inference_batch_size=1, max_new_tokens=4096)
    try:
        model = factory.from_pretrained(str(directory), **kwargs)
        model.local_memory_policy = dict(policy)
        return model
    except RuntimeError as error:
        if not is_cuda_oom(error) or policy['mode'] == 'cpu':
            raise
        # Retry once on CPU if another application consumed the measured budget.
        log(f'{kind}: GPU memory changed during loading; retrying on CPU.')
    free_gpu()
    return load_speech_model(kind, emit, force_cpu=True, asr_key=asr_key, reserve_bytes=reserve_bytes,
                             prefer_bfloat16=prefer_bfloat16)


def load_forced_aligner(emit=None, *, force_cpu=False, reserve_bytes=None, prefer_bfloat16=False):
    if APPLE:
        return engines.MlxAligner()
    return load_speech_model('aligner', emit, force_cpu=force_cpu, reserve_bytes=reserve_bytes,
                            prefer_bfloat16=prefer_bfloat16)


def load_asr(emit=None, *, force_cpu=False, asr_key=QWEN):
    if APPLE or asr_key == WHISPER:
        path = require_recognizer(ROOT, asr_key)
        try:
            return engines.alternate(asr_key, path, force_cpu)
        except RuntimeError as err:
            if force_cpu or not is_cuda_oom(err):
                raise
        free_gpu()
        return engines.alternate(asr_key, path, True)
    model = load_speech_model('asr', emit, force_cpu=force_cpu, asr_key=asr_key)
    try:
        # Allocate the aligner only after ASR, keeping generation headroom free.
        policy = model.local_memory_policy
        compact_cpu = policy['mode'] == 'cpu' and policy['dtype'] == 'bfloat16'
        model.alignment_deferred = compact_cpu
        if compact_cpu:
            # The two CPU models must never be resident together under RAM pressure.
            model.forced_aligner = None
            return model
        model.forced_aligner = load_forced_aligner(emit, force_cpu=force_cpu, reserve_bytes=int(1.5 * GIB),
                                                   prefer_bfloat16=compact_cpu)
        return model
    except (ImportError, ValueError, OSError, RuntimeError) as err:
        log(f'Loading the aligner separately: {err}')
        model.forced_aligner = None
        model.alignment_deferred = True
        return model


def aligned_items(result, offset, duration, language, speaker=None, segment_id=None):
    words = []
    for item in result:
        start = max(0.0, offset + float(item.start_time))
        end = min(duration, offset + float(item.end_time))
        if end >= start and item.text.strip():
            word = {'start': round(start, 3), 'end': round(end, 3), 'text': item.text, 'language': language}
            if speaker is not None:
                word['speaker'] = speaker
            if segment_id is not None:
                word['segment_id'] = segment_id
            words.append(word)
    return words


def quiet_background(chunk):
    """Skip near-silence and steady low-level noise, keeping even brief speech peaks.

    The HK recognizer can invent phrases on room tone. Work on 20 ms frames at
    16 kHz, without trimming any chunk or shifting its recording-wide offset.
    """
    import numpy as np
    if np.max(np.abs(chunk)) < 1e-4:
        return True
    if len(chunk) < 8000:
        return False
    # Include the partial last frame by overlapping the last full window.
    frames = chunk[:len(chunk) // 320 * 320].reshape(-1, 320)
    energy = np.mean(np.square(frames), axis=1)
    peak = max(float(energy.max()), float(np.mean(np.square(chunk[-320:]))))
    return peak < 0.008 ** 2 and peak < 2.0 * float(np.median(energy))


def recognize(samples, language, folder, context='', emit=None, *, model=None, splitter=None,
              model_choice=AUTO, job=None):
    """Recognize in order. A durable per-part record precedes each alignment attempt.

    Standalone callers get strict alignment. Project runs also preserve and expose
    partially aligned transcripts and can resume a matching interrupted pass.
    """
    import numpy as np
    from cantonese import traditional
    language = canonical_language(language)
    asr_key = resolve_model(language, model_choice)
    engines.check_context(asr_key, context)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    owns_model = model is None
    if splitter is None:
        if APPLE or asr_key == WHISPER:
            splitter = engines.split
        else:
            from qwen_asr.inference.utils import split_audio_into_chunks
            splitter = split_audio_into_chunks
    chunks = splitter(samples, 16000, max_chunk_sec=25.0 if asr_key == WHISPER else 30.0,
                      search_expand_sec=2.0)
    duration, aligner = len(samples) / 16000, None
    signature = job.get('signature') if job else None
    manifest = folder / 'progress.json'
    parts = {}
    if signature and manifest.is_file():
        try:
            previous = json.loads(manifest.read_text('utf-8'))
            if previous.get('signature') == signature and previous.get('total_parts') == len(chunks):
                parts = {p['part']: p for p in previous['parts']}
        except (ValueError, KeyError, TypeError):
            log('Incomplete checkpoint. Restarting recognition safely.')
    completed = set()
    warnings = []

    def checkpoint(phase):
        rows = [parts[key] for key in sorted(parts)]
        found = [p for p in rows if not p.get('silent')]
        texts = [p['raw'] for p in found]
        raw_text = '\n'.join(texts)
        from project_store import _atomic_text
        _atomic_text(folder / 'recognized.txt', raw_text + '\n')
        atomic_json(manifest, dict(signature=signature, completed_parts=len(completed), phase=phase,
                    recognized_parts=len(rows), total_parts=len(chunks), parts=rows, text=raw_text,
                    languages=[p['language'] for p in found],
                    recognized_chunks=[{key: p[key] for key in ('part','offset_seconds','text','language')}
                                       for p in found], warnings=warnings))

    def try_align(owner, part, chunk):
        nonlocal aligner
        offset, detected = part['offset_seconds'], part['language']
        index = part['part']
        emit_progress(emit, 'aligning', current=index, total=len(chunks), language=detected)
        try:
            if owner is None and aligner is None:
                aligner = (load_forced_aligner(emit, force_cpu=True, prefer_bfloat16=True)
                           if cpu_deferred else load_forced_aligner(emit))
            def do_align():
                engine = owner.forced_aligner if owner is not None else aligner
                return engine.align(audio=(chunk,16000), language=detected, text=part['text'])[0]
            try:
                aligned = do_align()
            except RuntimeError as err:
                if not owns_model or not is_cuda_oom(err):
                    raise
                if owner is not None:
                    owner.forced_aligner = None
                else:
                    aligner = None
                retry = True
            else:
                retry = False
            if retry:
                free_gpu()
                replacement = load_forced_aligner(emit, force_cpu=True)
                if owner is not None:
                    owner.forced_aligner = replacement
                else:
                    aligner = replacement
                aligned = do_align()
            items = aligned_items(aligned, offset, min(duration, offset+len(chunk)/16000), detected)
            if not items or not any(w['end'] > w['start'] for w in items):
                raise ValueError('The aligner returned no usable word timings.')
            part['words'] = items
        except (RuntimeError, ValueError, OSError, ImportError) as err:
            if job is None:
                raise
            log(f'Part {index} retained without alignment: {err}')
            warnings.append({'part':index, 'reason':'alignment_failed'})
            part['approximate'] = True
        completed.add(index)
        checkpoint('aligning')

    pending, cpu_deferred = [], False
    try:
        for index, (chunk, offset) in enumerate(chunks, 1):
            emit_progress(emit, 'transcribing', current=index, total=len(chunks), offset_seconds=offset)
            part = parts.get(index)
            if part and (part['offset_seconds'] != offset or part['samples'] != len(chunk)):
                raise RuntimeError('The audio chunk layout changed. Start a new project.')
            if part and (part.get('silent') or part.get('words') or not part.get('text','').strip()):
                completed.add(index)
                continue
            if not part:
                part = dict(part=index, offset_seconds=offset, samples=len(chunk))
                if (len(chunk) == 0 or float(np.max(np.abs(chunk))) < 1e-5
                        or (asr_key == HK and quiet_background(chunk))):
                    part['silent'] = True
                    parts[index] = part
                    completed.add(index)
                    checkpoint('transcribing')
                    continue
                if model is None:
                    emit_progress(emit, 'loading_models', message=f'Loading {ASR_NAMES[asr_key]}',
                                  asr_model=ASR_REPOS[asr_key])
                    model = load_asr(emit, asr_key=asr_key)
                try:
                    result = engines.infer(model, chunk, language, context)
                except RuntimeError as error:
                    if not owns_model or not is_cuda_oom(error):
                        raise
                    retry = True
                else:
                    retry = False
                if retry:
                    model = None
                    free_gpu()
                    model = load_asr(emit, force_cpu=True, asr_key=asr_key)
                    result = engines.infer(model, chunk, language, context)
                detected = language or engines.language_of(result.language)
                corrected = (traditional(result.text, detected)
                             if job is not None and job.get('script', 'hk') == 'hk' else result.text)
                part.update(raw=result.text, text=corrected, language=detected)
                parts[index] = part
                checkpoint('transcribing')
            if not part['text'].strip():
                completed.add(index)
                continue
            detected = part['language']
            if detected not in ALIGNMENT_LANGUAGES:
                if job is None:
                    raise UnsupportedAlignmentError(
                        f'Recognized {detected}, unsupported by the aligner. See recognized.txt.')
                part['approximate'] = True
                warnings.append({'part':index, 'reason':'unsupported_alignment', 'language':detected})
                completed.add(index)
                continue
            part.pop('approximate', None)
            if model is None or getattr(model, 'alignment_deferred', False):
                pending.append((part, chunk))
                cpu_deferred |= model is not None and not APPLE and asr_key != WHISPER
                continue
            try_align(model, part, chunk)
        if pending:
            model = None
            free_gpu()
            for part, chunk in pending:
                try_align(None, part, chunk)
        checkpoint('completed')
        found = [parts[k] for k in sorted(parts) if not parts[k].get('silent')]
        if job is not None:
            job.update(parts=found, warnings=warnings)
        return ('\n'.join(p['text'] for p in found), [p['language'] for p in found],
                [w for p in found for w in p.get('words', [])])
    finally:
        if owns_model:
            model = aligner = None
            free_gpu()


def make_segments(words):
    """Group by speaker and language and associate every retained word with an ID."""
    groups, current, members = [], None, []
    def flush():
        nonlocal current, members
        if current is None:
            return
        if current['end'] > current['start']:
            current['id'] = f's{len(groups) + 1:06d}'
            current['text'] = join_units([word['text'] for word in members])
            for word in members:
                word['segment_id'] = current['id']
            groups.append(current)
        current, members = None, []
    for word in words:
        if (current is None or word['speaker'] != current['speaker']
                or word.get('language') != current['language']
                or word['start'] - current['end'] > 1.0
                or word['end'] - current['start'] > 6.0
                or len(join_units([w['text'] for w in members] + [word['text']])) > 90):
            flush()
            current = {'start': word['start'], 'end': word['end'],
                       'speaker': word['speaker'], 'language': word.get('language', 'English')}
            members = [word]
        else:
            current['end'] = max(current['end'], word['end'])
            members.append(word)
    flush()
    return groups


def decode_recording(source, destination):
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('FFmpeg is unavailable. Run Check-Setup and check PATH.')
    completed = subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
                 '-protocol_whitelist', 'file,pipe', '-i', str(Path(source).resolve()),
                 '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(destination)],
                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    if completed.returncode:
        detail = completed.stderr.decode('utf-8', errors='replace').strip()
        raise RuntimeError('The recording could not be decoded. Check that it contains a readable audio track. ' + detail[-1200:])


def runner_identity(kind):
    import psutil
    return {'pid': os.getpid(), 'started': psutil.Process().create_time(), 'kind': kind}


def _retain_punctuation(groups, raw):
    """Use source spans for all displayed text, even when the aligner changes case."""
    if not groups:
        return False
    if len(groups) == 1:
        groups[0]['text'] = raw
        return True
    # Match character indices, never offsets into a casefolded string (e.g. ß).
    chars = [(char.casefold(), i) for i, char in enumerate(raw) if char.isalnum()]
    offset = 0
    boundaries = [0]
    for n, group in enumerate(groups):
        first = None
        for char in group['text']:
            if not char.isalnum():
                continue
            while offset < len(chars) and chars[offset][0] != char.casefold():
                offset += 1
            if offset == len(chars):
                return False
            if first is None:
                first = chars[offset][1]
            offset += 1
        if first is None:
            return False
        if n:
            boundaries.append(first)
    boundaries.append(len(raw))
    for group, start, end in zip(groups, boundaries, boundaries[1:]):
        group['text'] = raw[start:end].strip()
    return True


def build_sections(parts, words, duration, turns):
    if not parts:
        return make_segments(words)
    sections = []
    for part in parts:
        members = part.get('words', [])
        groups = make_segments(members)
        # A failed mapping must never replace recognized text with incomplete
        # aligner tokens. Keep the part editable and explicitly approximate.
        if not _retain_punctuation(groups, part['text']):
            for word in members:
                word.pop('segment_id', None)
            start = round(part['offset_seconds'], 3)
            end = min(duration, round(part['offset_seconds'] + part['samples'] / 16000, 3))
            if part['text'].strip() and end > start:
                groups = [dict(start=start, end=end, language=part['language'], text=part['text'],
                               timing='approximate', speaker='Unlabeled')]
                if turns:
                    label_words(groups, turns)
            else:
                groups = []
        replacements = {}
        for group in groups:
            if sections and group['start'] < sections[-1]['end']:
                group['start'] = sections[-1]['end']
            if group['end'] <= group['start'] and sections:
                if group.get('id'):
                    replacements[group['id']] = sections[-1]
                sections[-1]['text'] = join_units([sections[-1]['text'], group['text']])
                continue
            sid = f's{len(sections)+1:06d}'
            if group.get('id'):
                replacements[group['id']] = group
            group['id'] = sid
            sections.append(group)
        for word in members:
            section = replacements.get(word.get('segment_id'))
            if section:
                # The aligner may put overlapping words on opposite sides of a
                # speaker change. Bound both ends to the actual review interval.
                lo, hi = section['start'], section['end']
                word.update(segment_id=section['id'], speaker=section['speaker'],
                            start=min(hi, max(lo, word['start'])), end=min(hi, max(lo, word['end'])))
            else:
                word.pop('segment_id', None)
    return sections


def _fingerprint(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _checkpoint(path):
    """Corrupt or incomplete checkpoints are disposable. Project revisions are not."""
    try:
        value = json.loads(path.read_text('utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _prepare(source, review, folder, emit):
    state = folder / 'decoded.json'
    fingerprint = _fingerprint(source)
    if state.is_file() and review.is_file():
        doc = _checkpoint(state)
        if doc.get('source') == fingerprint and _fingerprint(review) == doc.get('audio'):
            return doc['audio']
    emit_progress(emit, 'decoding', message='Preparing review audio')
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / 'review.wav'
        decode_recording(source, path)
        path.replace(review)
    digest = _fingerprint(review)
    atomic_json(state, dict(source=fingerprint, audio=digest))
    return digest


def run_project(store, project_id, emit=None, *, job_id=None):
    """Common CLI and UI pipeline, with identity-bound preparation and model checkpoints."""
    import soundfile as sf
    project = store.load(project_id)
    if project.get('result') is not None:
        raise ValueError('This project already has a transcript. Create a new project to compare models.')
    if project.get('status') in ('running','queued','realigning') and (
            not job_id or project.get('active_job_id') != job_id):
        raise RuntimeError('Another worker owns this project.')
    options = project['options']
    language = canonical_language(options.get('language'))
    asr_key = resolve_model(language, options.get('model', AUTO))
    context = options.get('context', '')
    engines.check_context(asr_key, context)
    speakers = options.get('speakers') if options.get('separate_speakers', True) else None
    if speakers is not None and (isinstance(speakers, bool) or int(speakers) != speakers or speakers < 1):
        raise ValueError('The number of speakers must be a positive whole number.')
    started = time.monotonic()
    folder = store.project_dir(project_id)
    store.claim(project_id, 'running', job_id, runner_identity('transcribe'), project['revision'])
    try:
        log(f'Transcription model: {ASR_NAMES[asr_key]} ({ASR_REPOS[asr_key]})')
        emit_progress(emit, 'preparing', message='Preparing recording', asr_model=ASR_REPOS[asr_key])
        review = folder / 'review.wav'
        digest = _prepare(Path(project['source_path']), review, folder, emit)
        samples, sample_rate = sf.read(review, dtype='float32')
        if not len(samples) or sample_rate != 16000:
            raise RuntimeError('The recording contains no usable audio.')
        duration = len(samples) / sample_rate
        store.set_audio(project_id, review, duration)
        info = engines.provenance(asr_key)
        signature = hashlib.sha256(json.dumps([2, options, digest, info, CATALOG[ALIGNER_REPO]['revision']],
                                              sort_keys=True).encode()).hexdigest()
        job = dict(signature=signature, script=options.get('script', 'hk'))
        with gpu_session(emit):
            if not APPLE:
                import torch
                if not torch.cuda.is_available():
                    raise RuntimeError('Your NVIDIA GPU is unavailable. Run Check-Setup.cmd.')
            turns = []
            if options.get('separate_speakers', True):
                emit_progress(emit, 'diarization', message='Finding speakers')
                key = [digest, speakers, CATALOG[SPEAKER_REPO]['revision']]
                status = folder / 'diarized.json'
                existing = _checkpoint(status)
                if existing.get('key') == key and isinstance(existing.get('turns'), list):
                    turns = existing['turns']
                else:
                    turns = diarize_isolated(review, speakers, folder)
                    atomic_json(status, {'key':key, 'turns':turns})
            atomic_json(folder / 'speaker_turns.json', turns)
            text, languages, words = recognize(samples, language, folder, context=context, emit=emit,
                                                model_choice=asr_key, job=job)
        words.sort(key=lambda word: (word['start'], word['end']))
        if options.get('separate_speakers', True):
            label_words(words, turns)
        else:
            for word in words:
                word['speaker'] = 'Unlabeled'
        parts = job.get('parts', [])
        segments = build_sections(parts, words, round(duration,3), turns)
        words = [word for word in words if word.get('segment_id')]
        raw = '\n'.join(p['raw'] for p in parts) if parts else text
        result = {'source': str(project['source_path']), 'duration_seconds': round(duration, 3),
                  'languages': sorted(set(languages)), 'text': text, 'words': words, 'segments': segments,
                  'raw_text':raw, 'normalized_text':text, 'warnings':job.get('warnings', []), 'provenance':info,
                  'speaker_turns': turns, 'options': options,
                  'models': [ASR_REPOS[asr_key]] + ([ALIGNER_REPO] if words else []) +
                            ([SPEAKER_REPO] if options.get('separate_speakers', True) else []),
                  'elapsed_seconds': round(time.monotonic() - started, 2)}
        emit_progress(emit, 'saving', message='Saving transcript')
        finished = store.finish_transcription(project_id, result, expected_revision=project['revision'], job_id=job_id)
        try:
            (folder / 'progress.json').unlink(missing_ok=True)
        except OSError:
            log('Could not clear obsolete progress. The saved project is complete.')
        return finished
    except BaseException as error:
        store.update_job_status(project_id, 'cancelled' if isinstance(error, KeyboardInterrupt) else 'failed',
                                job_id, project.get('revision', 0), error=str(error))
        raise


def realign_project(store, project_id, expected_revision, emit=None, *, job_id=None):
    """Realign all changed sections against their selected intervals, atomically."""
    import soundfile as sf
    project = store.load(project_id)
    if project['revision'] != expected_revision:
        from project_store import ConflictError
        raise ConflictError('This project changed in another window. Reload it before updating timestamps.')
    dirty = set(project.get('needs_realign', []))
    if not dirty:
        return project
    sections = [segment for segment in project['result']['segments'] if segment['id'] in dirty]
    for segment in sections:
        if segment['end'] - segment['start'] > 180:
            raise ValueError('Shorten each section to 180 seconds or less before updating timestamps.')
        normalize_language(segment.get('language') or project['options'].get('language'))
    store.claim(project_id, 'realigning', job_id, runner_identity('realign'), expected_revision)
    partial = store.project_dir(project_id) / 'realign-progress.json'
    try:
        # A partial pass is never displayed as saved word data. Reuse requires
        # identical input audio, aligner build, intervals, text and revision.
        signature = hashlib.sha256(json.dumps([
            project_id, expected_revision, _fingerprint(Path(project['review_path'])),
            ALIGNER_REPO, CATALOG[ALIGNER_REPO]['revision'], sections
        ], sort_keys=True).encode()).hexdigest()
        previous = _checkpoint(partial)
        alignments = previous.get('alignments', {}) if previous.get('signature') == signature else {}
        if not isinstance(alignments, dict) or not set(alignments) <= dirty:
            alignments = {}
        with gpu_session(emit):
            import torch
            if not APPLE and not torch.cuda.is_available():
                raise RuntimeError('Your NVIDIA GPU is unavailable. Run Check-Setup.cmd.')
            model = None
            try:
                with sf.SoundFile(project['review_path']) as audio:
                    for index, segment in enumerate(sections, 1):
                        if segment['id'] in alignments:
                            continue
                        if model is None and segment['text'].strip():
                            emit_progress(emit, 'loading_models', message='Loading the forced aligner')
                            model = load_forced_aligner(emit)
                        emit_progress(emit, 'aligning', current=index, total=len(sections), segment_id=segment['id'])
                        if not segment['text'].strip():
                            alignments[segment['id']] = []
                            continue
                        audio.seek(round(segment['start'] * audio.samplerate))
                        samples = audio.read(round((segment['end'] - segment['start']) * audio.samplerate), dtype='float32')
                        language = normalize_language(segment.get('language') or project['options'].get('language'))
                        if language is None:
                            raise ValueError('This section has no supported language. Choose the spoken language and transcribe again.')
                        try:
                            aligned = model.align(audio=(samples, audio.samplerate), text=segment['text'], language=language)[0]
                        except RuntimeError as error:
                            if not is_cuda_oom(error):
                                raise
                            log('GPU memory changed during realignment; retrying this section on CPU.')
                            retry_on_cpu = True
                        else:
                            retry_on_cpu = False
                        if retry_on_cpu:
                            model = None
                            free_gpu()
                            model = load_forced_aligner(emit, force_cpu=True)
                            aligned = model.align(audio=(samples, audio.samplerate), text=segment['text'], language=language)[0]
                        alignments[segment['id']] = aligned_items(aligned, segment['start'], segment['end'], language,
                                                                   segment['speaker'], segment['id'])
                        if not alignments[segment['id']]:
                            raise RuntimeError('The edited section could not be aligned. Check its words and time range.')
                        atomic_json(partial, dict(signature=signature, alignments=alignments))
            finally:
                del model
                free_gpu()
        emit_progress(emit, 'saving', message='Saving updated word timestamps')
        finished = store.commit_alignment(project_id, expected_revision, alignments, job_id=job_id)
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            log('Could not clear obsolete alignment progress. It will be ignored.')
        return finished
    except BaseException as error:
        store.update_job_status(project_id, 'cancelled' if isinstance(error, KeyboardInterrupt) else 'failed',
                                job_id, expected_revision, error=str(error))
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('recording', nargs='*', help='One or more local files. Opens a picker if omitted.')
    parser.add_argument('--language', default=DEFAULT_LANGUAGE, help='Spoken language (default Cantonese), or auto')
    parser.add_argument('--model', choices=MODEL_CHOICES, default=AUTO)
    parser.add_argument('--context', default='', help='Names, vocabulary and background to guide recognition')
    parser.add_argument('--script', choices=('hk','original'), default='hk')
    parser.add_argument('--speakers', type=int, default=None)
    parser.add_argument('--output-dir', help='Parent folder for projects and explicitly requested exports')
    parser.add_argument('--skip-diarization', action='store_true')
    parser.add_argument('--resume', metavar='PROJECT_ID', help='Resume a project using its original options')
    parser.add_argument('--export', default='', help='Comma-separated export formats, e.g. docx,pdf,xlsx')
    parser.add_argument('--export-project', metavar='PROJECT_ID', help='Export an existing saved revision')
    parser.add_argument('--include-audio', action='store_true', help='Include review audio in a portable project')
    parser.add_argument('--title', default='')
    parser.add_argument('--heading-language', choices=['en','zh-Hant'], default='en')
    args = parser.parse_args()
    from project_store import ProjectStore
    from exports import FORMATS, export
    store = ProjectStore(Path(args.output_dir).resolve()) if args.output_dir else ProjectStore()
    formats = [f.strip().lower() for f in args.export.split(',') if f.strip()]
    if any(f not in FORMATS for f in formats):
        parser.error('Choose formats from ' + ', '.join(FORMATS))
    if args.export_project and not formats:
        parser.error('Use --export with --export-project.')
    if sum(bool(item) for item in (args.resume, args.recording, args.export_project)) > 1:
        parser.error('Choose files, --resume or --export-project.')
    if args.speakers is not None and args.speakers < 1:
        parser.error('--speakers must be at least 1')
    if not (args.resume or args.export_project):
        try:
            language = canonical_language(args.language) or 'auto'
            key = resolve_model(language, args.model)
            require_recognizer(ROOT, key)
            engines.check_context(key, args.context)
        except (ValueError, RuntimeError) as error:
            parser.error(str(error))
        if not args.recording:
            import tkinter as tk
            from tkinter import filedialog
            window = tk.Tk()
            window.withdraw()
            args.recording = filedialog.askopenfilenames(title='Choose audio or video',
                filetypes=[('Audio or video',' '.join('*.'+x for x in MEDIA)), ('All files','*.*')])
            window.destroy()
            if not args.recording:
                return

    def cli_progress(stage, **fields):
        detail = fields.get('message') or stage.replace('_', ' ').capitalize()
        if fields.get('total'):
            detail += f" {fields.get('current', 0)}/{fields['total']}"
        log(detail)

    failures = 0
    for name in args.recording or [None]:
        try:
            if name:
                media = Path(name).expanduser().resolve()
                if not media.is_file() or media.suffix.lower().lstrip('.') not in MEDIA:
                    raise ValueError(f'Unsupported or missing input: {name}')
                project = store.create(media, {'language':language, 'model':args.model, 'script':args.script,
                                         'context':args.context, 'separate_speakers':not args.skip_diarization,
                                         'speakers':args.speakers if not args.skip_diarization else None})
            else:
                project = store.load(args.resume or args.export_project)
            pid = project['id']
            log(f'Output folder: {store.project_dir(pid)}')
            if not args.export_project:
                log('Processing locally. Your recording will not be uploaded.')
                run_project(store, pid, cli_progress)
            if formats:
                dest = export(store, pid, store.load(pid)['revision'], formats, store.root / 'Exports',
                              title=args.title, locale=args.heading_language, audio=args.include_audio)
                log(f'Exported {dest}')
            else:
                paths = store.export_paths(pid)
                log(f'Finished. Open {paths.get("transcript") or paths["speakers"]}')
        except Exception as error:
            failures += 1
            if len(args.recording) <= 1:
                raise
            log(f'Failed: {name}: {error}')
    if failures:
        raise SystemExit(f'{failures} files failed. Completed projects were saved.')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--diarize-request':
        raise SystemExit(diarization_worker(sys.argv[2]))
    try:
        main()
    except KeyboardInterrupt:
        log('Stopped. Completed chunks have been kept.')
        sys.exit(130)
    except Exception as error:
        log(f'ERROR: {error}')
        if os.environ.get('QWEN_DEBUG') == '1':
            import traceback
            traceback.print_exc()
        sys.exit(1)
