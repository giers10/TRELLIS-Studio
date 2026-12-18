"""Platform checks for the macOS Workshop source preview. No setup writes or downloads."""
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from installer import setup
import studio_import


class WorkshopChecks(TestCase):
    def test_arm_workshop_uses_the_existing_cpu_install(self):
        with patch.object(sys, 'platform', 'darwin'), \
             patch.object(setup.platform, 'machine', return_value='arm64'), \
             patch.object(sys, 'argv', ['setup.py','--workshop-only','--uv',sys.executable]), \
             patch.object(setup, 'select_gpu'), patch.object(setup, 'forward_gpu_to_wsl'), \
             patch.object(setup, 'bundled_web', return_value=True), \
             patch.object(setup, 'install_workshop') as install, \
             patch.object(setup, 'download_assets') as download, \
             patch.dict(setup.os.environ):
            setup.main()
            install.assert_called_once_with(Path(sys.executable))
            download.assert_not_called()

    def test_verification_does_not_run_cuda_or_install_rigging(self):
        with patch.object(sys, 'platform', 'darwin'), \
             patch.object(setup.platform, 'machine', return_value='arm64'), \
             patch.object(sys, 'argv', ['setup.py','--workshop-only','--verify-only']), \
             patch.object(setup, 'select_gpu'), patch.object(setup, 'forward_gpu_to_wsl'), \
             patch.object(setup, 'verify') as verify, patch.object(setup, 'install_workshop') as install:
            setup.main()
            verify.assert_called_once_with(False, True)
            install.assert_not_called()

    def test_apple_silicon_scope(self):
        with patch.object(sys, 'platform', 'darwin'):
            for arch, workshop in [('arm64',False), ('x86_64',True), ('x86_64',False)]:
                with self.subTest(arch=arch, workshop=workshop), patch.object(setup.platform, 'machine', return_value=arch):
                    with self.assertRaisesRegex(RuntimeError,'workshop-only'):
                        setup.check_platform(workshop)

    def test_windows_and_linux(self):
        for windows, platform, arch in [(True,'win32','AMD64'), (False,'linux','x86_64')]:
            with patch.object(sys,'platform',platform), patch.object(setup,'WINDOWS',windows), \
                 patch.object(setup.platform,'machine',return_value=arch):
                setup.check_platform(True)
                setup.check_platform(False)

    def test_latest_model_is_local_and_revision_bound(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            self.assertIsNone(studio_import.latest_workshop_glb('.'))
            self.assertIsNone(studio_import.latest_workshop_glb(folder))
            target=root/'test.GlB'
            target.write_bytes(b'a'*48)
            (root/'unrelated.obj').write_bytes(b'e'*60)
            (root/'.hidden.glb').write_bytes(b'b'*60)
            (root/'pending.glb').write_bytes(b'c')
            (root/'older').mkdir()
            (root/'older'/'nested.glb').write_bytes(b'd'*100)
            if sys.platform != 'win32':
                (root/'link.glb').symlink_to(target)
            selected, token, info=studio_import.latest_workshop_glb(folder)
            self.assertEqual(selected, target)
            self.assertEqual(info.st_size,48)
            target.write_bytes(b'a'*60)
            self.assertNotEqual(token,studio_import.latest_workshop_glb(folder)[1])

    def test_explicit_blender_still_wins(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(sys,'platform','darwin'):
            binary=Path(folder)/'Blender'
            binary.touch()
            with patch.dict(studio_import.os.environ, {'TRELLIS_BLENDER':str(binary)}):
                self.assertEqual(studio_import.find_blender(),binary)


if __name__ == '__main__':
    main()
