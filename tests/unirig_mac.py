"""Standard-library checks for Mac capability polling and offline setup."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import hashlib
import os
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import mac_unirig as runtime
from installer import install_unirig_mac as setup


class UniRigMac(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name) / 'runtime with spaces'
        self.folder = Path(temp.name) / 'weights with spaces'
        self.folder.mkdir()
        self.enterContext(patch.dict(os.environ, TRELLIS_UNIRIG_HOME=str(home),
                                     TRELLIS_UNIRIG_WEIGHTS=str(self.folder)))
        self.enterContext(patch.object(runtime, 'supported', return_value=True))
        self.files = {name: (3, hashlib.sha256(b'abc').hexdigest()) for name in runtime.WEIGHTS}
        self.enterContext(patch.object(runtime, 'WEIGHTS', self.files))
        self.enterContext(patch.object(setup, 'WEIGHTS', self.files))
        self.runtime, weights = runtime.paths()
        self.assertEqual(self.folder, weights)

    def fake_install(self):
        for relative in ['.venv/bin/python', 'unirig/direct.py', 'ready']:
            file = self.runtime / relative
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()
        python = self.runtime / '.venv/bin/python'
        python.chmod(0o700)
        for name in self.files:
            (self.folder / name).write_bytes(b'abc')
        return python

    def test_isolated_command(self):
        job = self.folder / 'example job'
        self.assertFalse(runtime.availability()['ready'])
        self.assertFalse(self.runtime.exists())
        python = self.fake_install()
        with patch('subprocess.run', side_effect=AssertionError('polling started a subprocess')):
            self.assertTrue(runtime.availability()['ready'])
            self.assertEqual(runtime.command_for_job(job),
                             [str(python), '-I', '-u', str(runtime.ENTRY), str(job.resolve()), str(self.folder)])
        self.assertNotIn('torch', sys.modules)
        self.assertNotIn('unirig', sys.modules)

    def test_missing_or_truncated_weights(self):
        self.fake_install()
        bad = self.folder / 'skin.safetensors'
        bad.write_bytes(b'a')
        with self.assertRaisesRegex(RuntimeError, 'skin.safetensors'):
            runtime.command_for_job(self.folder)
        bad.unlink()
        self.assertFalse(runtime.availability()['ready'])

    def test_wrong_digest_never_overwrites_existing_file(self):
        self.fake_install()
        bad = self.folder / 'skeleton.safetensors'
        bad.write_bytes(b'bad')
        with patch.object(setup, 'download', side_effect=AssertionError('unexpected network')):
            with self.assertRaisesRegex(ValueError, 'Checksum'):
                setup.check_weights(self.folder, fetch=True)
        self.assertEqual(bad.read_bytes(), b'bad')

    def test_corrupt_archive_rejected_before_patch(self):
        archive = self.folder / 'source.tar.gz'
        archive.write_bytes(b'not an archive')
        with self.assertRaisesRegex(ValueError, 'Checksum'):
            setup.prepare_package(self.folder, archive)
        self.assertFalse((self.folder / 'unirig').exists())

    def test_invalid_path_and_unsupported_architecture(self):
        self.fake_install()
        with patch.dict(os.environ, TRELLIS_UNIRIG_HOME='relative'):
            self.assertFalse(runtime.availability()['ready'])
        with patch.object(runtime, 'supported', return_value=False):
            self.assertFalse(runtime.availability()['ready'])


if __name__ == '__main__':
    unittest.main()
