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
from optimization_transform_helpers import check_worlds

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'optimization_boundary_properties_test', root / '__init__.py',
    submodule_search_locations=[str(root)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)

settings = SimpleNamespace(
    report=lambda *_args: None, convert_coords=True, export_animations=False,
    export_lights=False, export_cameras=False, apply_modifiers=True,
    generate_lods=False, manual_lods=False,
)


def mesh(name):
    data = bpy.data.meshes.new(name + 'Data')
    data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    return bpy.data.objects.new(name, data)


with tempfile.TemporaryDirectory(prefix='optimization-boundary-properties-') as tmp:
    output = Path(tmp)
    source = bpy.data.collections.new('SwitchSource')
    source.objects.link(mesh('JoinableSwitch'))
    model = mesh('SwitchHandle')
    model['self.id'] = 'handle'
    source.objects.link(model)
    rheostat = bpy.data.objects.new('SwitchControl', None)
    rheostat['qml_type'] = 'Qml.Rheostat'
    rheostat['hover_text'] = 'root.hoverText'
    rheostat.parent = model
    source.objects.link(rheostat)
    plain_model = mesh('PlainSwitchHandle')
    source.objects.link(plain_model)
    plain_control = bpy.data.objects.new('PlainSwitchControl', None)
    plain_control['qml_type'] = 'Qml.Rheostat'
    plain_control['hover_text'] = 'root.hoverText'
    plain_control.parent = plain_model
    source.objects.link(plain_control)
    library = output / 'switch.blend'
    bpy.data.libraries.write(str(library), {source})
    with bpy.data.libraries.load(str(library), link=True) as (_, loaded):
        loaded.collections = ['SwitchSource']
    linked = loaded.collections[0]

    optimized = bpy.data.collections.new('OptimizedSwitches')
    optimized['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(optimized)
    optimized.objects.link(mesh('AnchorSwitch'))
    originals = {obj: dict(obj.items()) for obj in linked.all_objects}
    for index, value in enumerate(('"Forward"', '"Reverse"', None)):
        instance = bpy.data.objects.new(f'SwitchInstance{index}', None)
        instance.instance_type = 'COLLECTION'
        instance.instance_collection = linked
        if value is not None:
            instance['hoverText'] = value
            instance['gain'] = 1 if index == 0 else 1.5
            instance['SwitchControl.step'] = 2 if index == 0 else 3
        instance.location.x = index * 10
        optimized.objects.link(instance)

    object_collection = bpy.data.collections.new('ObjectLevelSwitches')
    bpy.context.scene.collection.children.link(object_collection)
    object_root = mesh('ObjectLevelRoot')
    object_root['optimizeMeshes'] = True
    object_collection.objects.link(object_root)
    object_instance = bpy.data.objects.new('ObjectLevelInstance', None)
    object_instance.instance_type = 'COLLECTION'
    object_instance.instance_collection = linked
    object_instance['hoverText'] = '"Object"'
    object_instance.parent = object_root
    object_collection.objects.link(object_instance)

    nested_source = bpy.data.collections.new('OuterSwitchSource')
    inner = bpy.data.objects.new('InnerSwitchInstance', None)
    inner.instance_type = 'COLLECTION'
    inner.instance_collection = linked
    inner['hoverText'] = 'root.hoverText'
    inner['validator'] = 'root.validator'
    inner.location = (3, 5, 1)
    nested_source.objects.link(inner)
    nested_optimized = bpy.data.collections.new('NestedOptimized')
    nested_optimized['optimizeMeshes'] = True
    nested_optimized['hoverText'] = '"Nested"'
    bpy.context.scene.collection.children.link(nested_optimized)
    nested_optimized.objects.link(mesh('NestedAnchor'))
    outer = bpy.data.objects.new('OuterSwitchInstance', None)
    outer.instance_type = 'COLLECTION'
    outer.instance_collection = nested_source
    outer['outerCaption'] = '"Nested"'
    outer['validator'] = 'null'
    outer.location = (10, 4, 2)
    nested_optimized.objects.link(outer)

    explicit = bpy.data.collections.new('ExplicitOptimized')
    explicit['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(explicit)
    explicit.objects.link(mesh('ExplicitAnchor'))
    explicit_outer = bpy.data.objects.new('ExplicitOuter', None)
    explicit_outer.instance_type = 'COLLECTION'
    explicit_outer.instance_collection = nested_source
    explicit_outer['hoverText'] = '"Explicit"'
    explicit.objects.link(explicit_outer)

    reusable = bpy.data.collections.new('ReusableOptimized')
    reusable['optimizeMeshes'] = True
    reusable.objects.link(mesh('ReusableAnchor'))
    reusable_model = mesh('ReusableHandle')
    reusable_model['self.id'] = 'reusableHandle'
    reusable.objects.link(reusable_model)
    reusable_control = bpy.data.objects.new('ReusableControl', None)
    reusable_control['qml_type'] = 'Qml.Rheostat'
    reusable_control['hover_text'] = 'root.hoverText'
    reusable_control.parent = reusable_model
    reusable.objects.link(reusable_control)
    reusable_instance = bpy.data.objects.new('ReusableInstance', None)
    reusable_instance.instance_type = 'COLLECTION'
    reusable_instance.instance_collection = reusable
    reusable_instance['hoverText'] = '"Reusable"'
    bpy.context.scene.collection.objects.link(reusable_instance)

    bpy.context.view_layer.update()
    exporter = addon.BalsamExporter(str(output / 'Scene.qml'), settings)
    assert exporter.export() == {'FINISHED'}
    sources, boundaries = exporter._object_optimization_plan(object_root)
    assert any(obj == object_root for obj, _matrix in sources)
    assert any(obj.name == 'JoinableSwitch' for obj, _matrix in sources)
    assert all(obj != object_instance for obj, _matrix, _context in boundaries)
    qml = (output / 'OptimizedSwitches.qml').read_text(encoding='utf-8')
    assert len(re.findall(r'component OptimizedBoundary\d+: Node \{\s*id: root', qml)) == 6, qml
    assert qml.count('property var hoverText') == 6, qml
    assert qml.count('property real gain') == 6, qml
    assert qml.count('property int override_SwitchControl_step') == 6, qml
    assert 'override_SwitchControl_step: 2' in qml, qml
    assert 'override_SwitchControl_step: 3' in qml, qml
    assert qml.count('picker.hoverText: root.hoverText') == 6, qml
    assert 'hoverText: "Forward"' in qml and 'hoverText: "Reverse"' in qml, qml
    assert qml.count('id: handle') == 3, qml
    assert 'objectName: "JoinableSwitch"' not in qml, qml
    assert {obj: dict(obj.items()) for obj in linked.all_objects} == originals
    object_qml = (output / 'ObjectLevelSwitches.qml').read_text(encoding='utf-8')
    assert 'hoverText: "Object"' in object_qml, object_qml
    nested_qml = (output / 'NestedOptimized.qml').read_text(encoding='utf-8')
    nested_sources, _, nested_boundaries, _ = exporter._collection_optimization_plan(
        nested_optimized, set(nested_optimized.all_objects))
    assert any(obj.name == 'JoinableSwitch' for obj, _matrix in nested_sources)
    assert all(obj != inner for obj, _matrix, _context in nested_boundaries)
    assert 'property var outerCaption' in nested_qml, nested_qml
    assert 'outerCaption: "Nested"' in nested_qml, nested_qml
    assert 'hoverText: root.hoverText' in nested_qml, nested_qml
    assert 'validator: null' in nested_qml, nested_qml
    assert not re.search(r'OptimizedBoundary\d+Scope\d+', nested_qml), nested_qml
    assert '_boundaryScope' not in nested_qml, nested_qml
    assert len(re.findall(r'^\s*property var hoverText\s*$', nested_qml, re.MULTILINE)) == 2, nested_qml
    assert 'SwitchSource {' not in nested_qml, nested_qml
    assert 'objectName: "JoinableSwitch"' not in nested_qml, nested_qml
    explicit_qml = (output / 'ExplicitOptimized.qml').read_text(encoding='utf-8')
    assert 'hoverText: "Explicit"' in explicit_qml, explicit_qml
    assert 'hoverText: root.hoverText' not in explicit_qml.replace(
        'picker.hoverText: root.hoverText', ''), explicit_qml
    linked_handle = linked.objects['SwitchHandle']
    expected = (outer.matrix_world @ Matrix.Translation(-nested_source.instance_offset)
                @ inner.matrix_world @ Matrix.Translation(-linked.instance_offset)
                @ linked_handle.matrix_world)
    check_worlds(nested_qml, 'SwitchHandle', [expected], addon.AXIS_FIX)
    reusable_qml = (output / 'ReusableOptimized.qml').read_text(encoding='utf-8')
    assert 'hoverText: root.hoverText' in reusable_qml, reusable_qml

    runner = os.environ.get('OPTIMIZATION_QML_TEST_RUNNER')
    if runner:
        (output / 'tst_Boundaries.qml').write_text('''\
import QtQuick
import QtQuick3D
import QtTest

TestCase {
    name: "BoundaryProperties"
    Component { id: sceneComponent; OptimizedSwitches {} }
    Component { id: nestedComponent; NestedOptimized {} }
    Component { id: reusableComponent; ReusableOptimized { hoverText: "Reusable" } }
    Component { id: objectComponent; ObjectLevelSwitches {} }
    Component { id: explicitComponent; ExplicitOptimized {} }
    function controlValues(scene) {
        const values = [];
        const seen = new Set();
        function visit(node) {
            if (seen.has(node))
                return;
            seen.add(node);
            if (node.picker !== undefined && node.picker.hoverText) {
                values.push(node.picker.hoverText);
                return;
            }
            for (const child of node.data || [])
                visit(child);
        }
        visit(scene);
        return values.sort().join(",");
    }
    function test_boundaries() {
        const scene = sceneComponent.createObject(null);
        verify(scene !== null);
        const values = [];
        for (const child of scene.children) {
            if (child.hoverText !== undefined)
                values.push(child.hoverText);
        }
        compare(values.sort().join(","), "Forward,Forward,Reverse,Reverse");
        compare(controlValues(scene), "Forward,Forward,Reverse,Reverse");
        scene.destroy();
    }
    function test_nested() {
        const scene = nestedComponent.createObject(null);
        verify(scene !== null);
        scene.hoverText = "Nested";
        compare(controlValues(scene), "Nested,Nested");
        scene.hoverText = "Changed";
        compare(controlValues(scene), "Changed,Changed");
        scene.destroy();
    }
    function test_reusable() {
        const scene = reusableComponent.createObject(null);
        verify(scene !== null);
        compare(controlValues(scene), "Reusable");
        scene.hoverText = "Updated";
        compare(controlValues(scene), "Updated");
        scene.destroy();
    }
    function test_object_optimization() {
        const scene = objectComponent.createObject(null);
        verify(scene !== null);
        compare(controlValues(scene), "Object,Object");
        scene.destroy();
    }
    function test_explicit_parent_value() {
        const scene = explicitComponent.createObject(null);
        verify(scene !== null);
        compare(controlValues(scene), "Explicit,Explicit");
        scene.destroy();
    }
}
''')
        subprocess.run([runner, '-input', str(output / 'tst_Boundaries.qml')],
                       check=True, env=os.environ.copy())

    class FailingExporter(addon.BalsamExporter):
        def _obj_qml(self, obj, *args, **kwargs):
            if obj.name == 'SwitchHandle' and self._object_property_sources:
                raise RuntimeError('injected boundary export failure')
            return super()._obj_qml(obj, *args, **kwargs)

    failing = FailingExporter(str(output / 'FailedScene.qml'), settings)
    try:
        failing.export()
    except RuntimeError as error:
        assert str(error) == 'injected boundary export failure'
    else:
        raise AssertionError('Expected injected export failure')
    assert {obj: dict(obj.items()) for obj in linked.all_objects} == originals
    assert not failing._active_collection_qml_scopes
    assert not failing._object_property_sources
    assert not failing._instance_target_properties
    assert not failing._optimization_id_suffix

print('OPTIMIZATION_BOUNDARY_PROPERTIES_OK')
