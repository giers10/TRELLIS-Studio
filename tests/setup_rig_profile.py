"""Default Setup skips UniRig on GPU profiles without a rig plan; no install runs here."""
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import MagicMock, patch
import importlib.util
import io
import os
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('studio_setup', ROOT / 'installer/setup.py')
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)
import gpu_runtime


def run_setup(profile, *extra_arguments):
    """Run setup.main() for one GPU profile with every external step mocked."""
    with TemporaryDirectory(prefix='rig-profile-setup-') as directory:
        root = Path(directory)
        (root / 'installer').mkdir()
        shutil.copyfile(ROOT / 'installer/gpu-runtime-profiles.json', root / 'installer/gpu-runtime-profiles.json')
        uv = root / 'uv'
        uv.write_bytes(b'')
        mocks = {
            'detect_windows_package_plan': MagicMock(return_value=(profile, 'test-plan', {})),
            'source': MagicMock(),
            'ensure_venvs': MagicMock(return_value=root / 'python'),
            'install_native_packages': MagicMock(),
            'run': MagicMock(),
            'ensure_web': MagicMock(),
            'download_assets': MagicMock(),
            'verify': MagicMock(),
            'record_workshop': MagicMock(),
            'install_rig': MagicMock(),
            'bundled_web': MagicMock(return_value=True),
        }
        argv = ['setup.py', '--uv', str(uv), '--accept-dinov3-license', *extra_arguments]
        output = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ))
            stack.enter_context(patch.dict(sys.modules, {'studio_import': SimpleNamespace(find_blender=lambda: '/blender')}))
            stack.enter_context(patch.object(sys, 'argv', argv))
            # The mocked GPU installation runs on an x64 target, including on Apple silicon hosts.
            stack.enter_context(patch.object(sys, 'platform', 'win32' if setup.WINDOWS else 'linux'))
            stack.enter_context(patch.object(setup.platform, 'machine', return_value='x86_64'))
            stack.enter_context(patch.object(setup, 'ROOT', root))
            stack.enter_context(patch.object(setup.shutil, 'disk_usage', return_value=SimpleNamespace(free=10**15)))
            for name, mock in mocks.items():
                stack.enter_context(patch.object(setup, name, mock))
            stack.enter_context(redirect_stdout(output))
            setup.main()
        return mocks, output.getvalue()


class RigProfileTests(TestCase):
    def test_profile_map(self):
        for profile in ('turing', 'pascal'):
            self.assertFalse(gpu_runtime.rig_supported(profile, ROOT), profile)
        for profile in ('ampere', 'ada', 'blackwell'):
            self.assertTrue(gpu_runtime.rig_supported(profile, ROOT), profile)

    def test_turing_default_install_skips_rig(self):
        mocks, output = run_setup('turing')
        mocks['install_rig'].assert_not_called()
        mocks['verify'].assert_called_once_with(rig=False)
        self.assertIn('Skipping the rig step', output)
        self.assertIn('Generation is ready', output)

    def test_supported_profile_still_installs_rig(self):
        mocks, output = run_setup('ampere')
        mocks['install_rig'].assert_called_once()
        self.assertNotIn('Skipping the rig step', output)

    def test_verify_only_matches_skipped_rig(self):
        mocks, _ = run_setup('turing', '--verify-only')
        mocks['verify'].assert_called_once_with(False, False)
        mocks, _ = run_setup('ampere', '--verify-only')
        mocks['verify'].assert_called_once_with(True, False)

    def test_explicit_skip_rig_unchanged(self):
        mocks, output = run_setup('ampere', '--skip-rig')
        mocks['install_rig'].assert_not_called()
        self.assertNotIn('Generation is ready; rigging was skipped', output)
        self.assertIn('INSTALLATION COMPLETE. Open TRELLIS.cmd launches Studio and MCP.', output)


if __name__ == '__main__':
    main()
