"""Run with Blender --background --factory-startup --python-exit-code 1 --python this_file.py."""
import importlib.util
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'global_mesh_optimization_test', root / '__init__.py',
    submodule_search_locations=[str(root)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)

bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)


def mesh(name, parent=None):
    data = bpy.data.meshes.new(name + 'Data')
    data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new(name, data)
    obj.parent = parent
    return obj


def read_output(folder):
    return '\n'.join(path.read_text(encoding='utf-8')
                     for path in folder.glob('*.qml'))


def check_unoptimized(folder):
    qml = read_output(folder)
    for name in ('CollectionMeshA', 'CollectionMeshB', 'ObjectMeshRoot',
                 'ObjectMeshChild', 'NestedMeshA', 'NestedMeshB',
                 'LinkedMeshA', 'LinkedMeshB'):
        assert f'objectName: "{name}"' in qml, (name, qml)
    assert 'optimizeMeshes' not in qml, qml
    assert not list((folder / 'meshes').rglob('*_OptimizedMesh*.mesh'))


def check_optimized(folder):
    qml = read_output(folder)
    assert 'objectName: "ObjectMeshChild"' not in qml, qml
    assert 'objectName: "CollectionMeshA"' not in qml, qml
    assert 'objectName: "NestedMeshA"' not in qml, qml
    assert 'objectName: "LinkedMeshA"' not in qml, qml
    for name in ('CollectionFlag_OptimizedMesh.mesh',
                 'ObjectMeshRoot_OptimizedMesh.mesh',
                 'LinkedFlag_OptimizedMesh.mesh'):
        assert list((folder / 'meshes').rglob(name)), (name, qml)


settings = SimpleNamespace(
    report=lambda *_args: None,
    convert_coords=True, export_animations=False, export_lights=False,
    export_cameras=False, apply_modifiers=True, generate_lods=False,
    manual_lods=False,
)

with tempfile.TemporaryDirectory(prefix='blender-global-optimize-') as tmp:
    output = Path(tmp)
    source = bpy.data.collections.new('LinkedFlag')
    source['optimizeMeshes'] = True
    source.objects.link(mesh('LinkedMeshA'))
    source.objects.link(mesh('LinkedMeshB'))
    library = output / 'linked.blend'
    bpy.data.libraries.write(str(library), {source})
    with bpy.data.libraries.load(str(library), link=True) as (_, loaded):
        loaded.collections = ['LinkedFlag']
    linked = loaded.collections[0]
    instance = bpy.data.objects.new('LinkedInstance', None)
    instance.instance_type = 'COLLECTION'
    instance.instance_collection = linked
    bpy.context.scene.collection.objects.link(instance)

    collection = bpy.data.collections.new('CollectionFlag')
    collection['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(collection)
    collection.objects.link(mesh('CollectionMeshA'))
    collection.objects.link(mesh('CollectionMeshB'))
    nested = bpy.data.collections.new('NestedFlag')
    nested['optimizeMeshes'] = True
    nested.objects.link(mesh('NestedMeshA'))
    nested.objects.link(mesh('NestedMeshB'))
    collection.children.link(nested)

    object_collection = bpy.data.collections.new('ObjectFlag')
    bpy.context.scene.collection.children.link(object_collection)
    object_root = mesh('ObjectMeshRoot')
    object_root['optimizeMeshes'] = True
    object_child = mesh('ObjectMeshChild', object_root)
    object_collection.objects.link(object_root)
    object_collection.objects.link(object_child)
    bpy.context.view_layer.update()

    instance['optimizeMeshes'] = True
    instance['LinkedMeshA.optimizeMeshes'] = False
    settings.optimize_meshes = False
    disabled = output / 'disabled'
    assert addon.BalsamExporter(str(disabled / 'Scene.qml'), settings).export() == {'FINISHED'}
    check_unoptimized(disabled)
    assert instance['optimizeMeshes'] is True
    assert instance['LinkedMeshA.optimizeMeshes'] is False
    del instance['optimizeMeshes']
    del instance['LinkedMeshA.optimizeMeshes']

    settings.optimize_meshes = True
    enabled = output / 'enabled'
    assert addon.BalsamExporter(str(enabled / 'Scene.qml'), settings).export() == {'FINISHED'}
    check_optimized(enabled)
    del settings.optimize_meshes
    default = output / 'default'
    assert addon.BalsamExporter(str(default / 'Scene.qml'), settings).export() == {'FINISHED'}
    check_optimized(default)

    addon.register()
    try:
        prop = bpy.ops.export_scene.qt_balsam.get_rna_type().properties['optimize_meshes']
        assert prop.default is True
        instance['optimizeMeshes'] = True
        instance['LinkedMeshA.optimizeMeshes'] = False
        operator_disabled = output / 'operator-disabled' / 'Scene.qml'
        assert bpy.ops.export_scene.qt_balsam(
            filepath=str(operator_disabled), optimize_meshes=False) == {'FINISHED'}
        check_unoptimized(operator_disabled.parent)
        assert instance['optimizeMeshes'] is True
        assert instance['LinkedMeshA.optimizeMeshes'] is False
        del instance['optimizeMeshes']
        del instance['LinkedMeshA.optimizeMeshes']
        operator_default = output / 'operator-default' / 'Scene.qml'
        assert bpy.ops.export_scene.qt_balsam(
            filepath=str(operator_default)) == {'FINISHED'}
        check_optimized(operator_default.parent)
    finally:
        addon.unregister()

print('GLOBAL_MESH_OPTIMIZATION_TESTS_OK')
