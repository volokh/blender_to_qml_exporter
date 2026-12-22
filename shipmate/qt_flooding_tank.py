"""Blender authoring options for a mesh exported as LM.FloodingTank."""
import math

import bpy
from bpy.props import FloatProperty
from bpy.types import Operator, Panel


QML_TYPE = "Qml.FloodingTank"
PROPERTY_NAMES = {"qml_type", "level", "tank_control", "tank_node"}


def is_qml_flooding_tank(obj):
    return obj.get("qml_type", "") == QML_TYPE


def flooding_tank_properties(properties):
    """Return QML members, excluding the mesh's ordinary Model members."""
    level = float(properties.get("level", 0.5))
    if not math.isfinite(level) or not 0.0 <= level <= 1.0:
        raise ValueError("FloodingTank level must be between 0 and 1")
    result = [("level", f"{level:.6f}")]
    for key, qml_name in (("tank_control", "tankControl"), ("tank_node", "node")):
        expression = properties.get(key, "")
        if expression:
            if not isinstance(expression, str) or not expression.strip():
                raise ValueError(f"FloodingTank {key} must be a QML expression")
            result.append((qml_name, expression.strip()))
    return result


def _get_level(obj):
    return float(obj.get("level", 0.5))


def _set_level(obj, value):
    obj["level"] = value


class OBJECT_OT_add_qml_flooding_tank(Operator):
    bl_idname = "object.add_qml_flooding_tank"
    bl_label = QML_TYPE
    bl_description = "Add a mesh exported as LM.FloodingTank"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        bpy.ops.mesh.primitive_cube_add(size=2.0, location=context.scene.cursor.location)
        obj = context.object
        obj.name = QML_TYPE
        obj["qml_type"] = QML_TYPE
        obj["level"] = 0.5
        obj["tank_control"] = ""
        obj["tank_node"] = ""
        return {'FINISHED'}


class OBJECT_PT_qml_flooding_tank(Panel):
    bl_label = "QML Flooding Tank"
    bl_idname = "OBJECT_PT_qml_flooding_tank"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'object'

    @classmethod
    def poll(cls, context):
        return context.object is not None and is_qml_flooding_tank(context.object)

    def draw(self, context):
        obj = context.object
        self.layout.prop(obj, "qml_flooding_tank_level", text="Level")
        for key, label in (("tank_control", "Tank control QML"), ("tank_node", "Node QML")):
            if key in obj:
                self.layout.prop(obj, f'["{key}"]', text=label)


classes = (OBJECT_OT_add_qml_flooding_tank, OBJECT_PT_qml_flooding_tank)


def qml_flooding_tank_register():
    bpy.types.Object.qml_flooding_tank_level = FloatProperty(
        name="Level", description="Filled fraction of the tank", min=0.0, max=1.0,
        get=_get_level, set=_set_level)
    for cls in classes:
        bpy.utils.register_class(cls)


def qml_flooding_tank_unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.Object.qml_flooding_tank_level
