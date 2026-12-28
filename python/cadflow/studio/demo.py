"""A guided linear stage. XYZ in mm; X is travel, Z is up."""
from ..project import Project, Parameter, Check, Scenario, Motion, Drive


def _build(m, p):
    def box(x, y, z, a, b, c):
        return m.translate(m.box(a, b, c), x, y, z)

    def drilled(x, y, z, a, b, c):
        block = box(x, y, z, a, b, c)
        for dx in (6, a - 6):
            for dy in (6, b - 6):
                tool = m.translate(m.cylinder(2.5, c + 2), x + dx, y + dy, z - 1)
                block = m.cut(block, tool)
                if not block.validate().ok:
                    raise ValueError('hole operation failed')
        return block

    return {'base': drilled(-8, -32, -7, 152, 64, 7),
            'guide_a': box(0, -24, 0, 136, 6, 8),
            'guide_b': box(0, 18, 0, 136, 6, 8),
            'carriage': drilled(6, -16, 0, p['length'], 32, 16),
            'stop': box(p['stop'], -17, 0, 8, 34, 12)}


def _scenarios(p):
    joint = Motion('carriage', ('stop', 'guide_a', 'guide_b'), p['stroke'])
    # Do not include the bearing surface: the slider intentionally touches it.
    checks = (Check('min_clearance_mm', '>=', 1), Check('max_overlap_mm3', '<=', 1e-6))
    runs = [Scenario('Travel sweep', joint, (*checks, Check('final_mm', '>=', 65)))]
    if p['powered']:
        motor = Drive(effort=p['force'], mass=p['mass'], seconds=0.3, damping=2)
        runs.append(Scenario('Motor test', joint, (*checks, Check('final_mm', '>=', 65)), drive=motor))
    return runs


def linear_stage(*, powered=True):
    return Project('Linear stage', {
        'length': Parameter('Carriage length', 30, 20, 48),
        'stroke': Parameter('Joint travel', 72, 40, 92),
        'stop': Parameter('Stop position', 113, 84, 128),
        'force': Parameter('Drive force', 1, 0, 3, 0.05, 'N'),
        'mass': Parameter('Moving mass', 0.35, 0.1, 1, 0.05, 'kg'),
        'powered': Parameter('Motor test', int(powered), 0, 1, 1, '', True),
    }, _build, _scenarios)
