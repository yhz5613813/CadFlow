"""Source geometry for explicitly selected Model fillets and chamfers."""

import json
import math
import unittest
from unittest.mock import Mock, call

import cadflow as cad


class EdgeDesignRecordTests(unittest.TestCase):
    def test_fillet_uses_evaluated_input_before_outer_placement(self):
        with cad.Model() as model:
            body = model.translate(model.rotate(model.box(13, 17, 23), 90), 8, -17, 5)
            edges = model.edges(body)
            indices = [i for i, edge in enumerate(edges) if math.isclose(edge.length, 23)][::-1]
            self.assertEqual(len(indices), 4)
            centers = [edges[i].center_of_mass for i in indices]
            rounded = model.fillet(body, 1.25, edges=iter(indices))
            placed = model.translate(model.scale(rounded, 2), 90, 20, -4)

        record = json.loads(json.dumps(placed.design_record(), allow_nan=False))
        self.assertEqual((record["version"], record["engine"]), (2, "Model"))
        params = next(n["params"] for n in record["nodes"] if n["op"] == "fillet")
        selected = params.pop("selected_edges")
        self.assertEqual(params, dict(radius=1.25, edges=indices, edge_indices=None))
        self.assertEqual([item["index"] for item in selected], indices)
        for item, center in zip(selected, centers):
            self.assertEqual(set(item), {"index", "length", "center", "endpoints"})
            self.assertAlmostEqual(item["length"], 23)
            self.assertLess(math.dist(item["center"], center), 1e-7)
            self.assertAlmostEqual(item["center"][2], 16.5)
            low, high = sorted(item["endpoints"], key=lambda point: point[2])
            self.assertLess(math.dist(low, (*center[:2], 5)), 1e-7)
            self.assertLess(math.dist(high, (*center[:2], 28)), 1e-7)

    def test_chamfer_closed_rim_and_reused_result(self):
        with cad.Model() as model:
            body = model.translate(model.cylinder(6, 15), 3, -8, 2)
            rim = next(i for i, edge in enumerate(model.edges(body))
                       if math.dist(edge.center_of_mass, (3, -8, 17)) < 1e-7)
            beveled = model.chamfer(body, 0.75, edge_indices=iter([rim]))
            pair = model.union(beveled, model.translate(beveled, 30, 0, 0))

        nodes = pair.design_record()["nodes"]
        chamfer, = [node for node in nodes if node["op"] == "chamfer"]
        self.assertEqual(nodes[-1]["inputs"][0], chamfer["id"])
        self.assertEqual(nodes[-2]["inputs"], [chamfer["id"]])
        params = chamfer["params"]
        item, = params.pop("selected_edges")
        self.assertEqual(params, dict(distance=0.75, edges=None, edge_indices=[rim]))
        self.assertEqual(item["index"], rim)
        self.assertAlmostEqual(item["length"], 12 * math.pi)
        self.assertLess(math.dist(item["center"], (3, -8, 17)), 1e-7)
        start, end = item["endpoints"]
        self.assertEqual(start, end)
        self.assertAlmostEqual(start[2], 17)
        self.assertAlmostEqual(math.dist(start, item["center"]), 6)

    def test_all_edges_and_unrecorded_inputs_do_not_query_geometry(self):
        session = Mock(spec=cad.NativeSession)
        model = cad.Model(session)
        body = model.box(12, 16, 20)
        for operation, dimension in ((model.fillet, "radius"), (model.chamfer, "distance")):
            for kwargs in ({}, {"edges": []}, {"edge_indices": ()}):
                node = operation(body, 1, **kwargs).design_record()["nodes"][-1]
                self.assertEqual(node["params"], {dimension: 1, "edges": None, "edge_indices": None})
        model.fillet(model.import_step("unrecorded.step"), 1, edges=[0])
        session.subshapes.assert_not_called()

    def test_only_selected_edges_are_measured_and_snapshots_are_independent(self):
        session = Mock(spec=cad.NativeSession)
        session.box.return_value = "body"
        session.subshapes.side_effect = [("unused", "arc"), ("a", "b")]
        session.center_of_mass.side_effect = {"a": (-1, 0, 0), "b": (1, 0, 0), "arc": (0, 2 / math.pi, 0)}.__getitem__
        session.length.return_value = math.pi
        model = cad.Model(session)
        indices = [1]
        result = model.fillet(model.box(12, 16, 20), 1, indices)
        indices.clear()
        first = result.design_record()["nodes"][-1]["params"]
        first["selected_edges"][0]["center"].clear()
        again = result.design_record()["nodes"][-1]["params"]
        self.assertEqual(again["edge_indices"], [1])
        self.assertEqual(again["selected_edges"][0]["center"], [0, 2 / math.pi, 0])
        self.assertEqual(session.subshapes.call_args_list, [call("body", 6), call("arc", 7)])
        session.length.assert_called_once_with("arc")

    def test_unresolved_selection_keeps_modeling_result_without_all_edge_fallback(self):
        session = Mock(spec=cad.NativeSession)
        model = cad.Model(session)
        body = model.box(12, 16, 20)
        session.subshapes.side_effect = [("edge",), (), cad.NativeError("unsupported query")]
        session.volume.return_value = 3500
        for _ in range(2):
            result = model.chamfer(body, 1, edges=[0])
            self.assertEqual(result.volume, 3500)
            with self.assertRaisesRegex(ValueError, "Missing design history"):
                result.design_record()


if __name__ == "__main__":
    unittest.main()
