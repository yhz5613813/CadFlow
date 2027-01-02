import math

import pytest

import cadflow as cad


@pytest.fixture
def model():
    with cad.Model() as model:
        yield model


@pytest.mark.parametrize("run,rise,width,wall", [(40, 30, 10, 1), (55, 42, 14, 2)])
def test_mitres_meet_both_supports_and_keep_cavity(model, run, rise, width, wall):
    m = model
    end = (run, 0, rise)
    tube = cad.stdlib.rectangular_tube(m, (0, 0, 0), end, width, 8, wall, x_dir=(0, 1, 0),
                                      start_normal=(0, 0, -1), end_normal=(1, 0, 0))
    length = math.hypot(run, rise)
    area = width * 8 - (width - 2 * wall) * (8 - 2 * wall)
    assert tube.validate().ok and tube.topology["solids"] == 1
    assert tube.volume == pytest.approx(area * length)
    mid = (run / 2, 0, rise / 2)
    section = cad.inspection.section(m, tube, mid, end)
    assert section.area == pytest.approx(area)
    assert len(m.subshapes(section, 5)) == 2
    assert tube.distance_to(m.translate(m.sphere(1), *mid)) == pytest.approx(4 - wall - 1)
    foot = m.translate(m.box(40, 40, 5), -20, -20, -5)
    stop = m.translate(m.box(5, 40, 40), run, -20, rise - 20)
    for support, point, normal, projected in (
        (foot, (0, 0, 0), (0, 0, 1), rise), (stop, end, (1, 0, 0), run)
    ):
        rim = cad.inspection.section(m, tube, point, normal)
        assert m.intersect(rim, support).area == pytest.approx(area * length / projected)
        assert m.intersect(tube, support).volume == pytest.approx(0)
    assert m.distance(tube, m.translate(stop, 2, 0, 0)) == pytest.approx(2)


def test_square_ends_and_impossible_sections(model):
    m = model
    tube = cad.stdlib.rectangular_tube(m, (1, 2, 3), (1, 2, 23), 10, 6, 1)
    assert tube.bbox == pytest.approx((-4, -1, 3, 6, 5, 23), abs=1e-6)
    solid = m.translate(m.box(10, 6, 20), -4, -1, 3)
    assert cad.inspection.section(m, solid, (1, 2, 13), (0, 0, 1)).area == pytest.approx(60)
    assert cad.inspection.section(m, tube, (1, 2, 13), (0, 0, 1)).area == pytest.approx(28)
    for kwargs in (dict(wall=3), dict(wall=1, end_normal=(1, 0, 0)), dict(wall=1, start_normal=(1, 0, 1))):
        with pytest.raises(ValueError):
            cad.stdlib.rectangular_tube(m, (0, 0, 0), (0, 0, 4), 10, 6, **kwargs)


@pytest.mark.parametrize("angle,thickness", [(0, 4), (37, 7), (180, 6)])
def test_bolt_drills_plate_and_both_tube_walls(model, angle, thickness):
    m = model
    plate = m.translate(m.box(24, 24, thickness), -12, -12, 0)
    tube = cad.stdlib.rectangular_tube(m, (-20, 0, thickness + 6), (20, 0, thickness + 6), 20, 12, 2)
    seat = (thickness, 8, -12)
    axis = (math.sin(math.radians(angle)), 0, math.cos(math.radians(angle)))
    parts = {name: m.translate(m.rotate(part, angle, (0, 1, 0)), *seat)
             for name, part in (("plate", plate), ("tube", tube))}
    drilled, bolt = cad.fastener.through_bolt(m, parts, seat, axis, 6, thickness + 12,
                                              hole_diameter=7, head_style="hex")
    for name, depth in (("plate", thickness), ("tube", 4)):
        assert parts[name].volume - drilled[name].volume == pytest.approx(math.pi * 3.5**2 * depth)
        assert drilled[name].topology["solids"] == 1
    assert m.distance(bolt, drilled["plate"]) == pytest.approx(0)
    assert m.distance(bolt, drilled["tube"]) == pytest.approx(0.5)
    assert not m.interference_pairs([*drilled.values(), bolt])
    group = m.group({**drilled, "bolt": bolt})
    assert group.validate().ok and group.topology["solids"] == 3
    assert group.components["bolt"] is bolt


@pytest.mark.parametrize("dx,z,length,reason", [
    (30, 4, 12, "rear: hole misses"), (10, 4, 12, "rear: incomplete"),
    (0, 4, 7, "rear: shank"), (0, 5, 12, "bearing area"),
])
def test_bad_joint_is_not_silently_repositioned(model, dx, z, length, reason):
    m = model
    front = m.translate(m.box(20, 20, 4), -10, -10, z - 4)
    rear = m.translate(front, dx, 0, 4)
    with pytest.raises(ValueError, match=reason):
        cad.fastener.through_bolt(m, {"front": front, "rear": rear}, (0, 0, 0), (0, 0, 1),
                                  6, length, hole_diameter=7, head_style="cylindrical")
    assert front.volume == pytest.approx(1600)


def test_full_bore_that_splits_a_target_is_rejected(model):
    neck = model.translate(model.box(7, 20, 4), -3.5, -10, 0)
    with pytest.raises(ValueError, match="neck: drilling split"):
        cad.fastener.through_bolt(model, {"neck": neck}, (0, 0, 0), (0, 0, 1),
                                  6, 12, hole_diameter=7, head_style="hex")
