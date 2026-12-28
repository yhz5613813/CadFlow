"""Loop-local source formulas and ordered placement on graph-backed parts."""

import sys
import unittest

import cadflow as cad


Pitch, Inset = 9.0, 9.0


def observe(fn, references):
    def capture(*args, **kwargs):
        source = cad.design_dependencies(fn, sys._getframe(1), {"Pitch", "Inset"})
        result = fn(*args, **kwargs)
        references.append((tuple(result) if isinstance(result, list) else result, source))
        return result
    return capture


def history(body, references):
    parameters = [dict(name="Pitch", value=Pitch), dict(name="Inset", value=Inset)]
    return cad.design_record(body, references=references, parameters=parameters)["nodes"]


class IterationTests(unittest.TestCase):
    def test_repeated_profiles_follow_the_active_station(self):
        refs = []
        circle = observe(cad.make_circle_rface, refs)
        with cad.GraphSession(), cad.Workplane(origin=(3, -6, 7), normal=(2, 3, -5), x_dir=(3, -2, 0)):
            body = cad.make_cylinder_rsolid(65, 8)
            for station in range(+4, -4, -2):
                centre = Inset + station * Pitch
                sketch = circle((centre, 5, -2), 1.5)
                tool = cad.extrude_rsolid(sketch, direction=(0, 0, 1), distance=12)
                turn = cad.rotate_shape(tool, 0.37, axis=(0, 0, 1))
                reflected = cad.mirror_shape(turn, (0, 0, 0), (1, -2, 0))
                body = cad.cut_rsolid(body, reflected, skip_non_intersecting=False)
        nodes = history(body, refs)
        edges = [n for n in nodes if n["op"] == "make_circle_redge"]
        self.assertEqual([n["params"]["center"][0] for n in edges], [45, 27, 9, -9])
        for edge, factor in zip(edges, (4, 2, 0, -2)):
            if factor:
                self.assertEqual(edge["parameter_combinations"]["center.0"]["terms"], [
                    dict(parameter="Inset", scale=1), dict(parameter="Pitch", scale=factor)])
            else:
                self.assertEqual(edge["parameter_refs"], {"center.0": ["Inset"]})
        self.assertEqual([n["role"] for n in nodes if n["op"] == "make_cut_rsolid"], ["hole"] * 4)

    def test_nested_loop_scalars_and_skipped_iterations(self):
        def measure(x):
            return cad.design_dependencies(measure, sys._getframe(1), {"Pitch", "Inset"})

        for row in [-2, 3]:
            shift = row * Inset
            for column in range(1, 6, 2):
                if column == 3:
                    continue
                local = column * Pitch
                result = measure(shift + local)
                self.assertEqual(result["combinations"]["x"], ({"Inset": row, "Pitch": column}, 0))
        self.assertNotIn("combinations", measure(shift + local))

    def test_unproven_iterations_do_not_gain_rules(self):
        def measure(x):
            return cad.design_dependencies(measure, sys._getframe(1), {"Pitch", "Inset"})

        for index in range(2):
            index = 1 - index
            self.assertNotIn("combinations", measure(Inset + index * Pitch))
        for dynamic in range(int(Pitch / 3)):
            self.assertNotIn("combinations", measure(Inset + dynamic * Pitch))
        for fixed in (1, 2):
            if fixed == 1:
                saved = Inset + fixed * Pitch
            self.assertNotIn("combinations", measure(saved))

    def test_reversed_members_keep_their_source_between_mirrors(self):
        refs = []
        pattern = observe(cad.linear_pattern_rsolidlist, refs)
        with cad.GraphSession(), cad.Workplane(origin=(-3, 7, 11), normal=(4, 2, 3), x_dir=(1, -2, 0)):
            block = cad.make_box_rsolid(2, 3, 4)
            before = cad.mirror_shape(block, (2, 0, 1), (3, 1, 4))
            row = pattern(before, (-2, 3, -6), 64, Pitch)
            row.reverse()
            after = cad.mirror_shape(row[0], (0, 1, -2), (-2, 1, 1))
            column = pattern(after, (0, -4, 3), 6, Inset)
            body = cad.rotate_shape(column[3], 0.51, axis=(1, 2, 3))
        nodes = history(body, refs)
        self.assertEqual([n["op"] for n in nodes], [
            "make_box_rsolid", "make_mirror_rshape", "make_translate_rshape",
            "make_mirror_rshape", "make_translate_rshape", "make_rotate_rshape"])
        for source, child in zip(nodes, nodes[1:]):
            self.assertEqual(child["inputs"], [source["id"]])
        self.assertEqual(nodes[2]["parameter_scales"]["vector.2"], dict(parameter="Pitch", op="multiply", constant=-54))
        self.assertEqual(nodes[4]["parameter_refs"], {"vector.1": ["Inset"], "vector.2": ["Inset"]})
