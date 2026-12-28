"""Fixed polyline trims in the B-spline's original knot domain."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cadflow as cad


BASIS = dict(u_degree=1, v_degree=1, u_knots=[-4, 6], v_knots=[7, 15], u_mults=[2, 2], v_mults=[2, 2])
PLANE = [[(0, 0, 0), (0, 24, 0)], [(20, 0, 0), (20, 24, 0)]]
OUTER = [(-3, 8), (5, 8), (3, 14), (-3, 14)]
BOX = [(-2, 9), (0, 9), (0, 11), (-2, 11)]
TRIANGLE = [(1, 10), (3, 10), (1, 12)]


class TestBSplineTrims(unittest.TestCase):
    def test_oblique_outer_and_two_holes_in_either_winding(self):
        # X = 2(U + 4), Y = 3(V - 7). The trapezoid has UV area 42.
        for outer, holes in ((OUTER, [BOX, TRIANGLE[::-1]]),
                             (OUTER[::-1] + [OUTER[-1]], [BOX[::-1], TRIANGLE + [TRIANGLE[0]]])):
            with self.subTest(outer=outer):
                face = cad.make_bspline_surface_rface(PLANE, **BASIS, uv_outer=outer, uv_holes=holes)
                self.assertEqual(len(face.get_inner_wires()), 2)
                self.assertAlmostEqual(face.get_area(), (42 - 4 - 2) * 6, delta=1e-6)

    def test_natural_boundary_and_omitted_trim_keys(self):
        for trims, area in (({}, 80), (dict(uv_holes=[]), 80), (dict(uv_holes=[BOX]), 76), (dict(uv_outer=OUTER), 42)):
            with self.subTest(trims=trims):
                with cad.GraphSession() as session:
                    face = cad.make_bspline_surface_rface(PLANE, **BASIS, **trims)
                    cad.capture_result(value=face)
                data = cad.export_model_json(session)
                node, = json.loads(data)["graph"]["nodes"]
                record, = cad.design_record(face)["nodes"]
                for source in (node, record):
                    self.assertEqual({"uv_outer", "uv_holes"} & source["params"].keys(),
                                     {key for key, rings in trims.items() if rings})
                replayed, = cad.replay_model_json(data, strict=True)
                for patch in (face, replayed):
                    self.assertAlmostEqual(patch.get_area(), area * 6, delta=1e-6)

    def test_fixed_trims_preserve_shared_weight_and_xyz_bindings(self):
        with cad.GraphSession() as session:
            x = cad.var("span", 20, unit="mm")
            y = cad.var("depth", 24, unit="mm")
            z = cad.var("rise", 3, unit="mm")
            w = cad.var("bias", 1.5, unit="1")
            poles = [[(0, 0, 0), (0, y, z)], [(x, 0, z), (x, y, 0)]]
            face = cad.make_bspline_surface_rface(
                poles, **BASIS, weights=[[1, w], [w, 1]], uv_outer=OUTER, uv_holes=[BOX, TRIANGLE])
            cad.capture_result(value=face)
        data = cad.export_model_json(session)
        node, = json.loads(data)["graph"]["nodes"]
        self.assertEqual(node["param_exprs"].keys(), {"control_points", "weights"})
        record, = cad.design_record(face)["nodes"]
        self.assertEqual(node["op"], "make_trimmed_bspline_surface_rface")
        self.assertEqual(record["op"], "make_bspline_surface_rface")
        bindings = {
            "control_points.1.0.0": "span", "control_points.1.1.0": "span",
            "control_points.0.1.1": "depth", "control_points.1.1.1": "depth",
            "control_points.0.1.2": "rise", "control_points.1.0.2": "rise",
            "weights.0.1": "bias", "weights.1.0": "bias",
        }
        self.assertEqual(record["direct_parameters"], bindings)
        self.assertEqual(record["parameter_refs"], {path: [name] for path, name in bindings.items()})
        for source in (node, record):
            params = source["params"]
            self.assertEqual(set(map(tuple, params["uv_outer"])), set(OUTER))
            self.assertCountEqual([set(map(tuple, ring)) for ring in params["uv_holes"]], [set(BOX), set(TRIANGLE)])
        replayed, = cad.replay_model_json(data, strict=True)
        self.assertEqual(len(replayed.get_inner_wires()), 2)
        self.assertAlmostEqual(replayed.get_area(), face.get_area(), places=7)

    def test_missing_trim_cannot_replay_as_an_uncut_face(self):
        with cad.GraphSession() as session:
            face = cad.make_bspline_surface_rface(PLANE, **BASIS, uv_holes=[BOX])
            cad.capture_result(value=face)
        payload = json.loads(cad.export_model_json(session))
        node, = payload["graph"]["nodes"]
        self.assertEqual(node["op"], "make_trimmed_bspline_surface_rface")
        del node["params"]["uv_holes"]
        with self.assertRaisesRegex(cad.CadFlowError, "inconsistent UV trim data"):
            cad.replay_model_json(json.dumps(payload), strict=True)

    def test_collapsed_side_adds_no_step_edge_at_apex(self):
        poles = [[(0, 0, 0), (0, 0, 0)], [(20, 0, 0), (20, 24, 0)]]
        # The entire U=-4 side maps to one point, including any subinterval.
        partial = [(-4, 9), (4, 9), (4, 13), (-4, 13)]
        full = [(-4, 7), (6, 7), (6, 15), (-4, 15)]
        for outer, gap in ((partial, 0), (partial, 1e-10), (full, 0)):
            with self.subTest(outer=outer, gap=gap), TemporaryDirectory() as directory:
                poles[0][1] = (0, gap, 0)
                face = cad.make_bspline_surface_rface(poles, **BASIS, uv_outer=outer)
                path = Path(directory) / "apex.step"
                cad.export_step(face, str(path))
                self.assertEqual(path.read_bytes().count(b"EDGE_CURVE("), 3)

    def test_rational_trim_across_c0_crease_and_replay(self):
        # Two perpendicular strips meet at U=0. Each unit of U spans 2 mm.
        profile = [(0, 0), (4, 0), (8, 0), (8, 6), (8, 12)]
        poles = [[(x, y, z) for y in (0, 12)] for x, z in profile]
        with cad.GraphSession() as session:
            face = cad.make_bspline_surface_rface(
                poles, u_degree=2, u_knots=[-4, 0, 6], u_mults=[3, 2, 3],
                v_degree=1, v_knots=[7, 15], v_mults=[2, 2], weights=[[1, 2] for _ in profile],
                uv_outer=[(-2, 9), (3, 9), (3, 11), (-2, 11)])
            cad.capture_result(value=face)
        replayed, = cad.replay_model_json(cad.export_model_json(session), strict=True)
        # Y = 24t/(1+t), t = (V-7)/8. The trim spans Y=4.8 to 8 on both strips.
        for patch in (face, replayed):
            self.assertAlmostEqual(patch.get_area(), (4 + 6) * (8 - 4.8), delta=1e-4)
            self.assertAlmostEqual(abs(patch.get_normal_at(0.25, 0.5).z), 1)
            self.assertAlmostEqual(abs(patch.get_normal_at(0.75, 0.5).x), 1)

    def test_reject_invalid_or_symbolic_trims(self):
        with cad.GraphSession():
            u = cad.var("u", -2)
            for trims in (
                dict(uv_outer=[(-3, 8), (4, 13), (-3, 13), (2, 8)]),
                dict(uv_outer=[(-5, 8), (4, 8), (0, 12)]),
                dict(uv_outer=OUTER, uv_holes=[[(4, 12), (5, 12), (4, 13)]]),
                dict(uv_holes=[BOX, [(-1, 10), (1, 10), (-1, 12)]]),
                dict(uv_holes=[BOX, [(-1.5, 9.5), (-0.5, 9.5), (-1, 10.5)]]),
                dict(uv_outer=[(u, 9), *BOX[1:]]),
                dict(uv_holes=[[(u, 9), *BOX[1:]]]),
            ):
                with self.subTest(trims=trims), self.assertRaises(cad.CadFlowError):
                    cad.make_bspline_surface_rface(PLANE, **BASIS, **trims)


if __name__ == "__main__":
    unittest.main()
