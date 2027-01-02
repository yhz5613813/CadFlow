"""Design bindings on shapes replayed from saved graphs."""

import json
import math
import unittest

import cadflow as cad


class TestReplayDesignBindings(unittest.TestCase):
    def test_reordered_graph_keeps_shared_ancestors_and_operand_order(self):
        graph = cad.GraphSession().graph
        stock = graph.add_node("make_box_rsolid", dict(width=2, height=3, depth=4))
        joint = graph.add_node("make_translate_rshape", dict(vector=(1, 0, 0)), inputs=[stock])
        left = graph.add_node("make_translate_rshape", dict(vector=(0, 1, 0)), inputs=[joint])
        right = graph.add_node("make_translate_rshape", dict(vector=(0, -1, 0)), inputs=[joint])
        cut = graph.add_node("make_cut_rsolid", inputs=[right, left])
        data = json.loads(cad.export_graph_json(graph))
        data["nodes"].reverse()
        restored = cad.import_graph_json(json.dumps(data))
        for node in (cut, right, left, joint):
            inputs = restored.get_node(node.node_id).inputs
            self.assertEqual(len(inputs), len(node.inputs))
            for actual, original in zip(inputs, node.inputs):
                self.assertIs(actual, restored.get_node(original.node_id))
        data["nodes"][0]["inputs"].append("missing")
        with self.assertRaisesRegex(ValueError, "references missing input"):
            type(graph).from_dict(data, strict=True)

    def test_fixed_projections_survive_nested_placement_and_replay(self):
        with cad.GraphSession() as session:
            pitch = cad.var("pitch", 2, unit="cm")
            gap = cad.var("gap", 3, unit="mm")
            base = cad.make_box_rsolid(4, 6, 8)
            with cad.Workplane(origin=(3, 5, 7), normal=(0, -1, 0)):
                with cad.Workplane(origin=(1, 2, 3)) as plane:
                    moved = cad.translate_shape(base, (pitch * cad.cos(.4) + gap, pitch * cad.sin(.4) - 1, 0))
            result = cad.translate_shape(moved, (0, gap / cad.sqrt(2), 0))
            cad.capture_result(value=result)

        original = cad.design_record(result)
        stock, first, second = original["nodes"]
        self.assertEqual(first["inputs"], [stock["id"]])
        self.assertEqual(second["inputs"], [first["id"]])
        self.assertEqual(first["frame"], plane.frame.to_dict())
        self.assertEqual(first["parameter_combinations"]["vector.0"], dict(
            terms=[dict(parameter="pitch", scale=math.cos(.4)), dict(parameter="gap", scale=1)], offset_mm=0))
        self.assertEqual(first["parameter_affines"]["vector.1"], dict(parameter="pitch", scale=math.sin(.4), offset_mm=-1))
        self.assertEqual(second["parameter_scales"]["vector.1"], dict(parameter="gap", op="multiply", constant=1/math.sqrt(2)))
        opaque = cad.design_record(result, references=[(moved, {"unknown_paths": {"vector": ["pitch"]}})])
        uncertain = opaque["nodes"][1]
        self.assertEqual(uncertain["untraced_parameters"], ["pitch"])
        self.assertNotIn("parameter_combinations", uncertain)
        self.assertNotIn("parameter_affines", uncertain)
        replayed, = cad.replay_model_json(cad.export_model_json(session), strict=True)
        self.assertEqual(cad.design_record(replayed), original)
        for solid in (result, replayed):
            self.assertAlmostEqual(solid.get_volume(), 4 * 6 * 8)
            centers = [face.get_center() for face in solid.get_faces()]
            self.assertEqual(len(centers), 6)
            for axis, shift in zip("xyz", (20 * math.cos(.4) + 3, 3 / math.sqrt(2), 20 * math.sin(.4) - 1)):
                before = sum(getattr(face.get_center(), axis) for face in base.get_faces()) / 6
                self.assertAlmostEqual(sum(getattr(c, axis) for c in centers) / 6, before + shift)

    def test_variable_projection_and_nonlinear_distance_stay_unbound(self):
        with cad.GraphSession() as session:
            pitch = cad.var("pitch", 9)
            angle = cad.var("angle", .4)
            base = cad.make_box_rsolid(4, 6, 8)
            result = cad.translate_shape(base, (pitch * cad.cos(angle), cad.sqrt(pitch), 0))
            cad.capture_result(value=result)
        replayed, = cad.replay_model_json(cad.export_model_json(session), strict=True)
        for solid in (result, replayed):
            move = cad.design_record(solid)["nodes"][-1]
            self.assertEqual(move["parameter_refs"], {"vector.0": ["pitch", "angle"], "vector.1": ["pitch"]})
            for field in ("direct_parameters", "parameter_scales", "parameter_affines", "parameter_combinations"):
                self.assertNotIn(field, move)

    def test_model_replay_restores_shared_pole_and_weight_variables(self):
        with cad.GraphSession() as session:
            rise = cad.var("rise", 3, unit="mm")
            weight = cad.var("weight", 1.5, unit="1")
            face = cad.make_bspline_surface_rface(
                [[(0, 0, 0), (0, 6, rise)], [(8, 0, rise), (8, 6, 0)]],
                weights=[[1, weight], [weight, 1]],
                u_degree=1, v_degree=1, u_knots=[-4, 6], v_knots=[7, 15],
                u_mults=[2, 2], v_mults=[2, 2],
            )
            cad.capture_result(value=face)
        data = cad.export_model_json(session)
        original = cad.design_record(face)
        replayed, = cad.replay_model_json(data, strict=True)
        restored = cad.design_record(replayed)
        self.assertEqual(restored, original)
        self.assertEqual(restored["nodes"][0]["direct_parameters"], {
            "control_points.0.1.2": "rise", "control_points.1.0.2": "rise",
            "weights.0.1": "weight", "weights.1.0": "weight",
        })

        with cad.GraphSession(graph_id=session.graph.graph_id):
            nested, = cad.replay_model_json(data, strict=True)
        self.assertEqual(cad.design_record(nested), original)

    def test_graph_only_replay_does_not_borrow_an_unrelated_session(self):
        with cad.GraphSession() as session:
            width = cad.var("width", 8)
            cad.make_box_rsolid(width, 5, 3)
        graph = cad.import_graph_json(cad.export_graph_json(session.graph))
        # Even a matching graph id and a resolvable expression id do not prove ownership.
        with cad.GraphSession(graph_id=session.graph.graph_id):
            cad.make_box_rsolid(width, 7, 2)
            replayed, = cad.replay_graph(graph, strict=True)
        with self.assertRaisesRegex(ValueError, "Missing expression at width"):
            cad.design_record(replayed)


if __name__ == "__main__":
    unittest.main()
