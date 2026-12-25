"""Run with Blender --background --factory-startup --python-exit-code 1 --python this_file.py."""
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
from optimization_transform_helpers import check_worlds as assert_worlds

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'optimization_instance_transforms_test', root / '__init__.py',
    submodule_search_locations=[str(root)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)

settings = SimpleNamespace(
    report=lambda *_args: None,
    convert_coords=True, export_animations=False, export_lights=False,
    export_cameras=False, apply_modifiers=True, generate_lods=False,
    manual_lods=False,
)


def mesh(name, parent=None):
    data = bpy.data.meshes.new(name + 'Data')
    data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new(name, data)
    obj.parent = parent
    return obj


def instance(name, collection, parent=None):
    obj = bpy.data.objects.new(name, None)
    obj.instance_type = 'COLLECTION'
    obj.instance_collection = collection
    obj.parent = parent
    return obj


def check_worlds(text, name, expected):
    assert_worlds(text, name, expected, addon.AXIS_FIX)


with tempfile.TemporaryDirectory(prefix='optimization-instance-transforms-') as directory:
    directory = Path(directory)
    source = bpy.data.collections.new('LinkedSource')
    source.instance_offset = (1, 2, 0)
    parent = mesh('SourceParent')
    parent.location = (2, 1, 0)
    parent.rotation_euler.z = 0.3
    protected = mesh('AnimatedProtected', parent)
    protected.location = (3, 0, 1)
    descendant = mesh('ProtectedChild', protected)
    descendant.location = (0, 2, 0)
    marker = bpy.data.objects.new('AnimatedMarker', None)
    marker['qml_type'] = 'Qml.PropertyAnimation'
    marker['property'] = 'eulerRotation'
    marker.parent = protected
    hatch = bpy.data.objects.new('ProtectedHatch', None)
    hatch['qml_type'] = 'Qml.Hatch'
    hatch.parent = descendant
    source.objects.link(parent)
    source.objects.link(protected)
    source.objects.link(descendant)
    source.objects.link(marker)
    source.objects.link(hatch)
    source.objects.link(mesh('SourceJoinable'))

    nested_source = bpy.data.collections.new('NestedSource')
    nested_source.instance_offset = (0.5, 0, 0)
    nested = mesh('NestedProtected')
    nested.location = (0, 2, 0)
    nested_marker = bpy.data.objects.new('NestedMarker', None)
    nested_marker['qml_type'] = 'Qml.PropertyAnimation'
    nested_marker['property'] = 'eulerRotation'
    nested_marker.parent = nested
    nested_source.objects.link(nested)
    nested_source.objects.link(nested_marker)
    inner = instance('NestedInstance', nested_source)
    inner.location = (0, 5, 0)
    source.objects.link(inner)
    separate = bpy.data.collections.new('SeparateLinked')
    separate['optimizeMeshes'] = False
    separate['category'] = '1'
    separate_model = mesh('SeparateProtected')
    separate_model['self.id'] = 'separateTarget'
    separate_model['self.visible'] = 'root.visible'
    separate_model.location = (1, 4, 2)
    separate_marker = bpy.data.objects.new('SeparateMarker', None)
    separate_marker['qml_type'] = 'Qml.PropertyAnimation'
    separate_marker['property'] = 'eulerRotation'
    separate_marker.parent = separate_model
    separate.objects.link(separate_model)
    separate.objects.link(separate_marker)
    source.children.link(separate)
    bpy.context.view_layer.update()

    library = directory / 'instances.blend'
    bpy.data.libraries.write(str(library), {source})
    with bpy.data.libraries.load(str(library), link=True) as (available, loaded):
        loaded.collections = ['LinkedSource']
    linked = loaded.collections[0]
    linked_parent = linked.objects['SourceParent']
    linked_protected = linked.objects['AnimatedProtected']
    linked_child = linked.objects['ProtectedChild']
    linked_inner = linked.objects['NestedInstance']
    linked_nested = linked_inner.instance_collection.objects['NestedProtected']
    linked_separate = linked.children['SeparateLinked'].objects['SeparateProtected']

    optimized = bpy.data.collections.new('OptimizedInstances')
    optimized['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(optimized)
    anchor = mesh('Anchor')
    anchor.location = (11, 0, 0)
    optimized.objects.link(anchor)
    instances = []
    for index, position in enumerate(((5, 2, 0), (15, -3, 1))):
        container = bpy.data.objects.new(f'Container{index}', None)
        container.location = position
        container.rotation_euler.z = 0.2 * (index + 1)
        container.scale = (-1.5 if index else 1.5, 0.8, 1.2)
        obj = instance(f'Link{index}', linked, container)
        obj.location = (2, 3, 0)
        optimized.objects.link(container)
        optimized.objects.link(obj)
        instances.append(obj)
    bpy.context.view_layer.update()

    exporter = addon.BalsamExporter(str(directory / 'Scene.qml'), settings)
    assert exporter.export() == {'FINISHED'}
    qml = (directory / 'OptimizedInstances.qml').read_text()
    prefixes = [obj.matrix_world @ Matrix.Translation(-linked.instance_offset)
                for obj in instances]
    check_worlds(qml, 'AnimatedProtected',
                 [prefix @ linked_protected.matrix_world for prefix in prefixes])
    check_worlds(qml, 'ProtectedChild',
                 [prefix @ linked_child.matrix_world for prefix in prefixes])
    check_worlds(qml, 'NestedProtected',
                 [prefix @ linked_inner.matrix_world
                  @ Matrix.Translation(-linked_inner.instance_collection.instance_offset)
                  @ linked_nested.matrix_world for prefix in prefixes])
    check_worlds(qml, 'SeparateProtected',
                 [prefix @ linked_separate.matrix_world for prefix in prefixes])
    assert qml.count('LM.Hatch {') == 2, qml
    assert qml.count('property var category: 1') == 2, qml
    ids = re.findall(r'^\s*id:\s*(\w+)', qml, re.MULTILINE)
    assert ids.count('separateTarget') == 2, (ids, qml)
    generated_ids = [identifier for identifier in ids
                     if identifier not in ('separateTarget', 'root')]
    assert len(generated_ids) == len(set(generated_ids)), (ids, qml)
    targets = re.findall(r'^\s*target:\s*(node_\w+)', qml, re.MULTILINE)
    assert len(targets) == 4 and len(set(targets)) == 4, (targets, qml)
    assert all(target in ids for target in targets), (targets, ids)
    assert qml.count('target: separateTarget') == 2, qml

    runner = os.environ.get('OPTIMIZATION_QML_TEST_RUNNER')
    if runner:
        (directory / 'tst_OptimizedScene.qml').write_text('''\
import QtQuick
import QtQuick3D
import QtTest

TestCase {
    name: "OptimizedScene"
    Component { id: sceneComponent; OptimizedInstances {} }
    function test_load() {
        const scene = sceneComponent.createObject(null);
        verify(scene !== null);
        scene.destroy();
    }
}
''')
        subprocess.run([runner, '-input', str(directory / 'tst_OptimizedScene.qml')],
                       check=True, env=os.environ.copy())

    settings.convert_coords = False
    exporter = addon.BalsamExporter(str(directory / 'UnconvertedScene.qml'), settings)
    assert exporter.export() == {'FINISHED'}
    unconverted = (directory / 'OptimizedInstances.qml').read_text()
    assert_worlds(unconverted, 'AnimatedProtected',
                  [prefix @ linked_protected.matrix_world for prefix in prefixes],
                  Matrix.Identity(4))
    settings.convert_coords = True

    object_collection = bpy.data.collections.new('ObjectOptimized')
    bpy.context.scene.collection.children.link(object_collection)
    outer = bpy.data.objects.new('ObjectOuter', None)
    outer.location = (4, 3, 0)
    outer.rotation_euler.z = 0.2
    object_root = mesh('ObjectRoot', outer)
    object_root['optimizeMeshes'] = True
    object_root.location = (8, 2, 1)
    object_root.rotation_euler.z = 0.4
    object_root.scale = (1.3, 1.3, 1.3)
    object_middle = mesh('ObjectMiddle', object_root)
    object_middle.location = (3, 4, 2)
    object_stop = mesh('ObjectStop', object_middle)
    object_stop.location = (1, 0, 3)
    object_marker = bpy.data.objects.new('ObjectMarker', None)
    object_marker['qml_type'] = 'Qml.PropertyAnimation'
    object_marker['property'] = 'eulerRotation'
    object_marker.parent = object_stop
    for obj in (outer, object_root, object_middle, object_stop, object_marker):
        object_collection.objects.link(obj)
    bpy.context.view_layer.update()
    exporter = addon.BalsamExporter(str(directory / 'ObjectScene.qml'), settings)
    assert exporter.export() == {'FINISHED'}
    object_qml = (directory / 'ObjectOptimized.qml').read_text()
    check_worlds(object_qml, 'ObjectStop', [object_stop.matrix_world])
    bounds = addon.validate_qt_mesh(str(
        directory / 'meshes/ObjectRoot_OptimizedMesh.mesh'))['meshes'][0]['subsets'][0]
    points = [addon.AXIS_FIX @ Matrix.Translation(-object_root.location)
              @ outer.matrix_world.inverted() @ obj.matrix_world @ vertex.co
              for obj in (object_root, object_middle) for vertex in obj.data.vertices]
    for axis in range(3):
        assert abs(bounds['boundsMin'][axis] - min(point[axis] for point in points)) < 0.002, bounds
        assert abs(bounds['boundsMax'][axis] - max(point[axis] for point in points)) < 0.002, bounds

    preserved_source = bpy.data.collections.new('PreservedSource')
    preserved_source['optimizeMeshes'] = False
    preserved_source.instance_offset = (1, 0, 0)
    preserved = mesh('PreservedRoot')
    preserved.location = (4, 1, 0)
    preserved_marker = bpy.data.objects.new('PreservedMarker', None)
    preserved_marker['qml_type'] = 'Qml.PropertyAnimation'
    preserved_marker['property'] = 'eulerRotation'
    preserved_marker.parent = preserved
    preserved_source.objects.link(preserved)
    preserved_source.objects.link(preserved_marker)
    all_preserved = bpy.data.collections.new('AllPreserved')
    all_preserved['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(all_preserved)
    preserved_instances = []
    for index in range(2):
        obj = instance(f'PreservedInstance{index}', preserved_source)
        obj.location = (10 * index, 2, 0)
        all_preserved.objects.link(obj)
        preserved_instances.append(obj)
    bpy.context.view_layer.update()
    exporter = addon.BalsamExporter(str(directory / 'PreservedScene.qml'), settings)
    assert exporter.export() == {'FINISHED'}
    preserved_qml = (directory / 'AllPreserved.qml').read_text()
    check_worlds(preserved_qml, 'PreservedRoot',
                 [obj.matrix_world @ Matrix.Translation(-preserved_source.instance_offset)
                  @ preserved.matrix_world for obj in preserved_instances])
    ids = re.findall(r'^\s*id:\s*(\w+)', preserved_qml, re.MULTILINE)
    assert len(ids) == len(set(ids)), (ids, preserved_qml)

    direct_source = bpy.data.collections.new('DirectOptimized')
    direct_source['optimizeMeshes'] = True
    direct_source.instance_offset = (3, 2, 1)
    direct_source.objects.link(mesh('DirectJoinable'))
    direct_stop = mesh('DirectProtected')
    direct_stop.location = (7, 5, 2)
    direct_marker = bpy.data.objects.new('DirectMarker', None)
    direct_marker['qml_type'] = 'Qml.PropertyAnimation'
    direct_marker['property'] = 'eulerRotation'
    direct_marker.parent = direct_stop
    direct_source.objects.link(direct_stop)
    direct_source.objects.link(direct_marker)
    direct_instance = instance('DirectInstance', direct_source)
    direct_instance.location = (25, 4, 3)
    bpy.context.scene.collection.objects.link(direct_instance)
    bpy.context.view_layer.update()
    exporter = addon.BalsamExporter(str(directory / 'DirectScene.qml'), settings)
    assert exporter.export() == {'FINISHED'}
    direct_qml = (directory / 'DirectOptimized.qml').read_text()
    check_worlds(direct_qml, 'DirectProtected',
                 [Matrix.Translation(-direct_source.instance_offset) @ direct_stop.matrix_world])

print('OPTIMIZATION_INSTANCE_TRANSFORMS_OK')
