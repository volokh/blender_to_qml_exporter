from bpy.types import Operator, Menu
from bpy.props import (
    StringProperty, BoolProperty, EnumProperty,
    FloatProperty, IntProperty
)
from bpy_extras.io_utils import ExportHelper, ImportHelper
from .qt_mesh_writer import write_mesh_file, extract_mesh_data, material_id_for_name, transform_collision_mesh, manual_lod_sources, custom_lod_distances_value
from .qt_cloth import cloth_modifier, rest_cloth_mesh, cloth_metadata
from .qt_mesh_importer import QtMeshImportError, import_qt_mesh_file
from .qt_mesh_validate import validate_qt_mesh
from .qt_simplifier import MAX_LOD_LEVEL
from .qt_lod_settings import active_lod_settings, lod_settings_register, lod_settings_unregister
from .qt_bsdf_mat_importer import mat_to_quick3d
from .qt_transform_format import roundToPrecesion, format_transform_number, format_transform_properties
from .shipmate.qt_shipmate import shipmate_register, shipmate_unregister, export_shipmate, shipmate_custom_property_names, ShipmateExportContext
from .shipmate.qt_flooding_tank import QML_TYPE as FLOODING_TANK_TYPE, PROPERTY_NAMES as FLOODING_TANK_PROPERTIES, flooding_tank_properties
from .shipmate.qt_step_sound import export_speaker
from .shipmate.qt_property_animation import is_qml_property_animation
from mathutils import Vector, Euler
from pathlib import Path
from contextlib import contextmanager, ExitStack
from idprop.types import IDPropertyArray, IDPropertyGroup
import re
import json
import struct
import math
import bmesh
import bpy
import shutil
import hashlib
from mathutils import Matrix

MESH_EXPORT_OBJECT_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT'}
QML_RESERVED_NAMES = frozenset((
    'as await break case catch class component const continue debugger default '
    'delete do else enum export extends false finally for function if implements '
    'import in instanceof interface let new null of on package pragma private '
    'property protected public readonly required return signal static super '
    'switch this throw true try typeof var void while with yield'
).split())

bl_info = {
    "name": "Qt Quick 3D Balsam Exporter Plugin",
    "author": "konvol",
    "version": (2, 2, 0),
    "blender": (4, 4, 0),
    "location": "File > Import/Export > Qt Quick 3D",
    "description": "Export Qt Quick 3D QML/native .mesh assets and import Qt Quick 3D .mesh files",
    "category": "Import-Export",
}


# ─────────────────────────────────────────────────────────────────
#  Qt .mesh binary format constants
#  Reverse-engineered from:
#    qtquick3d/src/utils/qssgmesh_p.h  (Qt 6.6, FILE_VERSION = 7)
#  @sa /opt/Qt/6.11.0/Src/qtquick3d/src/utils/qssgmesh.cpp
# ─────────────────────────────────────────────────────────────────

MESH_FILE_ID = 3365961549
MESH_FILE_VERSION = 7
MESH_FLAGS = 0
MULTI_MESH_FILE_ID = 555777497    # MultiMeshInfo::FILE_ID
MULTI_MESH_FILE_VERSION = 1
MESH_DATA_FILE_ID = 3365961549   # MeshDataHeader::FILE_ID
# latest (supports morph split, LODs, lightmaps)
MESH_DATA_FILE_VERSION = 7

COMPONENT_TYPE_UNSIGNED_INT16 = 4
COMPONENT_TYPE_UNSIGNED_INT32 = 6
COMPONENT_TYPE_FLOAT32 = 10

DRAW_MODE_TRIANGLES = 7
DRAW_MODE_LINES = 4

WINDING_CLOCKWISE = 2
WINDING_COUNTER_CLOCKWISE = 2

MESH_HEADER_SIZE = 12

##########


# QSSGRenderComponentType enum values
COMP_UINT8 = 1
COMP_UINT16 = 3
COMP_UINT32 = 5
COMP_UINT64 = 7
COMP_FLOAT32 = 10

LE = '<'   # all little-endian (x86/ARM default)

# Standard Qt Quick 3D vertex attribute names (must match exactly)
ATTR_POSITION = b"attr_pos"
ATTR_NORMAL = b"attr_norm"
ATTR_UV0 = b"attr_uv0"
ATTR_UV1 = b"attr_uv1"
ATTR_TANGENT = b"attr_textan"
ATTR_BINORMAL = b"attr_binormal"
ATTR_COLOR = b"attr_color"
ATTR_JOINTS = b"attr_joints"
ATTR_WEIGHTS = b"attr_weights"


# ══════════════════════════════════════════════════════════════════════════════
#  Qt .mesh format constants  (mirrors qssgmesh_p.h / qssgmesh.cpp)
# ══════════════════════════════════════════════════════════════════════════════

MULTI_HEADER_STRUCT_SIZE = 16
MULTI_ENTRY_STRUCT_SIZE = 16
MESH_HEADER_STRUCT_SIZE = 12
MESH_STRUCT_SIZE = 56
VERTEX_BUFFER_ENTRY_STRUCT_SIZE = 16
SUBSET_STRUCT_SIZE_V6 = 52

# _PAD4 = b"\x00\x00\x00\x00"
# ─────────────────────────────────────────────────────────────────
#  Low-level pack helpers
# ─────────────────────────────────────────────────────────────────


def _u32(v):
    return struct.pack(LE + 'I', int(v))


def _u16(v):
    return struct.pack(LE + 'H', int(v))


def _u64(v):
    return struct.pack(LE + 'Q', int(v))


def _f32(v):
    return struct.pack(LE + 'f', float(v))


def _utf16(s):
    return s.encode('utf-16le')


def uses_logic_module(text):
    return re.search(r'\bLM\.', text) is not None


AXIS_FIX = Matrix((
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, -1.0, 0.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
))


def blender_local_matrix(obj):
    if obj.parent:
        return obj.parent.matrix_world.inverted() @ obj.matrix_world
    return obj.matrix_world.copy()


def qt_local_matrix(obj, convert_coords=True):
    m = blender_local_matrix(obj)
    if convert_coords:
        m = AXIS_FIX @ m @ AXIS_FIX.inverted()
    return m


def qt_world_matrix(obj, convert_coords=True):
    m = obj.matrix_world.copy()
    if convert_coords:
        m = AXIS_FIX @ m @ AXIS_FIX.inverted()
    return m


def has_mirrored_handedness(obj, convert_coords=True):
    return qt_world_matrix(obj, convert_coords).to_3x3().determinant() < -1e-6


def _sign_component(value):
    return -1.0 if float(value) < 0.0 else 1.0


def qt_local_signed_scale(obj, convert_coords=True):
    scale = tuple(obj.scale[i] * obj.delta_scale[i] for i in range(3))
    if convert_coords:
        return (scale[0], scale[2], scale[1])
    return scale


def qt_local_trs(obj, convert_coords=True):
    m = qt_local_matrix(obj, convert_coords)
    loc, rot, scale = m.decompose()

    # Matrix decomposition cannot recover the user's original scale signs.
    # Select those signs, then compensate the rotation by the SAME axis flips.
    # Changing only scale (the old qt_local_trs_ helper) changes the transform.
    preferred = [_sign_component(v)
                 for v in qt_local_signed_scale(obj, convert_coords)]
    flips = [_sign_component(scale[i]) * preferred[i] for i in range(3)]
    if math.prod(flips) < 0.0:
        # A parent inverse/constraint can introduce reflection not present in
        # obj.scale. Keep the valid matrix decomposition in that case. A zero
        # scale axis, however, is free to absorb the orientation correction.
        zero_axis = next((i for i in range(3) if abs(scale[i]) < 1e-12), None)
        if zero_axis is None:
            preferred = [_sign_component(v) for v in scale]
            flips = [1.0, 1.0, 1.0]
        else:
            preferred[zero_axis] *= -1.0
            flips[zero_axis] *= -1.0

    rotation_matrix = rot.to_matrix() @ Matrix.Diagonal(Vector(flips))
    eul = rotation_matrix.to_euler('ZXY')  # Qt Quick 3D Node rotation order.
    signed_scale = tuple(abs(scale[i]) * preferred[i] for i in range(3))
    angles = tuple(math.degrees(v) for v in eul)
    return tuple(loc), angles, signed_scale


def qt_world_trs(obj, convert_coords=True):
    m = qt_world_matrix(obj, convert_coords)
    loc, rot, scale = m.decompose()
    angles = tuple(math.degrees(v) for v in rot.to_euler('ZXY'))
    signed_scale = tuple(scale)
    if m.to_3x3().determinant() < 0.0:
        signed_scale = (-signed_scale[0], signed_scale[1], signed_scale[2])
    return tuple(loc), angles, signed_scale


#####
# ══════════════════════════════════════════════════════════════════════════════
#  OffsetTracker  (mirrors MeshInternal::MeshOffsetTracker)
# ══════════════════════════════════════════════════════════════════════════════
'''
class _OffsetTracker:
    def __init__(self):
        self.counter = 0

    def advance(self, n: int):
        self.counter += n

    def aligned_advance(self, n: int) -> int:
        self.counter += n
        pad = 4 - (self.counter % 4)
        self.counter += pad
        return pad


def _pad(n: int) -> bytes:
    return _PAD4[:n]
'''


# ─────────────────────────────────────────────────────────────────
#  Common helpers
# ─────────────────────────────────────────────────────────────────


def sanitize(name):
    s = re.sub(r'[^A-Za-z0-9_]', '_', name)
    return ('_' + s if s and s[0].isdigit() else s) or '_'


def collection_qml_type_name(name):
    """Convert a Blender collection name to a stable QML component type."""
    words_ = re.findall(r'[A-Za-z0-9]+', name)
    type_name_ = ''.join(word_[0].upper() + word_[1:] for word_ in words_)
    if not type_name_:
        type_name_ = 'Collection'
    if type_name_[0].isdigit():
        type_name_ = f'Col{type_name_}'
    return type_name_


def qt_pos_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def qt_pos(value):
    """Blender Z-up → Qt Y-up coordinate conversion."""
    """Blender (X right, Y fwd, Z up)  →  Qt Quick 3D (X right, Y up, -Z fwd)"""

    value_ = tuple(value)
    return (value_[0], value_[2], -value_[1])


def qt_scale(value):
    value_ = tuple(value)
    return (value_[0], value_[2], value_[1])


def qt_rot(e):
    return (math.degrees(e.x),
            math.degrees(e.z),
            math.degrees(-e.y))


def inverse(t):
    return tuple(-1 * elem for elem in t)


# ─────────────────────────────────────────────────────────────────
#  PrincipledMaterial QML block
# ─────────────────────────────────────────────────────────────────

def mirror_info_for_obj(obj, convert_coords=True, instance_matrix=None, effective_world=None):
    signed_scale = qt_local_signed_scale(obj, convert_coords)
    scale_signs = tuple(_sign_component(v) for v in signed_scale)
    if effective_world is None:
        effective_world = qt_world_matrix(obj, convert_coords)
        if instance_matrix is not None:
            # Collection contents do not include their instancer in matrix_world.
            effective_world = instance_matrix @ effective_world
    mirrored = effective_world.to_3x3().determinant() < -1e-6

    # Object/instance reflection changes geometry and its tangent frame, not
    # the mesh's UV coordinates. Keep UVs intact; authored texture Mapping
    # transforms are exported separately by the material exporter.
    uv_scale = (1.0, 1.0)
    uv_offset = (0.0, 0.0)
    has_negative = any(v < 0.0 for v in scale_signs)

    if not mirrored and not has_negative:
        return None

    return {
        "mirrored": mirrored,
        "signed_scale": signed_scale,
        "scale_signs": scale_signs,
        "uv_scale": uv_scale,
        "uv_offset": uv_offset,
    }


def never_mirror_enabled(obj):
    """An object flag also protects the contents of a collection instance."""
    collection = getattr(obj, "instance_collection", None)
    return bool(obj.get("neverMirror", False) or
                (collection is not None and collection.get("neverMirror", False)))


def collection_has_never_mirror(collection, seen=None):
    seen = set() if seen is None else seen
    if collection in seen:
        return False
    seen.add(collection)
    if collection.get("neverMirror", False):
        return True
    for obj in collection.objects:
        if never_mirror_enabled(obj):
            return True
        nested = getattr(obj, "instance_collection", None)
        if nested is not None and collection_has_never_mirror(nested, seen):
            return True
    return any(collection_has_never_mirror(child, seen) for child in collection.children)


def never_mirror_frames(parent_linear, reference_linear, local_linear, position):
    """Two QML TRS frames implementing restoration about the object's origin.

    reference_linear is the desired world linear transform, with negative
    scale signs removed along the ancestry. Origin placement stays mirrored.
    SVD preserves shear from rotated/nonuniform ancestors; Matrix.decompose
    alone would silently lose it. NumPy is bundled with Blender.
    """
    import numpy as np
    parent = np.asarray(parent_linear, dtype=float)
    reference = np.asarray(reference_linear, dtype=float)
    local = np.asarray(local_linear, dtype=float)
    try:
        correction = np.linalg.solve(parent, reference) @ np.linalg.inv(local)
    except np.linalg.LinAlgError as exc:
        raise ValueError(
            "neverMirror requires nonzero object and ancestor scales") from exc
    if np.allclose(correction, np.eye(3), rtol=0, atol=1e-6):
        return None
    outer, scales, inner = np.linalg.svd(correction)
    # QML rotations are proper rotations; put any reflection into scale.
    if np.linalg.det(outer) < 0:
        outer[:, -1] *= -1
        scales[-1] *= -1
    if np.linalg.det(inner) < 0:
        inner[-1, :] *= -1
        scales[-1] *= -1
    pivot = np.asarray(position, dtype=float)
    return (pivot.tolist(), outer.tolist(), scales.tolist(),
            (-inner @ pivot).tolist(), inner.tolist())


def wrap_never_mirror(blocks, depth, name, frames, with_object_name=True):
    if frames is None or not blocks:
        return blocks
    position, outer, scale, inner_position, inner = frames

    def vec(v):
        return "Qt.vector3d(" + ", ".join(format(float(x), ".9g") for x in v) + ")"

    def quat(rows):
        q = Matrix(rows).to_quaternion()
        return "Qt.quaternion(" + ", ".join(format(float(x), ".9g") for x in q) + ")"
    indent = "    " * depth
    lines = [indent + "Node {", indent + "    // neverMirror: restore shape; keep the mirrored world origin.",
             indent + "    objectName: " +
             json.dumps(name + ".neverMirror") if with_object_name else "",
             indent + "    position: " + vec(position),
             indent + "    rotation: " + quat(outer),
             indent + "    scale: " + vec(scale),
             indent + "    Node {", indent +
             "        position: " + vec(inner_position),
             indent + "        rotation: " + quat(inner)]
    lines.extend(
        "        " + line for block in blocks for line in block.splitlines())
    lines.extend([indent + "    }", indent + "}"])
    return ["\n".join(lines)]


def restoration_component_suffix(actual_world, reference_world):
    # Placement-independent context: repeated identical instances reuse files.
    try:
        correction = actual_world.to_3x3().inverted() @ reference_world.to_3x3()
    except ValueError as exc:
        raise ValueError(
            "neverMirror requires nonzero ancestor scales") from exc
    values = [0.0 if abs(correction[r][c]) < 1e-6 else float(correction[r][c])
              for r in range(3) for c in range(3)]
    if all(abs(values[r * 3 + c] - (1.0 if r == c else 0.0)) < 1e-6
           for r in range(3) for c in range(3)):
        return ""
    signature = ",".join(f"{value:.6f}" for value in values)
    return "_Restore_" + hashlib.sha256(signature.encode("ascii")).hexdigest()[:12]


def mat_qml(mat, img_dir, exported_images, indent=1, material_id=None, mirror_info=None, with_object_name=True):
    return "\n".join(mat_to_quick3d(mat, img_dir, exported_images, indent, material_id, mirror_info, with_object_name))


def material_variant_suffix(mirror_info=None):
    if not mirror_info:
        return ""
    signs = "".join(
        "n" if v < 0.0 else "p" for v in mirror_info["scale_signs"])
    parity = "odd" if mirror_info["mirrored"] else "even"
    scale_digest = hashlib.sha1(
        ",".join(f"{v:.6g}" for v in mirror_info["signed_scale"]).encode(
            "utf-8")
    ).hexdigest()[:8]
    return f"_mirror_{signs}_{parity}_{scale_digest}"


'''
def material_id_for_name(name, mirror_info=None, material_lib=None):
    suffix = material_variant_suffix(mirror_info)
    id_ = f"mat_{sanitize(name)}{suffix}"
    if material_lib:
        id_+= f"_{sanitize(material_lib)}"

    return id_
'''

# ─────────────────────────────────────────────────────────────────
#  Light / Camera QML
# ─────────────────────────────────────────────────────────────────

_LIGHT_MAP = {'POINT': 'PointLight', 'SUN': 'DirectionalLight',
              'SPOT': 'SpotLight', 'AREA': 'AreaLight'}


def light_qml(obj, d=2, convert_coords=False, with_object_name=True):
    l = obj.data
    t = _LIGHT_MAP.get(l.type, 'PointLight')
    ind = "    " * d
    ind1 = "    " * (d + 1)
    pos, rot, sc = qt_local_trs(obj, convert_coords)
    # pos = qt_pos(obj.location)
    # rot = qt_rot(obj.rotation_euler)
    col = l.color
    lines = [f"{ind}{t} {{",
             f'{ind1}objectName: "{obj.name}"' if with_object_name else "",
             f"{ind1}position: Qt.vector3d{pos}",
             f"{ind1}scale: {sc}",
             f"{ind1}eulerRotation: Qt.vector3d{rot}",
             f"{ind1}color: Qt.rgba({col.r:.4f},{col.g:.4f},{col.b:.4f},1.0)",
             f"{ind1}brightness: {l.energy:.4f}"]
    if l.type == 'SPOT':
        lines += [f"{ind1}coneAngle: {math.degrees(l.spot_size):.4f}",
                  f"{ind1}innerConeAngle: {math.degrees(l.spot_size * (1 - l.spot_blend)):.4f}"]
    if l.use_shadow:
        lines.append(f"{ind1}castsShadow: true")
    lines.append(f"{ind}}}")
    return "\n".join(lines)


def camera_qml(obj, d=2, convert_coords=False, with_object_name=True):
    cam = obj.data
    ind = "    " * d
    ind1 = "    " * (d + 1)
    pos, rot, sc = qt_local_trs(obj, convert_coords)
    # pos = qt_pos(obj.location)
    # rot = qt_rot(obj.rotation_euler)
    if cam.type == 'ORTHO':
        lines = [f"{ind}OrthographicCamera {{",
                 f"{ind1}horizontalMagnification: {cam.ortho_scale:.4f}"]
    else:
        lines = [f"{ind}PerspectiveCamera {{",
                 f"{ind1}fieldOfView: {math.degrees(cam.angle):.4f}",
                 f"{ind1}fieldOfViewOrientation: PerspectiveCamera.Vertical"]
    lines += [f'{ind1}objectName: "{obj.name}"' if with_object_name else "",
              f"{ind1}position: Qt.vector3d{pos}",
              f"{ind1}scale: {sc}",
              f"{ind1}eulerRotation: Qt.vector3d{rot}",
              f"{ind1}clipNear: {cam.clip_start:.4f}",
              f"{ind1}clipFar: {cam.clip_end:.4f}",
              f"{ind}}}"]
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────
#  Animation → Timeline QML
# ─────────────────────────────────────────────────────────────────

def anim_qml(scene, node_ids, d=2, precision=roundToPrecesion):
    if not any(o.animation_data and o.animation_data.action
               for o in scene.objects):
        return ""

    fps = scene.render.fps
    s, e = scene.frame_start, scene.frame_end
    def I(n): return "    " * n
    lines = [f"{I(d)}Timeline {{",
             f"{I(d + 1)}id: timeline",
             f"{I(d + 1)}startFrame: {s}", f"{I(d + 1)}endFrame: {e}",
             f"{I(d + 1)}enabled: true",
             f"{I(d + 1)}animations: [",
             f"{I(d + 2)}TimelineAnimation {{",
             f"{I(d + 3)}duration: {int((e - s) / fps * 1000)}",
             f"{I(d + 3)}from: {s}", f"{I(d + 3)}to: {e}",
             f"{I(d + 3)}running: true", f"{I(d + 3)}loops: Animation.Infinite",
             f"{I(d + 2)}}}", f"{I(d + 1)}]", ""]

    prop_map = {
        'location': ('position', lambda v: qt_pos(Vector(v))),
        'rotation_euler': ('eulerRotation', lambda v: qt_rot(Euler(v, 'XYZ'))),
        'scale': ('scale', lambda v: qt_scale(Vector(v))),
    }

    for obj in scene.objects:
        if not (obj.animation_data and obj.animation_data.action):
            continue
        nid = node_ids.get(obj.name)
        if not nid:
            continue
        groups = {}
        for fc in obj.animation_data.action.fcurves:
            groups.setdefault(fc.data_path, {})[fc.array_index] = fc
        for dp, idx_map in groups.items():
            if dp not in prop_map:
                continue
            qt_prop, conv = prop_map[dp]
            frames = sorted(set(int(kp.co[0]) for fc in idx_map.values()
                                for kp in fc.keyframe_points))
            if not frames:
                continue
            lines += [f"{I(d + 1)}KeyframeGroup {{",
                      f"{I(d + 2)}target: {nid}",
                      f'{I(d + 2)}property: "{qt_prop}"']
            for fr in frames:
                vals = [idx_map[ax].evaluate(fr) if ax in idx_map else 0.0
                        for ax in range(3)]
                qv = conv(vals)
                vector = ', '.join(format_transform_number(v, precision) for v in qv)
                lines.append(f"{I(d + 3)}Keyframe {{ frame: {fr}; "
                             f"value: Qt.vector3d({vector}) }}")
            lines += [f"{I(d + 1)}}}", ""]

    lines.append(f"{I(d)}}}")
    return "\n".join(lines)


def is_linked(obj):
    if obj is None:
        return False

    if obj.type in MESH_EXPORT_OBJECT_TYPES:
        return obj.library is not None or (obj.data and obj.data.library is not None)

    if obj.type == 'EMPTY' and obj.instance_type == 'COLLECTION' and obj.instance_collection:
        return obj.library is not None or obj.instance_collection.library is not None

    return obj.library is not None


def hide_render(obj):
    has_renderable_collection = any(
        not col.hide_render
        for col in obj.users_collection
    )

    return (obj.hide_render and not is_linked(obj)) or not has_renderable_collection


def is_passive_rigid_body(obj):
    rigid_body = getattr(obj, "rigid_body", None)
    return rigid_body is not None and rigid_body.type == 'PASSIVE'


def get_rigid_body(obj):
    return getattr(obj, "rigid_body", None)


def is_identity_scale(value, epsilon=1.0e-6):
    if len(value) != 3:
        return False

    return all(abs(float(component) - 1.0) <= epsilon for component in value)


# ─────────────────────────────────────────────────────────────────
#  Main exporter
# ─────────────────────────────────────────────────────────────────

def renderable_collection_objects(collection):
    """Visible membership paths inside this scene/instance source.

    The entry collection may be hidden because it is an instance library.
    Honor visibility below that entry, without consulting unrelated collection
    memberships elsewhere in the scene.
    """
    objects = set()
    visited = set()

    def visit(current):
        if current in visited:
            return
        visited.add(current)
        objects.update(current.objects)
        for child in current.children:
            if not child.hide_render:
                visit(child)

    visit(collection)
    return objects


def has_linked_object_ancestor(obj):
    parent = obj.parent
    while parent is not None:
        if (parent.library is not None
                or getattr(parent, 'override_library', None) is not None
                or parent.instance_collection is not None):
            return True
        parent = parent.parent
    return False


def custom_property_value(value):
    if isinstance(value, IDPropertyGroup):
        return {key: custom_property_value(item) for key, item in value.items()}
    if isinstance(value, IDPropertyArray):
        return value.to_list()
    return value


def custom_properties(obj):
    rna = getattr(obj, 'bl_rna', None)
    runtime_names = ({prop.identifier for prop in rna.properties if prop.is_runtime}
                     if rna else set())
    return {
        key: custom_property_value(value)
        for key, value in obj.items()
        if key not in {'_RNA_UI', '_qt_balsam_qml_expressions'} and key not in runtime_names
        and not (key == 'booleans' and isinstance(value, IDPropertyGroup))
    }


def collection_optimize_meshes(collection):
    value = custom_properties(collection).get('optimizeMeshes')
    return value if isinstance(value, bool) else None


def object_optimize_meshes(obj):
    value = custom_properties(obj).get('optimizeMeshes')
    return value if isinstance(value, bool) else None


def set_custom_property(obj, key, value):
    # Blender rejects dictionary assignment into some existing property groups.
    if key in obj and (isinstance(obj[key], IDPropertyGroup) or isinstance(value, dict)):
        del obj[key]
    obj[key] = value


def custom_qml_value(value, object_name):
    if isinstance(value, str):
        if not value.strip():
            raise ValueError(f"{object_name}: QML expression cannot be empty")
        return value
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"{object_name}: custom property value cannot be emitted as QML: {error}") from error
    return f'({encoded})' if isinstance(value, dict) else encoded


def custom_qml_type(value, object_name, property_name, report):
    if isinstance(value, bool):
        return 'bool'
    if isinstance(value, int):
        if -(2 ** 31) <= value < 2 ** 31:
            return 'int'
        report({'WARNING'}, f"{object_name}: integer override "
               f"{property_name!r} is outside QML int range; using var")
    elif isinstance(value, float):
        return 'real'
    return 'var'


class BalsamExporter:
    def __init__(self, filepath, settings, with_object_name=None):
        self.root = Path(filepath).parent
        self.qml_path = Path(filepath)
        self.s = settings
        self.optimize_meshes = bool(getattr(settings, "optimize_meshes", True))
        self.transform_precision = int(getattr(settings, "roundToPrecesion", roundToPrecesion))
        self.with_object_name = bool(getattr(
            settings, "with_object_name", True) if with_object_name is None else with_object_name)

        self.s.report({"INFO"}, f"Working directory: '{self.root}'")
        self.mesh_dir = self.root / "meshes"
        self.img_dir = self.root / "images"
        for d in (self.mesh_dir, self.img_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.exp_sounds = {}
        self.exp_images = {}   # blender_name → "images/x.png"
        self.exp_materials = {}   # blender_name → (id_str, qml_str)
        self.exp_meshes = {}   # blender_name → "meshes/x.mesh"
        self._object_mesh_sources = {}
        self.collision_meshes = {}
        self.static_collision_blocks = []
        self.mesh_name_owners = {}
        self.component_files = set()
        self._collection_components = {}
        self._collection_component_names = {}
        self._active_collection_materials = []
        self._instance_target_properties = {}
        self._instance_property_sources = {}
        self._instance_authored_sources = {}
        self._object_property_sources = {}
        self._collection_instance_qml_schemas = {}
        self._active_collection_qml_scopes = []
        self._written_collection_instance_components = set()
        self._active_collection_layers = False
        self._layered_collections = set()
        self._optimizing_object_roots = set()
        self._optimization_id_suffix = ''
        self._optimization_boundary_counter = 0
        self.node_ids = {}   # blender_name → qml id
        self.uses_shipmate_material = False
        self.uses_physics = False
        self.uses_spatial_audio = False

    @contextmanager
    def _collection_instance_properties(self, instance):
        def qml_property_name(key, target=None):
            if target is not None:
                return f'override_{sanitize(target)}_{sanitize(key)}'
            reserved = {
                'children', 'data', 'default', 'eulerRotation', 'id', 'objectName',
                'enabled', 'opacity', 'parent', 'position', 'property', 'rotation', 'scale',
                'visible', 'x', 'y', 'z'
            }
            if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key) and key not in reserved:
                return key
            return f'override_{sanitize(key)}'

        def qml_value(value):
            return custom_qml_value(value, instance.name)

        def append_qml_properties(global_values, targeted_values):
            result = [
                {
                    'target': None, 'property': key,
                    'qml_name': qml_property_name(key), 'value': value,
                }
                for key, value in global_values.items()
            ]
            result.extend(
                {
                    'target': target, 'property': property_name,
                    'qml_name': qml_property_name(property_name, target),
                    'value': value,
                }
                for target, values in targeted_values.items()
                for property_name, value in values.items()
            )
            used_names = set()
            for prop in result:
                prop['qml_type'] = custom_qml_type(
                    prop['value'], instance.name, prop['property'], self.s.report)
                name = prop['qml_name']
                if name in used_names:
                    identity = f"{prop['target'] or ''}.{prop['property']}"
                    name += '_' + hashlib.sha256(
                        identity.encode('utf-8')).hexdigest()[:8]
                    prop['qml_name'] = name
                used_names.add(prop['qml_name'])
            return result

        source = self._instance_property_sources.get(instance)
        properties = source if source is not None else custom_properties(instance)
        authored = self._instance_authored_sources.get(instance)
        if authored is None:
            authored = properties
        global_properties = {}
        targeted_properties = {}
        for key, value in properties.items():
            if key.startswith('self.'):
                continue
            if not self.optimize_meshes and (key == 'optimizeMeshes'
                                             or key.endswith('.optimizeMeshes')):
                continue
            if key == 'Node.layers':
                global_properties[key] = value
                continue
            if '.' not in key:
                global_properties[key] = value
                continue
            target, property_name = key.split('.', 1)
            if not target or not property_name:
                raise ValueError(
                    f"{instance.name}: invalid object-property override {key!r}")
            targeted_properties.setdefault(target, {})[property_name] = value

        if targeted_properties:
            visited = set()
            names = set()

            def collect_names(collection):
                if collection in visited:
                    return
                visited.add(collection)
                for member in collection.all_objects:
                    names.add(member.name)
                    if member.instance_type == 'COLLECTION' and member.instance_collection:
                        collect_names(member.instance_collection)

            collect_names(instance.instance_collection)
            for target in targeted_properties:
                if target not in names:
                    self.s.report({'WARNING'}, f"{instance.name}: override target {target!r} "
                                  "does not match any object in the collection")

        original_targets = self._instance_target_properties
        original_sources = self._instance_property_sources
        original_authored_sources = self._instance_authored_sources
        original_object_sources = self._object_property_sources
        self._instance_property_sources = dict(original_sources)
        self._instance_authored_sources = dict(original_authored_sources)
        self._object_property_sources = dict(original_object_sources)
        effective_targets = {name: dict(values)
                             for name, values in targeted_properties.items()}
        for name, values in original_targets.items():
            effective_targets.setdefault(name, {}).update(values)
        qml_properties = append_qml_properties(
            {key: value for key, value in global_properties.items()
             if key != 'Node.layers'},
            effective_targets)
        instance_properties = []
        for prop in qml_properties:
            key = (f'{prop["target"]}.{prop["property"]}'
                   if prop['target'] is not None else prop['property'])
            if key in authored:
                instance_properties.append({**prop, 'value': authored[key]})
        self._instance_target_properties = effective_targets
        saved = []
        try:
            if properties or effective_targets:
                for member in instance.instance_collection.all_objects:
                    member_properties = self._object_property_sources.get(
                        member, custom_properties(member))
                    if member.instance_type == 'COLLECTION' and member.instance_collection:
                        source = custom_properties(member)
                        self._instance_authored_sources[member] = dict(source)
                        source.update(global_properties)
                        self._instance_property_sources[member] = source
                    overrides = dict(global_properties)
                    overrides.update(effective_targets.get(member.name, {}))
                    merged_properties = dict(member_properties)
                    object_name_overrides = {
                        key: value
                        for key, value in effective_targets.get(
                            member.name, {}).items()
                        if key in {'objectName', 'self.objectName'}
                    }
                    for key in object_name_overrides:
                        if key.startswith('self.'):
                            merged_properties.pop(key[5:], None)
                        else:
                            merged_properties.pop(f'self.{key}', None)
                    merged_properties.update(object_name_overrides)
                    self._object_property_sources[member] = merged_properties
                    original = {key: custom_property_value(member[key])
                                for key in overrides if key in member}
                    saved.append((member, original, overrides))
                    for key, value in overrides.items():
                        set_custom_property(member, key, value)
            yield qml_properties, qml_value, instance_properties
        finally:
            for member, original, overrides in reversed(saved):
                for key in overrides:
                    if key in original:
                        set_custom_property(member, key, original[key])
                    elif key in member:
                        del member[key]
            self._instance_target_properties = original_targets
            self._instance_property_sources = original_sources
            self._instance_authored_sources = original_authored_sources
            self._object_property_sources = original_object_sources

    def _prepare_collection_instance_qml_schemas(self, scene):
        schemas = {}

        def visit(instance, collection_path):
            collection = instance.instance_collection
            if collection is None or collection in collection_path:
                return
            with self._collection_instance_properties(instance) as (
                    qml_properties, _qml_value, _instance_properties):
                schema = schemas.setdefault(collection, {})
                for prop in qml_properties:
                    key = (prop['target'] or '', prop['property'], prop['qml_name'])
                    current = schema.get(key)
                    if current is None:
                        schema[key] = {**prop, 'value': None,
                                       'source_types': {prop['qml_type']}}
                    else:
                        types = current['source_types']
                        old_types = set(types)
                        types.add(prop['qml_type'])
                        if types <= {'int', 'real'}:
                            current['qml_type'] = 'real' if 'real' in types else 'int'
                        elif len(types) > 1:
                            if len(old_types) == 1:
                                self.s.report(
                                    {'WARNING'},
                                    f"{collection.name}: incompatible override types for "
                                    f"{prop['qml_name']!r}: {', '.join(sorted(types))}; using var")
                            current['qml_type'] = 'var'

                next_path = collection_path | {collection}
                for member in collection.all_objects:
                    if member.instance_type == 'COLLECTION' and member.instance_collection:
                        visit(member, next_path)

        for instance in scene.objects:
            if instance.instance_type == 'COLLECTION' and instance.instance_collection:
                visit(instance, set())

        self._collection_instance_qml_schemas = {
            collection: sorted(
                schema.values(),
                key=lambda prop: (prop['target'] or '', prop['property']))
            for collection, schema in schemas.items()
        }

    def _prepare_collection_layers(self, scene):
        layered = set()

        def visit(collection, inherited):
            if collection in layered and inherited:
                return
            has_layers = inherited or 'Node.layers' in custom_properties(collection)
            if has_layers:
                layered.add(collection)
            for child in collection.children:
                if not child.hide_render:
                    visit(child, has_layers)
            for obj in collection.objects:
                if (obj.instance_type == 'COLLECTION'
                        and obj.instance_collection is not None):
                    object_has_layers = 'Node.layers' in custom_properties(obj)
                    visit(obj.instance_collection, has_layers or object_has_layers)

        visit(scene.collection, False)
        self._layered_collections = layered

    def _mirror_key(self, mirror_info):
        if not mirror_info:
            return None
        return (
            mirror_info["mirrored"],
            tuple(mirror_info["signed_scale"]),
            tuple(mirror_info["uv_scale"]),
            tuple(mirror_info["uv_offset"]),
        )

    def _ensure_mat(self, mat, mirror_info=None):
        if not mat:
            return None

        material_id_ = material_id_for_name(
            mat) + material_variant_suffix(mirror_info)
        material_key = material_id_
        if self._active_collection_materials:
            self._active_collection_materials[-1].add(material_key)
        if material_key not in self.exp_materials:
            q = mat_qml(mat, self.img_dir, self.exp_images, indent=0,
                        material_id=material_id_, mirror_info=mirror_info, with_object_name=self.with_object_name)
            self.exp_materials[material_key] = (material_id_, q)
            if mirror_info:
                self.uses_shipmate_material = True

        return material_id_

    def _ensure_flag_mat(self, mat, profile, obj):
        base_id = self._ensure_mat(mat)
        if not base_id:
            return None
        values = dict(profile, meshCloth=True)
        for name in ('windStrength', 'windDirection', 'phase'):
            value = obj.get(name)
            if isinstance(value, (int, float)) and math.isfinite(value):
                values[name] = float(value)
        preferred = re.sub(r'_blend$', '', base_id) + '_flag'
        key = preferred
        signature = hashlib.sha256(json.dumps(
            values, sort_keys=True).encode()).hexdigest()[:12]

        def definition(identifier):
            lines = ['LM.FlagMaterial {', f'    id: {
                identifier}', f'    sourceMaterial: {base_id}']
            for name, value in sorted(values.items()):
                if isinstance(value, tuple):
                    encoded = f'Qt.vector3d{value}'
                elif isinstance(value, bool):
                    encoded = str(value).lower()
                else:
                    encoded = repr(value)
                lines.append(f'    {name}: {encoded}')
            return '\n'.join(lines + ['}'])
        if key in self.exp_materials and self.exp_materials[key][1] != definition(key):
            key += '_' + signature
        self.exp_materials[key] = (key, definition(key))
        if self._active_collection_materials:
            self._active_collection_materials[-1].add(key)
        return key

    def _manual_lods(self, obj):
        """Return enabled per-object manual LOD sources."""
        if not getattr(self.s, 'manual_lods', False):
            return []
        sources, problems = manual_lod_sources(obj)
        for problem in problems:
            self.s.report({"WARNING"}, problem)
        return [{'level': level, 'source': source}
                for level, source in sorted(sources.items())]

    def _generated_lod_limit(self, obj):
        if not self.s.generate_lods:
            return None
        limit = self.s.generate_lod_count
        settings = active_lod_settings(obj) if getattr(
            self.s, 'manual_lods', False) else None
        if settings is not None and settings.use_max:
            return min(settings.max_levels, limit)
        return limit

    def _lod_options(self):
        """LOD normal recalculation settings (recalculateLodNormals and its angles)."""
        return {
            'recalculate_normals': getattr(self.s, 'recalculate_lod_normals', False),
            'merge_angle': getattr(self.s, 'recalculate_lod_normals_merge_angle', 60.0),
            'split_angle': getattr(self.s, 'recalculate_lod_normals_split_angle', 25.0),
            'custom_distances': bool(getattr(self.s, 'manual_lods', False)),
            'vertex_caps': bool(getattr(self.s, 'lod_vertex_caps', False)),
            'distance_scale': float(getattr(self.s, 'custom_distance_scale', 1.0)),
            'camera_ranges': bool(getattr(self.s, 'lod_camera_ranges', True)),
            'use_meshoptimizer': bool(getattr(self.s, 'use_meshoptimizer', False)),
        }

    def extract_and_write_mesh(self, obj, filepath, lod_specs=None, manual_lods=None, lod_options=None):
        lod_label = " with embedded LODs" if lod_specs or manual_lods else ""
        self.s.report(
            {"INFO"}, f"Exporting obj: '{obj.name}', mesh: '{obj.data.name}'{lod_label} → '{filepath}' …")
        # safe = sanitize(obj.data.name)

        try:
            with rest_cloth_mesh(obj):
                mesh_data_ = extract_mesh_data(
                    obj,
                    apply_modifiers=self.s.apply_modifiers,
                    convert_coords=self.s.convert_coords,
                    lod_specs=lod_specs,
                    manual_lods=manual_lods,
                    lod_options=lod_options,
                    export_tangents=getattr(self.s, 'export_tangents', False),
                )
        except Exception as exc:
            self.s.report({"ERROR"}, f"Failed to extract '{obj.name}': {exc}")
            return {'result': False}

        for warning in mesh_data_.get('manual_lod_warnings', []):
            self.s.report({"WARNING"}, f"'{obj.name}': {warning}")

        if mesh_data_["vertex_count"] == 0:
            self.s.report(
                {"WARNING"}, f"'{obj.name}' has no geometry; skipping.")
            return {'result': False}

        # mesh_name = bpy.path.clean_name(obj.name)
        cloth_info = cloth_metadata(
            mesh_data_) if cloth_modifier(obj) else None
        if cloth_info:
            # GPU wind displacement must remain inside the mesh/shadow culling bounds.
            padding = cloth_info['flagWidth'] * 3.0
            for subset in mesh_data_['subsets_data']:
                subset['bmin'] = tuple(v - padding for v in subset['bmin'])
                subset['bmax'] = tuple(v + padding for v in subset['bmax'])
        write_mesh_file(mesh_data_, filepath)  # , subset_name=mesh_name)
        self.s.report({"INFO"}, f"{mesh_data_['vertex_count']} verts, "
                      f"{mesh_data_[
                          'index_count'] // 3} tris, entries: {len(mesh_data_['entries'])} → {filepath}"
                      )

        # validate_report_ = validate_qt_mesh(filepath)
        # self.s.report({"INFO"}, f'  Mesh validated: {validate_report_}')
        return {'material_names': mesh_data_['material_names'],
                'material_slot_indices': mesh_data_.get('material_slot_indices', []),
                'result': True,
                'cloth': cloth_info}
        # self.exp_meshes[obj.name]['material_names'] = mesh_data_['material_names']

    def _static_collision_mesh(self, obj, source, world_matrix):
        # Only the linear transform is baked: keep translation on the body for
        # precision. Static bodies are reparented to the exported scene root,
        # where no collection/object reflection can be lost by sceneScale().
        linear = world_matrix.to_3x3()
        values = tuple(float(linear[i][j]) for i in range(3) for j in range(3))
        key = (source, values)
        if key not in self.collision_meshes:
            digest = hashlib.sha256(struct.pack(
                '<9f', *values)).hexdigest()[:12]
            suffix = 'mirrored' if linear.determinant() < 0.0 else 'collision'
            base = Path(source)
            relative = str(base.with_name(
                f'{base.stem}_{suffix}_{digest}.mesh'))
            data = extract_mesh_data(
                obj, self.s.apply_modifiers, self.s.convert_coords)
            data = transform_collision_mesh(data, linear)
            write_mesh_file(data, str(self.root / relative))
            self.collision_meshes[key] = relative
        return self.collision_meshes[key]

    def _export_sound(self, sound):
        if sound is None:
            return ""

        source = sound if isinstance(sound, str) else sound.filepath
        print(f"sound: {source}, sound: {sound.name}, source:{source}")
        if sound.name.startswith("qrc:/"):
            return sound.name

        packed = sound.packed_file
        path = Path(bpy.path.abspath(sound.filepath, library=sound.library))
        try:
            data = bytes(packed.data) if packed else path.read_bytes()
        except OSError as error:
            self.s.report({'WARNING'}, f"Cannot export speaker sound {
                          sound.name}: {error}")
            return path.resolve().as_uri()

        suffix = re.sub(r"[^A-Za-z0-9.]", "_", path.suffix.lower()) or ".wav"
        digest = hashlib.sha256(data).hexdigest()[:16]
        key = digest + suffix

        if key not in self.exp_sounds:
            name = re.sub(r'[^A-Za-z0-9_-]', '_',
                          path.stem or sound.name) or "sound"
            relative = f"sounds/{name}-{digest}{suffix}"
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            self.exp_sounds[key] = relative

        return self.exp_sounds[key]

    def _object_custom_properties(self, obj):
        source = self._object_property_sources.get(obj)
        properties = source if source is not None else custom_properties(obj)
        for key in properties:
            if key.startswith('self.') and key[5:] in properties:
                raise ValueError(f"{obj.name}: custom properties {key[5:]!r} and {key!r} "
                                 "cannot both be present")
        return properties

    @contextmanager
    def _authored_object_properties(self, obj):
        source = self._object_property_sources.get(obj)
        if source is None:
            yield
            return
        current = custom_properties(obj)
        keys = source.keys() | current.keys()
        try:
            for key in keys:
                if key in source:
                    set_custom_property(obj, key, source[key])
                elif key in obj:
                    del obj[key]
            yield
        finally:
            for key in keys:
                if key in current:
                    set_custom_property(obj, key, current[key])
                elif key in obj:
                    del obj[key]

    def _node_layers(self, obj):
        current = obj
        while current is not None:
            properties = custom_properties(current)
            if 'Node.layers' in properties:
                authored = self._object_property_sources.get(
                    current, custom_properties(current))
                if current is obj and 'Node.layers' in authored:
                    return custom_qml_value(properties['Node.layers'], obj.name)
                return 'parent.layers'
            current = current.parent
        if self._active_collection_layers:
            return 'parent.layers'
        return None

    def _apply_custom_properties(self, owner_name, properties, lines,
                                 shipmate_properties=None,
                                 is_collection_instance=False,
                                 overrides=None, owned_properties=None):
        shipmate_properties = shipmate_properties or set()
        owned_properties = owned_properties or set()
        overrides = dict(overrides or {})
        for key, value in properties.items():
            if key.startswith('self.') and key[5:] in properties:
                raise ValueError(
                    f"{owner_name}: custom properties {key[5:]!r} and {key!r} "
                    "cannot both be present")
            if key == 'Node.layers':
                continue
            explicit = key.startswith('self.')
            if key in shipmate_properties or key in owned_properties:
                continue
            if is_collection_instance and not explicit:
                continue
            name = key[5:] if explicit else key
            if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', name, re.ASCII):
                raise ValueError(f"{owner_name}: invalid QML custom property name {key!r}")
            if not explicit and name == 'id':
                raise ValueError(f"{owner_name}: use self.id to assign a QML id")
            overrides[name] = (value, explicit)
        if not overrides:
            return lines

        indent = re.match(r'\s*', lines[0]).group() + '    '
        member_pattern = re.compile(
            re.escape(indent)
            + r'(?:(?P<declaration>(?:(?:readonly|required|default)\s+)*property\s+'
            r'[\w.]+(?:<[\w.]+>)?)\s+)?'
            r'(?P<name>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*(?::|;?\s*$)')
        result = []
        found = set()
        for line in lines:
            member = member_pattern.match(line)
            if member is None or member.group('name') not in overrides:
                result.append(line)
                continue
            name = member.group('name')
            value, explicit = overrides[name]
            if name in found:
                continue
            found.add(name)
            declaration = member.group('declaration')
            if declaration and explicit:
                prefix = f'{declaration} {name}'
            elif declaration:
                qml_type = custom_qml_type(value, owner_name, name, self.s.report)
                prefix = f'{declaration.rsplit(None, 1)[0]} {qml_type} {name}'
            else:
                prefix = name
            result.append(f'{indent}{prefix}: {custom_qml_value(value, owner_name)}')

        additions = []
        for name, (value, explicit) in overrides.items():
            if name in found:
                continue
            declares_property = (not explicit or (
                name in properties and name not in shipmate_properties
                and not is_collection_instance))
            if not declares_property:
                prefix = name
            else:
                if (not re.fullmatch(r'[a-z_]\w*', name, re.ASCII)
                        or name in QML_RESERVED_NAMES):
                    raise ValueError(
                        f"{owner_name}: {name!r} cannot be declared as a QML property; "
                        "use self.<name> to assign an existing QML member")
                declared_value = properties[name] if explicit else value
                qml_type = custom_qml_type(declared_value, owner_name, name, self.s.report)
                prefix = f'property {qml_type} {name}'
            additions.append(f'{indent}{prefix}: {custom_qml_value(value, owner_name)}')
        result[1:1] = additions
        return result

    def _apply_object_custom_properties(self, obj, lines):
        """Merge root members before adding children; each generated member is one entry."""
        properties = self._object_custom_properties(obj)
        is_collection_instance = (
            obj.instance_type == 'COLLECTION' and obj.instance_collection)
        shipmate_properties = shipmate_custom_property_names(obj) or set()
        if properties.get("qml_type") == FLOODING_TANK_TYPE:
            shipmate_properties = shipmate_properties | FLOODING_TANK_PROPERTIES
        overrides = {}
        root_type = re.match(r'\s*([A-Za-z_][\w.]*)\s*\{', lines[0] or '')
        if root_type is not None:
            qml_root_type = root_type.group(1)
            node_layers = self._node_layers(obj)
            if (qml_root_type in {'Node', 'Model', 'LM.CompartmentTrigger'} or
                    (qml_root_type in {'StaticRigidBody', 'DynamicRigidBody', 'TriggerBody'}
                     and node_layers == 'parent.layers') or is_collection_instance):
                if node_layers is not None:
                    overrides['layers'] = (node_layers, True)
        return self._apply_custom_properties(
            obj.name, properties, lines, shipmate_properties,
            is_collection_instance, overrides,
            owned_properties={'optimizeMeshes'})

    def _apply_collection_custom_properties(self, collection, lines,
                                            inherit_layers=False):
        properties = custom_properties(collection)
        overrides = {}
        if inherit_layers:
            overrides['layers'] = ('parent.layers', True)
        elif 'Node.layers' in properties:
            overrides['layers'] = (properties['Node.layers'], True)
        return self._apply_custom_properties(
            collection.name, properties, lines, overrides=overrides,
            owned_properties={'optimizeMeshes'})

    @contextmanager
    def _collection_layer_scope(self, collection, inherited=False):
        previous = self._active_collection_layers
        self._active_collection_layers = (
            inherited or previous
            or collection in self._layered_collections
            or 'Node.layers' in custom_properties(collection))
        try:
            yield
        finally:
            self._active_collection_layers = previous

    def _trigger_body_mesh_source(self, obj, d, instance_matrix,
                                  export_parent_matrix, render_objects,
                                  reference_parent_matrix):
        if obj.type != 'EMPTY' or obj.get('qml_type') != 'Qml.TriggerBody':
            return None
        return self._trigger_body_mesh_lookup(
            obj, d, instance_matrix, export_parent_matrix, render_objects,
            reference_parent_matrix)

    def _mesh_is_holdout_source(self, obj):
        if getattr(obj, 'is_holdout', False):
            return True
        for trigger in obj.children:
            if (trigger.get('qml_type') == 'Qml.TriggerBody'
                    and getattr(trigger, 'is_holdout', False)):
                return True
        return False

    def _trigger_body_mesh_lookup(self, obj, d, instance_matrix,
                                  export_parent_matrix, render_objects,
                                  reference_parent_matrix):
        if obj.parent and obj.parent.type in MESH_EXPORT_OBJECT_TYPES:
            return self._object_mesh_sources.get(obj.parent)

        pending = list(obj.children)
        while pending:
            child = pending.pop(0)
            if child.type in MESH_EXPORT_OBJECT_TYPES:
                self._obj_qml(
                    child, d + 1, instance_matrix=instance_matrix,
                    export_parent_matrix=export_parent_matrix,
                    render_objects=render_objects,
                    reference_parent_matrix=reference_parent_matrix)
                return self._object_mesh_sources.get(child)
            pending.extend(child.children)
        return None

    def _obj_qml(self, obj, d=2, offset=tuple((0, 0, 0)), instance_matrix=None,
                 export_parent_matrix=None, render_objects=None,
                 reference_parent_matrix=None, local_world_override=None):

        # Apply the same filter to top-level objects and all recursive children,
        # before writing meshes, materials, custom components or physics bodies.
        if (obj.hide_render or (render_objects is not None
                and obj not in render_objects
                and not has_linked_object_ancestor(obj))):
            return []
        if (self.optimize_meshes and object_optimize_meshes(obj) is True
                and obj not in self._optimizing_object_roots):
            self._optimizing_object_roots.add(obj)
            try:
                optimized = self._optimized_object_blocks(
                    obj, d, offset, instance_matrix, export_parent_matrix,
                    render_objects, reference_parent_matrix)
            finally:
                self._optimizing_object_roots.remove(obj)
            if optimized is not None:
                return optimized
        hide_render_ = obj.hide_render

        cols_ = []
        for col in obj.users_collection:
            cols_.append(f'{col.name}: {col.hide_render}')

        # library_ = obj.library.name if obj.library else ''
        library_name_ = obj.data.library.name if obj.data and obj.data.library else ''
        data_name_ = obj.data.name if obj.data else ''
        self.s.report({"INFO"}, f"processing object: {obj.name}, type: {obj.type}, data_name: {data_name_}, instance_type: {obj.instance_type}, has_collection: {
                      obj.instance_collection is not None}, offset: {offset}, cols: {cols_}, library: {library_name_}, hide_render: {hide_render_}")

        blocks = []
        nid = f"node_{sanitize(obj.name)}{self._optimization_id_suffix}"
        properties = self._object_custom_properties(obj)
        if 'self.id' in properties:
            nid = properties['self.id']
            if (not isinstance(nid, str) or not re.fullmatch(r'[a-z_]\w*', nid, re.ASCII)
                    or nid in QML_RESERVED_NAMES):
                raise ValueError(f"{obj.name}: self.id must be an unquoted QML id "
                                 "starting with a lowercase letter or underscore")
        self.node_ids[obj.name] = nid
        hosts_property_animation = any(is_qml_property_animation(
            child) and not child.hide_render for child in obj.children)

        def I(n): return "    " * n

        detached_root = (
            obj.parent is not None and render_objects is not None
            and obj.parent not in render_objects)
        if local_world_override is not None:
            local = local_world_override
            if self.s.convert_coords:
                local = AXIS_FIX @ local @ AXIS_FIX.inverted()
            loc, rot_quat, scale = local.decompose()
            pos = tuple(loc)
            angles = tuple(math.degrees(v) for v in rot_quat.to_euler('ZXY'))
            rot = angles
            sc = tuple(scale)
        else:
            pos, rot, sc = (
                qt_world_trs(obj, self.s.convert_coords)
                if detached_root
                else qt_local_trs(obj, self.s.convert_coords))
        pos = tuple(map(sum, zip(pos, inverse(offset))))
        parent_matrix = (
            Matrix.Identity(4) if detached_root
            else (export_parent_matrix if export_parent_matrix is not None
                  else Matrix.Identity(4)))
        local_matrix = (Matrix.Translation(Vector(pos))
                        @ Euler(tuple(math.radians(v) for v in rot), 'ZXY').to_matrix().to_4x4()
                        @ Matrix.Diagonal(Vector((*sc, 1.0))))
        exported_world = parent_matrix @ local_matrix
        reference_parent = (
            Matrix.Identity(4) if detached_root
            else (reference_parent_matrix
                  if reference_parent_matrix is not None else parent_matrix))
        reference_local = (Matrix.Translation(Vector(pos))
                           @ Euler(tuple(math.radians(v) for v in rot), 'ZXY').to_matrix().to_4x4()
                           @ Matrix.Diagonal(Vector((*[abs(v) for v in sc], 1.0))))
        reference_world = reference_parent @ reference_local
        frames = None
        if never_mirror_enabled(obj):
            frames = never_mirror_frames(
                [list(row) for row in parent_matrix.to_3x3()],
                [list(row) for row in reference_world.to_3x3()],
                [list(row) for row in local_matrix.to_3x3()], pos)
            origin = exported_world.translation.copy()
            exported_world = reference_world.copy()
            exported_world.translation = origin
        reference_world.translation = exported_world.translation
        mirror_info = mirror_info_for_obj(obj, self.s.convert_coords, instance_matrix,
                                          effective_world=exported_world)
        if never_mirror_enabled(obj):
            # A restoration wrapper can have negative local scale while its
            # combined world transform is ordinary. Bind ordinary materials.
            mirror_info = None
        # pos = qt_pos(obj.location)
        # rot = qt_rot(obj.rotation_euler)
        # sc = qt_scale(obj.scale)

        if obj.type in MESH_EXPORT_OBJECT_TYPES:
            cloth = cloth_modifier(obj)
            export_data_name_ = data_name_ if obj.type == 'MESH' else f"{
                obj.type}_{data_name_}"
            # Repeated instances of the same source object share evaluated
            # geometry. Distinct objects with modifiers may require different
            # meshes even when they use the same Blender mesh datablock.
            modified = self.s.apply_modifiers and obj.is_modified(
                bpy.context.scene, 'RENDER')
            panel_active = bool(
                getattr(self.s, 'manual_lods', False) and active_lod_settings(obj))
            owner = obj if cloth or modified or obj.type != 'MESH' or panel_active else obj.data
            holdout_rigid_body = bool(
                get_rigid_body(obj) is not None
                and getattr(obj, 'is_holdout', False))
            holdout_source = self._mesh_is_holdout_source(obj)
            generated_limit = self._generated_lod_limit(
                obj) if not cloth and not holdout_source else None
            base_key = (obj.type, library_name_, export_data_name_)
            previous = self.mesh_name_owners.setdefault(base_key, owner)
            if previous != owner:
                identity = f"{
                    obj.library.filepath if obj.library else ''}/{obj.name_full}"
                suffix = hashlib.sha256(
                    identity.encode('utf-8')).hexdigest()[:12]
                export_data_name_ += f'_{suffix}'

            if generated_limit is not None and generated_limit != self.s.generate_lod_count:
                export_data_name_ += f'_genlod{generated_limit}'

            manual_lods_ = (
                self._manual_lods(obj)
                if not cloth and not holdout_source else [])
            if manual_lods_:
                mesh_key_ = f"{
                    obj.type}/MLOD/{library_name_}/{export_data_name_}"
            else:
                mesh_key_ = f"{obj.type}/LOD/{library_name_}/{export_data_name_}" if generated_limit and library_name_ != '' else (
                    f"{obj.type}/LOD/{export_data_name_}" if generated_limit else (
                        f"{obj.type}/{library_name_}/{export_data_name_}" if library_name_ != '' else f'{
                            obj.type}/{export_data_name_}'
                    )
                )

            if cloth:
                mesh_key_ += '/CLOTH'
                export_data_name_ += '_cloth'

            self.s.report({"INFO"}, 'obj mesh key: ' + mesh_key_)
            if mesh_key_ not in self.exp_meshes:
                if library_name_ != '':
                    lib_dir = self.mesh_dir / library_name_
                    lib_dir.mkdir(parents=False, exist_ok=True)

                if manual_lods_:
                    data_name_suffixed_ = f"{export_data_name_}_MLODs"
                elif generated_limit:
                    data_name_suffixed_ = f"{export_data_name_}_LODs"
                else:
                    data_name_suffixed_ = export_data_name_
                if self.s.manual_lods and not manual_lods_ and not generated_limit \
                        and custom_lod_distances_value(obj) is not None:
                    self.s.report({"WARNING"}, f"'{obj.name}': LOD distance overrides ignored; no LOD levels "
                                  f"to attach them to (select LOD objects or enable LOD generation)")
                safe_data_name_ = sanitize(data_name_suffixed_)
                mp = self.mesh_dir / library_name_ / f"{safe_data_name_}.mesh"
                source_ = f"meshes/{library_name_}/{
                    safe_data_name_}.mesh" if library_name_ != '' else f"meshes/{safe_data_name_}.mesh"
                result_ = self.extract_and_write_mesh(
                    obj, str(mp),
                    generated_limit,
                    manual_lods=manual_lods_ or None,
                    lod_options=self._lod_options())
                if not result_['result']:
                    return blocks

                self.exp_meshes[mesh_key_] = {
                    'source': source_, 'material_names': result_['material_names'],
                    'material_slot_indices': result_.get('material_slot_indices', []),
                    'cloth': result_.get('cloth')}

            mesh_ = self.exp_meshes[mesh_key_]
            self._object_mesh_sources[obj] = mesh_["source"]
            # Bind materials per object, using each subset's mesh slot index.
            # This preserves one shared .mesh while supporting object-linked
            # material overrides on objects that share the mesh datablock.
            slot_indices = mesh_.get('material_slot_indices', [])
            material_variants = {}
            if slot_indices:
                mat_ids_ = []
                for slot_index in slot_indices:
                    mat = obj.material_slots[slot_index].material if slot_index < len(
                        obj.material_slots) else None
                    material_id_ = (self._ensure_flag_mat(mat, mesh_['cloth'], obj)
                                    if cloth else self._ensure_mat(mat, mirror_info))
                    mat_ids_.append(material_id_)
                if any(mat_ids_):
                    if None in mat_ids_:
                        self.s.report({'WARNING'},
                            f"'{obj.name}': mesh has both material-assigned and "
                            "material-free subsets; Qt cannot preserve their material "
                            "indices in one Model. Separate the material-free faces "
                            "to avoid rendering them or assigning incorrect materials.")
                        mat_ids_ = [material for material in mat_ids_ if material]
                else:
                    mat_ids_ = []
            else:
                # Backward compatibility for cached metadata created before
                # subset slot indices were recorded.
                mat_ids_ = [mat_name_ for mat_name_ in mesh_['material_names']]
                for slot in obj.material_slots:
                    if slot.material and material_id_for_name(slot.material) in mat_ids_:
                        base_id = material_id_for_name(slot.material)
                        material_variants[base_id] = self._ensure_flag_mat(slot.material, mesh_[
                                                                           'cloth'], obj) if cloth else self._ensure_mat(slot.material, mirror_info)
                mat_ids_ = [material_variants.get(
                    mid, mid) for mid in mat_ids_]

            # mat_ids = self.exp_meshes[obj.name]['material_names']
            rigid_body_ = get_rigid_body(obj)
            # is_static_rigid_body = is_passive_rigid_body(obj)
            # baked_static = (rigid_body_ is not None and rigid_body_.type == 'PASSIVE'
            #                and rigid_body_.collision_shape in {'MESH', 'CONVEX_HULL'})
            model_indent = d + 1 if rigid_body_ is not None else d
            is_flooding_tank = properties.get("qml_type") == FLOODING_TANK_TYPE
            model_type = "LM.FloodingTank" if is_flooding_tank else ("LM.Flag" if cloth else "Model")
            source_value = f'Qt.resolvedUrl({json.dumps(
                mesh_["source"])})' if cloth else json.dumps(mesh_["source"])
            source_property = "meshSource" if cloth else "source"
            model_lines_ = [f"{I(model_indent)}{model_type} {{",
                            # f"{I(d+1)}id: {nid}",
                            f'{I(
                                model_indent + 1)}objectName: "{obj.name}"' if self.with_object_name else "",
                            # qrc:/{mesh_}
                            f'{I(model_indent + 1)}{source_property}: {source_value}']

            if hosts_property_animation:
                model_lines_.insert(1, f"{I(model_indent + 1)}id: {nid}")

            if is_flooding_tank:
                tank_members = flooding_tank_properties(properties)
                for name, value in tank_members:
                    model_lines_.append(f'{I(model_indent + 1)}{name}: {value}')
                if not properties.get("tank_control"):
                    # Standalone tanks have no PipeSource or inventory. FloodingTank
                    # still requires a Model for its geometry bounds.
                    model_lines_.extend([
                        f'{I(model_indent + 1)}tankSource: null',
                        f'{I(model_indent + 1)}inventory: null',
                    ])
                    if not properties.get("tank_node"):
                        model_lines_.extend([
                            f'{I(model_indent + 1)}node: Model {{',
                            f'{I(model_indent + 2)}source: {json.dumps(mesh_["source"])}',
                            f'{I(model_indent + 2)}visible: false',
                            f'{I(model_indent + 1)}}}',
                        ])

            if cloth:
                for name, value in mesh_['cloth'].items():
                    if isinstance(value, tuple):
                        encoded = f"Qt.vector3d{value}"
                    elif isinstance(value, bool):
                        encoded = str(value).lower()
                    else:
                        encoded = repr(value)
                    model_lines_.append(
                        f'{I(model_indent + 1)}{name}: {encoded}')
                for name in ('windStrength', 'windDirection', 'phase'):
                    value = obj.get(name)
                    if isinstance(value, (int, float)) and math.isfinite(value):
                        model_lines_.append(
                            f'{I(model_indent + 1)}{name}: {float(value)}')

            if rigid_body_ is None:
                model_lines_.extend([f'{I(model_indent + 1)}position: Qt.vector3d{pos}',
                                     f'{I(model_indent + 1)}eulerRotation: Qt.vector3d{rot}',
                                     f'{I(model_indent + 1)}scale: Qt.vector3d{sc}'])

            # if mirror_info:
            #    model_lines_.append(
            #        f"{I(model_indent+1)}property bool shipmateMirroredInstance: {'true' if mirror_info['mirrored'] else 'false'}")
            #    model_lines_.append(
            #        f"{I(model_indent+1)}property vector3d shipmateSignedScale: Qt.vector3d{mirror_info['signed_scale']}")

            if not obj.visible_camera:
                model_lines_.append(f"{I(model_indent + 1)}visible: false")

            if not obj.visible_shadow:
                model_lines_.append(f"{I(model_indent + 1)}castsShadows: false")

            if obj.visible_raycast:
                model_lines_.append(f"{I(model_indent+1)}pickable: true")

            # if hide_render_:
            model_lines_.append(
                f"{I(model_indent + 1)}/*hide_render: {hide_render_}*/")
            if mat_ids_:
                model_lines_.append(
                    f"{I(model_indent + 1)}materials: [ {', '.join(mat_ids_)} ]")

            model_lines_ = self._apply_object_custom_properties(obj, model_lines_)

            holdout_rigid_body = bool(
                rigid_body_ is not None and getattr(obj, 'is_holdout', False))
            child_lines_ = []
            for child in obj.children:
                child_lines_.extend(
                    ln for ln in "\n".join(
                        self._obj_qml(
                            child,
                            d + 1 if holdout_rigid_body else model_indent + 1,
                            instance_matrix=instance_matrix,
                            export_parent_matrix=exported_world,
                            render_objects=render_objects,
                            reference_parent_matrix=reference_world)).split("\n"))

            if not holdout_rigid_body:
                model_lines_.extend(child_lines_)

            # closing Model
            model_lines_.append(f"{I(model_indent)}}}")

            '''if baked_static:
                self.uses_physics = True
                collision_source = self._static_collision_mesh(obj, mesh_['source'], exported_world)
                shape = 'LM.TriangleMeshShape' if rigid_body_.collision_shape == 'MESH' else 'LM.ConvexMeshShape'
                collision_lines = [
                    f'{I(d)}StaticRigidBody {{',
                    f'{I(d+1)}objectName: "{obj.name}_collision"' if self.with_object_name else "",
                    f'{I(d+1)}position: Qt.vector3d{tuple(exported_world.translation)}',
                ]
                if not rigid_body_.enabled or rigid_body_.kinematic:
                    collision_lines.append(f'{I(d+1)}simulationEnabled: false')
                collision_lines += [
                    f'{I(d+1)}collisionShapes: {shape} {{',
                    f'{I(d+2)}source: "{collision_source}"',
                    f'{I(d+2)}enableDebugDraw: true',
                    f'{I(d+2)}scale: Qt.vector3d(1.0, 1.0, 1.0)',
                    f'{I(d+1)}}}', f'{I(d)}}}',
                ]
                # Keep placement-specific collision bodies in the scene,
                # never in a reusable collection component.
                self.static_collision_blocks.append("\n".join(collision_lines))
                lines = model_lines_
            el'''
            if rigid_body_ is not None:
                is_static_ = rigid_body_.type == 'PASSIVE'
                self.uses_physics = True
                rigid_qml_type_ = 'StaticRigidBody' if is_static_ else 'DynamicRigidBody'
                is_vehicle_ = obj.get('qml_type', '') == 'Qml.Vehicle'
                print(f'rigid_qml_type: {obj.get("qml_type", "")}')
                if is_vehicle_:
                    rigid_qml_type_ = 'LM.FleetVehicle'

                lines = [f'{I(d)}{rigid_qml_type_} {{',
                         f'{I(d + 1)}objectName: "{obj.name}"',
                         f'{I(d + 1)}position: Qt.vector3d{pos}',
                         f'{I(d + 1)}eulerRotation: Qt.vector3d{rot}',
                         f'{I(d + 1)}scale: Qt.vector3d{sc}']

                if not is_static_:
                    lines.extend([f'{I(d + 1)}isKinematic: {"true" if rigid_body_.kinematic else "false"}',
                                  f'{I(d + 1)}mass: {rigid_body_.mass}',
                                  ])

                if not rigid_body_.enabled or (is_static_ and rigid_body_.kinematic):
                    lines.extend([f'{I(d + 1)}simulationEnabled: false'])

                lines.extend([f'{I(d + 1)}physicsMaterial: PhysicsMaterial {{',
                              f'{I(d + 2)}staticFriction: {rigid_body_.friction}',
                              f'{I(d + 2)}restitution: {rigid_body_.restitution}',
                              f'{I(d + 2)}dynamicFriction: {rigid_body_.friction}', # TODO: how to fill it?
                              f'{I(d + 1)}}}'
                              ])

                collision_source_ = mesh_["source"]
                if mirror_info:
                    collision_source_ = self._static_collision_mesh(
                        obj, mesh_['source'], exported_world)

                def fill_collision_shape(rigid_body):
                    lines_ = []
                    if rigid_body.collision_shape == 'BOX':
                        lines_.extend(
                            [f"{I(d + 1)}collisionShapes: BoxShape {{"])
                    if rigid_body.collision_shape == 'SPHERE':
                        lines_.extend(
                            [f"{I(d + 1)}collisionShapes: SphereShape {{"])
                    if rigid_body.collision_shape == 'CAPSULE':
                        lines_.extend(
                            [f"{I(d + 1)}collisionShapes: CapsuleShape {{"])
                    if rigid_body.collision_shape == 'CONVEX_HULL':
                        lines_.extend([f"{I(d + 1)}collisionShapes: LM.ConvexMeshShape {{",
                                       f'{I(d + 2)}source: "{collision_source_}"'])
                    if rigid_body.collision_shape == 'MESH':
                        lines_.extend([f"{I(d + 1)}collisionShapes: LM.TriangleMeshShape {{",
                                       f'{I(d + 2)}source: "{collision_source_}"'])

                    lines_.extend([
                        f"{I(d + 2)}enableDebugDraw: true",
                        # f"{I(d+2)}position: Qt.vector3d{pos}",
                        # f"{I(d+2)}eulerRotation: Qt.vector3d{rot}",
                        f"{I(d + 1)}}}",
                    ])

                    return lines_

                lines.extend(fill_collision_shape(rigid_body_))
                node_layers = self._node_layers(obj)
                if node_layers is not None:
                    lines.insert(1, f'{I(d + 1)}layers: {node_layers}')
                if holdout_rigid_body:
                    lines.extend(child_lines_)
                else:
                    lines.extend(model_lines_)

                # if not is_identity_scale(sc):
                #    lines.append(f"{I(d+2)}scale: Qt.vector3d{sc}")

                # closing StaticRigidBody
                lines.extend([
                    f"{I(d)}}}",
                ])
            else:
                lines = model_lines_

            blocks.append("\n".join(lines))

        elif obj.type == 'SPEAKER':
            self.uses_spatial_audio = True
            source = self._export_sound(obj.data.sound)
            if abs(obj.data.pitch - 1.0) > 0.000001:
                self.s.report({'WARNING'}, f"Speaker {obj.name}: SpatialSound has no pitch control; pitch {
                              obj.data.pitch} is retained as metadata.")

            animation = obj.animation_data
            if animation and animation.nla_tracks:
                self.s.report({'WARNING'}, f"Speaker {
                              obj.name}: NLA audio playback scheduling is not exported; use autoPlay/loops or runtime playback controls.")
            # lines = [f"{I(d)}Node {{", f"{I(d+1)}id: {nid}",
            #         f"{I(d+1)}objectName: {json.dumps(obj.name)}",
            #         f"{I(d+1)}position: Qt.vector3d{pos}",
            #         f"{I(d+1)}eulerRotation: Qt.vector3d{rot}",
            #         f"{I(d+1)}scale: Qt.vector3d{sc}"]
            lines = export_speaker(obj, nid, d, source, pos, rot, sc, bpy.context.scene.audio_distance_model,
                                   self.s.convert_coords, with_object_name=self.with_object_name)
            lines = self._apply_object_custom_properties(obj, lines)
            for child in obj.children:
                lines.extend(self._obj_qml(child, d + 1, instance_matrix=instance_matrix,
                                           export_parent_matrix=exported_world, render_objects=render_objects,
                                           reference_parent_matrix=reference_world))
            # lines.append(f"{I(d)}}}")
            blocks.append("\n".join(lines))

        elif obj.type == 'LIGHT' and self.s.export_lights:
            blocks.append(
                '\n'.join(self._apply_object_custom_properties(obj, light_qml(
                    obj, d, self.s.convert_coords, self.with_object_name).split('\n'))))
        elif obj.type == 'CAMERA' and self.s.export_cameras:
            blocks.append('\n'.join(self._apply_object_custom_properties(obj, camera_qml(
                obj, d, self.s.convert_coords, self.with_object_name).split('\n'))))
        elif obj.type == 'EMPTY':
            parent_id = self.node_ids.get(
                obj.parent.name, None) if obj.parent else None
            trigger_source = self._trigger_body_mesh_source(
                obj, d, instance_matrix, exported_world, render_objects,
                reference_world)
            if properties.get('qml_type') == 'Qml.TriggerBody':
                if trigger_source is None:
                    self.s.report(
                        {'WARNING'},
                        f"'{obj.name}': Qml.TriggerBody has no mesh parent or child; "
                        "no collision shape was exported")
                else:
                    self.uses_physics = True
            with self._authored_object_properties(obj):
                lines = export_shipmate(
                    obj, ShipmateExportContext(
                        node_id=nid, depth=d, parent_id=parent_id,
                        with_object_name=self.with_object_name,
                        convert_coords=self.s.convert_coords,
                        mesh_source=trigger_source))
            if any("LM.SpatialSound {" in line for line in lines):
                self.uses_spatial_audio = True

            if len(lines) == 0:
                is_collection_ = obj.instance_type == "COLLECTION" and obj.instance_collection is not None
                # node_name_ = sanitize(obj.instance_collection.name) if is_collection_ else 'Node'
                lines = [f"{I(d)}Node {{",
                         # f"{I(d+1)}id: {nid}",
                         f'{I(d + 1)}objectName: "{obj.name}"' if self.with_object_name else "",
                         f"{I(d + 1)}position: Qt.vector3d{pos}",
                         f"{I(d + 1)}eulerRotation: Qt.vector3d{rot}",
                         f"{I(d + 1)}scale: Qt.vector3d{sc}"]

                print(f'>>>EMPTY processing: {obj.name}, instance_type: {obj.instance_type}, instance_collection: {obj.instance_collection} \
                    obj.lib: {obj.library.name if obj.library else None}, data.lib: {obj.data.library.name if obj.data and obj.data.library else None} \
                    obj.instcol.lib: {obj.instance_collection.library.name if obj.instance_collection and obj.instance_collection.library else None}, children: {len(obj.children)}')

                if is_collection_:
                    # col_offs_ = qt_pos(obj.instance_collection.instance_offset)

                    # for chobj in obj.instance_collection.children:
                    #    print(f'>>>COLLECTION processing collection child obj name: {chobj.name}, cobj: {chobj}')
                    #    lines.extend(ln for ln in
                    #             "\n".join(self._obj_qml(chobj, d + 1, col_offs_)).split("\n"))

                    # write to file
                    tabs_ = 0
                    collection_matrix = exported_world
                    with self._collection_instance_properties(obj) as (
                            qml_properties, qml_value, instance_properties):
                        col_name_ = self._collection_component_type(
                            obj.instance_collection)
                        if collection_matrix.to_3x3().determinant() < -1e-6:
                            # A reusable component contains fixed material bindings.
                            # Odd/even instance contexts therefore need separate files.
                            col_name_ += "_Mirrored"
                        if collection_has_never_mirror(obj.instance_collection):
                            col_name_ += restoration_component_suffix(
                                exported_world, reference_world)
                        component_qml_properties = self._collection_instance_qml_schemas.get(
                            obj.instance_collection, qml_properties)
                        with self._collection_layer_scope(
                                obj.instance_collection,
                                inherited=self._node_layers(obj) is not None):
                            self._active_collection_qml_scopes.append(component_qml_properties)
                            try:
                                data_ = self.process_collection(
                                    obj.instance_collection, tabs=tabs_ + 1,
                                    instance_matrix=collection_matrix,
                                    export_parent_matrix=exported_world,
                                    reference_parent_matrix=reference_world,
                                    split_local_collections=True)
                            finally:
                                self._active_collection_qml_scopes.pop()

                    component_lines_ = [f'{I(tabs_)}Node {{',
                                        f'{I(tabs_ + 1)}id: root']
                    component_lines_.extend(
                        f'{I(tabs_ + 1)}property {prop["qml_type"]} {prop["qml_name"]}'
                        for prop in component_qml_properties)
                    component_lines_.extend(data_)
                    component_lines_.append(f'{I(tabs_)}}}')
                    component_lines_ = self._apply_collection_custom_properties(
                        obj.instance_collection, component_lines_,
                        inherit_layers=(
                            obj.instance_collection in self._layered_collections))
                    out_file_data_ = ['import QtQuick',
                                      'import QtQuick3D',
                                      'import QtQuick3D.SpatialAudio' if any(
                                          'LM.SpatialSound {' in block for block in data_) else '',
                                      'import QtQuick3D.Physics' if self.uses_physics else '',
                                      'import LogicModule as LM' if uses_logic_module(
                                          "\n".join(component_lines_)) else '',
                                      'import "."',
                                      '',
                                      *component_lines_]
                    qml_text_ = "\n".join(out_file_data_)
                    component_path_ = self.root / f'{col_name_}.qml'
                    if col_name_ not in self._written_collection_instance_components:
                        component_path_.write_text(format_transform_properties(qml_text_, self.transform_precision), encoding='utf-8')
                        self._written_collection_instance_components.add(col_name_)
                    self.component_files.add(f'{col_name_}.qml')

                    # lines.append(qml_text_)#, offset=col_offs_))
                    lines = [f'{I(d)}{col_name_} {{',
                             f'{I(
                                 d + 1)}objectName: "{obj.name}"' if self.with_object_name else "",
                             *[
                                 f'{I(d + 1)}{prop["qml_name"]}: {qml_value(prop["value"])}'
                                 for prop in instance_properties
                    ],
                        f"{I(d + 1)}position: Qt.vector3d{pos}",
                        f"{I(d + 1)}eulerRotation: Qt.vector3d{rot}",
                        f"{I(d + 1)}scale: Qt.vector3d{sc}"]
                    collection_properties_ = custom_properties(
                        obj.instance_collection)
                    if ('Node.layers' not in properties
                            and 'Node.layers' in collection_properties_):
                        lines.insert(
                            1,
                            f'{I(d + 1)}layers: '
                            f'{custom_qml_value(collection_properties_["Node.layers"], obj.name)}')

                    '''
                    for cobj in obj.instance_collection.all_objects:
                        print(f'>>>COLLECTION processing collection obj: {cobj.name}, type: {cobj.type}, parent: {cobj.parent.name if cobj.parent else None}, hide_render: {cobj.hide_render}, offset: {col_offs_}')

                        if cobj.parent is None:
                            lines.extend(ln for ln in
                                     "\n".join(self._obj_qml(cobj, d + 1, col_offs_)).split("\n"))
                        else:
                            print(f'ingoring...')
                    '''
                # else:

                # if hosts_property_animation:
                #    lines.insert(1, f"{I(d+1)}id: {nid}")

                # Object children belong to this particular instance, not to
                # its shared collection component. Append after choosing the
                # final Node/component block so they cannot be discarded.
                # Their transforms are parent-local; the collection offset has
                # already been applied to the parent.
                lines = self._apply_object_custom_properties(obj, lines)
                for child in obj.children:
                    lines.extend(ln for ln in "\n".join(
                        self._obj_qml(child, d + 1, instance_matrix=instance_matrix,
                                      export_parent_matrix=exported_world, render_objects=render_objects, reference_parent_matrix=reference_world)).split("\n"))

                lines.append(f"{I(d)}}}")

            else:
                lines = self._apply_object_custom_properties(obj, lines)
                closing_line = lines.pop()
                for child in obj.children:
                    lines.extend(self._obj_qml(
                        child, d + 1, instance_matrix=instance_matrix,
                        export_parent_matrix=exported_world, render_objects=render_objects,
                        reference_parent_matrix=reference_world))
                lines.append(closing_line)

            if len(lines) > 0:
                blocks.append("\n".join(lines))

        return wrap_never_mirror(blocks, d, obj.name, frames, self.with_object_name)

    def _optimization_branch_safe(self, obj):
        if obj.hide_render or obj.type not in MESH_EXPORT_OBJECT_TYPES:
            return False
        if get_rigid_body(obj) is not None or cloth_modifier(obj) is not None:
            return False
        if obj.animation_data:
            return False
        properties = dict(self._object_custom_properties(obj))
        properties.pop('optimizeMeshes', None)
        properties.pop('Node.layers', None)
        if properties:
            return False
        for child in obj.children:
            if child.hide_render:
                continue
            if object_optimize_meshes(child) is False:
                continue
            if child.instance_collection is not None:
                if collection_optimize_meshes(child.instance_collection) is False:
                    return False
                continue
            if not self._optimization_branch_safe(child):
                return False
        return True

    def _mesh_branch_objects(self, obj):
        result = [obj]
        for child in obj.children:
            if child.hide_render:
                continue
            if object_optimize_meshes(child) is False:
                continue
            if child.type in MESH_EXPORT_OBJECT_TYPES:
                result.extend(self._mesh_branch_objects(child))
        return result

    def _optimization_source_properties(self, source_objects):
        merged = {}
        for item in source_objects:
            source = item[0]
            for key, value in self._object_custom_properties(source).items():
                if key == 'optimizeMeshes':
                    continue
                if key not in merged or (
                        type(merged[key]) is type(value)
                        and merged[key] == value):
                    merged[key] = value
                    continue
                property_name = key[5:] if key.startswith('self.') else key
                alias = f'override_{sanitize(source.name)}_{sanitize(property_name)}'
                suffix = 2
                base_alias = alias
                while alias in merged:
                    alias = f'{base_alias}_{suffix}'
                    suffix += 1
                merged[alias] = value
        return merged

    def _object_optimization_plan(self, obj, instance_context=()):
        if obj.type not in MESH_EXPORT_OBJECT_TYPES | {'EMPTY'}:
            return None
        source_objects = []
        boundaries = []

        def visit_collection(collection, prefix, context):
            for child in collection.children:
                if child.hide_render:
                    continue
                if collection_optimize_meshes(child) is False:
                    boundaries.append((child, prefix, context))
                    continue
                visit_collection(child, prefix, context)
            for member in collection.objects:
                if member.hide_render or member.parent is not None:
                    continue
                visit_instance_member(member, prefix, context)

        def visit_instance_member(member, prefix, context):
            if member.instance_collection is not None:
                # Instance children belong to the instance transform, not to the
                # collection. Keep the instance when flattening would lose them.
                if (any(not child.hide_render for child in member.children)
                        or collection_optimize_meshes(member.instance_collection) is False):
                    boundaries.append((member, prefix, context))
                    return True
                member_matrix = (
                    prefix @ member.matrix_world
                    @ Matrix.Translation(
                        -member.instance_collection.instance_offset))
                with self._collection_instance_properties(member):
                    visit_collection(member.instance_collection, member_matrix,
                                     context + (member,))
                return True
            if member.type in MESH_EXPORT_OBJECT_TYPES | {'EMPTY'}:
                setting = object_optimize_meshes(member)
                if setting is False:
                    boundaries.append((member, prefix, context))
                    return True
                planned = self._object_optimization_plan(member, context)
                if planned is None:
                    boundaries.append((member, prefix, context))
                    return True
                member_sources, member_boundaries = planned
                source_objects.extend(
                    (source, prefix @ world)
                    for source, world in member_sources)
                for boundary, child_prefix, child_context in member_boundaries:
                    boundaries.append((boundary, prefix @ child_prefix, child_context))
                return True
            return False

        def current_can_join(current):
            if current.hide_render or current.type not in MESH_EXPORT_OBJECT_TYPES:
                return False
            return not (get_rigid_body(current) is not None
                        or cloth_modifier(current) is not None
                        or current.animation_data)

        def visit(current, context):
            if current.hide_render:
                return
            setting = object_optimize_meshes(current)
            if current is not obj and setting is False:
                boundaries.append((current, Matrix.Identity(4), context))
                return
            if current.instance_collection is not None:
                if any(not child.hide_render for child in current.children):
                    if current is obj:
                        return False
                    boundaries.append((current, Matrix.Identity(4), context))
                    return True
                if collection_optimize_meshes(
                        current.instance_collection) is False:
                    boundaries.append((current, Matrix.Identity(4), context))
                    return True
                with self._collection_instance_properties(current):
                    visit_collection(
                        current.instance_collection,
                        current.matrix_world @ Matrix.Translation(
                            -current.instance_collection.instance_offset),
                        context + (current,))
                return True
            if current.type == 'EMPTY':
                properties = dict(self._object_custom_properties(current))
                properties.pop('optimizeMeshes', None)
                properties.pop('Node.layers', None)
                if properties or current.animation_data:
                    if current is obj:
                        return False
                    boundaries.append((current, Matrix.Identity(4), context))
                    return True
            if current.type != 'EMPTY' and not current_can_join(current):
                if current is obj:
                    return False
                boundaries.append((current, Matrix.Identity(4), context))
                return True
            if current.type in MESH_EXPORT_OBJECT_TYPES:
                protected_children = [
                    child for child in current.children
                    if not child.hide_render
                    and (child.type not in MESH_EXPORT_OBJECT_TYPES
                         and child.instance_collection is None)]
                if protected_children:
                    boundaries.append((current, Matrix.Identity(4), context))
                    return True
            for child in current.children:
                if child.hide_render:
                    continue
                if child.instance_collection is not None:
                    if (any(not nested.hide_render for nested in child.children)
                            or collection_optimize_meshes(child.instance_collection) is False):
                        boundaries.append((child, Matrix.Identity(4), context))
                        continue
                    instance_matrix = (
                        child.matrix_world
                        @ Matrix.Translation(
                            -child.instance_collection.instance_offset))
                    with self._collection_instance_properties(child):
                        visit_collection(
                            child.instance_collection, instance_matrix,
                            context + (child,))
                    continue
                if child.type in MESH_EXPORT_OBJECT_TYPES:
                    result = visit(child, context)
                    if result is False:
                        return False
                else:
                    visit(child, context)
            if current.type in MESH_EXPORT_OBJECT_TYPES:
                source_objects.append(
                    (current, current.matrix_world.copy()))
            return True

        if visit(obj, instance_context) is False:
            return None
        return source_objects, boundaries

    def _collection_optimization_plan(self, collection, render_objects):
        mesh_objects = []
        object_roots = []
        object_boundaries = []
        collection_boundaries = []

        def visit_collection(current, prefix=Matrix.Identity(4),
                             instance_contents=False, preserve_roots=False,
                             instance_context=()):
            for child in current.children:
                if child.hide_render:
                    continue
                setting = collection_optimize_meshes(child)
                if setting is False:
                    collection_boundaries.append((child, prefix, instance_context))
                else:
                    visit_collection(
                        child, prefix, instance_contents, preserve_roots,
                        instance_context)
            for obj in current.objects:
                parent_instance = (
                    obj.parent if obj.parent is not None
                    and obj.parent.instance_collection is not None else None)
                detached_parent = (
                    obj.parent is not None
                    and (parent_instance is not None
                         or obj.parent.name not in current.objects))
                if (obj.hide_render
                        or (obj.parent is not None and not detached_parent)):
                    continue
                member_context = instance_context
                if (parent_instance is not None
                        and parent_instance not in member_context):
                    member_context += (parent_instance,)
                if obj.instance_collection is not None:
                    setting = collection_optimize_meshes(obj.instance_collection)
                    instance_matrix = (
                        prefix @ obj.matrix_world
                        @ Matrix.Translation(-obj.instance_collection.instance_offset))
                    with self._collection_instance_properties(obj):
                        visit_collection(
                            obj.instance_collection, instance_matrix, True,
                            preserve_roots=setting is False,
                            instance_context=member_context + (obj,))
                    continue
                if not instance_contents and obj not in render_objects:
                    continue
                if preserve_roots:
                    object_roots.append((obj, prefix, member_context))
                    continue
                if object_optimize_meshes(obj) is False:
                    object_roots.append((obj, prefix, member_context))
                    continue
                plan = self._object_optimization_plan(obj, member_context)
                if plan is None:
                    object_roots.append((obj, prefix, member_context))
                    continue
                planned_sources, planned_boundaries = plan
                mesh_objects.extend(
                    (source, prefix @ world)
                    for source, world in planned_sources)
                for boundary, boundary_prefix, boundary_context in planned_boundaries:
                    boundary_prefix = prefix @ boundary_prefix
                    if isinstance(boundary, bpy.types.Collection):
                        collection_boundaries.append((boundary, boundary_prefix, boundary_context))
                    else:
                        object_boundaries.append((boundary, boundary_prefix, boundary_context))

        visit_collection(collection)
        return (mesh_objects, object_roots, object_boundaries,
                collection_boundaries)

    @contextmanager
    def _joined_optimization_object(self, collection, source_objects):
        if not source_objects:
            yield None
            return

        created_names = []
        created_meshes = []
        joined_objects = []
        material_indices = {}
        joined_materials = []
        source_materials = {}

        def normalize_uv_layers(mesh):
            layers = list(mesh.uv_layers)
            if not layers:
                return
            active = mesh.uv_layers.active
            ordered = ([active] if active is not None else []) + [
                layer for layer in layers if layer != active]
            for index, layer in enumerate(ordered):
                layer.name = f'__qt_uv_{index}'
            for index, layer in enumerate(ordered[:2]):
                layer.name = 'UVMap' if index == 0 else 'UVMap.001'
            mesh.uv_layers.active_index = (
                ordered.index(active) if active is not None else 0)

        def evaluated_copy(item, name, base_source=None):
            source, world_matrix = item[:2]
            depsgraph = bpy.context.evaluated_depsgraph_get()
            evaluated = source.evaluated_get(depsgraph)
            evaluated_mesh = evaluated.to_mesh()
            mesh = evaluated_mesh.copy()
            evaluated.to_mesh_clear()
            materials = list(mesh.materials)
            # Evaluated mesh data alone does not preserve object-linked overrides.
            source_slots = source.material_slots
            for index in range(min(len(materials), len(source_slots))):
                if source_slots[index].link == 'OBJECT':
                    materials[index] = source_slots[index].material
            polygon_indices = []
            for polygon in mesh.polygons:
                index = polygon.material_index
                if base_source is not None and base_source != source:
                    # Manual LOD slots correspond to their source's LOD0 slots.
                    base_materials = source_materials[base_source]
                    if index in base_materials:
                        material = base_materials[index]
                    elif index < len(base_source.material_slots):
                        material = base_source.material_slots[index].material
                    else:
                        material = materials[index] if index < len(materials) else None
                else:
                    material = materials[index] if index < len(materials) else None
                    source_materials.setdefault(source, {})[index] = material
                if material not in material_indices:
                    material_indices[material] = len(joined_materials)
                    joined_materials.append(material)
                polygon_indices.append(material_indices[material])
            mesh.materials.clear()
            for material in joined_materials:
                mesh.materials.append(material)
            for polygon, index in zip(mesh.polygons, polygon_indices):
                polygon.material_index = index
            mesh.name = f'{source.data.name}_Optimized'
            linear_matrix = world_matrix.to_3x3().to_4x4()
            # Apply rotation/scale to the copy before joining; reflections reverse winding.
            mesh.transform(linear_matrix)
            if linear_matrix.determinant() < 0:
                mesh.flip_normals()
            normalize_uv_layers(mesh)
            created_meshes.append(mesh)
            copy = bpy.data.objects.new(name, mesh)
            copy.matrix_world = Matrix.Translation(world_matrix.translation)
            bpy.context.scene.collection.objects.link(copy)
            created_names.append(copy.name)
            return copy

        def join_sources(sources, name):
            copies = [evaluated_copy(
                item, f'__qt_optimize_{item[0].name}',
                item[2] if len(item) > 2 else None)
                for item in sources]
            for copy in copies:
                for material in joined_materials[len(copy.data.materials):]:
                    copy.data.materials.append(material)
            joined = copies[0]
            if len(copies) > 1:
                # Restrict the operator to temporary objects, not the user's selection.
                with bpy.context.temp_override(
                        object=joined, active_object=joined,
                        selected_objects=copies, selected_editable_objects=copies):
                    if 'FINISHED' not in bpy.ops.object.join():
                        raise RuntimeError(f"Could not join meshes for '{name}'")
            joined.name = name
            joined_objects.append(joined)
            return joined

        try:
            joined = join_sources(
                source_objects, f'{collection.name}_Optimized')
            joined.name = collection.name
            joined.visible_raycast = False
            joined.data.name = f'{collection.name}_OptimizedMesh'
            for key in list(joined.keys()):
                del joined[key]
            joined['self.objectName'] = json.dumps(collection.name)

            if getattr(self.s, 'manual_lods', False):
                manual_by_level = {}
                for source, source_matrix in source_objects:
                    manual_sources, problems = manual_lod_sources(source)
                    for problem in problems:
                        self.s.report({'WARNING'}, problem)
                    for level, manual_source in manual_sources.items():
                        manual_by_level.setdefault(level, []).append(
                            (source, manual_source))

                if manual_by_level and hasattr(joined, 'qt_lod_settings'):
                    joined.qt_lod_settings.enabled = True
                    for level, level_sources in manual_by_level.items():
                        selected = {source: manual
                                    for source, manual in level_sources}
                        lod_objects = [
                            (selected.get(source, source), source_matrix, source)
                            for source, source_matrix in source_objects]
                        lod_joined = join_sources(
                            lod_objects, f'{collection.name}_Optimized_LOD{level}')
                        setattr(joined.qt_lod_settings,
                                f'lod{level}', lod_joined)

            bpy.context.view_layer.update()
            yield joined
        finally:
            for obj in reversed(joined_objects):
                if obj.name in bpy.data.objects:
                    bpy.data.objects.remove(obj, do_unlink=True)
            for name in created_names:
                if name in bpy.data.objects:
                    bpy.data.objects.remove(
                        bpy.data.objects[name], do_unlink=True)
            for mesh in created_meshes:
                if mesh.name in bpy.data.meshes and mesh.users == 0:
                    bpy.data.meshes.remove(mesh)

    def _optimized_collection_blocks(self, collection, tabs, offset, render_objects,
                                     instance_matrix, export_parent_matrix,
                                     reference_parent_matrix, split_local_collections):
        mesh_objects, object_roots, object_boundaries, collection_boundaries = \
            self._collection_optimization_plan(collection, render_objects)
        blocks = []
        with self._collection_layer_scope(collection):
            with self._joined_optimization_object(collection, mesh_objects) as joined:
                if joined is not None:
                    source_properties = (
                        self._optimization_source_properties(mesh_objects) or {})
                    for key, value in source_properties.items():
                        set_custom_property(joined, key, value)
                    blocks.extend(self._obj_qml(
                        joined, d=tabs, offset=offset,
                        instance_matrix=instance_matrix,
                        export_parent_matrix=export_parent_matrix,
                        render_objects=None,
                        reference_parent_matrix=reference_parent_matrix))

            for obj, object_prefix, object_context in object_roots:
                blocks.extend(self._optimized_boundary_qml(
                    obj, tabs, offset, object_prefix, instance_matrix,
                    export_parent_matrix, reference_parent_matrix,
                    instance_context=object_context))

            for boundary, boundary_prefix, boundary_context in object_boundaries:
                blocks.extend(self._optimized_boundary_qml(
                    boundary, tabs, offset, boundary_prefix, instance_matrix,
                    export_parent_matrix, reference_parent_matrix,
                    instance_context=boundary_context))

        for child, child_prefix, child_context in collection_boundaries:
            if (split_local_collections and child.library is None
                    and child_prefix == Matrix.Identity(4)
                    and not child_context):
                component_type = self._build_collection_component(
                    child, offset=offset, instance_matrix=instance_matrix,
                    export_parent_matrix=export_parent_matrix,
                    reference_parent_matrix=reference_parent_matrix)
                invocation = [f'{"    " * tabs}{component_type} {{']
                properties = custom_properties(child)
                if 'Node.layers' in properties:
                    invocation.append(
                        f'{"    " * (tabs + 1)}layers: '
                        f'{custom_qml_value(properties["Node.layers"], child.name)}')
                invocation.append(f'{"    " * tabs}}}')
                blocks.extend(invocation)
                continue

            with self._collection_layer_scope(child):
                child_lines = self._preserved_optimization_collection(
                    child, tabs + 1, offset, child_prefix, instance_matrix,
                    export_parent_matrix, reference_parent_matrix, child_context)
            node_lines = [
                f'{"    " * tabs}Node {{',
                *child_lines,
                f'{"    " * tabs}}}',
            ]
            blocks.extend(self._apply_collection_custom_properties(
                child, node_lines))
        return blocks

    def _optimized_object_blocks(self, obj, d, offset, instance_matrix,
                                 export_parent_matrix, render_objects,
                                 reference_parent_matrix):
        plan = self._object_optimization_plan(obj)
        if plan is None:
            return None
        source_objects, boundaries = plan
        if any(isinstance(boundary, bpy.types.Collection)
               for boundary, _prefix, _context in boundaries):
            return None
        joined_sources = [
            (source, obj.parent.matrix_world.inverted() @ world
             if obj.parent is not None else world)
            for source, world in source_objects
        ]

        blocks = []
        with self._joined_optimization_object(obj, joined_sources) as joined:
            if joined is None:
                return None
            desired_origin = blender_local_matrix(obj).translation
            origin_delta = joined.matrix_world.translation - desired_origin
            joined.data.transform(Matrix.Translation(origin_delta))
            if getattr(self.s, 'manual_lods', False):
                manual_sources, _ = manual_lod_sources(joined)
                for manual_source in manual_sources.values():
                    manual_source.data.transform(Matrix.Translation(origin_delta))
            joined.parent = obj.parent
            joined.matrix_parent_inverse = Matrix.Identity(4)
            joined.matrix_basis = Matrix.Translation(desired_origin)
            bpy.context.view_layer.update()
            joined_world = joined.matrix_world.copy()
            joined_position = blender_local_matrix(obj).translation
            if self.s.convert_coords:
                joined_position = Vector(qt_pos(joined_position))
            joined_position -= Vector(offset)
            joined_local = Matrix.Translation(joined_position)
            joined_export_world = (
                export_parent_matrix if export_parent_matrix is not None
                else Matrix.Identity(4)) @ joined_local
            joined_reference_world = (
                reference_parent_matrix if reference_parent_matrix is not None
                else (export_parent_matrix if export_parent_matrix is not None
                      else Matrix.Identity(4))) @ joined_local
            source_properties = (
                self._optimization_source_properties(source_objects) or {})
            for key, value in source_properties.items():
                set_custom_property(joined, key, value)
            blocks.extend(self._obj_qml(
                joined, d=d, offset=offset, instance_matrix=instance_matrix,
                export_parent_matrix=export_parent_matrix,
                render_objects=None,
                reference_parent_matrix=reference_parent_matrix))

        if boundaries and blocks:
            lines = blocks[0].splitlines()
            closing = lines.pop()
            for boundary, boundary_prefix, boundary_context in boundaries:
                boundary_local = (
                    joined_world.inverted()
                    @ (boundary_prefix or Matrix.Identity(4))
                    @ boundary.matrix_world)
                lines.extend("\n".join(self._optimized_boundary_qml(
                    boundary, d + 1, (0, 0, 0), boundary_prefix,
                    instance_matrix, joined_export_world,
                    joined_reference_world, boundary_local,
                    instance_context=boundary_context)).splitlines())
            lines.append(closing)
            blocks = ["\n".join(lines)]
        return blocks

    def _optimized_boundary_qml(self, boundary, depth, offset, prefix,
                                instance_matrix, export_parent_matrix,
                                reference_parent_matrix, local=None,
                                instance_context=()):
        prefix = prefix if prefix is not None else Matrix.Identity(4)
        if local is None:
            local = prefix @ boundary.matrix_world
        qt_local = (AXIS_FIX @ local @ AXIS_FIX.inverted()
                    if self.s.convert_coords else local.copy())
        qt_local.translation -= Vector(offset)
        self._optimization_boundary_counter += 1
        boundary_number = self._optimization_boundary_counter
        previous = self._optimization_id_suffix
        self._optimization_id_suffix = f'_opt{boundary_number}'
        try:
            with ExitStack() as stack:
                schema = {}
                assignments = {}
                for instance in instance_context:
                    properties, qml_value, values = stack.enter_context(
                        self._collection_instance_properties(instance))
                    instance_schema = self._collection_instance_qml_schemas.get(
                        instance.instance_collection, properties)
                    for prop in instance_schema:
                        schema[prop['qml_name']] = prop
                    for prop in values:
                        name = prop['qml_name']
                        value = qml_value(prop['value'])
                        if name not in assignments or value != f'root.{name}':
                            assignments[name] = value
                scoped = bool(schema) or any(
                        'self.id' in self._object_custom_properties(obj)
                        for obj in (boundary, *boundary.children_recursive))
                if not schema and scoped:
                    outer_schema = (self._active_collection_qml_scopes[-1]
                                    if self._active_collection_qml_scopes else [])
                    schema = {prop['qml_name']: prop for prop in outer_schema}
                    assignments = {name: f'root.{name}' for name in schema}
                if scoped:
                    depth += 1
                location, rotation, scale = qt_local.decompose()
                reconstructed = Matrix.LocRotScale(location, rotation, scale)
                if max(abs(qt_local[row][col] - reconstructed[row][col])
                       for row in range(4) for col in range(4)) > 1e-5:
                    result = self._sheared_optimization_boundary_qml(
                        boundary, depth, qt_local, instance_matrix,
                        export_parent_matrix, reference_parent_matrix)
                else:
                    result = self._obj_qml(
                        boundary, d=depth, offset=offset,
                        instance_matrix=instance_matrix,
                        export_parent_matrix=export_parent_matrix,
                        render_objects=None,
                        reference_parent_matrix=reference_parent_matrix,
                        local_world_override=local)
                if scoped:
                    indent = '    ' * (depth - 1)
                    component = f'OptimizedBoundary{boundary_number}'
                    return [f'{indent}component {component}: Node {{',
                            f'{indent}    id: root',
                            *[f'{indent}    property {prop["qml_type"]} {name}'
                              for name, prop in schema.items()],
                            f'{indent}    layers: parent.layers',
                            *result, f'{indent}}}', f'{indent}{component} {{',
                            *[f'{indent}    {name}: {value}'
                              for name, value in assignments.items()],
                            f'{indent}}}']
                return result
        finally:
            self._optimization_id_suffix = previous

    def _sheared_optimization_boundary_qml(self, boundary, depth, transform,
                                          instance_matrix, export_parent_matrix,
                                          reference_parent_matrix):
        import numpy as np

        pos, angles, scale = qt_local_trs(boundary, self.s.convert_coords)
        authored = (Matrix.Translation(Vector(pos))
                    @ Euler(tuple(math.radians(v) for v in angles), 'ZXY').to_matrix().to_4x4()
                    @ Matrix.Diagonal(Vector((*scale, 1.0))))
        if abs(authored.determinant()) < 1e-12:
            authored = Matrix.Identity(4)
            use_authored = False
        else:
            use_authored = True
        frame = transform @ authored.inverted()
        u, singular, vt = np.linalg.svd(np.array(frame.to_3x3()))
        if np.linalg.det(u) < 0:
            u[:, -1] *= -1
            singular[-1] *= -1
        if np.linalg.det(vt) < 0:
            vt[-1, :] *= -1
            singular[-1] *= -1
        left = Matrix(u.tolist()).to_4x4()
        left.translation = frame.translation
        left @= Matrix.Diagonal(Vector((*singular, 1.0)))
        right = Matrix(vt.tolist()).to_4x4()

        def node_lines(matrix, indentation):
            position, rotation, scale = matrix.decompose()
            angles = tuple(math.degrees(v) for v in rotation.to_euler('ZXY'))
            indent = '    ' * indentation
            return [f'{indent}Node {{',
                    f'{indent}    layers: parent.layers',
                    f'{indent}    position: Qt.vector3d{tuple(position)}',
                    f'{indent}    eulerRotation: Qt.vector3d{angles}',
                    f'{indent}    scale: Qt.vector3d{tuple(scale)}']

        parent = (export_parent_matrix if export_parent_matrix is not None
                  else Matrix.Identity(4))
        reference = (reference_parent_matrix if reference_parent_matrix is not None
                     else parent)
        lines = node_lines(left, depth) + node_lines(right, depth + 1)
        lines.extend('\n'.join(self._obj_qml(
            boundary, d=depth + 2, offset=(0, 0, 0),
            instance_matrix=instance_matrix,
            export_parent_matrix=parent @ left @ right,
            render_objects=None,
            reference_parent_matrix=reference @ left @ right,
            local_world_override=None if use_authored else Matrix.Identity(4),
        )).splitlines())
        lines.extend([f'{"    " * (depth + 1)}}}', f'{"    " * depth}}}'])
        return ['\n'.join(lines)]

    def _preserved_optimization_collection(self, collection, depth, offset,
                                            prefix, instance_matrix,
                                            export_parent_matrix,
                                            reference_parent_matrix,
                                            instance_context=()):
        blocks = []
        for child in collection.children:
            if child.hide_render:
                continue
            with self._collection_layer_scope(child):
                contents = self._preserved_optimization_collection(
                    child, depth + 1, offset, prefix, instance_matrix,
                    export_parent_matrix, reference_parent_matrix, instance_context)
            lines = [f'{"    " * depth}Node {{', *contents,
                     f'{"    " * depth}}}']
            blocks.extend(self._apply_collection_custom_properties(child, lines))
        for obj in collection.objects:
            if not obj.hide_render and obj.parent is None:
                blocks.extend(self._optimized_boundary_qml(
                    obj, depth, offset, prefix, instance_matrix,
                    export_parent_matrix, reference_parent_matrix,
                    instance_context=instance_context))
        return blocks

    def _collection_component_type(self, collection):
        if collection in self._collection_components:
            return self._collection_components[collection]['type']

        type_name_ = collection_qml_type_name(collection.name)
        owner_ = self._collection_component_names.get(type_name_)
        if owner_ is not None and owner_ != collection:
            identity_ = f'{
                collection.library.filepath if collection.library else ""}/{collection.name_full}'
            digest_ = hashlib.sha256(identity_.encode('utf-8')).hexdigest()[:8]
            type_name_ = f'{type_name_}_{digest_}'

        self._collection_component_names[type_name_] = collection
        file_name_ = f'{type_name_}.qml'
        self._collection_components[collection] = {
            'collection': collection,
            'file': file_name_,
            'type': type_name_,
            'body': [],
            'materials': set(),
            'built': False,
        }
        return type_name_

    def _build_collection_component(self, collection, offset=(0, 0, 0), instance_matrix=None,
                                    export_parent_matrix=None, reference_parent_matrix=None):
        type_name_ = self._collection_component_type(collection)
        component_ = self._collection_components[collection]
        if component_['built']:
            return type_name_

        component_['built'] = True
        material_keys_ = set()
        self._active_collection_materials.append(material_keys_)
        try:
            with self._collection_layer_scope(collection):
                component_['body'] = self.process_collection(
                    collection,
                    tabs=1,
                    offset=offset,
                    instance_matrix=instance_matrix,
                    export_parent_matrix=export_parent_matrix,
                    reference_parent_matrix=reference_parent_matrix,
                    split_local_collections=True,
                )
        except Exception:
            component_['built'] = False
            raise
        finally:
            self._active_collection_materials.pop()
        component_['materials'] = material_keys_
        return type_name_

    def _write_collection_components(self):
        for component_ in self._collection_components.values():
            if not component_['built']:
                continue
            body_ = '\n'.join(component_['body'])
            material_text_ = []
            for material_key_ in sorted(component_['materials']):
                material_ = self.exp_materials.get(material_key_)
                if material_ is not None:
                    material_text_.append(material_[1])

            material_section_ = '\n\n'.join(
                '\n'.join(('    ' + line_ if line_.strip() else line_)
                          for line_ in material_qml_.split('\n'))
                for material_qml_ in material_text_
            )
            content_ = material_section_ + '\n' + body_
            imports_ = ['import QtQuick', 'import QtQuick3D']
            if 'SpatialSound {' in content_:
                imports_.append('import QtQuick3D.SpatialAudio')
            if any(token_ in content_ for token_ in ('StaticRigidBody {', 'DynamicRigidBody {')):
                imports_.append('import QtQuick3D.Physics')
            if uses_logic_module(content_):
                imports_.append('import LogicModule as LM')
            imports_.extend(['import "."', ''])

            collection_name_ = component_['collection'].name
            lines_ = [f'// {component_["file"]}',
                      *imports_, 'Node {', '    id: root']
            if self.with_object_name:
                lines_.append(f'    objectName: {
                              json.dumps(collection_name_)}')
            if material_section_:
                lines_.extend(['', '    // Materials', material_section_])
            if body_:
                lines_.extend(['', body_])
            lines_.append('}')
            root_lines_ = lines_[lines_.index('Node {'):]
            root_lines_ = self._apply_collection_custom_properties(
                component_['collection'], root_lines_,
                inherit_layers=component_['collection'] in self._layered_collections)
            if (uses_logic_module('\n'.join(root_lines_))
                    and 'import LogicModule as LM' not in lines_):
                lines_.insert(lines_.index('import "."'), 'import LogicModule as LM')
            lines_ = lines_[:lines_.index('Node {')] + root_lines_
            (self.root / component_['file']
             ).write_text(format_transform_properties('\n'.join(lines_) + '\n', self.transform_precision), encoding='utf-8')
            self.component_files.add(component_['file'])

    def process_collection(self, collection, tabs=2, offset=tuple((0, 0, 0)), instance_matrix=None, export_parent_matrix=None,
                           render_objects=None, reference_parent_matrix=None, split_local_collections=False):
        if render_objects is None:
            render_objects = renderable_collection_objects(collection)
        if self.optimize_meshes and collection_optimize_meshes(collection) is True:
            collection_offset = (qt_pos(collection.instance_offset)
                                 if self.s.convert_coords
                                 else tuple(collection.instance_offset))
            return self._optimized_collection_blocks(
                collection, tabs, collection_offset, render_objects, instance_matrix,
                export_parent_matrix, reference_parent_matrix,
                split_local_collections)
        objs_ = []
        node_blocks_ = []
        col_offs_ = qt_pos(collection.instance_offset) if self.s.convert_coords else tuple(
            collection.instance_offset)

        print(f'>>>COLLECTION processing: {collection.name}, hide_render: {collection.hide_render}, offset: {
              col_offs_}, instance offset: {collection.instance_offset}, offset: {offset}')
        for child_ in collection.children:
            if not child_.hide_render:
                objs_.append(f'ch: {child_.name}')
                if split_local_collections and child_.library is None:
                    component_type_ = self._build_collection_component(
                        child_, offset=col_offs_, instance_matrix=instance_matrix,
                        export_parent_matrix=export_parent_matrix,
                        reference_parent_matrix=reference_parent_matrix)
                    component_instance_lines_ = [
                        f'{"    " * tabs}{component_type_} {{']
                    child_properties_ = custom_properties(child_)
                    if 'Node.layers' in child_properties_:
                        component_instance_lines_.append(
                            f'{"    " * (tabs + 1)}layers: '
                            f'{custom_qml_value(child_properties_["Node.layers"], child_.name)}')
                    elif child_ in self._layered_collections:
                        component_instance_lines_.append(
                            f'{"    " * (tabs + 1)}layers: parent.layers')
                    component_instance_lines_.append(
                        f'{"    " * tabs}}}')
                    node_blocks_.extend(component_instance_lines_)
                else:
                    with self._collection_layer_scope(child_):
                        child_lines_ = self.process_collection(
                            child_, tabs=tabs + 1, offset=col_offs_,
                            instance_matrix=instance_matrix,
                            export_parent_matrix=export_parent_matrix,
                            render_objects=render_objects,
                            reference_parent_matrix=reference_parent_matrix,
                            split_local_collections=(
                                split_local_collections and child_.library is None))
                    collection_lines_ = [
                        f'{"    " * tabs}Node {{',
                        *child_lines_,
                        f'{"    " * tabs}}}',
                    ]
                    node_blocks_.extend(
                        self._apply_collection_custom_properties(
                            child_, collection_lines_,
                            inherit_layers=(
                                child_ in self._layered_collections
                                and 'Node.layers' not in custom_properties(child_))))

        # self elements in collection
        for obj_ in collection.objects:
            detached_parent = (
                obj_.parent is not None
                and render_objects is not None
                and obj_.parent not in render_objects)
            renderable_ = (
                (obj_.parent is None or detached_parent)
                and not obj_.hide_render)
            print(f'[{collection.name}] processing objects in COLLECTION w/ obj: {obj_.name}, type: {obj_.type}, parent: {
                  obj_.parent.name if obj_.parent else None}, hide_render: {obj_.hide_render} {", IGNORING..." if not renderable_ else ""}')
            if renderable_:
                objs_.append(f'{obj_.name}')
                with self._collection_layer_scope(collection):
                    node_blocks_.extend(self._obj_qml(obj_, d=tabs, offset=col_offs_, instance_matrix=instance_matrix,
                                        export_parent_matrix=export_parent_matrix, render_objects=render_objects, reference_parent_matrix=reference_parent_matrix))

        self.s.report({"INFO"}, f'root objs: {objs_}')
        return node_blocks_

    def export(self):
        context = bpy.context
        active = context.view_layer.objects.active
        if not self.optimize_meshes or active is None or active.mode == 'OBJECT':
            return self._export_scene()

        # A background .blend load can reopen in Edit Mode with unflushed edits.
        mode = active.mode
        selected = set(context.selected_objects)
        if not bpy.ops.object.mode_set.poll() or 'FINISHED' not in bpy.ops.object.mode_set(mode='OBJECT'):
            raise RuntimeError(f"Cannot leave {mode} mode for mesh optimization")
        try:
            return self._export_scene()
        finally:
            context.view_layer.objects.active = active
            for obj in set(context.selected_objects) ^ selected:
                obj.select_set(obj in selected)
            if 'FINISHED' not in bpy.ops.object.mode_set(mode=mode):
                raise RuntimeError(f"Could not restore {mode} mode after export")

    def _export_scene(self):
        scene = bpy.context.scene
        stem = sanitize(self.qml_path.stem)

        self._prepare_collection_instance_qml_schemas(scene)
        self._prepare_collection_layers(scene)

        # Process all top-level objects
        node_blocks = self.process_collection(
            scene.collection, tabs=1, split_local_collections=True)
        scene_root_lines_ = ["Node {", "    id: root"]
        if self.with_object_name:
            scene_root_lines_.append(f"    objectName: '{stem}'")
        scene_root_lines_.append("}")
        scene_root_lines_ = self._apply_collection_custom_properties(
            scene.collection, scene_root_lines_)

        # node_blocks = []
        # for obj in [o for o in scene.objects if o.parent is None]:
        #    node_blocks.extend(self._obj_qml(obj, d=2))

        # Animation
        anim = anim_qml(scene, self.node_ids, d=1,
                        precision=self.transform_precision) if self.s.export_animations else ""

        # ── Assemble QML ──────────────────────────────────────────
        imports = ["import QtQuick", "import QtQuick3D"]
        if self.uses_spatial_audio:
            imports.append("import QtQuick3D.SpatialAudio")

        if self.uses_physics:
            imports.append("import QtQuick3D.Physics")

        mat_section = ""
        for name, (mid, mq) in self.exp_materials.items():
            reindented = "\n".join(("    " + l if l.strip() else l)
                                   for l in mq.split("\n"))
            mat_section += reindented + "\n\n"

        scene_body = mat_section + \
            "\n".join(scene_root_lines_) + \
            "\n".join(node_blocks) + \
            "\n".join(self.static_collision_blocks) + anim
        imports += [""]
        if uses_logic_module(scene_body):
            imports.append('import LogicModule as LM')
        imports.append('import "."')
        if self.s.export_animations:
            imports.append("import QtQuick.Timeline")

        qml = f'// {stem}.qml\n' + '\n'.join(imports)
        qml += f"\n\n// Qt Quick 3D — exported by Blender Qt qml Exporter\n"
        qml += f"// Native .mesh files — no balsam conversion step required\n\n"
        qml += "\n".join(scene_root_lines_[:-1])
        # if self.s.convert_coords:
        #    qml += f"\n    scale: Qt.vector3d(100., 100., 100.)"

        qml += "\n\n"
        if mat_section:
            qml += "    // ── Materials ─────────────────────────────────────────\n"
            qml += mat_section

        qml += "    // ── Scene Nodes ───────────────────────────────────────\n"
        if node_blocks:
            qml += "\n".join(node_blocks) + "\n"
        # Models and placement-specific collision blocks are direct children
        # of the scene root, so their exported scene-root coordinates remain
        # unchanged without an extra wrapper Node.
        if self.static_collision_blocks:
            qml += "\n".join(self.static_collision_blocks) + "\n"

        if anim:
            qml += "\n\n    // ── Animations ────────────────────────────────────\n"
            qml += anim

        qml += "\n}\n"

        self.qml_path.write_text(format_transform_properties(qml, self.transform_precision), encoding='utf-8')
        self._write_collection_components()

        shipmate_material_files = []

        '''
        if self.uses_shipmate_material:
            addon_dir = Path(__file__).parent
            material_assets = (
                ("PrincipledBSDFMaterial.qml", addon_dir / "PrincipledBSDFMaterial.qml"),
                ("shaders/bsdf_principled.vert", addon_dir / "shaders" / "bsdf_principled.vert"),
                ("shaders/bsdf_principled.frag", addon_dir / "shaders" / "bsdf_principled.frag"),
            )
            for mesh__name, src_path in material_assets:
                dest_path = self.root / mesh__name
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src_path, dest_path)
                shipmate_material_files.append(mesh__name)
        '''
        # ── .qrc ──────────────────────────────────────────────────
        meshes_sources_ = []
        for item in self.exp_meshes:
            meshes_sources_.append(self.exp_meshes[item]['source'])

        meshes_sources_.extend(self.collision_meshes.values())
        all_files = ([self.qml_path.name] +
                     sorted(self.component_files) +
                     list(meshes_sources_) +
                     list(self.exp_images.values()) +
                     list(self.exp_sounds.values()) +
                     shipmate_material_files)
        qrc = ['<RCC>', '    <qresource prefix="/">']
        for f in sorted(set(all_files)):
            qrc.append(f'        <file>{f}</file>')
        qrc += ['    </qresource>', '</RCC>']
        (self.root / f"{self.qml_path.stem}.qrc").write_text(
            "\n".join(qrc), encoding='utf-8')

        # ── CMake snippet ─────────────────────────────────────────
        cmake = [f"# No balsam step needed — .mesh files are already in Qt native format",
                 f"qt_add_resources(${{TARGET}} \"{stem}_assets\"",
                 f"    PREFIX \"/\"", f"    FILES"]
        for f in sorted(set(all_files)):
            cmake.append(f"        {f}")
        cmake.append(")")
        (self.root / "CMakeLists_qt3d_snippet.txt").write_text(
            "\n".join(cmake), encoding='utf-8')

        # ── Manifest ──────────────────────────────────────────────
        (self.root / "export_manifest.json").write_text(json.dumps({
            "scene": scene.name, "qml": self.qml_path.name,
            "meshes": meshes_sources_, "images": self.exp_images, "sounds": sorted(self.exp_sounds.values()),
            "materials": [mid for mid, _ in self.exp_materials.values()],
        }, indent=2), encoding='utf-8')

        # {"CANCELLED"}
        return {'FINISHED'}


# ─────────────────────────────────────────────────────────────────
#  Blender Operator & registration
# ─────────────────────────────────────────────────────────────────

class EXPORT_OT_qt_balsam(bpy.types.Operator):
    """Export Blender scene to Qt Quick 3D QML and native .mesh assets."""
    bl_idname = "export_scene.qt_balsam"
    bl_label = "Qt Quick 3D (.qml)"
    bl_options = {'PRESET', 'UNDO'}

    filepath: bpy.props.StringProperty(subtype='FILE_PATH')
    filter_glob: bpy.props.StringProperty(default="*.qml", options={'HIDDEN'})

    roundToPrecesion: bpy.props.IntProperty(
        name="Transform Precision", default=roundToPrecesion, min=0, max=15,
        description="Decimal places used when exporting positions, rotations and scales")

    with_object_name: bpy.props.BoolProperty(
        name="Object Names", default=True,
        description="Include objectName properties on exported nodes, materials and Shipmate objects")

    export_cameras: bpy.props.BoolProperty(
        name="Cameras", default=False,
        description="Export cameras as Qt camera nodes")
    export_lights: bpy.props.BoolProperty(
        name="Lights", default=False,
        description="Export lights as Qt light nodes")
    export_animations: bpy.props.BoolProperty(
        name="Animations", default=False,
        description="Export object animations via Timeline/KeyframeGroup")
    apply_modifiers: bpy.props.BoolProperty(
        name="Apply Modifiers", default=True,
        description="Apply mesh modifiers before exporting geometry")
    optimize_meshes: bpy.props.BoolProperty(
        name="Optimize Meshes", default=True,
        description="Honor optimizeMeshes flags on objects and collections; disable to preserve individual models")
    export_tangents: bpy.props.BoolProperty(
        name="Tangents and Binormals", default=False,
        description="Export tangent and binormal vertex attributes for tangent-space materials")
    manual_lods: bpy.props.BoolProperty(
        name="Manual LODs", default=False,
        description="Use enabled per-object Qt Quick 3D LOD panel overrides")
    generate_lods: bpy.props.BoolProperty(
        name="Generate LODs", default=False,
        description="Generate LOD1-LOD7 index-only simplifications of the original mesh vertices. "
                    "With Manual LODs on, only levels without a manual LOD object are generated")
    generate_lod_count: bpy.props.IntProperty(
        name="LOD Levels", default=7, min=1, max=MAX_LOD_LEVEL,
        description="Highest generated LOD level. Lower values stop earlier, for small objects")
    use_meshoptimizer: bpy.props.BoolProperty(
        name="Use meshoptimizer", default=False,
        description="Generate LODs with the optional meshoptimizer Python bindings instead of the built-in simplifier")
    lod_vertex_caps: bpy.props.BoolProperty(
        name="Keep Vertex Caps", default=False,
        description="Generated levels halve the LOD0 vertex count and stop at 20 vertices; each level's "
                    "index target is searched to fit its cap (slower than Qt's level loop)")
    lod_camera_ranges: bpy.props.BoolProperty(
        name="Camera Distance LODs", default=False,
        description="Estimate LOD transitions at fixed camera distances for a 60-degree vertical FOV, "
                    "1080-pixel viewport, unit model scale and unit LOD biases. Disable for legacy distances")
    custom_distance_scale: bpy.props.FloatProperty(
        name="Distance Scale", default=1.0, min=1e-6, precision=3,
        description="Every exported LOD distance is divided by this value (100 makes them 100 times smaller)")
    recalculate_lod_normals: bpy.props.BoolProperty(
        name="Recalculate LOD Normals", default=False,
        description="Recalculate the normals of generated LODs (recalculateLodNormals). "
                    "Vertices whose normal changes beyond the split angle are duplicated")
    recalculate_lod_normals_merge_angle: bpy.props.FloatProperty(
        name="Merge Angle", default=60.0, min=0.0, max=270.0, precision=1,
        description="Faces closer than this angle (degrees) share a smoothed normal "
                    "(recalculateLodNormalsMergeAngle)")
    recalculate_lod_normals_split_angle: bpy.props.FloatProperty(
        name="Split Angle", default=25.0, min=0.0, max=270.0, precision=1,
        description="A vertex is split when its LOD normal differs from LOD0 by more than this "
                    "angle, in degrees (recalculateLodNormalsSplitAngle)")
    selected_only: bpy.props.BoolProperty(
        name="Selected Only", default=False,
        description="Only export currently selected objects")
    convert_coords: bpy.props.BoolProperty(
        name="Convert Coordinates (Z-up → Y-up)",
        description="Convert Blender's Z-up to Qt Quick 3D's Y-up coordinate system",
        default=True,
    )
    filter_items: bpy.props.StringProperty()

    def execute(self, context):
        if not self.filepath.endswith(".qml"):
            self.filepath += ".qml"
        return BalsamExporter(self.filepath, self).export()

    def invoke(self, context, event):
        self.filepath = sanitize(context.scene.name) + ".qml"
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        lo = self.layout
        lo.use_property_split = True
        lo.use_property_decorate = False
        b = lo.box()
        b.label(text="Include", icon='SCENE_DATA')
        b.prop(self, "export_cameras")
        b.prop(self, "export_lights")
        b.prop(self, "export_animations")
        b.prop(self, "with_object_name")
        b.prop(self, "roundToPrecesion")
        b2 = lo.box()
        b2.label(text="Mesh", icon='MESH_DATA')
        b2.prop(self, "apply_modifiers")
        b2.prop(self, "optimize_meshes")
        b2.prop(self, "export_tangents")
        b2.prop(self, "manual_lods")
        b2.prop(self, "generate_lods")
        if self.generate_lods:
            b2.prop(self, "generate_lod_count")
            b2.prop(self, "use_meshoptimizer")
            if not self.use_meshoptimizer:
                b2.prop(self, "lod_vertex_caps")
        camera_row = b2.row()
        camera_row.enabled = not (
            self.generate_lods and self.use_meshoptimizer)
        camera_row.prop(self, "lod_camera_ranges")
        if self.generate_lods and self.use_meshoptimizer:
            b2.label(text="meshoptimizer uses camera distance ranges", icon='INFO')
        b2.prop(self, "recalculate_lod_normals")
        if self.recalculate_lod_normals:
            b2.prop(self, "recalculate_lod_normals_merge_angle")
            b2.prop(self, "recalculate_lod_normals_split_angle")
        b2.prop(self, "custom_distance_scale")
        b2.prop(self, "selected_only")
        b2.prop(self, "convert_coords")


class IMPORT_OT_qt_mesh(bpy.types.Operator, ImportHelper):
    """Import a Qt Quick 3D native .mesh file as Blender mesh geometry."""
    bl_idname = "import_scene.qt_quick3d_mesh"
    bl_label = "Qt Quick 3D Mesh (.mesh)"
    bl_options = {'PRESET', 'UNDO'}

    filename_ext = ".mesh"
    filter_glob: bpy.props.StringProperty(default="*.mesh", options={'HIDDEN'})

    convert_coords: bpy.props.BoolProperty(
        name="Convert Coordinates (Y-up -> Z-up)",
        description="Convert Qt Quick 3D's Y-up coordinates back to Blender's Z-up coordinates",
        default=True,
    )
    import_normals: bpy.props.BoolProperty(
        name="Normals",
        description="Import attr_norm as custom split normals when present",
        default=True,
    )
    import_uvs: bpy.props.BoolProperty(
        name="UVs",
        description="Import attr_uv0 as a Blender UV map when present",
        default=True,
    )
    import_colors: bpy.props.BoolProperty(
        name="Vertex Colors",
        description="Import attr_color as a corner color attribute when present",
        default=True,
    )

    def execute(self, context):
        try:
            objects = import_qt_mesh_file(
                self.filepath,
                context=context,
                convert_coords=self.convert_coords,
                import_normals=self.import_normals,
                import_uvs=self.import_uvs,
                import_colors=self.import_colors,
            )
        except QtMeshImportError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        except Exception as exc:
            self.report({'ERROR'}, f"Failed to import Qt .mesh: {exc}")
            return {'CANCELLED'}

        self.report({'INFO'}, f"Imported {
                    len(objects)} Qt Quick 3D mesh object(s).")
        return {'FINISHED'}

    def draw(self, context):
        lo = self.layout
        lo.use_property_split = True
        lo.use_property_decorate = False
        b = lo.box()
        b.label(text="Geometry", icon='MESH_DATA')
        b.prop(self, "convert_coords")
        b.prop(self, "import_normals")
        b.prop(self, "import_uvs")
        b.prop(self, "import_colors")


def menu_func_export(self, context):
    self.layout.operator(EXPORT_OT_qt_balsam.bl_idname,
                         text="Qt Quick 3D (.qml)")


def menu_func_import(self, context):
    self.layout.operator(IMPORT_OT_qt_mesh.bl_idname,
                         text="Qt Quick 3D Mesh (.mesh)")


def register():
    lod_settings_register()
    bpy.utils.register_class(EXPORT_OT_qt_balsam)
    bpy.utils.register_class(IMPORT_OT_qt_mesh)
    bpy.types.TOPBAR_MT_file_export.append(menu_func_export)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)

    shipmate_register()


def unregister():
    shipmate_unregister()

    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    bpy.types.TOPBAR_MT_file_export.remove(menu_func_export)
    bpy.utils.unregister_class(IMPORT_OT_qt_mesh)
    bpy.utils.unregister_class(EXPORT_OT_qt_balsam)
    lod_settings_unregister()


if __name__ == "__main__":
    register()
