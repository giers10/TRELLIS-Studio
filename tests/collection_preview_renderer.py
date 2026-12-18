"""Collection render checks. Pass --blender to also run a real CPU render."""
from contextlib import contextmanager
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collection_preview_renderer as renderer

WITH_BLENDER = '--blender' in sys.argv
if WITH_BLENDER:
    sys.argv.remove('--blender')


class BrowserLaunchTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory(prefix='trellis-preview-launch-test-'))
        self.root = Path(folder).resolve()
        self.glb = self.root / 'model.glb'
        self.glb.write_bytes(b'glTF\x02\x00\x00\x00' + b'synthetic fixture')
        self.three = self.root / 'three'
        (self.three / 'build').mkdir(parents=True)
        (self.three / 'build' / 'three.module.js').write_text('// synthetic Three fixture')

    @contextmanager
    def launch_fixture(self, env, *, platform='nt', completed=True, cancel=None, spawn_error=None):
        process = Mock()
        process.poll.return_value = None
        server = Mock(server_port=12345)
        server.__enter__ = Mock(return_value=server)
        server.__exit__ = Mock(return_value=False)
        thread = Mock()

        def thumbnail_server(_glb, _token, results, finished):
            if completed:
                results.update(textured=b'synthetic textured image', clay=b'synthetic clay image', front_yaw=90)
                finished.set()
            return server

        def popen(*_args, **_kwargs):
            if spawn_error:
                raise spawn_error
            if cancel is not None:
                cancel.set()
            return process

        with patch.object(renderer, 'os', SimpleNamespace(name=platform, environ=env)), \
                patch.object(renderer, 'THREE', self.three), \
                patch.object(renderer, '_find_browser', return_value=Path('synthetic-browser.exe')), \
                patch.object(renderer, '_thumbnail_server', side_effect=thumbnail_server) as factory, \
                patch.object(renderer.threading, 'Thread', return_value=thread), \
                patch.object(renderer.subprocess, 'CREATE_NO_WINDOW', 0x08000000, create=True), \
                patch.object(renderer.subprocess, 'Popen', side_effect=popen) as spawn, \
                patch.object(renderer, '_stop_browser') as stop:
            yield SimpleNamespace(process=process, server=server, thread=thread,
                                  factory=factory, spawn=spawn, stop=stop)

    def test_windows_browser_gets_independent_env_without_inherited_compat_layers(self):
        env = {'__COMPAT_LAYER': 'DetectorsAppHealth', '__compat_layer': 'synthetic layer',
               'TRELLIS_PREVIEW_BROWSER': 'synthetic-browser.exe', 'PATH': 'synthetic-path', 'CUSTOM': 'preserved'}
        original = dict(env)
        with self.launch_fixture(env) as fixture:
            result = renderer.render_collection_card(self.glb)
        self.assertEqual(result, ((b'synthetic textured image', b'synthetic clay image'), 90))
        child = fixture.spawn.call_args.kwargs
        self.assertIsNot(child['env'], env)
        self.assertEqual(child['env'], {name: value for name, value in original.items()
                                       if name.upper() != '__COMPAT_LAYER'})
        self.assertEqual(env, original)
        self.assertEqual(child['creationflags'], 0x08000000)
        fixture.stop.assert_called_once_with(fixture.process)
        fixture.server.shutdown.assert_called_once()
        fixture.thread.join.assert_called_once()

    def test_non_windows_launch_keeps_existing_environment_and_session_behavior(self):
        env = {'__COMPAT_LAYER': 'preserved outside Windows', 'CUSTOM': 'preserved'}
        with self.launch_fixture(env, platform='posix') as fixture:
            renderer.render_collection_card(self.glb)
        self.assertNotIn('env', fixture.spawn.call_args.kwargs)
        self.assertTrue(fixture.spawn.call_args.kwargs['start_new_session'])
        self.assertEqual(env['__COMPAT_LAYER'], 'preserved outside Windows')

    def test_unavailable_explicit_override_does_not_fall_back_or_launch(self):
        env = {'TRELLIS_PREVIEW_BROWSER': str(self.root / 'no-preview-browser.exe')}
        with patch.object(renderer, 'os', SimpleNamespace(name='nt', environ=env)), \
                patch.object(renderer.shutil, 'which', return_value='another-browser.exe') as fallback, \
                patch.object(renderer.subprocess, 'Popen') as spawn:
            self.assertIsNone(renderer._find_browser())
            with self.assertRaisesRegex(RuntimeError, 'required for Collection previews'):
                renderer.render_collection_card(self.glb)
        fallback.assert_not_called()
        spawn.assert_not_called()
        self.assertEqual(env, {'TRELLIS_PREVIEW_BROWSER': str(self.root / 'no-preview-browser.exe')})

    def test_already_cancelled_render_does_not_launch(self):
        cancel = Event()
        cancel.set()
        with self.launch_fixture({'__COMPAT_LAYER': 'unchanged'}) as fixture:
            with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                renderer.render_collection_card(self.glb, cancel=cancel)
        fixture.spawn.assert_not_called()
        fixture.factory.assert_not_called()
        fixture.stop.assert_not_called()

    def test_cancel_after_launch_preserves_parent_env_and_cleans_owned_resources(self):
        cancel = Event()
        env = {'__COMPAT_LAYER': 'DetectorsAppHealth', 'CUSTOM': 'preserved'}
        with self.launch_fixture(env, completed=False, cancel=cancel) as fixture:
            with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                renderer.render_collection_card(self.glb, cancel=cancel)
        self.assertEqual(env, {'__COMPAT_LAYER': 'DetectorsAppHealth', 'CUSTOM': 'preserved'})
        self.assertEqual(fixture.spawn.call_args.kwargs['env'], {'CUSTOM': 'preserved'})
        fixture.stop.assert_called_once_with(fixture.process)
        fixture.server.shutdown.assert_called_once()
        fixture.thread.join.assert_called_once()

    def test_spawn_failure_still_closes_server_and_worker(self):
        with self.launch_fixture({}, spawn_error=OSError('synthetic launch failure')) as fixture:
            with self.assertRaisesRegex(OSError, 'synthetic launch failure'):
                renderer.render_collection_card(self.glb)
        fixture.stop.assert_not_called()
        fixture.server.shutdown.assert_called_once()
        fixture.thread.join.assert_called_once()


class BlenderLaunchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.glb = self.root / 'model.glb'
        self.enterContext(patch.dict(os.environ, {'TRELLIS_PREVIEW_RENDERER': 'blender'}))
        self.enterContext(patch.object(renderer, '_find_browser', side_effect=AssertionError('browser discovery')))
        self.enterContext(patch.object(renderer, '_thumbnail_server', side_effect=AssertionError('browser server')))

    def fixture(self, images=None):
        # A GLB container is enough for the launch boundary. The opt-in real
        # render below generates a complete model with a known front view.
        glb = dict(asset={'version': '2.0'}, meshes=[{'primitives': []}])
        if images:
            glb['images'] = images
        data = json.dumps(glb).encode()
        data += b' ' * (-len(data) % 4)
        self.glb.write_bytes(struct.pack('<4sIIII', b'glTF', 2, 20 + len(data), len(data), 0x4E4F534A) + data)

    def test_explicit_blender_does_not_require_a_browser_or_three(self):
        self.fixture()
        Image.new('RGBA', (8, 8), (1, 2, 3, 150)).save(self.root / 'input.png')
        original = self.glb.read_bytes()
        process = Mock(returncode=0)
        process.poll.return_value = 0

        @contextmanager
        def launch(command, *, cwd, env, **kwargs):
            self.assertEqual(command[0], str(Path(sys.executable).resolve()))
            for flag in ('--background', '--factory-startup', '--offline-mode', '--disable-autoexec'):
                self.assertIn(flag, command)
            self.assertEqual(Path(env['BLENDER_USER_CONFIG']).parent, cwd)
            self.assertEqual((cwd / 'model.glb').read_bytes(), original)
            self.assertTrue((cwd / 'reference.png').is_file())
            for mode in ('textured', 'clay'):
                Image.new('RGBA', renderer.IMAGE_SIZE, 'red').save(cwd / (mode + '.png'))
            (cwd / 'front-yaw.txt').write_text('-90')
            yield SimpleNamespace(process=process)

        with patch.object(renderer, 'find_blender', return_value=Path(sys.executable)), \
                patch.object(renderer, 'owned_process', side_effect=launch) as spawn, \
                patch.object(renderer, 'THREE', self.root / 'missing'):
            self.assertTrue(renderer.collection_preview_renderer_available())
            (textured, clay), yaw = renderer.render_collection_card(self.glb)
        self.assertEqual(yaw, -90)
        for data in (textured, clay):
            with Image.open(BytesIO(data), formats=('WEBP',)) as image:
                self.assertEqual(image.size, renderer.IMAGE_SIZE)
        self.assertFalse(spawn.call_args.kwargs['cwd'].exists())
        self.assertEqual(self.glb.read_bytes(), original)

    def test_missing_blender_external_resources_and_cancellation_block_launch(self):
        cancel = Event()
        with patch.object(renderer, 'find_blender', return_value=None) as find, \
                patch.object(renderer, 'owned_process') as spawn:
            self.assertFalse(renderer.collection_preview_renderer_available())
            with self.assertRaisesRegex(RuntimeError, 'TRELLIS_BLENDER'):
                renderer.render_collection_card(self.glb)
            find.return_value = Path(sys.executable)
            self.fixture([{'uri': 'untrusted.png'}])
            with self.assertRaisesRegex(ValueError, 'external file'):
                renderer.render_collection_card(self.glb)
            self.fixture([None])
            with self.assertRaisesRegex(ValueError, 'resource description'):
                renderer.render_collection_card(self.glb)
            cancel.set()
            with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                renderer.render_collection_card(self.glb, cancel=cancel)
            spawn.assert_not_called()

    def test_interrupted_render_exits_owned_context_and_discards_partial_images(self):
        self.fixture()
        for message in ('cancelled', 'timed out'):
            cancel = Event()
            with self.subTest(message=message), patch.object(renderer, 'find_blender', return_value=Path(sys.executable)), \
                    patch.object(renderer, 'owned_process') as spawn, patch.object(renderer, 'TIMEOUT_SECONDS', 0):
                child = spawn.return_value.__enter__.return_value.process
                child.poll.return_value = None
                if message == 'cancelled':
                    child.poll.side_effect = cancel.set
                with self.assertRaisesRegex(RuntimeError, message):
                    renderer.render_collection_card(self.glb, cancel=cancel)
                spawn.return_value.__exit__.assert_called_once()
                self.assertFalse(spawn.call_args.kwargs['cwd'].exists())

    def test_blank_or_wrong_size_output_is_rejected(self):
        path = self.root / 'clay.png'
        for dimensions, color in [(renderer.IMAGE_SIZE, (0, 0, 0, 0)), ((16, 16), 'red')]:
            Image.new('RGBA', dimensions, color).save(path)
            with self.assertRaisesRegex(ValueError, 'empty or invalid'):
                renderer._webp(path)

    @unittest.skipUnless(WITH_BLENDER, 'pass --blender to exercise Blender')
    def test_real_render_and_reference_alignment(self):
        import trimesh
        model = trimesh.util.concatenate([
            trimesh.creation.box(extents=[.3, 1, .25]).apply_translation([-.35, 0, 0]),
            trimesh.creation.box(extents=[.7, .3, .25]).apply_translation([.15, -.35, 0]),
        ])
        model.visual = trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(
            baseColorFactor=[255, 30, 30, 255], metallicFactor=.15, roughnessFactor=.5))
        model.export(self.glb)
        reference = Image.new('RGBA', (120, 120))
        draw = ImageDraw.Draw(reference)
        draw.rectangle((10, 10, 39, 109), fill='red')
        draw.rectangle((40, 80, 109, 109), fill='red')
        reference.save(self.root / 'input.png')
        original = self.glb.read_bytes()
        (textured, clay), yaw = renderer.render_collection_card(self.glb)
        self.assertEqual(self.glb.read_bytes(), original)
        self.assertEqual(yaw, 0)
        self.assertNotEqual(textured, clay)
        with Image.open(BytesIO(textured)) as a, Image.open(BytesIO(clay)) as b:
            self.assertEqual(a.size, renderer.IMAGE_SIZE)
            self.assertEqual(a.getchannel('A').getbbox(), b.getchannel('A').getbbox())


if __name__ == '__main__':
    unittest.main()
