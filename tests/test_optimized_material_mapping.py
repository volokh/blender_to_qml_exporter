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

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'optimized_material_mapping_test', root / '__init__.py',
    submodule_search_locations=[str(root)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)

settings = SimpleNamespace(
    report=lambda *_args: None, convert_coords=False, export_animations=False,
    export_lights=False, export_cameras=False, apply_modifiers=True,
    generate_lods=False, manual_lods=False,
)


def triangle(name, x, material=None):
    data = bpy.data.meshes.new(name + 'Mesh')
    data.from_pydata([(x, 0, 0), (x + 1, 0, 0), (x, 1, 0)], [], [(0, 1, 2)])
    if material:
        data.materials.append(material)
    return bpy.data.objects.new(name, data)


with tempfile.TemporaryDirectory(prefix='optimized-material-mapping-') as tmp:
    output = Path(tmp)
    collection = bpy.data.collections.new('MaterialMapping')
    collection['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(collection)
    material_a = bpy.data.materials.new('MappingA')
    material_b = bpy.data.materials.new('MappingB')
    material_c = bpy.data.materials.new('MappingC')
    first = triangle('First', 0, material_a)
    missing = triangle('NoMaterial', 10)
    second = triangle('Second', 20, material_b)
    second.data.materials.append(material_a)
    second.data.clear_geometry()
    second.data.from_pydata(
        [(20, 0, 0), (21, 0, 0), (20, 1, 0),
         (40, 0, 0), (41, 0, 0), (40, 1, 0)],
        [], [(0, 1, 2), (3, 4, 5)])
    second.data.polygons[1].material_index = 1
    shared = bpy.data.objects.new('ObjectOverride', first.data)
    shared.location.x = 30
    shared.material_slots[0].link = 'OBJECT'
    shared.material_slots[0].material = material_c
    empty_override = bpy.data.objects.new('EmptyObjectOverride', first.data)
    empty_override.location.x = 50
    empty_override.material_slots[0].link = 'OBJECT'
    empty_override.material_slots[0].material = None
    for obj in (first, second, shared):
        collection.objects.link(obj)
    pick_collection = bpy.data.collections.new('PickOnly')
    pick_collection['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(pick_collection)
    for obj in (missing, empty_override):
        pick_collection.objects.link(obj)
    object_collection = bpy.data.collections.new('ObjectLevelMaterialMapping')
    bpy.context.scene.collection.children.link(object_collection)
    object_root = triangle('MaterialRoot', 200, material_a)
    object_root['optimizeMeshes'] = True
    object_child = bpy.data.objects.new('MaterialChild', first.data)
    object_child.location.x = 210
    object_child.material_slots[0].link = 'OBJECT'
    object_child.material_slots[0].material = material_c
    object_child.parent = object_root
    object_collection.objects.link(object_root)
    object_collection.objects.link(object_child)
    bpy.context.view_layer.update()

    exporter = addon.BalsamExporter(str(output / 'Scene.qml'), settings)
    sources = [(obj, obj.matrix_world.copy())
               for obj in (first, missing, second, shared, empty_override)]
    source_state = {
        obj: ([slot.material for slot in obj.material_slots],
              [polygon.material_index for polygon in obj.data.polygons])
        for obj, _matrix in sources
    }
    with exporter._joined_optimization_object(collection, sources) as joined:
        actual = {}
        for polygon in joined.data.polygons:
            x = round(min((joined.matrix_world @ joined.data.vertices[i].co).x
                          for i in polygon.vertices))
            actual[x] = joined.material_slots[polygon.material_index].material
        assert actual == {0: material_a, 10: None, 20: material_b,
                          30: material_c, 40: material_a, 50: None}, actual
    with exporter._joined_optimization_object(
            collection, [sources[1], sources[2], sources[0], sources[3], sources[4]]) as joined:
        actual = {}
        for polygon in joined.data.polygons:
            x = round(min((joined.matrix_world @ joined.data.vertices[i].co).x
                          for i in polygon.vertices))
            actual[x] = joined.material_slots[polygon.material_index].material
        assert actual == {0: material_a, 10: None, 20: material_b,
                          30: material_c, 40: material_a, 50: None}, actual

    exporter.export()
    qml = (output / 'MaterialMapping.qml').read_text()
    materials = re.search(r'materials: \[ (.*?) \]', qml).group(1).split(', ')
    report = addon.validate_qt_mesh(str(output / 'meshes/MaterialMapping_OptimizedMesh.mesh'))
    subsets = report['meshes'][0]['subsets']
    actual = {materials[index]: (round(subset['boundsMin'][0]),
                                 round(subset['boundsMax'][0]))
              for index, subset in enumerate(subsets)}
    assert actual == {'mat_MappingA': (0, 41),
                      'mat_MappingB': (20, 21), 'mat_MappingC': (30, 31)}, actual
    assert 'DefaultMaterial' not in qml and '_qt_balsam_default_material' not in qml
    pick_qml = (output / 'PickOnly.qml').read_text()
    assert 'materials: [' not in pick_qml
    assert 'DefaultMaterial' not in pick_qml

    importer = sys.modules[spec.name + '.qt_mesh_importer']
    qt_mesh = importer.read_qt_mesh_file(
        output / 'meshes/MaterialMapping_OptimizedMesh.mesh')[0]
    indices = importer._read_index_buffer(qt_mesh)
    position = importer._attribute_map(qt_mesh)['attr_pos']
    triangles = {}
    for index, subset in enumerate(qt_mesh.subsets):
        subset_indices = indices[subset.offset:subset.offset + subset.count]
        for offset in range(0, len(subset_indices), 3):
            xs = [importer._read_vertex_attribute(qt_mesh, position, vertex)[0]
                  for vertex in subset_indices[offset:offset + 3]]
            triangles[round(min(xs))] = materials[index]
    assert triangles == {0: 'mat_MappingA', 20: 'mat_MappingB',
                         30: 'mat_MappingC', 40: 'mat_MappingA'}, triangles

    object_qml = (output / 'ObjectLevelMaterialMapping.qml').read_text()
    object_materials = re.search(r'materials: \[ (.*?) \]', object_qml).group(1).split(', ')
    object_mesh = importer.read_qt_mesh_file(
        output / 'meshes/MaterialRoot_OptimizedMesh.mesh')[0]
    object_indices = importer._read_index_buffer(object_mesh)
    object_position = importer._attribute_map(object_mesh)['attr_pos']
    object_triangles = {}
    for index, subset in enumerate(object_mesh.subsets):
        subset_indices = object_indices[subset.offset:subset.offset + subset.count]
        for offset in range(0, len(subset_indices), 3):
            xs = [importer._read_vertex_attribute(object_mesh, object_position, vertex)[0]
                  for vertex in subset_indices[offset:offset + 3]]
            object_triangles[round(min(xs))] = object_materials[index]
    assert object_triangles == {200: 'mat_MappingA', 210: 'mat_MappingC'}, object_triangles

    runner = os.environ.get('OPTIMIZATION_QML_TEST_RUNNER')
    if runner:
        (output / 'tst_Materials.qml').write_text('''\
import QtQuick
import QtQuick3D
import QtTest

TestCase {
    name: "OptimizedMaterials"
    Component { id: component; MaterialMapping {} }
    Component { id: pickComponent; PickOnly {} }
    function test_materials() {
        const scene = component.createObject(null);
        verify(scene !== null);
        const model = scene.children.find(child => child.objectName === "MaterialMapping");
        verify(model !== undefined);
        compare(model.materials.length, 3);
        verify(model.materials[1] !== null);
        scene.destroy();
    }
    function test_pick_only() {
        const scene = pickComponent.createObject(null);
        verify(scene !== null);
        const model = scene.children.find(child => child.objectName === "PickOnly");
        verify(model !== undefined);
        compare(model.materials.length, 0);
        scene.destroy();
    }
}
''')
        subprocess.run([runner, '-input', str(output / 'tst_Materials.qml')],
                       env=os.environ.copy(), check=True)

    addon.lod_settings_register()
    try:
        lod_first = triangle('FirstLOD1', 100)
        lod_second = triangle('SecondLOD1', 120, material_a)
        lod_missing = triangle('MissingLOD1', 110, material_b)
        for source, lod in ((first, lod_first), (second, lod_second),
                            (missing, lod_missing)):
            source.qt_lod_settings.enabled = True
            source.qt_lod_settings.lod1 = lod
        settings.manual_lods = True
        with exporter._joined_optimization_object(collection, sources) as joined:
            lod = joined.qt_lod_settings.lod1
            assert lod is not None
            lod_materials = {}
            for polygon in lod.data.polygons:
                x = round(min((lod.matrix_world @ lod.data.vertices[i].co).x
                              for i in polygon.vertices))
                lod_materials[x] = lod.material_slots[polygon.material_index].material
            assert lod_materials == {100: material_a, 110: None, 120: material_b,
                                     30: material_c, 50: None}, lod_materials
            data = addon.extract_mesh_data(
                joined, apply_modifiers=True, convert_coords=False,
                manual_lods=[{'level': 1, 'source': lod}])
            writer = sys.modules[spec.name + '.qt_mesh_writer']
            positions = writer._attribute_array(data, writer.ATTR_POSITION, 3)
            for subset in data['subsets_data']:
                material = joined.material_slots[subset['mat_idx']].material
                lod_range = subset['lods'][0]
                indices = data['indices'][lod_range['offset']:
                                          lod_range['offset'] + lod_range['count']]
                xs = {round(positions[index][0]) for index in indices}
                if material == material_a:
                    assert 100 in xs and 120 not in xs, xs
                if material == material_b:
                    assert 120 in xs and 100 not in xs, xs
        lod_exporter = addon.BalsamExporter(str(output / 'LodScene.qml'), settings)
        lod_exporter.export()
        lod_qml = (output / 'MaterialMapping.qml').read_text()
        lod_materials = re.search(r'materials: \[ (.*?) \]', lod_qml).group(1).split(', ')
        qt_lod_mesh = importer.read_qt_mesh_file(
            output / 'meshes/MaterialMapping_OptimizedMesh_MLODs.mesh')[0]
        lod_indices = importer._read_index_buffer(qt_lod_mesh)
        lod_position = importer._attribute_map(qt_lod_mesh)['attr_pos']
        lod_triangles = {}
        for index, subset in enumerate(qt_lod_mesh.subsets):
            if not subset.lods:
                continue
            level = subset.lods[0]
            subset_indices = lod_indices[level.offset:level.offset + level.count]
            for offset in range(0, len(subset_indices), 3):
                xs = [importer._read_vertex_attribute(qt_lod_mesh, lod_position, vertex)[0]
                      for vertex in subset_indices[offset:offset + 3]]
                lod_triangles[round(min(xs))] = lod_materials[index]
        assert lod_triangles == {
            100: 'mat_MappingA', 120: 'mat_MappingB',
            30: 'mat_MappingC'}, lod_triangles
    finally:
        settings.manual_lods = False
        addon.lod_settings_unregister()
    assert source_state == {
        obj: ([slot.material for slot in obj.material_slots],
              [polygon.material_index for polygon in obj.data.polygons])
        for obj, _matrix in sources
    }

print('OPTIMIZED_MATERIAL_MAPPING_OK')
