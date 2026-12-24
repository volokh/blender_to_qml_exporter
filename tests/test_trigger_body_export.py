"""Run: Blender --background --factory-startup --python tests/test_trigger_body_export.py"""
import importlib.util
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy


root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'trigger_body_export_test', root / '__init__.py',
    submodule_search_locations=[str(root)],
)
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)


def clear_scene():
    for obj in list(bpy.context.scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)


def make_mesh(name):
    mesh = bpy.data.meshes.new(name + 'Mesh')
    mesh.from_pydata(
        [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
        [],
        [(0, 1, 2)],
    )
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def make_trigger(name, parent=None):
    obj = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(obj)
    obj['qml_type'] = 'Qml.TriggerBody'
    obj.parent = parent
    return obj


def make_exporter(output):
    settings = SimpleNamespace(
        report=lambda *_args: None,
        convert_coords=True,
        export_animations=False,
        export_lights=False,
        export_cameras=False,
        apply_modifiers=True,
        generate_lods=False,
        generate_lod_count=4,
        manual_lods=False,
    )
    return addon.BalsamExporter(str(output / 'Scene.qml'), settings)


clear_scene()
with tempfile.TemporaryDirectory(prefix='blender-trigger-body-') as folder:
    output = Path(folder)
    exporter = make_exporter(output)

    model = make_mesh('Hull')
    model['Node.layers'] = 2
    trigger = make_trigger('HullTrigger', model)
    trigger['onBodyEntered'] = 'console.log(`entered: ${collisionCount}`)'
    trigger['onBodyExited'] = ''
    bpy.context.view_layer.update()

    qml = '\n'.join(exporter._obj_qml(model, d=0))
    assert 'TriggerBody {' in qml, qml
    assert 'collisionShapes: LM.ConvexMeshShape {' in qml, qml
    assert 'source: "meshes/HullMesh.mesh"' in qml, qml
    assert 'enableDebugDraw: true' in qml, qml
    assert 'onBodyEntered: console.log(`entered: ${collisionCount}`)' in qml, qml
    assert 'onBodyExited:' not in qml, qml
    assert qml.count('Model {') == 1 and qml.count('TriggerBody {') == 1, qml
    assert qml.count('layers: 2') == 1, qml
    assert qml.index('Model {') < qml.index('layers: 2') < qml.index('TriggerBody {'), qml
    assert 'TriggerBody {\n        layers: parent.layers' in qml, qml

    clear_scene()
    for body_type in ('PASSIVE', 'ACTIVE'):
        exporter = make_exporter(output)
        holdout = make_mesh(f'Holdout_{body_type}')
        holdout.is_holdout = True
        bpy.context.view_layer.objects.active = holdout
        holdout.select_set(True)
        bpy.ops.rigidbody.object_add()
        holdout.rigid_body.type = body_type
        holdout_trigger = make_trigger(f'HoldoutTrigger_{body_type}', holdout)
        holdout_trigger['onBodyEntered'] = 'console.log("holdout")'
        bpy.context.view_layer.update()

        qml = '\n'.join(exporter._obj_qml(holdout, d=0))
        body_name = 'StaticRigidBody' if body_type == 'PASSIVE' else 'DynamicRigidBody'
        assert qml.startswith(f'{body_name} {{'), qml
        assert 'Model {' not in qml, qml
        assert '\n    TriggerBody {' in qml, qml
        assert qml.count(
            f'source: "meshes/Holdout_{body_type}Mesh.mesh"') == 2, qml
        assert 'LM.ConvexMeshShape {' in qml, qml
        assert 'onBodyEntered: console.log("holdout")' in qml, qml
        clear_scene()

    exporter = make_exporter(output)
    holdout = make_mesh('HoldoutCompartment')
    holdout.is_holdout = True
    bpy.context.view_layer.objects.active = holdout
    holdout.select_set(True)
    bpy.ops.rigidbody.object_add()
    holdout.rigid_body.type = 'PASSIVE'
    compartment = make_trigger('HoldoutCompartmentTrigger', holdout)
    compartment['compartmentName'] = 'CR'
    bpy.context.view_layer.update()
    qml = '\n'.join(exporter._obj_qml(holdout, d=0))
    assert 'Model {' not in qml, qml
    assert '\n    LM.CompartmentTrigger {' in qml, qml
    assert qml.count(
        'source: "meshes/HoldoutCompartmentMesh.mesh"') == 2, qml
    clear_scene()

    exporter_settings = SimpleNamespace(
        report=lambda *_args: None,
        convert_coords=True,
        export_animations=False,
        export_lights=False,
        export_cameras=False,
        apply_modifiers=True,
        generate_lods=True,
        generate_lod_count=4,
        manual_lods=True,
    )
    holdout = make_mesh('HoldoutNoLOD')
    holdout.is_holdout = True
    bpy.context.view_layer.objects.active = holdout
    holdout.select_set(True)
    bpy.ops.rigidbody.object_add()
    holdout.rigid_body.type = 'PASSIVE'
    holdout['Node.layers'] = 2
    bpy.context.view_layer.update()
    no_lod_exporter = addon.BalsamExporter(
        str(output / 'HoldoutNoLOD.qml'), exporter_settings)
    qml = '\n'.join(no_lod_exporter._obj_qml(holdout, d=0))
    assert 'HoldoutNoLODMesh_LODs.mesh' not in qml, qml
    assert 'HoldoutNoLODMesh_MLODs.mesh' not in qml, qml
    assert 'source: "meshes/HoldoutNoLODMesh.mesh"' in qml, qml
    clear_scene()

    clear_scene()
    exporter = make_exporter(output)
    trigger = make_trigger('ParentTrigger')
    child = make_mesh('ChildModel')
    child.parent = trigger
    trigger['onBodyEntered'] = 'console.log("enter")'
    trigger['onBodyExited'] = 'console.log("exit")'
    bpy.context.view_layer.update()

    qml = '\n'.join(exporter._obj_qml(trigger, d=0))
    assert qml.startswith('TriggerBody {'), qml
    assert 'source: "meshes/ChildModelMesh.mesh"' in qml, qml
    assert qml.count('Model {') == 1, qml
    assert 'onBodyEntered: console.log("enter")' in qml, qml
    assert 'onBodyExited: console.log("exit")' in qml, qml

    clear_scene()
    settings = SimpleNamespace(
        report=lambda *_args: None,
        convert_coords=True,
        export_animations=False,
        export_lights=False,
        export_cameras=False,
        apply_modifiers=True,
        generate_lods=True,
        generate_lod_count=4,
        manual_lods=True,
    )
    holdout_trigger_exporter = addon.BalsamExporter(
        str(output / 'HoldoutTrigger.qml'), settings)
    holdout_source = make_mesh('HoldoutTriggerSource')
    holdout_marker = make_trigger('HoldoutTriggerMarker', holdout_source)
    holdout_marker.is_holdout = True
    bpy.context.view_layer.update()
    qml = '\n'.join(holdout_trigger_exporter._obj_qml(holdout_source, d=0))
    assert 'Model {' in qml, qml
    assert 'HoldoutTriggerSourceMesh_LODs.mesh' not in qml, qml
    assert 'HoldoutTriggerSourceMesh_MLODs.mesh' not in qml, qml
    assert qml.count(
        'source: "meshes/HoldoutTriggerSourceMesh.mesh"') == 2, qml
    clear_scene()

    trigger = make_trigger('ParentTrigger')
    child = make_mesh('ChildModel')
    child.parent = trigger
    exporter = make_exporter(output)

    layer_parent = bpy.data.objects.new('TriggerLayerParent', None)
    bpy.context.collection.objects.link(layer_parent)
    layer_parent['Node.layers'] = 8
    trigger.parent = layer_parent
    bpy.context.view_layer.update()
    qml = '\n'.join(exporter._obj_qml(layer_parent, d=0))
    assert 'TriggerBody {\n        layers: parent.layers' in qml, qml

    trigger['onBodyEntered'] = ''
    trigger['onBodyExited'] = ''
    trigger['compartmentName'] = 'CR."Inner"'
    qml = '\n'.join(exporter._obj_qml(trigger, d=0))
    assert qml.startswith('LM.CompartmentTrigger {'), qml
    assert 'compartmentName: "CR.\\"Inner\\""' in qml, qml
    assert 'shipData: shipData_' in qml, qml
    assert 'source: "meshes/ChildModelMesh_001.mesh"' in qml, qml
    trigger['onBodyEntered'] = 'console.log("conflict")'
    try:
        exporter._obj_qml(trigger, d=0)
    except ValueError as error:
        assert 'cannot also specify body handlers' in str(error), error
    else:
        raise AssertionError('Conflicting compartment handlers were accepted')
    trigger['onBodyEntered'] = ''
    trigger['compartmentName'] = ''

    exporter = make_exporter(output)
    exporter.export()
    generated_qml = '\n'.join(
        path.read_text(encoding='utf-8') for path in output.glob('*.qml')
    )
    assert 'import QtQuick3D.Physics' in generated_qml, generated_qml
    assert 'import LogicModule as LM' in generated_qml, generated_qml

print('TRIGGER_BODY_EXPORT_TESTS_OK')
