"""Run with Blender --background --factory-startup --python-exit-code 1 --python this_file.py."""
import importlib.util
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy
from mathutils import Matrix, Vector

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'optimization_mirrored_winding_test', root / '__init__.py',
    submodule_search_locations=[str(root)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)
settings = SimpleNamespace(
    report=lambda *_args: None, convert_coords=True, export_animations=False,
    export_lights=False, export_cameras=False, apply_modifiers=True,
    generate_lods=False, manual_lods=False,
)


def triangle(name):
    mesh = bpy.data.meshes.new(name + 'Mesh')
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    return bpy.data.objects.new(name, mesh)


with tempfile.TemporaryDirectory(prefix='optimization-mirrored-winding-') as tmp:
    collection = bpy.data.collections.new('Mirrored')
    collection['optimizeMeshes'] = True
    bpy.context.scene.collection.children.link(collection)
    sources = []
    for index, scale in enumerate(((1, 1, 1), (-1, 1, 1), (-2, -3, 1), (2, 3, -1))):
        obj = triangle(f'Triangle{index}')
        obj.location.x = index * 10
        obj.rotation_euler = (0.3, 0.2, 0.4)
        obj.scale = scale
        collection.objects.link(obj)
        sources.append(obj)
    bpy.context.view_layer.update()
    original = [(obj.matrix_world.copy(), tuple(obj.data.polygons[0].vertices))
                for obj in sources]
    exporter = addon.BalsamExporter(str(Path(tmp) / 'Scene.qml'), settings)
    expected = [(obj.matrix_world.to_3x3().inverted().transposed()
                 @ Vector((0, 0, 1))).normalized() for obj in sources]
    with exporter._joined_optimization_object(
            collection, [(obj, obj.matrix_world.copy()) for obj in sources]) as joined:
        assert joined.scale == Vector((1, 1, 1))
        assert joined.rotation_euler.to_matrix() == Matrix.Identity(3)
        for polygon in joined.data.polygons:
            points = [joined.matrix_world @ joined.data.vertices[i].co
                      for i in polygon.vertices]
            index = round(sum(p.x for p in points) / len(points) / 10)
            normal = (points[1] - points[0]).cross(points[2] - points[0]).normalized()
            assert normal.dot(expected[index]) > 0.999, (index, normal, expected[index])
    exporter.export()
    qml = (Path(tmp) / 'Mirrored.qml').read_text()
    assert re.search(r'eulerRotation: Qt.vector3d\(0, 0, 0\)', qml), qml
    assert re.search(r'scale: Qt.vector3d\(1, 1, 1\)', qml), qml
    importer = sys.modules[spec.name + '.qt_mesh_importer']
    mesh = importer.read_qt_mesh_file(
        Path(tmp) / 'meshes/Mirrored_OptimizedMesh.mesh')[0]
    attributes = importer._attribute_map(mesh)
    indices = importer._read_index_buffer(mesh)
    for offset in range(0, len(indices), 3):
        points = [Vector(importer._read_vertex_attribute(mesh, attributes['attr_pos'], i))
                  for i in indices[offset:offset + 3]]
        index = round(sum(p.x for p in points) / 3 / 10)
        normal = (points[1] - points[0]).cross(points[2] - points[0]).normalized()
        assert normal.dot(addon.AXIS_FIX.to_3x3() @ expected[index]) > 0.999
    assert original == [(obj.matrix_world.copy(), tuple(obj.data.polygons[0].vertices))
                        for obj in sources]

print('OPTIMIZATION_MIRRORED_WINDING_OK')
