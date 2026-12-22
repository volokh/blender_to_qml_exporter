import json

import bpy
from bpy.props import StringProperty
from bpy.types import Operator, Panel

from .qt_export_context import ShipmateExportContext


QML_TYPE = 'Qml.TriggerBody'
PROPERTY_NAMES = {'qml_type', 'onBodyEntered', 'onBodyExited', 'compartmentName'}


class OBJECT_OT_add_qml_trigger_body(Operator):
    bl_idname = 'object.add_qml_trigger_body'
    bl_label = QML_TYPE
    bl_description = 'Add a Qml.TriggerBody marker'
    bl_options = {'REGISTER', 'UNDO'}

    onBodyEntered: StringProperty(
        name='On Body Entered',
        default='',
        description='QML handler exported as onBodyEntered without quotes',
    )
    onBodyExited: StringProperty(
        name='On Body Exited',
        default='',
        description='QML handler exported as onBodyExited without quotes',
    )
    compartmentName: StringProperty(
        name='Compartment Name',
        default='',
        description='Track the character in this ship compartment; leave empty for a general trigger',
    )

    def execute(self, context):
        obj = bpy.data.objects.new(QML_TYPE, None)
        obj.empty_display_type = 'PLAIN_AXES'
        obj.empty_display_size = 0.25
        context.collection.objects.link(obj)
        obj.location = context.scene.cursor.location
        obj['qml_type'] = QML_TYPE
        obj['onBodyEntered'] = self.onBodyEntered
        obj['onBodyExited'] = self.onBodyExited
        obj['compartmentName'] = self.compartmentName

        for selected in context.selected_objects:
            selected.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        return {'FINISHED'}


class OBJECT_OT_enable_compartment_tracking(Operator):
    bl_idname = 'object.enable_compartment_tracking'
    bl_label = 'Enable Compartment Tracking'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.object is not None and is_qml_trigger_body(context.object)

    def execute(self, context):
        context.object['compartmentName'] = ''
        return {'FINISHED'}


class OBJECT_PT_qml_trigger_body(Panel):
    bl_label = 'QML TriggerBody'
    bl_idname = 'OBJECT_PT_qml_trigger_body'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'object'

    @classmethod
    def poll(cls, context):
        return context.object is not None and is_qml_trigger_body(context.object)

    def draw(self, context):
        layout = self.layout
        layout.prop(context.object, '["qml_type"]', text='Qml Type')
        layout.prop(context.object, '["onBodyEntered"]', text='On Body Entered')
        layout.prop(context.object, '["onBodyExited"]', text='On Body Exited')
        if 'compartmentName' in context.object:
            layout.prop(context.object, '["compartmentName"]', text='Compartment Name')
        else:
            layout.operator(OBJECT_OT_enable_compartment_tracking.bl_idname)


def is_qml_trigger_body(obj):
    return obj.type == 'EMPTY' and obj.get('qml_type', '') == QML_TYPE


def export_qml_trigger_body(obj, context: ShipmateExportContext):
    indent = '    ' * context.depth
    member_indent = '    ' * (context.depth + 1)
    shape_indent = '    ' * (context.depth + 2)
    compartment_name = obj.get('compartmentName', '').strip()
    if compartment_name and (obj.get('onBodyEntered', '') or obj.get('onBodyExited', '')):
        raise ValueError(f"'{obj.name}': compartment triggers cannot also specify body handlers")
    lines = [f'{indent}{"LM.CompartmentTrigger" if compartment_name else "TriggerBody"} {{']
    if compartment_name:
        lines.extend([
            f'{member_indent}compartmentName: {json.dumps(compartment_name, ensure_ascii=True)}',
            f'{member_indent}shipData: shipData_',
        ])
    if context.mesh_source:
        lines.extend([
            f'{member_indent}collisionShapes: LM.ConvexMeshShape {{',
            f'{shape_indent}source: "{context.mesh_source}"',
            f'{shape_indent}enableDebugDraw: true',
            f'{member_indent}}}',
        ])
    for name in ('onBodyEntered', 'onBodyExited'):
        value = obj.get(name, '')
        if value:
            lines.append(f'{member_indent}{name}: {value}')
    lines.append(f'{indent}}}')
    return lines


classes = (
    OBJECT_OT_add_qml_trigger_body,
    OBJECT_OT_enable_compartment_tracking,
    OBJECT_PT_qml_trigger_body,
)


def qml_trigger_body_register():
    for cls in classes:
        bpy.utils.register_class(cls)


def qml_trigger_body_unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == '__main__':
    qml_trigger_body_register()
