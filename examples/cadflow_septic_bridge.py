"""Compare two transitions between identical doubly curved supports, in mm."""
import json
from pathlib import Path
import sys

import numpy as np
import cadflow as cad
from cadflow.fairing import fair_bezier_net


def split(net, t):
    left, right = [], []
    while len(net):
        left.append(net[0])
        right.append(net[-1])
        net = (1-t)*net[:-1] + t*net[1:]
    return np.array(left), np.array(right[::-1])


def main(output):
    output.mkdir(parents=True, exist_ok=False)
    i,j = np.indices((4,4), dtype=float)
    net = np.stack([10*i, 10*j, 3*np.sin(.9*i)*np.cos(.7*j)+.4*i*j], axis=2)
    a, rest = split(net, 1/3)
    _, b = split(rest, .5)
    results = {}
    with cad.Model() as model:
        left, right = (model.bezier_surface(n.tolist()) for n in (a,b))
        def nearest(face, target):
            return min(model.edges(face), key=lambda e: np.linalg.norm(e.center_of_mass-target))
        ea = nearest(left, a[-1].mean(axis=0))
        eb = nearest(right, b[0].mean(axis=0))
        for order in ('G2','G3'):
            bridge = model.blend_surface(left, ea, right, eb, continuity=order)
            assert bridge.validate().ok and bridge.area > 0
            model_path = output / (order + '.step')
            shell = model.sew([left,bridge,right], tolerance=1e-5)
            assert shell.validate().ok and shell.topology['faces']==3
            shell.export_step(str(model_path))
            reopened = model.import_step(str(model_path))
            assert reopened.validate().ok and reopened.topology['faces']==3
            assert abs(reopened.area - shell.area) < 1e-5
            rows = []
            for phase, shape in [('sewn',shell), ('reopened',reopened)]:
                edges = shape.continuity(samples=101)['edges']
                assert len(edges)==2 and all(e['curvature_rate_samples']==101 for e in edges)
                stats = {k:max(e[k] for e in edges) for k in ('max_gap','max_angle_degrees',
                         'max_curvature_gap','max_curvature_rate_gap')}
                assert stats['max_gap'] < 1e-5 and stats['max_angle_degrees'] < .001
                assert stats['max_curvature_gap'] < 1e-5
                if order == 'G3':
                    assert stats['max_curvature_rate_gap'] < 1e-7
                rows.append({'phase':phase, **stats})
            results[order] = rows
        i,j=np.indices((11,10),dtype=float)
        z=.1*i*i+.2*i*j
        z[5,5]+=3
        poles=np.stack((i*3,j*3,z),axis=2)
        result=fair_bezier_net(poles,preserve=3,max_deviation=.75,strength=20)
        fair=model.bezier_surface(result.poles.tolist())
        assert fair.validate().ok and fair.area>0
        path=output/'fair.step'
        fair.export_step(str(path))
        check=model.import_step(str(path))
        assert check.validate().ok and abs(check.area-fair.area)<1e-5
        results['fairing']={'energy_before':result.energy_before,'energy_after':result.energy_after,
                            'bound_mm':result.displacement_bound,'locked_rows':result.locked_rows}
    (output/'metrics.json').write_text(json.dumps(results,indent=2),encoding='utf8')
    print(json.dumps(results))


if __name__=='__main__':
    main(Path(sys.argv[1]))
