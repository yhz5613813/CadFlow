"""Headless engineering and Studio regressions; MuJoCo tests use the optional extra."""
import json
import math
from http.client import HTTPConnection
from threading import Thread
from zipfile import ZipFile
from io import BytesIO

import pytest

from cadflow.project import Check, Drive, Motion, Parameter, Project, Scenario
from cadflow.studio import linear_stage, server


@pytest.mark.parametrize('value', [True, None, '31', 0, 49, 30.5, math.nan, math.inf])
def test_bad_parameters_rejected_before_geometry(value):
    with pytest.raises(ValueError):
        linear_stage().run({'length': value})


def test_validation_contract():
    assert Parameter('teeth', 4, 2, 10, 2, '', True).validate(6.0) == 6
    with pytest.raises(ValueError):
        Parameter('invalid', 10, 1, 2)
    with pytest.raises(ValueError):
        linear_stage().run({'unknown': 1})
    with pytest.raises(ValueError):
        Motion('a', ('b',), 1, (0, 0, 0))
    with pytest.raises(ValueError):
        Check('unmeasured', '<', 0).evaluate({})
    with pytest.raises(ValueError):
        Drive(1, 0, 2)


def test_clearance_and_failed_frame_reporting():
    stage = linear_stage(powered=False)
    good = stage.run(preview=True)
    assert good['ok']
    run = good['scenarios'][0]
    assert run['metrics']['min_clearance_mm'] == pytest.approx(2)
    assert set(good['meshes']) == set(good['parts'])
    assert len(good['meshes']['carriage']['triangles']) > 36
    bad = stage.run({'stroke': 92})
    assert bad['revision'] != good['revision'] and not bad['ok']
    run = bad['scenarios'][0]
    check = run['checks'][1]
    assert check['actual'] > 0 and check['obstacle'] == 'stop'
    assert run['frames'][check['frame']]['position'] == check['position']
    assert stage.run()['revision'] == good['revision']


def test_intermediate_collision_not_just_endpoints():
    def build(model, _):
        return {'moving': model.box(1, 2, 3), 'block': model.translate(model.box(1, 2, 3), 5, 0, 0)}
    scan = Scenario('sweep', Motion('moving', ('block',), 10), (Check('max_overlap_mm3', '<=', 0),), 3)
    result = Project('interference', {}, build, lambda _: [scan]).run()
    assert not result['ok']
    check = result['scenarios'][0]['checks'][0]
    assert check['frame'] == 1 and check['actual'] == pytest.approx(6)


def test_drive_units_proxy_rebuild_and_failure():
    pytest.importorskip('mujoco')
    project = linear_stage()
    good = project.run()
    assert good['ok']
    run = good['scenarios'][1]
    assert run['frames'][-1]['time_s'] == pytest.approx(0.3)
    assert run['backend']['boxes']['carriage']['size_mm'][0] == pytest.approx(30)
    assert run['metrics']['final_mm'] == pytest.approx(72, abs=1)
    weak = project.run({'force': 0.1, 'length': 32})
    assert not weak['ok'] and weak['scenarios'][0]['ok']
    run = weak['scenarios'][1]
    assert run['backend']['boxes']['carriage']['size_mm'][0] == pytest.approx(32)
    assert 6 < run['metrics']['final_mm'] < 10
    blocked = project.run({'stroke': 92})['scenarios'][1]
    assert 74 < blocked['metrics']['peak_mm'] < 80


@pytest.mark.parametrize('powered', [False, True])
def test_rotation_about_world_pivot(powered):
    def build(model, _):
        return {'arm': model.translate(model.box(20, 2, 2), 10, -1, 0),
                'end': model.translate(model.box(2, 2, 2), 9, 24, 0)}
    if powered:
        pytest.importorskip('mujoco')
    joint = Motion('arm', ('end',), 90, (0, 0, 2), 'hinge', (10, 0, 0))
    drive = Drive(0.01, 0.1, 0.3, 0.001) if powered else None
    run = Scenario('hinge', joint, (Check('final_deg', '>=', 88),), 11, drive)
    result = Project('hinge', {}, build, lambda _: [run]).run()
    metrics = result['scenarios'][0]['metrics']
    assert result['ok'] and metrics['min_clearance_mm'] == pytest.approx(4, abs=0.1)


def test_local_api_and_versioned_step_delivery():
    with server(linear_stage(powered=False), 0) as httpd:
        worker = Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        def request(path, body=None, **headers):
            conn = HTTPConnection('127.0.0.1', httpd.server_port, timeout=30)
            try:
                conn.request('GET' if body is None else 'POST', path,
                             None if body is None else json.dumps(body),
                             {'Content-Type': 'application/json', **headers})
                response = conn.getresponse()
                return response.status, response.read()
            finally:
                conn.close()
        try:
            assert json.loads(request('/schema')[1])['parameters']['stroke']['default'] == 72
            assert request('/run', {}, Origin='https://example.org')[0] == 403
            assert request('/run', {'force': 4})[0] == 422
            status, data = request('/run', {})
            result = json.loads(data)
            assert status == 200 and result['ok']
            headers = {'If-Match': result['revision']}
            assert request('/export', {'stroke': 92}, **headers)[0] == 409
            status, data = request('/export', {}, **headers)
            assert status == 200
            with ZipFile(BytesIO(data)) as z:
                report = json.loads(z.read('report.json'))
                assert report['revision'] == result['revision'] and 'meshes' not in report
                for part in result['parts']:
                    assert z.read(part + '.step').startswith(b'ISO-10303-21;')
        finally:
            httpd.shutdown()
            worker.join()
