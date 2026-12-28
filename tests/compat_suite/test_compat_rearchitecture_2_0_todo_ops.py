"""TDD coverage for remaining Phase 1 expressionized primitive/profile APIs."""

from __future__ import annotations

import unittest

import cadflow as cad
from cadflow.graph import GraphSession


class TestRemainingPrimitiveProfileExpressionSupport(unittest.TestCase):
    def test_point_accepts_expression_coordinates_and_records_param_exprs(self):
        x = cad.var("px", 1.0)
        y = cad.var("py", 2.0)

        with GraphSession() as session:
            point = cad.make_point_rvertex(x, y, 3.0)

        self.assertIsInstance(point, cad.Vertex)
        leaf = session.graph.leaf_nodes()[0]
        self.assertIn("x", leaf.param_exprs)
        self.assertIn("y", leaf.param_exprs)

    def test_line_accepts_expression_points_and_records_param_exprs(self):
        x = cad.var("lx", 2.0)

        with GraphSession() as session:
            edge = cad.make_line_redge((0.0, 0.0, 0.0), (x, 0.0, 0.0))

        self.assertIsInstance(edge, cad.Edge)
        leaf = session.graph.leaf_nodes()[0]
        self.assertIn("end", leaf.param_exprs)

    def test_rectangle_wire_accepts_expression_dimensions_and_records_param_exprs(self):
        w = cad.var("rw", 3.0)
        h = cad.var("rh", 2.0)

        with GraphSession() as session:
            wire = cad.make_rectangle_rwire(w, h)

        self.assertIsInstance(wire, cad.Wire)
        ops = session.graph.topological_order()
        self.assertTrue(any(node.op == "make_line_redge" for node in ops))
        self.assertTrue(any(node.op == "make_wire_from_edges_rwire" for node in ops))
        line_nodes = [node for node in ops if node.op == "make_line_redge"]
        self.assertTrue(
            any(
                "start" in node.param_exprs or "end" in node.param_exprs
                for node in line_nodes
            )
        )

    def test_rectangle_face_projects_only_active_dimensions(self):
        for normal, width_axis, height_axis in [
            ((1, 0, 0), 1, 2), ((0, 1, 0), 0, 2), ((0, 0, 1), 1, 0)
        ]:
            with self.subTest(normal=normal), GraphSession():
                face = cad.make_rectangle_rface(cad.var("W", 40), cad.var("H", 18), normal=normal)
                solid = cad.extrude_rsolid(face, normal, 9)
                self.assertAlmostEqual(face.get_area(), 40 * 18)
                self.assertAlmostEqual(solid.get_volume(), 40 * 18 * 9)
                record = cad.design_record(solid)
                self.assertEqual(record["version"], 2)
                lines = [n for n in record["nodes"] if n["op"] == "make_line_redge"]
                self.assertEqual(len(lines), 4)
                paths = {f"{end}.{axis}": [name] for end in ("start", "end")
                         for axis, name in ((width_axis, "W"), (height_axis, "H"))}
                for line in lines:
                    self.assertEqual(line["parameter_refs"], paths)
                    self.assertEqual(set(line["parameter_scales"]), set(paths))
                    for path, rule in line["parameter_scales"].items():
                        self.assertEqual(rule["parameter"], paths[path][0])
                        self.assertEqual(abs(rule["constant"]), .5)

    def test_rectangle_preserves_oblique_and_sampled_direction_dependencies(self):
        for normal in ((2, 3, 4), (1e-14, 1, 1)):
            with self.subTest(normal=normal), GraphSession():
                face = cad.make_rectangle_rface(cad.var("W", 13), cad.var("H", 7),
                                               center=(3, -2, 1), normal=normal)
                self.assertAlmostEqual(face.get_area(), 13 * 7)
                for edge in cad.design_record(face)["nodes"][:4]:
                    for end in ("start", "end"):
                        refs = edge["parameter_refs"]
                        self.assertEqual(set(refs[f"{end}.0"]), {"W", "H"})
                        self.assertEqual(set(refs[f"{end}.1"]), {"W", "H"})
                        self.assertEqual(refs[f"{end}.2"], ["H"])
        with GraphSession():
            tilt = cad.var("tilt", 0)
            wire = cad.make_rectangle_rwire(cad.var("W", 13), 7, normal=(tilt, 0, 1))
            for edge in cad.design_record(wire)["nodes"][:4]:
                self.assertEqual(edge["parameter_refs"]["start.0"], ["W"])
                self.assertEqual(edge["parameter_refs"]["end.0"], ["W"])

    def test_polyline_accepts_expression_points_and_records_param_exprs(self):
        y = cad.var("ply", 1.0)

        with GraphSession() as session:
            wire = cad.make_polyline_rwire(
                [(0.0, 0.0, 0.0), (1.0, y, 0.0), (2.0, 0.0, 0.0)],
                closed=False,
            )

        self.assertIsInstance(wire, cad.Wire)
        ops = session.graph.topological_order()
        line_nodes = [node for node in ops if node.op == "make_line_redge"]
        self.assertGreaterEqual(len(line_nodes), 2)
        self.assertTrue(
            any(
                "start" in node.param_exprs or "end" in node.param_exprs
                for node in line_nodes
            )
        )


if __name__ == "__main__":
    unittest.main()
