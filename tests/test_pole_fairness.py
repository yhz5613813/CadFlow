"""Direct pole, geometry and exchange regressions for joint fairing."""
import json
import numpy as np
import pytest
import cadflow as cad
from cadflow.studio.panel import Panel
from cadflow.styling import Seam, solve_network, fair_network, network_quality
from test_surface_analysis import requires_occt


def pair():
    i, j = np.indices((7, 7), dtype=float)
    nets = [np.stack((i*5+x, j*5, i*0), axis=-1) for x in (0, 30)]
    return nets, [Seam(0, 'u1', 1, 'u0', 3)]


def test_legacy_matches_v2_wheel():
    old = solve_network(*pair(), pins={(0,6,3):(30,15,5)}, strength=10, pole_fairness=0)
    np.testing.assert_allclose(old.nets[0][4,:,2], [0., .30764168733398, .71486413204862,
                                3.051111041632409, .71486413204862, .30764168733398, 0.], atol=1e-10, rtol=0)
    assert old.energy_after == pytest.approx(5.807867431164905, abs=1e-10)


@pytest.mark.parametrize('value', [-1, 1e6+1, float('nan'), float('inf'), True, None, '1'])
def test_invalid_weight(value):
    with pytest.raises(ValueError, match='pole_fairness'):
        solve_network(*pair(), pole_fairness=value)


@pytest.mark.parametrize('weight', [0, 1, 1e6])
def test_affine_rectangular_invariance(weight):
    i, j = np.indices((6, 10), dtype=float)
    net = np.stack((3*i+j, 2*j-i, 124-3*i+8*j), axis=-1)
    out = solve_network([net], [], lock_outer=-1, strength=20, pole_fairness=weight)
    np.testing.assert_allclose(out.nets[0], net, atol=1e-9, rtol=0)


@requires_occt
def test_selection_never_relaxes_pins_or_budget():
    pin = {(0,6,3):(30,15,5)}
    with pytest.raises(ValueError, match='budget'):
        fair_network(*pair(), pins=pin, max_deviation=4)
    with pytest.raises(ValueError, match='incompatible'):
        fair_network(*pair(), pins={**pin, (1,0,3):(30,15,7)})
    result, weight = fair_network(*pair(), pins=pin, max_deviation=10)
    assert result.bound <= 10 and result.residual < 1e-9
    np.testing.assert_allclose(result.nets[1][0,3], [30,15,5], atol=1e-9)
    repeat = solve_network(*pair(), pins=pin, pole_fairness=weight)
    np.testing.assert_allclose(repeat.nets, result.nets, atol=1e-10)


@requires_occt
def test_direct_fairness_reduces_native_undulation():
    i, j = np.indices((8,8), dtype=float)
    nets = [np.stack((10*i+x,10*j+y,0*i),axis=2) for x,y in ((0,0),(70,0),(0,70),(70,70))]
    seams = [Seam(0,'u1',1,'u0',3), Seam(2,'u1',3,'u0',3),
             Seam(0,'v1',2,'v0',3), Seam(1,'v1',3,'v0',3)]
    def count(**kwargs):
        solved = solve_network(nets, seams, pins={(3,0,0):(70,70,12), (0,4,4):(40,40,1.8)},
                               lock_outer=2, strength=30, **kwargs)
        with cad.Model() as model:
            quality = network_quality(solved.build(model))
            assert quality['ok']
            return sum(w['code']=='surface.control_net_undulation' for w in quality['warnings'])
    assert count(pole_fairness=0) == 4 and count() == 0


@requires_occt
def test_panel_separates_diagnostics_from_geometric_acceptance(tmp_path):
    normal = Panel().run({})
    assert normal['ok'] and not normal['quality']['warnings']
    out = tmp_path/'extreme'
    report = Panel().run({'crown':-20, 'left':15, 'right':-15}, export=out)
    stored = json.loads((out/'report.json').read_text())
    assert report['ok'] and stored['revision'] == report['revision']
    for key in ('quality', 'step_quality'):
        assert stored[key]['ok'] and stored[key]['warnings']
        assert stored[key]['self_intersection']=={'checked':True,'interfering_pairs':0}
