from __future__ import annotations

import math

import pytest

import cadflow


def _fixed_rectangle(model: cadflow.Model):
    sketch = model.sketch("plate")
    sketch = (
        sketch.add_point("p0", 0, 0)
        .add_point("p1", 4, 0)
        .add_point("p2", 4, 2)
        .add_point("p3", 0, 2)
    )
    sketch = (
        sketch.add_line("bottom", "p0", "p1")
        .add_line("right", "p1", "p2")
        .add_line("top", "p2", "p3")
        .add_line("left", "p3", "p0")
    )
    for point in ("p0", "p1", "p2", "p3"):
        sketch = sketch.constrain_fix(point)
    return sketch


def test_workplane_is_explicit_nested_and_does_not_leak() -> None:
    with cadflow.Model() as model:
        outer = model.workplane(origin=(10, 20, 30), normal=(0, 1, 0))
        with outer:
            assert cadflow.current_frame().origin == pytest.approx((10, 20, 30))
            with model.workplane(origin=(2, 3, 4), normal=(1, 0, 0)) as inner:
                assert inner.point((0, 0, 0)) == pytest.approx((12, 24, 27))
                sketch = inner.sketch("nested")
            assert sketch.frame.origin == pytest.approx((12, 24, 27))
        assert cadflow.current_frame().origin == pytest.approx((0, 0, 0))


def test_modern_sketch_uses_existing_solver_and_lowers_native_face() -> None:
    with cadflow.Model() as model:
        sketch = _fixed_rectangle(model)
        result = sketch.inspect(require_fully_constrained=True)
        assert result.status == "solved"
        assert result.dof == 0
        assert result.backend == "py-slvs"
        face = sketch.to_native_face(model, require_fully_constrained=True)
        assert face.kind == "face"
        assert face.area == pytest.approx(8.0)
        assert face.bbox == pytest.approx((0, 0, 0, 4, 2, 0), abs=1e-6)


def test_shape_and_operation_feedback_are_machine_readable() -> None:
    with cadflow.Model() as model:
        base = model.box(2, 3, 4)
        description = base.describe()
        assert description["topology"]["solids"] == 1
        assert base.validate().status == "valid"

        result = model.apply("translate", base, 1, 2, 3)
        assert result.report.ok
        assert result.shape.bbox == pytest.approx((1, 2, 3, 3, 5, 7))

        blocked = model.preflight("shell", base, thickness=-1)
        assert blocked.status == "blocked"
        assert blocked.diagnostics[0].code == "parameter.invalid"


def test_offset_arc_section_revolves_to_exact_hollow_dome(tmp_path) -> None:
    from cadflow.inspect import brep

    with cadflow.Model() as model:
        with model.workplane(origin=(5, -3, 7), normal=(0, -1, 0)) as plane:
            sketch = plane.sketch("section")
            for name, x, y in (("o", 0, 0), ("a", 12, 0), ("b", 0, 12),
                               ("c", 0, 10), ("d", 10, 0)):
                sketch = sketch.add_point(name, x, y).constrain_fix(name)
            sketch = (sketch.add_arc("outer", "a", "b", "o")
                      .add_line("axis", "b", "c").add_arc("inner", "d", "c", "o")
                      .add_line("lip", "d", "a"))
            face = sketch.to_native_face(model, profile="outer", require_fully_constrained=True)
        assert face.area == pytest.approx(11 * math.pi)
        lid = model.revolve(face, origin=(5, -3, 7))
        assert lid.validate().ok and lid.topology["solids"] == 1
        assert lid.volume == pytest.approx(2 * math.pi / 3 * (12**3 - 10**3))
        assert lid.bbox == pytest.approx((-7, -15, 7, 17, 9, 19), abs=1e-5)
        lid.export_step(str(tmp_path / "lid.step"))
    report = brep.inspect_step_rsummary(tmp_path / "lid.step")
    assert report["valid"] and report["body_count"] == 1
    assert report["surface_type_statistics"] == {"SPHERE": 2, "PLANE": 1}


def test_native_sketch_mixed_arc_and_bspline_preserves_curve_area() -> None:
    with cadflow.Model() as model:
        sketch = (model.sketch("mixed").add_point("right", 2, 0)
                  .add_point("left", -2, 0).add_point("o", 0, 0)
                  .add_arc("cap", "right", "left", "o")
                  .add_bspline("base", "left", "right",
                               ["left", (-1, -1.5), (1, -1.5), "right"]))
        face = sketch.to_native_face(model)
        solid = model.extrude(face, 0, 0, 2)
        assert solid.validate().ok and solid.topology["solids"] == 1
        assert face.area == pytest.approx(2 * math.pi + 3.15, rel=1e-5)
        assert solid.volume == pytest.approx(2 * face.area, rel=1e-5)


def test_closed_wire_rejects_open_disconnected_and_foreign_curves() -> None:
    with cadflow.Model() as model, cadflow.Model() as other:
        arc = model.arc((1, 0, 0), (0, 1, 0), (-1, 0, 0))
        with pytest.raises(cadflow.NativeError, match="closed wire"):
            model.closed_wire([arc])
        with pytest.raises(cadflow.NativeError, match="disconnected"):
            model.closed_wire([arc, model.polyline([(5, 0, 0), (6, 0, 0)])])
        with pytest.raises(ValueError, match="belong to this Model"):
            model.closed_wire([arc, other.polyline([(-1, 0, 0), (1, 0, 0)])])
        with pytest.raises(TypeError, match="to_native_face"):
            model.revolve(_fixed_rectangle(model).to_face())


def test_capabilities_advertise_feedback_and_python_sketch_boundary() -> None:
    with cadflow.Model() as model:
        capabilities = model.capabilities()
        assert "sketch" in capabilities["frontend"]
        assert "feedback" in capabilities["frontend"]
        assert capabilities["selection"] == {"indices": True, "semantic": False}
