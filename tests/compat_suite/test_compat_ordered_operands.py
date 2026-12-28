"""Ordered CAD operands are independent of graph dependency edges."""
import json
import unittest

import cadflow as cad
from cadflow.serializer import export_graph_json, import_graph_json, replay_graph


class TestOrderedOperands(unittest.TestCase):
    def test_repeated_cut_preserves_order_but_not_duplicate_edges(self):
        for policy in ("full", "graph"):
            with self.subTest(policy=policy), cad.GraphSession() as session:
                stock = cad.make_box_rsolid(80, 60, 16)
                first = cad.make_cylinder_rsolid(5, 30, (-12, 0, -5))
                second = cad.translate_shape(first, (24, 0, 0))
                result = cad.cut_rsolid(stock, [first, [second, first]], tracking_policy=policy)
                cad.capture_result(value=result)

            ordered = [n.node_id for n in session.graph.nodes]
            stock_id, first_id, second_id, cut_id = ordered
            operands = [stock_id, first_id, second_id, first_id]
            payload = json.loads(cad.export_model_json(session))
            graph = payload["graph"]
            cut = next(n for n in graph["nodes"] if n["node_id"] == cut_id)
            self.assertEqual(cut["inputs"], operands)
            self.assertEqual([src for src, dst in graph["edges"] if dst == cut_id], operands[:3])
            design = cad.design_record(result)
            ids = [n["id"] for n in design["nodes"]]
            self.assertEqual(design["nodes"][-1]["inputs"], [*ids[:3], ids[1]])
            graph["nodes"].reverse()
            rebuilt, = cad.replay_model_json(json.dumps(payload))
            self.assertEqual(cad.design_record(rebuilt), design)
            self.assertAlmostEqual(rebuilt.get_volume(), result.get_volume(), places=6)

            # Replaying the final tool a second time must now hit the strict
            # no-intersection check, even though the final volume was unchanged.
            cut["params"]["skip_non_intersecting"] = False
            with self.assertRaisesRegex(ValueError, "cut_rsolid"):
                cad.replay_model_json(json.dumps(payload))
            cut["params"]["skip_non_intersecting"] = True
            cut["inputs"].pop()
            for strict in (True, False):
                with self.assertRaisesRegex(ValueError, "do not match tool_count"):
                    cad.replay_model_json(json.dumps(payload), strict=strict)

    def test_closed_loft_uses_first_section_again(self):
        with cad.GraphSession() as session:
            first = cad.make_circle_rwire((15, 0, 0), 2, normal=(0, 1, 0))
            sections = [first] + [cad.rotate_shape(first, a) for a in (90, 180, 270)] + [first]
            solid = cad.loft_rsolid(sections, ruled=True)
        data = json.loads(export_graph_json(session.graph))
        loft = next(n for n in data["nodes"] if n["op"] == "make_loft_rsolid")
        self.assertEqual(len(loft["inputs"]), 5)
        self.assertEqual(loft["inputs"][0], loft["inputs"][-1])
        self.assertEqual(sum(dst == loft["node_id"] for _, dst in data["edges"]), 4)
        rebuilt, = replay_graph(import_graph_json(json.dumps(data)))
        self.assertAlmostEqual(rebuilt.get_volume(), solid.get_volume(), places=6)
        loft["inputs"].pop()
        with self.assertRaisesRegex(ValueError, "do not match profile_count"):
            replay_graph(import_graph_json(json.dumps(data)))

    def test_loft_resolves_slots_before_checking_profile_count(self):
        with cad.GraphSession() as session:
            start = cad.make_circle_rwire((0, 0, 0), 4)
            end = cad.make_circle_rwire((0, 0, 10), 6)
            shell = cad.loft_rshell([start, end], ruled=True)
            wires = cad.free_boundaries_rwirelist(shell)
            self.assertEqual(len(wires), 2)
            solid = cad.loft_rsolid(wires[::-1], ruled=True)
        data = json.loads(export_graph_json(session.graph))
        loft = next(n for n in data["nodes"] if n["op"] == "make_loft_rsolid")
        self.assertEqual(len(loft["inputs"]), 1)
        refs = loft["params"]["input_refs"]
        self.assertEqual([r["output_slot"] for r in refs], [1, 0])
        rebuilt, = replay_graph(import_graph_json(json.dumps(data)))
        self.assertAlmostEqual(rebuilt.get_volume(), solid.get_volume(), places=6)
        for bad_slot in (2, 0.5, None):
            refs[0]["output_slot"] = bad_slot
            with self.assertRaisesRegex(ValueError, "output slot|output_slot"):
                replay_graph(import_graph_json(json.dumps(data)))
        # Older records consume both outputs in producer order.
        del loft["params"]["input_refs"]
        legacy, = replay_graph(import_graph_json(json.dumps(data)))
        self.assertAlmostEqual(legacy.get_volume(), solid.get_volume(), places=6)

    def test_single_selected_slot_is_not_all_producer_outputs(self):
        with cad.GraphSession() as session:
            a = cad.make_circle_rwire((0, 0, 0), 4)
            b = cad.make_circle_rwire((0, 0, 10), 4)
            wires = cad.free_boundaries_rwirelist(cad.loft_rshell([a, b], ruled=True))
            end = cad.make_circle_rwire((0, 0, 30), 4)
            original = cad.loft_rsolid([wires[1], end], ruled=True)
        payload = json.loads(cad.export_model_json(session))
        loft = next(n for n in payload["graph"]["nodes"] if n["op"] == "make_loft_rsolid")
        refs = loft["params"]["input_refs"]
        self.assertEqual([ref["output_slot"] for ref in refs], [1, 0])
        rebuilt, = cad.replay_model_json(json.dumps(payload))
        self.assertAlmostEqual(rebuilt.get_volume(), original.get_volume(), places=6)
        refs[0]["output_slot"] = 0
        other, = cad.replay_model_json(json.dumps(payload))
        self.assertNotAlmostEqual(other.get_volume(), original.get_volume(), places=6)
        # Without refs there are three available profiles and no evidence
        # for which one to omit. Never choose a slot by position or count.
        del loft["params"]["input_refs"]
        with self.assertRaisesRegex(ValueError, "do not match profile_count"):
            cad.replay_model_json(json.dumps(payload))

    def test_repeated_union_and_intersection(self):
        for operation in (cad.union_rsolid, cad.intersect_rsolid):
            with self.subTest(operation=operation.__name__), cad.GraphSession() as session:
                left = cad.make_box_rsolid(20, 20, 12)
                right = cad.translate_shape(left, (5, 0, 0))
                solid = operation(left, right, left)
            data = json.loads(export_graph_json(session.graph))
            row = data["nodes"][-1]
            self.assertEqual(len(row["inputs"]), 3)
            self.assertEqual(row["inputs"][0], row["inputs"][-1])
            rebuilt, = replay_graph(import_graph_json(json.dumps(data)))
            self.assertAlmostEqual(rebuilt.get_volume(), solid.get_volume(), places=6)
            row["inputs"].pop()
            with self.assertRaisesRegex(ValueError, "do not match input_count"):
                replay_graph(import_graph_json(json.dumps(data)))
        for operation in (cad.make_2d_union_rface, cad.make_2d_intersect_rface):
            with self.subTest(operation=operation.__name__), cad.GraphSession() as session:
                face = cad.make_circle_rface((0, 0, 0), 5)
                result = operation(face, face)
            rebuilt, = replay_graph(import_graph_json(export_graph_json(session.graph)))
            self.assertAlmostEqual(rebuilt.get_area(), result.get_area(), places=6)
