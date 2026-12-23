"""Formatting of numeric Qt Quick 3D transforms at the QML boundary."""
import re

roundToPrecesion = 6

_NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
_TRIPLE = rf'\(\s*({_NUMBER})\s*,\s*({_NUMBER})\s*,\s*({_NUMBER})\s*\)'
_TRANSFORM = re.compile(
    rf'^(?P<prefix>\s*(?:position|eulerRotation|scale)\s*:\s*)'
    rf'(?:Qt\.vector3d\s*)?{_TRIPLE}', re.MULTILINE)


def format_transform_number(value, precision=roundToPrecesion):
    """Round only for output, keeping full precision in transform calculations."""
    value = float(value)
    # Blender's matrix decomposition can leave a few millionths on zero axes.
    eps_ = 1e-6
    zero_epsilon_ = min(eps_, 10 ** (1 - precision))
    value = 0.0 if abs(value) < zero_epsilon_ else round(value, precision) + 0.0
    if value == 0:
        return '0'

    return f'{value:.{precision}f}'.rstrip('0').rstrip('.') if precision else f'{value:.0f}'


def format_transform_properties(qml, precision=roundToPrecesion):
    def replace(match):
        values = ', '.join(format_transform_number(v, precision)
                           for v in match.groups()[1:])
        return f'{match.group("prefix")}Qt.vector3d({values})'

    return _TRANSFORM.sub(replace, qml)
