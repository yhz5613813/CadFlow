"""Optional pattern evidence requires original, fully reachable GraphSession calls."""

import sys
import unittest

import cadflow as cad
from cadflow.design import _CaptureReferences


Pitch = 8.0


def trace(fn, refs):
    def invoke(*args, **kwargs):
        outputs = fn(*args, **kwargs)
        source = cad.design_dependencies(fn, sys._getframe(1), refs.declared)
        refs.append((tuple(outputs), source))
        return outputs
    return invoke


def snapshot(body, refs):
    parameters = [dict(name="Pitch", value=Pitch)] if refs.declared else []
    design = cad.design_record(body, parameters=parameters, references=refs)
    return design, refs.take_patterns(body, design)


class PatternCaptureTests(unittest.TestCase):
    def test_direct_spacing_original_order_and_oblique_frame(self):
        refs = _CaptureReferences({"Pitch"}, __file__)
        repeat = trace(cad.linear_pattern_rsolidlist, refs)
        with cad.GraphSession(), cad.Workplane(origin=(2, -3, 8), normal=(1, -2, 3), x_dir=(2, 1, 0)):
            stock = cad.make_cylinder_rsolid(45, 6)
            seed = cad.make_cylinder_rsolid(1, 11, (-5, 3, -2))
            cutters = repeat(seed, (-3, 4, 0), 4, Pitch)
            cutters.reverse()
            body = cad.cut_rsolid(stock, cutters, skip_non_intersecting=False)
        design, rows = snapshot(body, refs)
        self.assertNotIn("patterns", design)
        moves = [n for n in design["nodes"] if n["op"] == "make_translate_rshape"]
        self.assertEqual(rows, [dict(op="linear_pattern_rsolidlist", seed=moves[0]["inputs"][0],
                                     outputs=[n["id"] for n in reversed(moves)], count=4,
                                     frame=moves[0]["frame"], direction=[-3, 4, 0], spacing=dict(mm=8, direct="Pitch"))])
        self.assertEqual(refs.take_patterns(body, design), [])

    def test_radial_and_linear_tools_have_distinct_sources(self):
        refs = _CaptureReferences(set(), __file__)
        with cad.GraphSession():
            stock = cad.make_cylinder_rsolid(55, 8)
            bit = cad.make_cylinder_rsolid(1, 12, (15, 0, -2))
            radial = cad.radial_pattern_rsolidlist(bit, (2, -1, 3), (0, 0, -2), 5, 287)
            other = cad.mirror_shape(bit, (-5, 0, 0), (1, 0, 0))
            line = cad.linear_pattern_rsolidlist(other, (0, 2, 0), 3, 6.5)
            body = cad.cut_rsolid(stock, radial, line, skip_non_intersecting=False)
        design, rows = snapshot(body, refs)
        nodes = {n["id"]: n for n in design["nodes"]}
        arc, row = rows
        self.assertEqual(arc["op"], "radial_pattern_rsolidlist")
        self.assertEqual((arc["center"], arc["axis"], arc["total_rotation_angle"]), ([2, -1, 3], [0, 0, -2], 287))
        self.assertEqual([nodes[k]["op"] for k in arc["outputs"]], ["make_translate_rshape"] + 4 * ["make_rotate_rshape"])
        self.assertEqual(row["spacing"], {"mm": 6.5})
        self.assertEqual(nodes[row["seed"]]["op"], "make_mirror_rshape")
        self.assertNotEqual(arc["seed"], row["seed"])
        self.assertEqual(nodes[design["root"]]["inputs"][1:], arc["outputs"] + row["outputs"])

    def test_replacement_by_equal_member_and_manual_copies_are_not_calls(self):
        refs = _CaptureReferences(set(), __file__)
        with cad.GraphSession():
            stock = cad.make_cylinder_rsolid(40, 8)
            seed = cad.make_cylinder_rsolid(1, 12, (0, 0, -2))
            line = cad.linear_pattern_rsolidlist(seed, (1, 0, 0), 3, 7)
            second = cad.linear_pattern_rsolidlist(seed, (1, 0, 0), 3, 7)
            line[1] = second[1]
            mixed = cad.cut_rsolid(stock, line)
            manual = cad.cut_rsolid(stock, [cad.translate_shape(seed, (7 * i, 0, 0)) for i in range(3)])
            complete = cad.cut_rsolid(stock, second)
        for body in (mixed, manual, second[0]):
            self.assertEqual(snapshot(body, refs)[1], [])
        design = cad.design_record(complete, references=refs)
        self.assertEqual(refs.take_patterns(complete, design.copy()), [])
        self.assertEqual(refs.take_patterns(complete, design), [])
        design = cad.design_record(complete, references=refs)
        self.assertEqual(refs.take_patterns(mixed, design), [])

    def test_reused_calls_do_not_share_returned_vectors_or_frames(self):
        refs = _CaptureReferences(set(), __file__)
        with cad.GraphSession():
            stock = cad.make_cylinder_rsolid(45, 6)
            seed = cad.make_cylinder_rsolid(1, 11, (12, 0, -2))
            original = seed
            ring = cad.radial_pattern_rsolidlist(seed, (0, 0, 0), (0, 0, 1), 3, 300)
            seed = cad.mirror_shape(seed, (-5, 0, 0), (1, 0, 0))
            line = cad.linear_pattern_rsolidlist(seed, (0, 1, 0), 3, 9)
            body = cad.cut_rsolid(stock, ring, line)
        aliases = dict(original=original, seed=seed)
        design = cad.design_record(body, names=aliases, references=refs)
        arc, row = refs.take_patterns(body, design)
        self.assertEqual(arc["seed"], "name:original:make_cylinder_rsolid")
        self.assertEqual(row["seed"], "name:seed:make_mirror_rshape")
        arc["axis"][0] = row["direction"][0] = row["frame"]["origin"][0] = 42
        self.assertTrue(all(n["frame"]["origin"][0] == 0 for n in design["nodes"]))
        self.assertEqual(refs.take_patterns(body, design), [])
        fresh = cad.design_record(body, names=aliases, references=refs)
        fresh["nodes"][0]["label"] = "Plate"
        second_arc, second_row = refs.take_patterns(body, fresh)
        self.assertEqual(second_arc["axis"], [0, 0, 1])
        self.assertEqual(second_row["direction"], [0, 1, 0])

    def test_seed_replacement_and_rewiring_invalidate_pending_evidence(self):
        refs = _CaptureReferences(set(), __file__)
        with cad.GraphSession():
            stock = cad.make_cylinder_rsolid(45, 6)
            seed = cad.make_cylinder_rsolid(1, 11, (12, 0, -2))
            tools = cad.linear_pattern_rsolidlist(seed, (0, 1, 0), 3, 9)
            body = cad.cut_rsolid(stock, tools)
        design = cad.design_record(body, references=refs)
        nodes = design["nodes"]
        nodes[2]["inputs"][0] = nodes[0]["id"]
        self.assertEqual(refs.take_patterns(body, design), [])
        design = cad.design_record(body, references=refs)
        nodes = design["nodes"]
        nodes[1] = dict(nodes[0], id=nodes[1]["id"])
        self.assertEqual(refs.take_patterns(body, design), [])

    def test_radial_witness_allows_labels_but_rejects_in_place_lineage_changes(self):
        refs = _CaptureReferences(set(), __file__)
        with cad.GraphSession():
            stock = cad.make_cylinder_rsolid(45, 6)
            bit = cad.make_cylinder_rsolid(1, 11, (12, 0, -2))
            seed = cad.mirror_shape(bit, (0, 0, 0), (1, 0, 0))
            tools = cad.radial_pattern_rsolidlist(seed, (0, 0, 0), (0, 0, 1), 4, 308)
            body = cad.cut_rsolid(stock, tools)
        design = cad.design_record(body, references=refs)
        for node in design["nodes"]:
            node["label"] = "Enriched " + node["op"]
        row, = refs.take_patterns(body, design)
        for target, field, value in (
                (row["outputs"][1], "angle", 78),
                (row["seed"], "plane_origin", [1, 0, 0]),
                (next(n["inputs"][0] for n in design["nodes"] if n["id"] == row["seed"]), "radius", 2)):
            with self.subTest(field=field):
                fresh = cad.design_record(body, references=refs)
                changed = next(n for n in fresh["nodes"] if n["id"] == target)
                self.assertNotEqual(changed["params"][field], value)
                changed["params"][field] = value
                self.assertEqual(refs.take_patterns(body, fresh), [])
        fresh = cad.design_record(body, references=refs)
        seed_node = next(n for n in fresh["nodes"] if n["id"] == row["seed"])
        seed_node["inputs"][0] = fresh["nodes"][0]["id"]
        self.assertEqual(refs.take_patterns(body, fresh), [])

    def test_unproved_pattern_arguments_are_not_fixed(self):
        refs = _CaptureReferences({"Pitch"}, __file__)
        repeat = trace(cad.linear_pattern_rsolidlist, refs)
        around = trace(cad.radial_pattern_rsolidlist, refs)
        with cad.GraphSession():
            stock = cad.make_cylinder_rsolid(50, 6)
            seed = cad.make_cylinder_rsolid(1, 12, (12, 0, -2))
            cases = [
                repeat(seed, (Pitch - 8, 1, 0), 3, 8),
                repeat(seed, (0, 1, 0), 3, Pitch / 2 + 4),
                repeat(seed, (0, 1, 0), int(Pitch / 2), 8),
                around(seed, (0, 0, 0), (0, 0, 1), 3, 30 * Pitch),
                around(seed, (Pitch - 8, 0, 0), (0, 0, 1), 3, 240),
                around(seed, (0, 0, 0), (Pitch - 8, 0, 1), 3, 240),
            ]
            for tools in cases:
                self.assertEqual(snapshot(cad.cut_rsolid(stock, tools), refs)[1], [])
            fixed = around(seed, (0, 0, 0), (0, 0, 1), 3, 240)
            self.assertEqual(len(snapshot(cad.cut_rsolid(stock, fixed), refs)[1]), 1)
