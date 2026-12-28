"""Surface network, planar cap and variable-radius regression cases."""
import json
import math
import numpy as np
import pytest
import cadflow as cad
from cadflow.styling import Seam, solve_network, polygon_cap
from cadflow.studio.panel import Panel
from test_surface_analysis import requires_occt


def nets():
    i, j = np.indices((7, 7), dtype=float)
    return [np.stack((i*5+x, j*5, i*0), axis=-1) for x in (0, 30)]


@pytest.mark.parametrize('order', [0, 1, 2, 3])
@pytest.mark.parametrize('reverse', [True, False])
def test_bezier_jet_identity(order, reverse):
    a, b = nets()
    if reverse:
        b = b[:, ::-1]
    result = solve_network([a, b], [Seam(0, 'u1', 1, 'u0', order, reverse)],
                           pins={(0, 6, 3): (30, 15, 5)}, strength=10)
    x, y = result.nets
    if reverse:
        y = y[:, ::-1]
    for d in range(order+1):
        np.testing.assert_allclose(np.diff(x, d, axis=0)[-1], np.diff(y, d, axis=0)[0], atol=1e-9)
    assert result.residual < 1e-9
    assert y[0, 3, 2] == pytest.approx(5)
    np.testing.assert_allclose(x[0], a[0], atol=1e-10)


def test_network_rejects_invalid_or_incompatible_edits():
    seam = Seam(0, 'u1', 1, 'u0')
    with pytest.raises(ValueError, match='incompatible'):
        solve_network(nets(), [seam], pins={(0,6,3):(30,15,5), (1,0,3):(30,15,1)})
    with pytest.raises(ValueError, match='budget'):
        solve_network(nets(), [seam], pins={(0,6,3):(30,15,5)}, max_deviation=1)
    with pytest.raises(ValueError, match='paired'):
        solve_network(nets(), [seam,seam])
    with pytest.raises(ValueError, match='lock'):
        solve_network(nets(), [seam], pins={(0,0,0):(0,0,5)})


@requires_occt
@pytest.mark.parametrize('height', [-10, 0, 17, 24])
def test_panel_round_trip(height, tmp_path):
    report=Panel().run({'crown':height, 'left':-2, 'right':8}, export=tmp_path/'panel')
    assert report['ok'] and all(check['ok'] for check in report['step_checks'])
    assert len(report['nets'])==4 and report['residual'] < 1e-10
    assert json.loads((tmp_path/'panel/report.json').read_text())['revision']==report['revision']


@requires_occt
@pytest.mark.parametrize('count', [3,4,5,6])
@pytest.mark.parametrize('height', [-3,4])
def test_cap_against_plane_and_step(count,height,tmp_path):
    t = np.arange(count)*math.tau/count
    polygon = np.stack((30*np.cos(t),24*np.sin(t)),axis=1)
    with cad.Model() as m:
        cap=polygon_cap(m,polygon,height,order=3)
        flat=m.face(m.polyline([(x,y,0.) for x,y in polygon],closed=True))
        step=tmp_path/'cap.step'
        cap.export_step(str(step))
        reopened=m.faces(m.import_step(str(step)))[0]
        for face in (cap,reopened):
            assert face.topology['edges']==count and face.validate().ok
            assert face.bbox[5 if height>0 else 2]==pytest.approx(height,abs=1e-5)
            assert face.area>flat.area
            check=face.curvature_rate_with(flat,samples=31,rate_tolerance=1e-6)
            assert check['ok'] and len(check['edges'])==count


@requires_occt
def test_invalid_caps():
    with cad.Model() as m:
        with pytest.raises(ValueError):polygon_cap(m,[(0,0),(0,1),(1,0),(.2,.2)],1)
        with pytest.raises(ValueError):polygon_cap(m,[(0,0)]*7,1,order=3)


@requires_occt
def test_fillet_laws_and_roundtrip(tmp_path):
    with cad.Model() as m:
        box=m.box(12,14,30)
        equal=m.variable_fillet(box,0,[(0,2),(1,2)])
        assert equal.volume==pytest.approx(m.fillet(box,2,edges=[0]).volume,rel=1e-5)
        linear=m.variable_fillet(box,0,[(0,1),(1,3)])
        crown=m.variable_fillet(box,0,[(0,1),(.5,4),(1,1)])
        assert 0<crown.volume<linear.volume<equal.volume<box.volume
        assert crown.continuity()['summary']['G1']==2
        path=tmp_path/'law.step';crown.export_step(str(path))
        copy=m.import_step(str(path))
        assert copy.validate().ok and copy.topology['solids']==1
        assert copy.volume==pytest.approx(crown.volume,rel=1e-6)
        for law in [[],[(.1,1),(1,2)],[(0,1),(.5,1),(.5,2),(1,2)],[(0,0),(1,2)],[(0,math.nan),(1,1)]]:
            with pytest.raises(cad.NativeError):m.variable_fillet(box,0,law)
