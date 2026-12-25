import math
import re

from mathutils import Euler, Matrix, Vector


def node_worlds(text, target):
    stack = []
    results = []
    for line in text.splitlines():
        opening = re.match(r'^\s*(?:component\s+\w+:\s*)?[A-Za-z_][\w.]*\s*\{$', line)
        if opening:
            stack.append({'name': '', 'position': (0, 0, 0),
                          'rotation': (0, 0, 0), 'scale': (1, 1, 1)})
            continue
        if line.strip() == '}' and stack:
            node = stack.pop()
            local = (Matrix.Translation(Vector(node['position']))
                     @ Euler(tuple(math.radians(v) for v in node['rotation']), 'ZXY').to_matrix().to_4x4()
                     @ Matrix.Diagonal(Vector((*node['scale'], 1))))
            if node['name'] == target:
                world = Matrix.Identity(4)
                for parent in stack:
                    world @= (Matrix.Translation(Vector(parent['position']))
                              @ Euler(tuple(math.radians(v) for v in parent['rotation']), 'ZXY').to_matrix().to_4x4()
                              @ Matrix.Diagonal(Vector((*parent['scale'], 1))))
                results.append(world @ local)
            continue
        if not stack:
            continue
        name = re.match(r'^\s*objectName:\s*"([^"]+)"', line)
        if name:
            stack[-1]['name'] = name.group(1)
        vector = re.match(r'^\s*(position|eulerRotation|scale):\s*Qt.vector3d\(([^)]+)\)', line)
        if vector:
            key = {'eulerRotation': 'rotation'}.get(vector.group(1), vector.group(1))
            stack[-1][key] = tuple(float(v) for v in vector.group(2).split(','))
    return results


def check_worlds(text, name, expected, axis_fix):
    actual = node_worlds(text, name)
    assert len(actual) == len(expected), (name, len(actual), len(expected), text)
    expected = [axis_fix @ matrix @ axis_fix.inverted() for matrix in expected]
    unmatched = actual[:]
    for matrix in expected:
        found = next((candidate for candidate in unmatched
                      if max(abs(candidate[r][c] - matrix[r][c])
                             for r in range(4) for c in range(4)) < 0.002), None)
        assert found is not None, (name, matrix, actual, text)
        unmatched.remove(found)
