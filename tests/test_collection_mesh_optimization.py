"""Run: Blender --background --factory-startup --python-exit-code 1 --python this_file.py."""
import importlib.util
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy


root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'collection_mesh_optimization_test', root / '__init__.py',
    submodule_search_locations=[str(root)],
)
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)

bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)


def mesh(name, x, material):
    data = bpy.data.meshes.new(name + 'Mesh')
    data.from_pydata(
        [(x, 0, 0), (x + 1, 0, 0), (x, 1, 0)],
        [],
        [(0, 1, 2)],
    )
    data.materials.append(material)
    obj = bpy.data.objects.new(name, data)
    return obj


settings = SimpleNamespace(
    report=lambda *_args: None,
    convert_coords=True,
    export_animations=False,
    export_lights=False,
    export_cameras=False,
    apply_modifiers=True,
    generate_lods=False,
    manual_lods=False,
)

with tempfile.TemporaryDirectory(prefix='blender-collection-optimize-') as folder:
    output = Path(folder)
    material = bpy.data.materials.new('OptimizedMaterial')
    second_material = bpy.data.materials.new('OptimizedMaterial2')
    optimized = bpy.data.collections.new('OptimizedCollection')
    optimized['optimizeMeshes'] = True
    optimized['Node.layers'] = 3
    bpy.context.scene.collection.children.link(optimized)

    first = mesh('JoinedA', 0, material)
    second = mesh('JoinedB', 2, second_material)
    second.data.materials.clear()
    second.data.materials.append(second_material)
    second.data.materials.append(material)
    second.data.polygons[0].material_index = 0
    optimized.objects.link(first)
    optimized.objects.link(second)
    protected_parent = mesh('ProtectedParent', 36, material)
    protected_middle = mesh('ProtectedMiddle', 38, material)
    protected_stop = mesh('ProtectedStop', 40, material)
    protected_middle.parent = protected_parent
    protected_stop.parent = protected_middle
    marker = bpy.data.objects.new('ProtectedAnimation', None)
    marker['qml_type'] = 'Qml.PropertyAnimation'
    marker['property'] = 'eulerRotation'
    marker.parent = protected_stop
    for item in (protected_parent, protected_middle, protected_stop, marker):
        optimized.objects.link(item)
    false_root = mesh('CollectionObjectBoundary', 1, material)
    false_root['optimizeMeshes'] = False
    false_child = mesh('CollectionObjectBoundaryChild', 1.5, material)
    false_child.parent = false_root
    optimized.objects.link(false_root)
    optimized.objects.link(false_child)

    inherited = bpy.data.collections.new('InheritedNested')
    third = mesh('JoinedC', 4, material)
    inherited.objects.link(third)
    optimized.children.link(inherited)

    boundary = bpy.data.collections.new('SeparateNested')
    boundary['optimizeMeshes'] = False
    fourth = mesh('SeparateD', 6, material)
    boundary.objects.link(fourth)
    optimized.children.link(boundary)

    transform_root = mesh('TransformOptimizeRoot', 70, material)
    transform_root['optimizeMeshes'] = True
    transform_root.location = (2.0, 3.0, 4.0)
    transform_root.rotation_euler = (0.2, 0.3, 0.4)
    transform_root.scale = (1.5, 1.25, 0.75)
    transform_middle = mesh('TransformOptimizeMiddle', 72, material)
    transform_middle.parent = transform_root
    transform_middle.location = (1.0, 2.0, 3.0)
    transform_stop = mesh('TransformOptimizeStop', 74, material)
    transform_stop.parent = transform_middle
    transform_stop.location = (4.0, 5.0, 6.0)
    transform_stop.rotation_euler = (0.1, 0.2, 0.3)
    transform_marker = bpy.data.objects.new('TransformAnimation', None)
    transform_marker['qml_type'] = 'Qml.PropertyAnimation'
    transform_marker['property'] = 'eulerRotation'
    transform_marker.parent = transform_stop
    for item in (
            transform_root, transform_middle, transform_stop,
            transform_marker):
        optimized.objects.link(item)

    curve_data = bpy.data.curves.new('OptimizedCurveData', 'CURVE')
    curve_data.dimensions = '3D'
    curve_data.resolution_u = 1
    curve_data.bevel_depth = 0.2
    spline = curve_data.splines.new('POLY')
    spline.points.add(1)
    spline.points[0].co = (20.0, 0.0, 0.0, 1.0)
    spline.points[1].co = (21.0, 0.0, 0.0, 1.0)
    curve = bpy.data.objects.new('JoinedCurve', curve_data)
    optimized.objects.link(curve)

    modifier_collection = bpy.data.collections.new('ModifierCollection')
    modifier_collection['optimizeMeshes'] = True
    modifier_mesh = bpy.data.meshes.new('ModifierPlaneMesh')
    modifier_mesh.from_pydata(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
        [],
        [(0, 1, 2, 3)],
    )
    modifier_mesh.materials.append(material)
    modifier_object = bpy.data.objects.new('ModifierPlane', modifier_mesh)
    array = modifier_object.modifiers.new('TwoCopies', 'ARRAY')
    array.count = 2
    modifier_collection.objects.link(modifier_object)
    bpy.context.scene.collection.children.link(modifier_collection)

    object_owned = bpy.data.collections.new('ObjectOwnedOptimization')
    object_root = mesh('ObjectOptimizeRoot', 10, material)
    object_root['optimizeMeshes'] = True
    object_child = mesh('ObjectOptimizeChild', 12, material)
    object_child.parent = object_root
    object_boundary = mesh('ObjectOptimizeBoundary', 14, material)
    object_boundary['optimizeMeshes'] = False
    object_boundary.parent = object_child
    object_owned.objects.link(object_root)
    object_owned.objects.link(object_child)
    object_owned.objects.link(object_boundary)
    object_instance_source = bpy.data.collections.new(
        'ObjectOptimizeInstanceSource')
    object_instance_source.objects.link(
        mesh('ObjectOptimizeInstanceMesh', 16, material))
    object_instance = bpy.data.objects.new('ObjectOptimizeInstance', None)
    object_instance.instance_type = 'COLLECTION'
    object_instance.instance_collection = object_instance_source
    object_instance.parent = object_root
    object_owned.objects.link(object_instance)
    bpy.context.scene.collection.children.link(object_owned)

    scaled_root = mesh('ScaledOptimizeRoot', 0, material)
    scaled_root['optimizeMeshes'] = True
    scaled_root.scale = (2.0, 3.0, 4.0)
    scaled_child = mesh('ScaledOptimizeChild', 2, material)
    scaled_child.parent = scaled_root
    scaled_child.location = (1.0, 0.0, 0.0)
    scaled_child.scale = (0.5, 0.25, 0.75)
    object_owned.objects.link(scaled_root)
    object_owned.objects.link(scaled_child)

    empty_root = bpy.data.objects.new('EmptyOptimizer', None)
    empty_root['optimizeMeshes'] = True
    empty_child = mesh('EmptyOptimizerChild', 30, material)
    empty_child.parent = empty_root
    bpy.context.scene.collection.objects.link(empty_root)
    bpy.context.scene.collection.objects.link(empty_child)

    controlled = mesh('ControlledParent', 8, material)
    control = bpy.data.objects.new('ControlledChild', None)
    control['qml_type'] = 'Qml.Rheostat'
    control.parent = controlled
    optimized.objects.link(controlled)
    optimized.objects.link(control)

    original_objects = {
        obj.name: (obj.data, tuple(obj.matrix_world.translation))
        for obj in [first, second, third, fourth, controlled]
    }
    bpy.context.view_layer.update()

    exporter = addon.BalsamExporter(str(output / 'Scene.qml'), settings)
    assert exporter.export() == {'FINISHED'}

    component = (output / 'OptimizedCollection.qml').read_text(encoding='utf-8')
    modifier_component = (output / 'ModifierCollection.qml').read_text(
        encoding='utf-8')
    boundary_component = (output / 'SeparateNested.qml').read_text(encoding='utf-8')
    scene = (output / 'Scene.qml').read_text(encoding='utf-8')
    object_component = (
        output / 'ObjectOwnedOptimization.qml').read_text(encoding='utf-8')
    scene_qml = (output / 'Scene.qml').read_text(encoding='utf-8')

    optimized_sources = [
        path for path in output.joinpath('meshes').glob(
            'OptimizedCollection_OptimizedMesh.mesh')
    ]
    assert len(optimized_sources) == 1, sorted(path.name for path in output.joinpath('meshes').glob('*.mesh'))
    assert component.count(
        'objectName: "OptimizedCollection"') == 2, component
    assert 'objectName: "JoinedA"' not in component
    assert 'objectName: "JoinedB"' not in component
    assert 'objectName: "JoinedC"' not in component
    assert 'objectName: "ProtectedParent"' not in component
    assert 'objectName: "ProtectedMiddle"' not in component
    assert 'objectName: "ProtectedStop"' in component
    assert 'LM.PropertyAnimation {' in component

    expected_matrix = (
        addon.AXIS_FIX @ transform_stop.matrix_world
        @ addon.AXIS_FIX.inverted())
    expected_pos, _rotation, _scale = expected_matrix.decompose()
    stop_name_index = component.index(
        'objectName: "TransformOptimizeStop"')
    transformed = component[
        component.rfind('Model {', 0, stop_name_index):]
    assert 'objectName: "TransformOptimizeStop"' in transformed
    position = re.search(
        r'position:\s*Qt\.vector3d\(([^)]+)\)', transformed)
    assert position is not None, transformed
    actual_pos = tuple(float(value.strip()) for value in position.group(1).split(','))
    assert all(abs(actual - expected) < 1e-4
               for actual, expected in zip(actual_pos, expected_pos)), (
                   actual_pos, tuple(expected_pos), component)
    assert 'objectName: "JoinedCurve"' not in component
    assert 'objectName: "ControlledParent"' in component
    assert 'LM.RheostatButton {' in component
    assert 'objectName: "SeparateD"' in boundary_component
    assert 'objectName: "CollectionObjectBoundary"' in component
    assert 'objectName: "CollectionObjectBoundaryChild"' in component
    assert 'optimizeMeshes' not in component + boundary_component
    assert 'layers: 3' in scene
    assert component.count('layers: parent.layers') >= 2
    assert re.search(
        r'materials: \[\s*mat_OptimizedMaterial\s*,'
        r'\s*mat_OptimizedMaterial2\s*\]',
        component), component
    assert 'objectName: "ModifierCollection"' in modifier_component
    assert not list(output.joinpath('meshes').glob('OptimizedCurve*.mesh'))

    modifier_report = addon.validate_qt_mesh(str(
        output / 'meshes/ModifierCollection_OptimizedMesh.mesh'))
    assert modifier_report['meshes'][0]['lods'][0]['triangles'] == 4, modifier_report
    assert modifier_object.modifiers.get('TwoCopies') is not None
    settings.apply_modifiers = False
    modifier_without_toggle_exporter = addon.BalsamExporter(
        str(output / 'ModifierWithoutToggle.qml'), settings)
    modifier_without_toggle_exporter.export()
    modifier_without_toggle_report = addon.validate_qt_mesh(str(
        output / 'meshes/ModifierCollection_OptimizedMesh.mesh'))
    assert (modifier_without_toggle_report['meshes'][0]['lods'][0]['triangles']
            == 4), modifier_without_toggle_report
    settings.apply_modifiers = True
    assert 'objectName: "ObjectOptimizeRoot"' in object_component, object_component
    assert 'objectName: "ObjectOptimizeChild"' not in object_component
    assert 'objectName: "ObjectOptimizeBoundary"' in object_component
    assert 'objectName: "ObjectOptimizeInstance"' not in object_component
    assert 'objectName: "EmptyOptimizer"' in scene_qml
    assert 'objectName: "EmptyOptimizerChild"' not in scene_qml
    assert 'EmptyOptimizer_OptimizedMesh.mesh' in scene_qml

    object_parent = mesh('CollectionObjectParent', 22, material)
    object_start = mesh('CollectionObjectStart', 24, material)
    object_start['optimizeMeshes'] = True
    object_child = mesh('CollectionObjectStartChild', 26, material)
    object_child.parent = object_start
    object_start.parent = object_parent
    object_owned.objects.link(object_parent)
    object_owned.objects.link(object_start)
    object_owned.objects.link(object_child)
    bpy.context.view_layer.update()
    hierarchy_exporter = addon.BalsamExporter(
        str(output / 'ObjectHierarchy.qml'), settings)
    hierarchy_exporter.export()
    hierarchy_component = (
        output / 'ObjectOwnedOptimization.qml').read_text(encoding='utf-8')
    assert 'objectName: "CollectionObjectParent"' in hierarchy_component
    assert 'objectName: "CollectionObjectStart"' in hierarchy_component
    assert hierarchy_component.count(
        'objectName: "CollectionObjectStart"') == 1
    assert 'objectName: "CollectionObjectStartChild"' not in hierarchy_component
    assert hierarchy_component.index('objectName: "CollectionObjectParent"') < (
        hierarchy_component.index('objectName: "CollectionObjectStart"'))
    assert 'optimizeMeshes' not in object_component
    assert object_component.index('objectName: "ObjectOptimizeRoot"') < (
        object_component.index('ObjectOptimizeBoundary'))

    scaled_qml = (
        object_component[object_component.index('objectName: "ScaledOptimizeRoot"') - 30:]
        if 'objectName: "ScaledOptimizeRoot"' in object_component else '')
    assert 'scale: Qt.vector3d(1, 1, 1)' in scaled_qml, object_component
    scaled_mesh = addon.validate_qt_mesh(str(
        output / 'meshes/ScaledOptimizeRoot_OptimizedMesh.mesh'))
    assert scaled_mesh['meshes'][0]['subsets'][0]['boundsMin'][0] < -1.0
    assert scaled_mesh['meshes'][0]['subsets'][0]['boundsMax'][0] > 1.0

    report = addon.validate_qt_mesh(str(optimized_sources[0]))
    assert report['meshes'][0]['lods'][0]['vertices'] > 9, report
    assert len(report['meshes'][0]['subsets']) == 2, report
    assert [subset['name'] for subset in report['meshes'][0]['subsets']] == [
        'subset_0', 'subset_1'], report
    assert report['meshes'][0]['subsets'][0]['levels'][0]['vertices'] >= 6, report

    addon.lod_settings_register()
    try:
        lod_a = mesh('JoinedA_LOD1', 0, material)
        lod_b = mesh('JoinedB_LOD1', 2, material)
        for source, lod in [(first, lod_a), (second, lod_b)]:
            source.qt_lod_settings.enabled = True
            source.qt_lod_settings.lod1 = lod
        settings.manual_lods = True
        manual_exporter = addon.BalsamExporter(
            str(output / 'ManualScene.qml'), settings)
        manual_exporter.export()
        manual_sources = [
            path for path in output.joinpath('meshes').glob(
                'OptimizedCollection_OptimizedMesh_MLODs.mesh')
        ]
        assert len(manual_sources) == 1, manual_sources
        manual_report = addon.validate_qt_mesh(str(manual_sources[0]))
        assert len(manual_report['meshes'][0]['lods']) == 2, manual_report
        assert manual_report['meshes'][0]['lods'][1]['vertices'] > 12, manual_report
    finally:
        settings.manual_lods = False
        for source in [first, second]:
            source.qt_lod_settings.enabled = False
        addon.lod_settings_unregister()

    dense_mesh = bpy.data.meshes.new('DenseOptimizedMesh')
    vertices = [(float(x), float(y), 0.0)
                for y in range(11) for x in range(11)]
    faces = []
    for y in range(10):
        for x in range(10):
            corner = y * 11 + x
            faces.append((corner, corner + 1, corner + 12, corner + 11))
    dense_mesh.from_pydata(vertices, [], faces)
    dense_mesh.materials.append(material)
    dense = bpy.data.objects.new('DenseOptimizedObject', dense_mesh)
    optimized.objects.link(dense)
    bpy.context.view_layer.update()
    settings.generate_lods = True
    settings.generate_lod_count = 1
    generated_exporter = addon.BalsamExporter(
        str(output / 'GeneratedScene.qml'), settings)
    generated_exporter.export()
    generated_sources = [
        path for path in output.joinpath('meshes').glob(
            'OptimizedCollection_OptimizedMesh_LODs.mesh')
    ]
    assert len(generated_sources) == 1, generated_sources
    generated_report = addon.validate_qt_mesh(str(generated_sources[0]))
    assert len(generated_report['meshes'][0]['lods']) >= 2, generated_report

    assert len([obj for obj in bpy.data.objects
                if obj.name.startswith('__qt_optimize_')]) == 0
    for name, (data, translation) in original_objects.items():
        assert bpy.data.objects[name].data == data
        assert tuple(bpy.data.objects[name].matrix_world.translation) == translation

    hidden_collection = bpy.data.collections.new('HiddenInstanceSource')
    hidden_collection.hide_render = True
    hidden_collection.objects.link(mesh(
        'HiddenSourceMember', 16, material))
    hidden_parent = mesh('HiddenBarrierParent', 12, material)
    hidden_child = mesh('HiddenBarrierChild', 14, material)
    hidden_child.parent = hidden_parent
    hidden_instance = bpy.data.objects.new('HiddenBarrierInstance', None)
    hidden_instance.instance_type = 'COLLECTION'
    hidden_instance.instance_collection = hidden_collection
    hidden_instance.parent = hidden_child
    optimized.objects.link(hidden_parent)
    optimized.objects.link(hidden_child)
    optimized.objects.link(hidden_instance)
    bpy.context.view_layer.update()

    hidden_exporter = addon.BalsamExporter(
        str(output / 'HiddenBarrier.qml'), settings)
    hidden_exporter.export()
    hidden_component = (
        output / 'OptimizedCollection.qml').read_text(encoding='utf-8')
    assert hidden_component.count(
        'objectName: "OptimizedCollection"') == 2, hidden_component
    assert 'objectName: "HiddenBarrierParent"' not in hidden_component
    assert 'objectName: "HiddenBarrierChild"' not in hidden_component
    hidden_mesh = (
        output / 'meshes/OptimizedCollection_OptimizedMesh_LODs.mesh')
    hidden_report = addon.validate_qt_mesh(str(hidden_mesh))
    visible_vertices = hidden_report['meshes'][0]['lods'][0]['vertices']
    hidden_instance.hide_render = True
    bpy.context.view_layer.update()
    disabled_exporter = addon.BalsamExporter(
        str(output / 'HiddenDisabled.qml'), settings)
    disabled_exporter.export()
    disabled_mesh = (
        output / 'meshes/OptimizedCollection_OptimizedMesh_LODs.mesh')
    disabled_report = addon.validate_qt_mesh(str(disabled_mesh))
    assert (disabled_report['meshes'][0]['lods'][0]['vertices']
            == visible_vertices - 3), (visible_vertices, disabled_report)

    instance_source = bpy.data.collections.new('OptimizableInstanceSource')
    instanced_mesh = mesh('InstancedSourceMesh', 20, material)
    instanced_parent = mesh('InstancedProtectedParent', 22, material)
    instanced_parent.parent = instanced_mesh
    instanced_animation = bpy.data.objects.new(
        'InstancedProtectedAnimation', None)
    instanced_animation['qml_type'] = 'Qml.PropertyAnimation'
    instanced_animation['property'] = 'eulerRotation'
    instanced_animation.parent = instanced_parent
    instance_source.objects.link(instanced_mesh)
    instance_source.objects.link(instanced_parent)
    instance_source.objects.link(instanced_animation)
    traversable_instance = bpy.data.objects.new('TraversableInstance', None)
    traversable_instance.instance_type = 'COLLECTION'
    traversable_instance.instance_collection = instance_source
    traversable_instance.location.x = 3
    external_instance_parent = bpy.data.objects.new(
        'ExternalInstanceParent', None)
    traversable_instance.parent = external_instance_parent
    optimized.objects.link(traversable_instance)
    bpy.context.view_layer.update()

    traversable_exporter = addon.BalsamExporter(
        str(output / 'TraversableInstance.qml'), settings)
    traversable_exporter.export()
    traversable_component = (
        output / 'OptimizedCollection.qml').read_text(encoding='utf-8')
    assert 'objectName: "TraversableInstance"' not in traversable_component
    assert 'objectName: "OptimizedCollection"' in traversable_component
    assert 'objectName: "InstancedSourceMesh"' not in traversable_component
    assert 'objectName: "InstancedProtectedParent"' in traversable_component
    assert 'LM.PropertyAnimation {' in traversable_component

    preserved_source = bpy.data.collections.new(
        'PreservedInstanceSource')
    preserved_source['optimizeMeshes'] = False
    preserved_parent = mesh('PreservedInstanceParent', 40, material)
    preserved_child = mesh('PreservedInstanceChild', 42, material)
    preserved_child.parent = preserved_parent
    preserved_source.objects.link(preserved_parent)
    preserved_source.objects.link(preserved_child)
    preserved_instance = bpy.data.objects.new(
        'PreservedInstance', None)
    preserved_instance.instance_type = 'COLLECTION'
    preserved_instance.instance_collection = preserved_source
    preserved_instance.location.x = 5
    optimized.objects.link(preserved_instance)
    bpy.context.view_layer.update()
    preserved_exporter = addon.BalsamExporter(
        str(output / 'PreservedInstance.qml'), settings)
    preserved_exporter.export()
    preserved_component = (
        output / 'OptimizedCollection.qml').read_text(encoding='utf-8')
    assert 'objectName: "PreservedInstance"' not in preserved_component
    assert 'objectName: "PreservedInstanceParent"' in preserved_component
    assert 'objectName: "PreservedInstanceChild"' in preserved_component
    assert preserved_component.index(
        'objectName: "PreservedInstanceParent"') < (
            preserved_component.index(
                'objectName: "PreservedInstanceChild"'))

    instance_source['optimizeMeshes'] = False
    protected_exporter = addon.BalsamExporter(
        str(output / 'ProtectedInstance.qml'), settings)
    protected_exporter.export()
    protected_component = (
        output / 'OptimizedCollection.qml').read_text(encoding='utf-8')
    assert 'objectName: "TraversableInstance"' not in protected_component
    assert 'objectName: "InstancedSourceMesh"' in protected_component

    all_protected_source = bpy.data.collections.new(
        'AllProtectedInstanceSource')
    all_protected_source['optimizeMeshes'] = True
    all_protected_parent = mesh(
        'AllProtectedParent', 50, material)
    all_protected_child = mesh(
        'AllProtectedChild', 52, material)
    all_protected_child.parent = all_protected_parent
    all_protected_animation = bpy.data.objects.new(
        'AllProtectedAnimation', None)
    all_protected_animation['qml_type'] = 'Qml.PropertyAnimation'
    all_protected_animation['property'] = 'eulerRotation'
    all_protected_animation.parent = all_protected_parent
    for item in (
            all_protected_parent, all_protected_child,
            all_protected_animation):
        all_protected_source.objects.link(item)
    all_protected_instance = bpy.data.objects.new(
        'AllProtectedInstance', None)
    all_protected_instance.instance_type = 'COLLECTION'
    all_protected_instance.instance_collection = all_protected_source
    optimized.objects.link(all_protected_instance)
    optimized['optimizeMeshes'] = True
    bpy.context.view_layer.update()
    all_protected_exporter = addon.BalsamExporter(
        str(output / 'AllProtectedInstance.qml'), settings)
    all_protected_exporter.export()
    all_protected_qml = (
        output / 'OptimizedCollection.qml').read_text(
            encoding='utf-8')
    assert 'objectName: "AllProtectedParent"' in all_protected_qml
    assert 'objectName: "AllProtectedChild"' in all_protected_qml
    assert 'LM.PropertyAnimation {' in all_protected_qml

    expected_joined = addon.validate_qt_mesh(str(
        output / 'meshes/OptimizedCollection_OptimizedMesh_LODs.mesh'))
    assert expected_joined['meshes'][0]['lods'][0]['vertices'] >= 3
    assert 'objectName: "InstancedProtectedParent"' in protected_component
    assert 'objectName: "InstancedProtectedParent"' in protected_component
    assert 'LM.PropertyAnimation {' in protected_component

    mixed_source = bpy.data.collections.new(
        'ObjectStartedLinkedSource')
    mixed_joinable = mesh('ObjectStartedJoinable', 60, material)
    mixed_plain = mesh('ObjectStartedPlain', 62, material)
    mixed_animated = mesh('ObjectStartedAnimated', 64, material)
    mixed_animated.parent = mixed_plain
    mixed_anim = bpy.data.objects.new('ObjectStartedAnimation', None)
    mixed_anim['qml_type'] = 'Qml.PropertyAnimation'
    mixed_anim['property'] = 'eulerRotation'
    mixed_anim.parent = mixed_animated
    for item in (mixed_joinable, mixed_plain, mixed_animated, mixed_anim):
        mixed_source.objects.link(item)

    local_object_root = mesh('ObjectStartedRoot', 58, material)
    local_object_root['optimizeMeshes'] = True
    local_link = bpy.data.objects.new('ObjectStartedLink', None)
    local_link.instance_type = 'COLLECTION'
    local_link.instance_collection = mixed_source
    local_link.parent = local_object_root
    optimized.objects.link(local_object_root)
    optimized.objects.link(local_link)
    bpy.context.view_layer.update()
    mixed_exporter = addon.BalsamExporter(
        str(output / 'ObjectStartedLinked.qml'), settings)
    mixed_exporter.export()
    mixed_component = (
        output / 'OptimizedCollection.qml').read_text(
            encoding='utf-8')
    assert 'objectName: "ObjectStartedJoinable"' not in mixed_component, mixed_component
    assert 'objectName: "ObjectStartedPlain"' not in mixed_component
    assert 'objectName: "ObjectStartedAnimated"' in mixed_component
    assert 'LM.PropertyAnimation {' in mixed_component

print('COLLECTION_MESH_OPTIMIZATION_TESTS_OK')
