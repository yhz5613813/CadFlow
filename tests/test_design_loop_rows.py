"""Source evidence for scalar columns unpacked by real modeling loops."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import cadflow as cad
from cadflow.design import _CaptureReferences, _capture_inputs, _model_references


def capture(source, *, graph=False):
    values = dict(A=12.0, B=12.0)
    parameters = [dict(name=k, value=v, unit="mm") for k, v in values.items()]
    with TemporaryDirectory() as folder, (cad.GraphSession() if graph else cad.Model()) as model:
        entry = Path(folder) / "rows.py"
        entry.write_text(source, encoding="utf8")
        refs = _CaptureReferences(values, entry)

        def box(*args):
            part = cad.make_box_rsolid(*args)
            refs.append((part, cad.design_dependencies(cad.make_box_rsolid, sys._getframe(1), refs.declared)))
            return part

        inputs = _capture_inputs.set((refs.declared, str(entry)))
        token = _model_references.set(refs)
        try:
            exec(compile(source, str(entry), "exec"), dict(values, m=model, box=box, __name__="__main__"))
        finally:
            _model_references.reset(token)
            _capture_inputs.reset(inputs)
        return [cad.design_record(shape, parameters=parameters, references=refs)["nodes"][-1]
                for shape, _ in refs]


class LoopRowTests(unittest.TestCase):
    def test_composite_key_separates_equal_radii_and_constant(self):
        first, fixed, second, stepped = capture("""
for station, radius, reverse in [(3, A / 2, False), (3, 6.0, True),
                                 (8, B / 2, False), (8, B / 2 + 1.5, True)]:
    tool = m.cylinder(radius, 15 if reverse else 9)
""")
        for node, name in ((first, "A"), (second, "B")):
            self.assertEqual(node["parameter_refs"], {"radius": [name]})
            self.assertEqual(node["parameter_scales"], {"radius": dict(parameter=name, op="divide", constant=2)})
        self.assertEqual(fixed["parameter_refs"], {})
        self.assertEqual(stepped["parameter_affines"], {"radius": dict(parameter="B", scale=.5, offset_mm=1.5)})
        for node in (first, fixed, second, stepped):
            self.assertNotIn("untraced_parameters", node)

    def test_signed_positions_control_placement_only(self):
        left, down, right, up = capture("""
for x, r in [(-18, A), (18, B)]:
    tool = m.cylinder(r, 8)
    if x < 0:
        part = m.translate(tool, x, 0, -4)
    else:
        part = m.translate(tool, x, 0, 4)
""")
        for tool, move, name in ((left, down, "A"), (right, up, "B")):
            self.assertEqual(tool["parameter_refs"], {"radius": [name]})
            self.assertEqual(tool["direct_parameters"], {"radius": name})
            self.assertEqual(move["parameter_refs"], {})
            self.assertNotIn("untraced_parameters", tool)
            self.assertNotIn("untraced_parameters", move)

    def test_graph_box_skipped_row_and_combination(self):
        combined, direct = capture("""
for [width, level, enabled] in ([A, 2, False], [(A + B) / 2 + 1, 5, True], [B, 9, True]):
    if enabled:
        part = box(width, level, 4)
""", graph=True)
        self.assertEqual(combined["parameter_combinations"], {"width": dict(offset_mm=1, terms=[
            dict(parameter="A", scale=.5), dict(parameter="B", scale=.5)])})
        self.assertEqual(direct["direct_parameters"], {"width": "B"})
        self.assertNotIn("untraced_parameters", direct)

    def test_ambiguous_or_modified_rows_keep_possible_sources(self):
        cases = {
            "duplicate": "for key, r in [(1, A), (1, B)]:",
            "key reassigned": "for key, r in [(1, A), (2, B)]:\n    key = 2",
            "value reassigned": "for key, r in [(1, A), (2, B)]:\n    if key == 1: r = B",
            "key in default": "for key, r in [(1, A), (2, B)]:\n    def f(x=(key := 2)): pass",
            "radius in default": "for key, r in [(1, A), (2, B)]:\n    def f(x=(r := B)): pass",
            "input in decorator": "for key, r in [(1, A), (2, B)]:\n    @(lambda fn, x=(A := B): fn)\n    def f(): pass",
            "for else": "for key, r in [(1, A), (2, B)]: pass\nelse:",
            "alias mutation": "rows = [[1, A], [2, B]]\nother = rows\nother[0][0] = 2\nfor key, r in rows:",
            "dependent key": "for key, r in [(A, A), (B + 1, B)]:",
            "branch": "for key, r in ([(1, A)] if A > 10 else [(1, B)]):",
        }
        scripts = {name: header + "\n    part = m.cylinder(r, 8)\n" for name, header in cases.items()}
        scripts["after loop"] = "for key, r in [(1, A), (2, B)]: pass\npart = m.cylinder(r, 8)\n"
        scripts["previous row"] = """
prev = B
for key, r in [(1, A), (2, B)]:
    part = m.cylinder(prev, 8)
    prev = r
"""
        for case, source in scripts.items():
            with self.subTest(case=case):
                nodes = capture(source)
                self.assertTrue(nodes)
                for node in nodes:
                    possible = set(node["parameter_refs"].get("radius", ()))
                    possible.update(node.get("untraced_parameters", ()))
                    self.assertEqual(possible, {"A", "B"})
                    for field in ("direct_parameters", "parameter_scales", "parameter_affines", "parameter_combinations"):
                        self.assertNotIn("radius", node.get(field, {}))

    def test_driver_used_as_control_stays_uncertain(self):
        nodes = capture("""
for key, r in [(1, A), (2, B)]:
    if r > 10:
        part = m.cylinder(r, 8)
""")
        self.assertEqual(len(nodes), 2)
        for node in nodes:
            self.assertEqual(set(node["untraced_parameters"]), {"A", "B"})
