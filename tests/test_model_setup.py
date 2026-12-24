"""Verify the model installer without network access or GPU work."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import download_models
from asr_models import (ALIGNER_REPO, ASR_REPOS, HK, HK_FILES, HK_REVISION,
                        QWEN, SPEAKER_REPO, model_folder)


class ModelSetupTests(unittest.TestCase):
    def test_all_includes_both_models_and_legacy_downloads_keep_their_scope(self):
        plan = download_models.download_plan
        self.assertEqual(plan('all'), [ASR_REPOS[QWEN], ASR_REPOS[HK], ALIGNER_REPO, SPEAKER_REPO])
        self.assertEqual(plan('asr'), [ASR_REPOS[QWEN]])
        self.assertEqual(plan('qwen'), [ASR_REPOS[QWEN], ALIGNER_REPO])
        self.assertEqual(plan(HK), [ASR_REPOS[HK]])

    def test_hk_upgrade_is_pinned_token_free_and_preserves_original(self):
        def fake_download(repo, *, local_dir, **kwargs):
            self.assertEqual(repo, ASR_REPOS[HK])
            self.assertEqual(local_dir.name, model_folder(repo))
            self.assertIs(kwargs['token'], False)
            self.assertEqual(kwargs['revision'], HK_REVISION)
            self.assertFalse(kwargs['force_download'])
            self.assertEqual(kwargs['allow_patterns'], list(HK_FILES))
            self.assertEqual([x for x in HK_FILES if x.endswith('.safetensors')], ['model.safetensors'])
            self.assertFalse(any('/' in x for x in HK_FILES))
            local_dir.mkdir()
            for name in HK_FILES:
                (local_dir / name).write_bytes(b'fixture')

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'models').mkdir()
            manifest = root / 'models' / 'revisions.json'
            manifest.write_text(json.dumps({ASR_REPOS[QWEN]:'old'}),encoding='utf-8')
            hub = Mock()
            hub.snapshot_download.side_effect = fake_download
            with patch.dict(sys.modules, {'huggingface_hub':hub}), \
                    patch.object(download_models, 'ROOT', root), \
                    patch.object(download_models, 'configure'), \
                    patch.object(download_models, 'HK_WEIGHT_SHA256',hashlib.sha256(b'fixture').hexdigest()), \
                    patch.object(sys, 'argv',['download_models.py','--only',HK]), \
                    patch.dict(download_models.os.environ):
                download_models.main()
            hub.HfApi.assert_not_called()
            hub.snapshot_download.assert_called_once()
            self.assertEqual(json.loads(manifest.read_text()),{ASR_REPOS[QWEN]:'old',ASR_REPOS[HK]:HK_REVISION})

    def test_incomplete_or_corrupt_weights_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)
            with self.assertRaisesRegex(RuntimeError,'incomplete'):
                download_models.verify_hk(target)
            for name in HK_FILES:
                (target / name).write_bytes(b'broken')
            with self.assertRaisesRegex(RuntimeError,'failed verification'):
                download_models.verify_hk(target)
