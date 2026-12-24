"""Run: Blender --background --factory-startup --python-exit-code 1 --python this_file.py."""
import importlib.util
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy


root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'mesh_import_materials_test', root / '__init__.py',
    submodule_search_locations=[str(root)],
)
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)
importer = sys.modules[spec.name + '.qt_mesh_importer']

bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)

mesh = bpy.data.meshes.new('TwoSubsets')
mesh.from_pydata(
    [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
    [],
    [(0, 1, 2), (0, 2, 3)],
)
material_a = bpy.data.materials.new('MaterialA')
material_b = bpy.data.materials.new('MaterialB')
mesh.materials.append(material_a)
mesh.materials.append(material_b)
mesh.polygons[1].material_index = 1
obj = bpy.data.objects.new('TwoSubsets', mesh)
bpy.context.collection.objects.link(obj)

settings = SimpleNamespace(
    report=lambda *_args: None,
    apply_modifiers=True,
    convert_coords=True,
    manual_lods=False,
    generate_lods=False,
)

with tempfile.TemporaryDirectory(prefix='blender-mesh-material-import-') as folder:
    path = Path(folder) / 'TwoSubsets.mesh'
    exporter = addon.BalsamExporter(str(path.with_suffix('.qml')), settings)
    assert exporter._obj_qml(obj)
    exported_path = next(Path(folder).glob('meshes/*.mesh'))

    imported = importer.import_qt_mesh_file(
        exported_path, convert_coords=True)
    assert len(imported) == 1
    materials = list(imported[0].data.materials)
    assert [mat.name for mat in materials] == ['subset_0', 'subset_1']
    assert all(mat.use_nodes and mat.node_tree is not None for mat in materials)

    base_colors = []
    for mat in materials:
        principled = next(
            node for node in mat.node_tree.nodes
            if node.type == 'BSDF_PRINCIPLED')
        output = mat.node_tree.nodes.get('Material Output')
        assert any(
            link.from_node == principled and link.to_node == output
            for link in mat.node_tree.links)
        color = tuple(principled.inputs['Base Color'].default_value)
        assert color == tuple(mat.diffuse_color), (color, mat.diffuse_color)
        assert principled.inputs['Roughness'].default_value == 0.5
        base_colors.append(color)
    assert base_colors[0] != base_colors[1]

print('MESH_IMPORT_MATERIALS_TESTS_OK')
