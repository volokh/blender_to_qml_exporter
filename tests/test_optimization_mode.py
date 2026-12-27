"""Run with Blender --background --factory-startup --python-exit-code 1 --python this_file.py."""
import importlib.util
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'optimization_mode_test', root / '__init__.py',
    submodule_search_locations=[str(root)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)

settings = SimpleNamespace(
    report=lambda *_args: None, convert_coords=True, export_animations=False,
    export_lights=False, export_cameras=False, apply_modifiers=True,
    generate_lods=False, manual_lods=False,
)


def state():
    return (bpy.context.mode, bpy.context.view_layer.objects.active,
            set(bpy.context.selected_objects), set(bpy.data.objects), set(bpy.data.meshes))


class FailingExporter(addon.BalsamExporter):
    def _obj_qml(self, obj, *args, **kwargs):
        if obj.type == 'MESH' and obj.data.name == 'Parts_OptimizedMesh':
            assert bpy.context.mode == 'OBJECT'
            assert len(obj.data.polygons) == 12
            raise RuntimeError('injected failure after join')
        return super()._obj_qml(obj, *args, **kwargs)


with tempfile.TemporaryDirectory(prefix='optimization-mode-') as tmp:
    output = Path(tmp)
    parts = bpy.data.collections.new('Parts')
    parts['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(parts)
    cube = bpy.context.active_object
    for x in (4, 8):
        part = cube.copy()
        part.data = cube.data.copy()
        part.location.x = x
        parts.objects.link(part)
    bpy.context.view_layer.update()
    part.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    path = str(output / 'Edit.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    assert bpy.context.mode == 'EDIT_MESH'
    assert not bpy.ops.object.select_all.poll()
    for mode in ('EDIT', 'OBJECT', 'SCULPT'):
        if mode != 'EDIT':
            bpy.ops.object.mode_set(mode=mode)
        before = state()
        assert addon.BalsamExporter(str(output / 'Scene.qml'), settings).export() == {'FINISHED'}
        assert state() == before
        mesh = addon.validate_qt_mesh(str(output / 'meshes/Parts_OptimizedMesh.mesh'))
        assert mesh['meshes'][0]['lods'][0]['triangles'] == 24
        try:
            FailingExporter(str(output / 'Failure.qml'), settings).export()
        except RuntimeError as error:
            assert str(error) == 'injected failure after join', error
        else:
            raise AssertionError('Expected export failure')
        assert state() == before

print('OPTIMIZATION_MODE_OK')
