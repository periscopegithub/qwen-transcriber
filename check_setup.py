"""Check imports, CUDA, and offline loading of both recognizers and their helpers."""
import argparse
import importlib.metadata
import json
import os
import shutil
from pathlib import Path

from asr_models import ALIGNER_REPO, ASR_REPOS, HK, HK_FILES, SPEAKER_REPO, model_folder

ROOT = Path(__file__).resolve().parent
from local_runtime import configure
configure()
os.environ['HF_HOME'] = str(ROOT / 'runtime' / 'huggingface')
os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'
os.environ['PYANNOTE_METRICS_ENABLED'] = '0'
os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
os.environ['DO_NOT_TRACK'] = '1'

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--load-models', action='store_true')
    args = parser.parse_args()
    import torch
    import torchaudio
    try:
        import torchcodec
        codec_available = True
    except (ImportError, RuntimeError, OSError):
        codec_available = False
    from qwen_asr import Qwen3ASRModel
    from pyannote.audio import Pipeline
    report = {'versions': {name: importlib.metadata.version(name) for name in
              ['torch', 'torchaudio', 'torchcodec', 'qwen-asr', 'transformers', 'pyannote.audio']},
              'ffmpeg': shutil.which('ffmpeg'), 'cuda_available': torch.cuda.is_available(),
              'gpu': torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
              'application_audio_decoding': 'Local FFmpeg, passed to pyannote as an in-memory waveform',
              'optional_torchcodec_file_reader_available': codec_available,
              'models': {}}
    if not report['cuda_available']:
        raise RuntimeError('CUDA is not available.')
    # Run an actual GPU operation, not just a driver-presence check.
    tensor = torch.ones((32, 32), device='cuda', dtype=torch.bfloat16)
    report['gpu_computation_ok'] = (tensor @ tensor).float().mean().item() == 32.0
    for repo in [*ASR_REPOS.values(), ALIGNER_REPO, SPEAKER_REPO]:
        name = model_folder(repo)
        path = ROOT / 'models' / name
        if repo == ASR_REPOS[HK]:
            files = HK_FILES
        elif repo == SPEAKER_REPO:
            files = ('config.yaml', 'embedding/pytorch_model.bin', 'segmentation/pytorch_model.bin')
        elif (path / 'model.safetensors.index.json').is_file():
            index = json.loads((path / 'model.safetensors.index.json').read_text(encoding='utf-8'))
            files = ('config.json', *set(index['weight_map'].values()))
        else:
            files = ('config.json', 'model.safetensors')
        report['models'][name] = all((path / file).is_file() for file in files)
    if args.load_models and all(report['models'].values()):
        from transcribe import free_gpu, gpu_session
        with gpu_session():
            pipeline = Pipeline.from_pretrained(ROOT / 'models' / model_folder(SPEAKER_REPO))
            pipeline.to(torch.device('cuda'))
            del pipeline
            free_gpu()
            for repo in ASR_REPOS.values():
                print(f'Checking {repo} offline...', flush=True)
                model = Qwen3ASRModel.from_pretrained(
                    str(ROOT / 'models' / model_folder(repo)), dtype=torch.bfloat16,
                    device_map='cuda:0', attn_implementation='sdpa', max_inference_batch_size=1,
                    forced_aligner=str(ROOT / 'models' / model_folder(ALIGNER_REPO)),
                    forced_aligner_kwargs={'dtype': torch.bfloat16, 'device_map': 'cuda:0', 'attn_implementation': 'sdpa'})
                del model
                free_gpu()
            report['offline_model_loading_ok'] = True
    print(json.dumps(report, indent=2))
    (ROOT / 'setup-status.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    if not all(report['models'].values()):
        raise SystemExit('Models are incomplete. Run Download-Models.cmd after HuggingFace-Login.cmd.')

if __name__ == '__main__':
    main()
