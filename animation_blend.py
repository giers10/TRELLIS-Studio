"""Save a Blender companion for an edited GLB without re-exporting the GLB."""
from pathlib import Path
import sys

import bpy

stage = Path(sys.argv[sys.argv.index('--') + 1])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=str(stage / 'model.glb'))
if (stage / 'requad-source.blend').is_file():
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from mac_quad_restore import restore_quads
    restore_quads(bpy.context.scene, stage / 'requad-source.blend')
bpy.ops.file.pack_all()
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(stage / 'model.blend'))
