from __future__ import annotations

import json
import math
import unittest

import cadflow as cad


LINEAR = dict(u_degree=1, v_degree=1, u_knots=[0, 1], v_knots=[0, 1], u_mults=[2, 2], v_mults=[2, 2])
RECTANGLE = [[(0, 0, 0), (0, 6, 0)], [(8, 0, 0), (8, 6, 0)]]


class TestBSplineSurface(unittest.TestCase):
    def test_rational_quarter_cylinder(self):
        self.assertIs(cad.surface.make_bspline_surface_rface, cad.make_bspline_surface_rface)
        radius, height = 9, 7
        poles = [[(x, y, z) for z in (0, height)] for x, y in ((radius, 0), (radius, radius), (0, radius))]
        weights = [[1, 1], [math.sqrt(0.5)] * 2, [1, 1]]
        with cad.GraphSession() as session:
            face = cad.make_bspline_surface_rface(
                poles, u_degree=2, v_degree=1, u_knots=[-3, 5], v_knots=[4, 7],
                u_mults=[3, 3], v_mults=[2, 2], weights=weights, tag_prefix="skin",
            )
            cad.capture_result(value=face)
        data = cad.export_model_json(session)
        self.assertEqual(json.loads(data)["graph"]["nodes"][0]["params"]["weights"], weights)
        replayed, = cad.replay_model_json(data, strict=True)
        for patch in (face, replayed):
            self.assertIsInstance(patch, cad.Face)
            self.assertIn("skin.face", cad.list_tags(patch))
            self.assertEqual(len(patch.get_edges()), 4)
            self.assertAlmostEqual(patch.get_area(), math.pi * radius * height / 2, delta=1e-4)
            # At t=1/4 the exact radial normal is the rational Bernstein sum.
            w = math.sqrt(0.5)
            normal = patch.get_normal_at(0.25, 0.5)
            self.assertAlmostEqual(normal.x, (9 + 6*w) / (10 + 6*w))
            self.assertAlmostEqual(normal.y, (1 + 6*w) / (10 + 6*w))

    def test_multispan_local_poles_and_transformed_replay(self):
        basis = dict(
            u_degree=3, v_degree=2, u_knots=[-2, -1, 3, 5], v_knots=[4, 6, 11],
            u_mults=[4, 2, 1, 4], v_mults=[3, 1, 3],
        )
        with cad.GraphSession() as session:
            pitch = cad.var("pitch", 3)
            poles = [[(i * pitch, j * 4, 0) for j in range(4)] for i in range(7)]
            with cad.Workplane(origin=(10, 20, 30), normal=(0, 1, 0), x_dir=(1, 0, 0)):
                face = cad.make_bspline_surface_rface(poles, **basis)
            mirrored = cad.mirror_shape(face, plane_origin=(0, 0, 0), plane_normal=(1, 0, 0))
            moved = cad.translate_shape(mirrored, (5, -1, 2))
            cad.capture_result(value=moved)

        data = cad.export_model_json(session)
        node = json.loads(data)["graph"]["nodes"][0]
        self.assertEqual(node["op"], "make_bspline_surface_rface")
        self.assertEqual(node["params"]["control_points"][6][3], [18, 12, 0])
        self.assertEqual(node["param_exprs"].keys(), {"control_points"})
        self.assertEqual(node["param_exprs"]["control_points"][6][3][0]["expr_id"], poles[6][3][0].expr_id)
        self.assertIsNone(node["params"]["weights"])
        for key, value in basis.items():
            self.assertEqual(node["params"][key], value)
        self.assertIs(type(node["params"]["u_degree"]), int)
        self.assertIs(type(node["params"]["v_mults"][1]), int)
        replayed, = cad.replay_model_json(data, strict=True)
        self.assertAlmostEqual(replayed.get_area(), moved.get_area(), places=7)
        for patch in (moved, replayed):
            corners = {
                tuple(round(x, 7) for x in vertex.get_coordinates())
                for edge in patch.get_edges() for vertex in edge.get_vertices()
            }
            self.assertEqual(corners, {(x, 19, z) for x in (-23, -5) for z in (20, 32)})

    def test_full_interior_multiplicity_keeps_the_crease(self):
        # Two quadratic spans meet at U=1. The join is one eighth along the parameter domain.
        poles = [[(x, y, z) for y in (0, 5)] for x, z in ((0, 0), (2, 0), (4, 0), (4, 3), (4, 6))]
        face = cad.make_bspline_surface_rface(
            poles, u_degree=2, v_degree=1, u_knots=[0, 1, 8], v_knots=[0, 1],
            u_mults=[3, 2, 3], v_mults=[2, 2],
        )
        self.assertAlmostEqual(face.get_normal_at(0.05, 0.5).z, 1)
        self.assertAlmostEqual(face.get_normal_at(0.20, 0.5).x, -1)

    def test_reject_invalid_poles_and_basis(self):
        for grid in (RECTANGLE[:1], [RECTANGLE[0], RECTANGLE[1][:1]], [[(0, 0)] * 2] * 2,
                     [[(0, 0, math.nan)] * 2] * 2, [[(0, 0, 0)] * 2] * 2):
            with self.subTest(grid=grid), self.assertRaises(cad.CadFlowError):
                cad.make_bspline_surface_rface(grid, **LINEAR)
        for changes in (
            dict(u_degree=0), dict(v_degree=2), dict(u_degree=True), dict(v_degree=1.5),
            dict(u_knots=[1, 1]), dict(v_knots=[3, 2]), dict(v_knots=[0, math.inf]),
            dict(u_knots=[-1e308, 1e308]),
            dict(u_mults=[2]), dict(v_mults=[2, 1]), dict(u_mults=[2, 2.5]),
            dict(u_knots=[0, 1, 2], u_mults=[1, 1, 2]),
            dict(weights=[[1, 1]]), dict(weights=[[1], [1, 1]]),
            *(dict(weights=[[1, w], [1, 1]]) for w in (0, -1, math.nan, math.inf, True, "2")),
        ):
            with self.subTest(changes=changes), self.assertRaises(cad.CadFlowError):
                cad.make_bspline_surface_rface(RECTANGLE, **(LINEAR | changes))
        with self.assertRaises(cad.CadFlowError):
            cad.make_bspline_surface_rface(
                RECTANGLE * 2, **(LINEAR | dict(u_knots=[0, 1, 2], u_mults=[2, 2, 2])),
            )

    def test_replay_shared_rational_weights(self):
        with cad.GraphSession() as session:
            w = cad.var("curvature", 1.4)
            points = [[(0, 0, 0), (0, 6, 0)], [(8, 0, 0), (8, 6, 4)]]
            face = cad.make_bspline_surface_rface(points, weights=[[1, w], [w / 2, 1]], **LINEAR)
            cad.capture_result(value=face)
        data = cad.export_model_json(session)
        node, = json.loads(data)["graph"]["nodes"]
        self.assertEqual(node["params"]["weights"], [[1, 1.4], [0.7, 1]])
        self.assertEqual(node["param_exprs"]["weights"][0][1]["expr_id"], w.expr_id)
        replayed, = cad.replay_model_json(data, strict=True)
        self.assertAlmostEqual(replayed.get_area(), face.get_area(), places=7)

    def test_reject_symbolic_structural_parameters_and_damaged_replay(self):
        with cad.GraphSession() as session:
            value = cad.var("value", 1)
            length = cad.var("length", 1, unit="mm")
            for changes in (dict(weights=[[1, length], [1, 1]]), dict(weights=[[1, value-1], [1, 1]]), dict(v_knots=[0, value])):
                with self.assertRaises(cad.CadFlowError):
                    cad.make_bspline_surface_rface(RECTANGLE, **(LINEAR | changes))
            face = cad.make_bspline_surface_rface(RECTANGLE, **LINEAR)
            cad.capture_result(value=face)
        data = json.loads(cad.export_model_json(session))
        node, = data["graph"]["nodes"]
        node["param_exprs"] = {"weights": [[{"expr_id": value.expr_id}, None], [None, None]]}
        with self.assertRaises(cad.CadFlowError):
            cad.replay_model_json(json.dumps(data), strict=True)
        del node["param_exprs"]
        del node["params"]["v_knots"]
        with self.assertRaisesRegex(cad.CadFlowError, "v_knots"):
            cad.replay_model_json(json.dumps(data), strict=True)


if __name__ == "__main__":
    unittest.main()
