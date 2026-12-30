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

    linked_shipmate_nodes = []
    for parent_name, node_name, qml_type in (
            ('LinkedParent', 'LinkedMaterialSwitcher', 'Qml.MaterialSwitcher'),
            ('LinkedRheostatParent', 'LinkedRheostat', 'Qml.Rheostat'),
            ('LinkedAnimationParent', 'LinkedAnimation', 'Qml.PropertyAnimation')):
        parent = mesh(parent_name)
        node = bpy.data.objects.new(node_name, None)
        node['qml_type'] = qml_type
        if qml_type == 'Qml.PropertyAnimation':
            node['property'] = 'eulerRotation'
        node.parent = parent
        linked_shipmate_nodes.extend((parent, node))
    linked_shipmate_source = bpy.data.collections.new('LinkedShipmateSource')
    for obj in linked_shipmate_nodes:
        linked_shipmate_source.objects.link(obj)
    linked_object_library = output / 'linked-object.blend'
    bpy.data.libraries.write(
        str(linked_object_library), {linked_shipmate_source})
    for obj in linked_shipmate_nodes:
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.collections.remove(linked_shipmate_source)
    with bpy.data.libraries.load(str(linked_object_library), link=True) as (_, loaded):
        loaded.collections = ['LinkedShipmateSource']
    linked_shipmate_source = loaded.collections[0]

    collection = bpy.data.collections.new('CollectionFlag')
    collection['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(collection)
    collection.objects.link(mesh('CollectionMeshA'))
    collection.objects.link(mesh('CollectionMeshB'))
    property_mesh = mesh('PropertyMesh')
    property_mesh['prop'] = 1.0
    property_peer = mesh('PropertyPeer')
    property_peer['prop'] = 2.0
    collection.objects.link(property_mesh)
    collection.objects.link(property_peer)
    shipmate_instance = bpy.data.objects.new('LinkedShipmateInstance', None)
    shipmate_instance.instance_type = 'COLLECTION'
    shipmate_instance.instance_collection = linked_shipmate_source
    for parent_name in (
            'LinkedParent', 'LinkedRheostatParent', 'LinkedAnimationParent'):
        shipmate_instance[f'{parent_name}.objectName'] = f'"Current{parent_name}"'
    collection.objects.link(shipmate_instance)
    linked_child = bpy.data.objects.new(
        'NestedLinkedObject', linked.objects['LinkedMeshA'].data)
    linked_child['self.objectName'] = '"CurrentNestedLinkedObject"'
    linked_child.parent = shipmate_instance
    collection.objects.link(linked_child)
    linked_child_switcher = bpy.data.objects.new(
        'NestedLinkedMaterialSwitcher', None)
    linked_child_switcher['qml_type'] = 'Qml.MaterialSwitcher'
    linked_child_switcher.parent = linked_child
    nested = bpy.data.collections.new('NestedFlag')
    nested['optimizeMeshes'] = True
    nested.objects.link(mesh('NestedMeshA'))
    nested.objects.link(mesh('NestedMeshB'))
    collection.children.link(nested)

    object_collection = bpy.data.collections.new('ObjectFlag')
    bpy.context.scene.collection.children.link(object_collection)
    object_root = mesh('ObjectMeshRoot')
    object_root['optimizeMeshes'] = True
    object_root['prop'] = 1.0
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
    exporter = addon.BalsamExporter(str(enabled / 'Scene.qml'), settings)
    assert exporter.export() == {'FINISHED'}
    check_optimized(enabled)
    qml = read_output(enabled)
    for parent_name in (
            'LinkedParent', 'LinkedRheostatParent', 'LinkedAnimationParent'):
        assert f'objectName: "Current{parent_name}"' in qml, qml
        assert f'objectName: "{parent_name}"' not in qml, qml
    assert 'LM.MaterialSwitcher {' in qml, qml
    assert 'objectName: "CurrentNestedLinkedObject"' in qml, qml
    assert 'objectName: "NestedLinkedObject"' not in qml, qml
    assert 'LM.RheostatButton {' in qml, qml
    assert 'LM.PropertyAnimation {' in qml, qml
    assert 'objectName: "LinkedMeshA"' not in qml, qml
    assert list((enabled / 'meshes').rglob('CollectionFlag_OptimizedMesh.mesh'))
    assert 'property real prop: 1.0' in qml, qml
    assert 'objectName: "PropertyMesh"' not in qml, qml
    assert 'objectName: "PropertyPeer"' not in qml, qml
    assert 'property real prop: 1.0' in qml, qml
    assert 'property real override_PropertyPeer_prop: 2.0' in qml, qml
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
