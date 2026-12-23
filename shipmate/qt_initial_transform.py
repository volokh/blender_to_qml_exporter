import math

from mathutils import Quaternion


def snap_to_zero(value, eps=1e-9):
    return 0.0 if abs(value) < eps else value


def clean_angle(value, eps=None, digits=None):
    # Keep full precision until the exporter formats the final QML value.
    value = math.degrees(value)
    if digits is not None:
        value = round(value, digits)
    return 0.0 if eps is not None and abs(value) < eps else value


def initial_transform(obj, convert_coords=True):
    position = tuple(obj.location)
    if obj.rotation_mode == 'QUATERNION':
        rotation = obj.rotation_quaternion.copy()
    elif obj.rotation_mode == 'AXIS_ANGLE':
        angle, x, y, z = obj.rotation_axis_angle
        rotation = Quaternion((x, y, z), angle)
    else:
        rotation = obj.rotation_euler.to_quaternion()

    if convert_coords:
        position = (position[0], position[2], -position[1])
        rotation = Quaternion((rotation.w, rotation.x, rotation.z, -rotation.y))

    angles = tuple(clean_angle(value) for value in rotation.to_euler('ZXY'))
    return position, angles
