"""Independent reference values, support coupling and physical STEP round trips."""
import math
import numpy as np
import pytest
import cadflow as cad
from cadflow.fairing import fair_bezier_net
from test_blend_surface import _edge_near, _thirds, _rectangle
from test_surface_analysis import requires_occt


@requires_occt
def test_cubic_rate_nonuniform_parameterization():
    # x(t)=3t+3t², z(t)=2t²+t³, y=v. At t=0 the section has
    # dκ/ds = z'''/x'³ - 3 z'' x'' / x'⁴ = -2/3. Compare to z=0.
    with cad.Model() as m:
        face=m.bezier_surface([[(x,y,z) for y in (0,5)]
                               for x,z in [(0,0),(1,0),(3,2/3),(6,3)]])
        flat=_rectangle(m,[(-5,0,0),(0,0,0),(0,5,0),(-5,5,0)])
        e=face.continuity_with(flat)['edges'][0]
        assert e['max_curvature_rate_gap']==pytest.approx(2/3,abs=1e-10)
        assert not face.curvature_rate_with(flat,rate_tolerance=1)['ok']


@requires_occt
@pytest.mark.parametrize('reverse',[False,True])
def test_wavy_septic_step_round_trip(tmp_path, reverse):
    with cad.Model() as m:
        a,ea,b,eb=_thirds(m)
        if reverse:
            a,ea,b,eb=b,eb,a,ea
        baseline=m.blend_surface(a,ea,b,eb)
        bridge=m.blend_surface(a,ea,b,eb,continuity='G3')
        assert bridge.validate().ok and bridge.area>0
        assert bridge.surface_quality()['faces'][0]['definition']['u_degree']==7
        file=tmp_path/'septic.step'
        bridge.export_step(str(file))
        reopened=m.faces(m.import_step(str(file)))[0]
        assert reopened.area==pytest.approx(bridge.area,rel=1e-8)
        for support in (a,b):
            before=baseline.curvature_rate_with(support,rate_tolerance=1e-7)
            assert not before['ok'] and before['edges'][0]['max_curvature_rate_gap']>1e-5
            for shape in (bridge,reopened):
                check=shape.curvature_rate_with(support,samples=101,rate_tolerance=1e-7)
                assert check['ok'] and check['edges'][0]['max_gap']<1e-6
        assert not bridge.curvature_rate_with(m.translate(a,0,0,100),rate_tolerance=1e-5)['ok']
        with pytest.raises(ValueError):
            bridge.curvature_rate_with(a,rate_tolerance=math.inf)


@requires_occt
def test_mixed_order_and_closed_rim():
    with cad.Model() as m:
        a,ea,b,eb=_thirds(m)
        bridge=m.blend_surface(a,ea,b,eb,continuity=('G3','G2'))
        assert bridge.curvature_rate_with(a,rate_tolerance=1e-7)['ok']
        assert not bridge.curvature_rate_with(b,rate_tolerance=1e-7)['ok']
        def wall(shape):
            return next(f for f in m.faces(shape) if f.surface_metrics()['surface_geometry']=='cylinder')
        narrow=wall(m.cylinder(4,10))
        wide=wall(m.translate(m.cylinder(8,10),0,0,14))
        flare=m.blend_surface(narrow,_edge_near(m,narrow,(0,0,10)),
                              wide,_edge_near(m,wide,(0,0,14)),continuity='G3')
        assert flare.validate().ok
        for face in (narrow,wide):
            assert flare.curvature_rate_with(face,rate_tolerance=1e-6)['ok']


def noisy_net():
    i,j=np.indices((11,10),dtype=float)
    z=0.1*i*i+0.2*i*j
    z[5,5]+=3.0
    return np.stack((i*3,j*3,z),axis=-1)


@pytest.mark.parametrize('order',[0,1,2,3])
def test_fairing_bound_and_locks(order):
    net=noisy_net(); original=net.copy()
    result=fair_bezier_net(net,max_deviation=.75,preserve=order,strength=20)
    assert np.array_equal(net,original)
    assert 0 < result.displacement_bound <= .75
    assert result.energy_after < result.energy_before
    delta=result.poles-net
    lock=order+1
    assert not delta[:lock].any() and not delta[-lock:].any()
    assert not delta[:,:lock].any() and not delta[:,-lock:].any()
    with cad.Model() as m:
        before=m.bezier_surface(net.tolist())
        after=m.fair_bezier_surface(net,max_deviation=.75,preserve=order,strength=20)
        assert after.validate().ok
        samples=lambda s:np.asarray([x['point'] for x in s.curvature_samples(31,29)])
        assert np.linalg.norm(samples(before)-samples(after),axis=1).max()<=result.displacement_bound+1e-10


def test_fairing_limits():
    with pytest.raises(ValueError):fair_bezier_net(noisy_net()[:5],max_deviation=2)
    with pytest.raises(ValueError):fair_bezier_net(noisy_net(),max_deviation=-1)
    assert np.array_equal(fair_bezier_net(noisy_net(),max_deviation=0).poles,noisy_net())
