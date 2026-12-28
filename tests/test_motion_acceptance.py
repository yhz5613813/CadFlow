"""Regression gates for motion validation and collision geometry."""
import pytest
from cadflow.project import Check, Drive, Motion, Project, Scenario
from cadflow.studio import linear_stage

pytest.importorskip('mujoco')


@pytest.mark.parametrize('offset', [0, 6])
@pytest.mark.parametrize('rotated', [False, True])
def test_pin_through_plate_or_hits_stock(offset, rotated):
    def build(m, _):
        stock = m.translate(m.box(20, 20, 5), -10, -10, 8)
        parts = {'pin': m.translate(m.cylinder(2, 4), offset, 0, 0),
                 'plate': m.cut(stock, m.translate(m.cylinder(3, 7), 0, 0, 7))}
        if rotated:
            return {k: m.rotate(v, degrees=90, axis=(0, 1, 0)) for k, v in parts.items()}
        return parts

    axis = (1, 0, 0) if rotated else (0, 0, 1)
    drive = Drive(.2, .1, .2, gravity=(0, 0, 0), proxy='strict')
    scan = Scenario('insert', Motion('pin', ('plate',), 20, axis),
                    (Check('final_mm', '>=', 19),), 21, drive)
    result = Project('fit', {}, build, lambda p: [scan]).run()['scenarios'][0]
    assert result['backend']['proxies']['plate']['type'] == 'compound'
    if offset:
        assert not result['ok'] and 3.9 < result['metrics']['peak_mm'] < 5
    else:
        assert result['ok'] and result['metrics']['max_overlap_mm3'] == 0
        assert result['metrics']['min_clearance_mm'] == pytest.approx(1, abs=1e-6)


def test_strict_rejects_unhandled_fallback():
    def build(m, _):
        return {'a': m.sphere(4), 'b': m.translate(m.box(5, 5, 5), 40, 0, 0)}
    scenario = Scenario('run', Motion('a', ('b',), 5), (Check('peak_mm', '>', 0),),
                        drive=Drive(.1, .1, .02, proxy='strict'))
    with pytest.raises(ValueError, match='rigid proxy'):
        Project('strict', {}, build, lambda p: [scenario]).run()


def test_off_frame_minimum_is_not_hidden_by_downsampling():
    result = linear_stage().run({'stop': 110, 'force': 2.6})
    run = result['scenarios'][1]
    assert not result['ok'] and len(run['frames']) == 31
    check = run['checks'][0]
    assert check['actual'] < 1 and check['time_s'] == pytest.approx(.163, abs=.002)
    assert check['position'] == pytest.approx(74-check['actual'])
    assert min(f['pairs'][0]['clearance_mm'] for f in run['frames']) > 1
