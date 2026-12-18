"""Regression tests for unstable point-grid B-spline fits (OCCT 7.9.3)."""

import math

import numpy as np
import pytest

import cadflow as cad


with cad.NativeSession() as session:
    requires_occt = pytest.mark.skipif("analytic" in session.version, reason="requires OCCT")


def wave_grid():
    # Original 25 x 17 failure: 55 mm of input relief produced a 309 m wave.
    points = []
    for i in range(25):
        u = i / 24.0
        row = []
        for j in range(17):
            v = j / 16.0
            phase = 2 * math.pi * (
                1.72 * u - 0.085 + 0.085 * math.sin(math.pi * v) + 0.075 * (v - 0.5)
            )
            z = (21 + 4.5 * math.cos(math.pi * u) + 2 * math.sin(math.pi * v)) * math.sin(phase)
            z += 6.5 * math.sin(2 * math.pi * (0.82 * v + 0.19 * u - 0.12))
            z += 3 * math.cos(2 * math.pi * (0.7 * u - 0.55 * v))
            row.append((210 * (u - 0.5), 140 * (v - 0.5), z))
        points.append(row)
    points = np.asarray(points)
    z = points[:, :, 2]
    z[:] = (z - (z.min() + z.max()) / 2) * (55 / np.ptp(z))
    return points


def sampled(face, rows, columns):
    values = face.curvature_samples(rows, columns)
    return np.asarray([s["point"] for s in values]).reshape(rows, columns, 3)


@requires_occt
@pytest.mark.parametrize("maximum,tol", [(8, 0.001), (3, 0.001), (8, 0.05),
                                         (5, 0.05), (8, 0.25), (3, 0.25)])
def test_wave_fit_meets_tolerance_and_stays_local(maximum, tol):
    grid = wave_grid()
    with cad.Model() as model:
        face = model.fit_surface(grid, tolerance=tol, degree_min=3, degree_max=maximum)
        assert face.topology["faces"] == 1
        assert np.linalg.norm(sampled(face, 25, 17) - grid, axis=2).max() <= tol
        span = np.ptp(sampled(face, 97, 65), axis=(0, 1))
        np.testing.assert_allclose(span[:2], [210, 140], atol=2 * tol)
        assert 55 - 2 * tol < span[2] < 56
        assert 36500 < face.area < 37000
        assert face.bbox[5] - face.bbox[2] < 56
        definition = face.surface_quality()["faces"][0]["definition"]
        assert all(3 <= definition[k] <= maximum for k in ("u_degree", "v_degree"))


@requires_occt
def test_original_wave_step_roundtrip_and_graph(tmp_path):
    grid = wave_grid()
    step = str(tmp_path / "wave.step")
    with cad.Model() as model:
        fitted = model.fit_surface(grid)
        assert fitted.validate().ok
        assert 36500 < fitted.area < 37000
        assert fitted.surface_metrics()["bbox"] == pytest.approx(fitted.bbox, abs=1e-6)
        fitted.export_step(step)
        face, = model.faces(model.import_step(step))
        assert np.linalg.norm(sampled(face, 25, 17) - grid, axis=2).max() <= 0.001
        assert face.bbox == pytest.approx(fitted.bbox, abs=1e-5)
        assert face.mesh(0.2)["triangles"]
        assert face.bbox == pytest.approx(fitted.bbox, abs=1e-5)
        graph = cad.Graph()
        ref = graph.add("fit_surface", grid)
        graph.add("area", ref)
        assert float(graph.execute()[1]) == pytest.approx(fitted.area, rel=1e-5)


@requires_occt
@pytest.mark.parametrize("scale,offset", [(0.001, 0), (1.0, 1e8), (1000, 0)])
def test_fit_is_stable_after_transpose_translation_and_scaling(scale, offset):
    grid = wave_grid().transpose(1, 0, 2) * scale + offset
    tol = 0.001 * scale
    with cad.Model() as model:
        face = model.fit_surface(grid, tolerance=tol)
        assert np.linalg.norm(sampled(face, 17, 25) - grid, axis=2).max() <= tol
        assert 36500 < face.area / scale**2 < 37000


@requires_occt
def test_nonuniform_spacing_and_two_point_direction():
    grid = [[(x, y, 0.1 * x * y) for y in (0, 3)] for x in (0, 0.01, 0.25, 1, 5, 200)]
    with cad.Model() as model:
        face = model.fit_surface(grid, degree_min=4, degree_max=5, tolerance=1e-8)
        xyz = sampled(face, 51, 11)
        assert np.all(np.diff(xyz[:, :, 0], axis=0) > 0)
        np.testing.assert_allclose(xyz[:, :, 2], 0.1 * xyz[:, :, 0] * xyz[:, :, 1], atol=1e-8)
        definition = face.surface_quality()["faces"][0]["definition"]
        assert all(4 <= definition[k] <= 5 for k in ("u_degree", "v_degree"))


@requires_occt
def test_frequent_real_waves_are_preserved_without_spurious_peaks():
    grid = np.array([[(i, j, 0.4 * math.sin(2.6 * i)) for j in range(11)] for i in range(11)])
    with cad.Model() as model:
        face = model.fit_surface(grid, tolerance=1e-6)
        assert np.linalg.norm(sampled(face, 11, 11) - grid, axis=2).max() <= 1e-6
        assert np.abs(sampled(face, 201, 5)[:, :, 2]).max() < 0.65


@requires_occt
def test_unattainable_tolerance_and_degenerate_data_fail_closed():
    with cad.Model() as model:
        with pytest.raises(cad.NativeError, match="unstable surface fit"):
            model.fit_surface(wave_grid(), tolerance=1e-25)
        with pytest.raises(cad.NativeError, match="degenerate"):
            model.fit_surface([[(i + j, 0, 0) for j in range(4)] for i in range(4)])
        with pytest.raises(cad.NativeError, match="degenerate"):
            model.fit_surface([[(0, 0, 0), (0, 1, 0)]] * 3)
        with pytest.raises(cad.NativeError, match="degree"):
            model.fit_surface(wave_grid(), degree_max=100)
        assert model.fit_surface(wave_grid()).validate().ok


@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan])
def test_nonfinite_inputs_are_rejected(value):
    grid = wave_grid()
    with cad.Model() as model:
        with pytest.raises(cad.NativeError, match="finite"):
            model.fit_surface(grid, tolerance=value)
        grid[10, 4, 1] = value
        with pytest.raises(cad.NativeError, match="finite"):
            model.fit_surface(grid)


@requires_occt
@pytest.mark.parametrize("tol", [0.001, 0.05])
def test_compatibility_fit_matches_native(tol):
    grid = wave_grid().tolist()
    legacy = cad.fit_point_grid_rface(grid, tolerance=tol)
    with cad.Model() as model:
        face = model.fit_surface(grid, tolerance=tol)
        assert legacy.get_area() == pytest.approx(face.area, rel=1e-7)
        assert 36500 < legacy.get_area() < 37000
