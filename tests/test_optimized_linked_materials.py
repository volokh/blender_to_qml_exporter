"""Run with Blender --background --factory-startup --python-exit-code 1 --python this_file.py."""
import importlib.util
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'optimized_linked_materials_test', root / '__init__.py',
    submodule_search_locations=[str(root)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)

messages = []
settings = SimpleNamespace(
    report=lambda levels, message: messages.append((levels, message)),
    convert_coords=False, export_animations=False, export_lights=False,
    export_cameras=False, apply_modifiers=True, generate_lods=False,
    manual_lods=False,
)


def two_faces(name, x, materials):
    mesh = bpy.data.meshes.new(name + 'Mesh')
    mesh.from_pydata(
        [(x, 0, 0), (x + 1, 0, 0), (x, 1, 0),
         (x + 10, 0, 0), (x + 11, 0, 0), (x + 10, 1, 0)],
        [], [(0, 1, 2), (3, 4, 5)])
    for material in materials:
        mesh.materials.append(material)
    mesh.polygons[1].material_index = 1
    return bpy.data.objects.new(name, mesh)


with tempfile.TemporaryDirectory(prefix='optimized-linked-materials-') as tmp:
    output = Path(tmp)
    mat_a = bpy.data.materials.new('LinkedMat1')
    mat_b = bpy.data.materials.new('LinkedMat2')
    library = output / 'LinkedMaterials.blend'
    bpy.data.libraries.write(str(library), {mat_a, mat_b})
    with bpy.data.libraries.load(str(library), link=True) as (_, loaded):
        loaded.materials = ['LinkedMat1', 'LinkedMat2']
    linked_a, linked_b = loaded.materials
    assert linked_a.library and linked_b.library
    collection = bpy.data.collections.new('LinkedMaterialJoin')
    collection['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(collection)
    obj1 = two_faces('First', 0, (linked_a, linked_b))
    obj2 = two_faces('Second', 20, (linked_b, linked_a))
    collection.objects.link(obj1)
    collection.objects.link(obj2)
    bpy.context.view_layer.update()

    exporter = addon.BalsamExporter(str(output / 'Scene.qml'), settings)
    exporter.export()
    qml = (output / 'LinkedMaterialJoin.qml').read_text()
    material_list = re.search(r'materials: \[ (.*?) \]', qml).group(1).split(', ')
    assert len(material_list) == 2, material_list
    assert 'DefaultMaterial' not in qml and '_qt_balsam_default_material' not in qml
    importer = sys.modules[spec.name + '.qt_mesh_importer']
    qt_mesh = importer.read_qt_mesh_file(
        output / 'meshes/LinkedMaterialJoin_OptimizedMesh.mesh')[0]
    indices = importer._read_index_buffer(qt_mesh)
    position = importer._attribute_map(qt_mesh)['attr_pos']
    actual = {}
    for index, subset in enumerate(qt_mesh.subsets):
        for offset in range(subset.offset, subset.offset + subset.count, 3):
            xs = [importer._read_vertex_attribute(qt_mesh, position, vertex)[0]
                  for vertex in indices[offset:offset + 3]]
            actual[round(min(xs))] = material_list[index]
    assert actual == {
        0: addon.material_id_for_name(linked_a),
        10: addon.material_id_for_name(linked_b),
        20: addon.material_id_for_name(linked_b),
        30: addon.material_id_for_name(linked_a),
    }, actual
    assert [obj1.data.polygons[0].material_index, obj1.data.polygons[1].material_index] == [0, 1]
    assert [obj2.data.polygons[0].material_index, obj2.data.polygons[1].material_index] == [0, 1]

    mixed = two_faces('MixedSlots', 40, (linked_a,))
    mixed.data.materials.append(None)
    bpy.context.scene.collection.objects.link(mixed)
    bpy.context.view_layer.update()
    addon.BalsamExporter(str(output / 'MixedScene.qml'), settings).export()
    assert any('WARNING' in levels and 'material-free subsets' in message
               for levels, message in messages), messages
    assert 'DefaultMaterial' not in (output / 'MixedScene.qml').read_text()

print('OPTIMIZED_LINKED_MATERIALS_OK')
