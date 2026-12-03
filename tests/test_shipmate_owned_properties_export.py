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
    'shipmate_owned_properties_test', root / '__init__.py',
    submodule_search_locations=[str(root)],
)
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)

settings = SimpleNamespace(
    report=lambda *_args: None, convert_coords=True, export_animations=False,
    export_lights=False, export_cameras=False, apply_modifiers=False,
    generate_lods=False, manual_lods=False,
)


def empty(name, qml_type=None):
    obj = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(obj)
    if qml_type:
        obj['qml_type'] = qml_type
    return obj


def export_object(exporter, obj):
    bpy.context.view_layer.update()
    return '\n'.join(exporter._obj_qml(obj, d=0))


def assert_property_conflict(exporter, obj, name, conflicting_object=None):
    try:
        export_object(exporter, obj)
    except ValueError as error:
        message = str(error)
        expected = conflicting_object or obj
        assert expected.name in message and repr(name) in message and repr('self.' + name) in message, message
    else:
        raise AssertionError(f'Expected a {name!r} property conflict for {obj.name}')


with tempfile.TemporaryDirectory(prefix='blender-owned-properties-') as folder:
    output = Path(folder)
    exporter = addon.BalsamExporter(str(output / 'Scene.qml'), settings)

    for qml_type, generated_name in [
        ('Qml.MaterialSwitcher', 'activated'),
        ('Qml.NodeSwitcher', 'active'),
    ]:
        switcher = empty('Owned' + qml_type.split('.')[-1], qml_type)
        switcher['self.active'] = 'root.switchEnabled'
        switcher['self.another'] = 'root.otherValue'
        switcher['self.id'] = 'switcher'
        text = export_object(exporter, switcher)
        assert re.findall(r'^\s*' + generated_name + r': (.+)$', text, re.MULTILINE) == [
            'root.switchEnabled'], text
        assert 'id: switcher' in text and 'another: root.otherValue' in text, text
        if qml_type == 'Qml.MaterialSwitcher':
            assert not re.search(r'^\s*active\s*:', text, re.MULTILINE), text
        switcher['self.active'] = ''
        text = export_object(exporter, switcher)
        assert not re.search(r'^\s*' + generated_name + r'\s*:', text, re.MULTILINE), text
        assert 'another: root.otherValue' in text, text
        switcher['active'] = False
        assert_property_conflict(exporter, switcher, 'active')
        del switcher['active']
        export_object(exporter, switcher)
        bpy.data.objects.remove(switcher, do_unlink=True)

    plain = empty('PlainSelfActive')
    plain['self.active'] = 'root.switchEnabled'
    assert 'active: root.switchEnabled' in export_object(exporter, plain)
    plain['active'] = True
    assert_property_conflict(exporter, plain, 'active')
    del plain['self.active']
    assert 'property bool active: true' in export_object(exporter, plain)
    bpy.data.objects.remove(plain, do_unlink=True)

    rheostat = empty('Rheostat', 'Qml.Rheostat')
    rheostat['value'] = [1.0, 2.0, 3.0]
    rheostat['self.value'] = 'root.otherValue'
    assert_property_conflict(exporter, rheostat, 'value')
    del rheostat['value']
    text = export_object(exporter, rheostat)
    assert re.findall(r'^\s*value: (.+)$', text, re.MULTILINE) == ['root.otherValue'], text
    bpy.data.objects.remove(rheostat, do_unlink=True)

    for name in ['boundAmount', 'objectName', 'easing.type', 'id']:
        obj = empty('Conflict_' + name)
        obj[name] = 0
        obj['self.' + name] = ''
        assert_property_conflict(exporter, obj, name)
        bpy.data.objects.remove(obj, do_unlink=True)

    conflict = empty('SceneConflict')
    conflict['enabled'] = False
    conflict['self.enabled'] = 'true'
    full_exporter = addon.BalsamExporter(str(output / 'InvalidScene.qml'), settings)
    try:
        full_exporter.export()
    except ValueError as error:
        assert conflict.name in str(error) and "'self.enabled'" in str(error), error
    else:
        raise AssertionError('Expected full scene export to fail on conflicting properties')
    assert not (output / 'InvalidScene.qml').exists()
    bpy.data.objects.remove(conflict, do_unlink=True)

    parent = empty('SeparateParent')
    child = empty('SeparateChild')
    child.parent = parent
    parent['quantity'] = 1
    child['self.quantity'] = 'root.quantity'
    text = export_object(exporter, parent)
    assert 'property int quantity: 1' in text and 'quantity: root.quantity' in text, text
    bpy.data.objects.remove(child, do_unlink=True)
    bpy.data.objects.remove(parent, do_unlink=True)

    collection = bpy.data.collections.new('OwnedSwitchers')
    switcher = bpy.data.objects.new('CollectionSwitcher', None)
    switcher['qml_type'] = 'Qml.MaterialSwitcher'
    switcher['self.active'] = 'root.collectionEnabled'
    switcher['self.another'] = 'root.otherValue'
    collection.objects.link(switcher)
    instance = empty('Instance')
    instance.instance_type = 'COLLECTION'
    instance.instance_collection = collection
    export_object(exporter, instance)
    component = (output / 'OwnedSwitchers.qml').read_text()
    assert 'activated: root.collectionEnabled' in component, component
    assert 'another: root.otherValue' in component, component
    assert not re.search(r'^\s*active\s*:', component, re.MULTILINE), component
    switcher['active'] = True
    conflict_exporter = addon.BalsamExporter(str(output / 'Conflict.qml'), settings)
    assert_property_conflict(conflict_exporter, instance, 'active', switcher)
    assert switcher['active'] is True and switcher['self.active'] == 'root.collectionEnabled'

print('SHIPMATE_OWNED_PROPERTIES_EXPORT_TESTS_OK')
