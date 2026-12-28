"""Model edge filters must account for both selector and upstream dimensions."""

from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent
import unittest

import cadflow as cad
from cadflow.design import _CaptureReferences, _capture_inputs, _model_references


def capture(code, lift=8.0, **extra):
    values = dict(Lift=lift, **extra)
    declarations = "".join(f"{k} = {v}\n" for k, v in values.items())
    source = "import math\nimport cadflow as cad\n" + declarations + "with cad.Model() as m:\n" + indent(code, "    ")
    with TemporaryDirectory() as folder:
        entry = Path(folder) / "edge.py"
        entry.write_text(source, encoding="utf8")
        refs = _CaptureReferences(values, entry)
        inputs = _capture_inputs.set((refs.declared, str(entry)))
        token = _model_references.set(refs)
        space = {"__name__": "__main__"}
        try:
            exec(compile(source, str(entry), "exec"), space)
        finally:
            _model_references.reset(token)
            _capture_inputs.reset(inputs)
        return cad.design_record(space["result"], parameters=[dict(name=k, value=v) for k,v in values.items()], references=refs)["nodes"]


class EdgeQueryTests(unittest.TestCase):
    def test_omitted_finish_defaults_control_both_sides_of_the_branch(self):
        for signature in ("part, reach=Lift", "part, reach=Lift, /", "part, *, reach=Lift"):
            for lift in (4, 8):
                with self.subTest(signature=signature, lift=lift):
                    nodes = capture(f"""
bar = m.box(51, 19, 8)
def finish({signature}):
    ids = [i for i,e in enumerate(m.edges(part)) if e.center_of_mass[2] > 7.9]
    if reach > 5:
        return m.fillet(part, .5, edges=ids)
    return part
result = m.translate(finish(bar), 0, 0, Lift)
""", lift)
                    self.assertEqual([n["op"] for n in nodes], ["box", "fillet", "translate"] if lift > 5 else ["box", "translate"])
                    self.assertEqual(nodes[-1]["untraced_parameters"], ["Lift"])
                    self.assertNotIn("direct_parameters", nodes[-1])
                    if lift > 5:
                        self.assertEqual(nodes[-2]["untraced_parameters"], ["Lift"])

    def test_loop_default_reads_outer_scope_without_tainting_unrelated_dimensions(self):
        for signature in ("count=Count", "count=Count, /", "*, count=Count", "count=count"):
            with self.subTest(signature=signature):
                nodes = capture(f"""
count = Count
def place({signature}):
    part = m.box(51, 19, 8)
    for i in range(count):
        part = m.translate(part, 1, 0, 0)
    return part
result = m.translate(place(), Count, 0, Lift)
""", Count=3)
                self.assertEqual(nodes[-1]["untraced_parameters"], ["Count"])
                self.assertEqual(nodes[-1]["direct_parameters"], {"z": "Lift"})

    def test_module_expression_must_be_immutable_through_aliases(self):
        for change in ("values.append(Lift - .1)", "values += [Lift - .1]"):
            selections = []
            for lift in (3, 8):
                nodes = capture(f"""
bar = m.box(51, 19, 8)
levels = [7.9] * 2
def adjust(values):
    {change}
adjust(levels)
ids = [i for i,e in enumerate(m.edges(bar)) if e.center_of_mass[2] > levels[-1]]
done = m.fillet(bar, .4, edges=ids)
result = m.translate(done, 0, 0, Lift)
""", lift)
                self.assertEqual(nodes[-2]["untraced_parameters"], ["Lift"])
                selections.append(nodes[-2]["params"]["edges"])
            self.assertNotEqual(*selections)

    def test_temporary_method_replacement_before_consumption(self):
        for selection in (
            "with patch.object(m, 'edges', reorder):\n    {query}",
            "swap = patch.object(m, 'edges', reorder)\nswap.start()\n{query}\nswap.stop()",
        ):
            selections = []
            for lift in (3, 8):
                query = "ids = [i for i,e in enumerate(m.edges(bar)) if e.center_of_mass[2] > 7.9]"
                nodes = capture(f"""
from unittest.mock import patch
bar = m.box(51, 19, 8)
original = m.edges
def reorder(part):
    seq = original(part)
    return seq[Lift:] + seq[:Lift]
{selection.format(query=query)}
done = m.fillet(bar, .4, edges=ids)
result = m.translate(done, 0, 0, Lift)
""", lift)
                self.assertEqual(nodes[-2]["untraced_parameters"], ["Lift"])
                selections.append(nodes[-2]["params"]["edges"])
            self.assertNotEqual(*selections)

    def test_score_retains_only_proven_inputs_and_rejects_dynamic_callback(self):
        for score, expected in (("goal = (Pick, 0, 0)", ["Pick"]),
                                ("goal = (float(str(Pick)), 0, 0)", ["Lift", "Pick"])):
            nodes = capture(f"""
body = m.box(33,17,9)
boundary = m.edges(body)
def cost(j):
    {score}
    return math.dist(boundary[j].center_of_mass, goal)
indices = [min(range(len(boundary)), key=cost)]
finished = m.fillet(body, .4, edges=indices)
result = m.translate(finished, Pick, 0, Lift)
""", Pick=8)
            self.assertEqual(nodes[-2]["untraced_parameters"], expected)
            self.assertEqual(nodes[-1]["direct_parameters"]["z"], "Lift")

    def test_saved_edges_of_rotated_cylinder_and_reused_helper(self):
        source = """
def finish(part):
    boundary = m.edges(part)
    indices = [i for i, item in enumerate(boundary) if item.length > 25]
    return m.fillet(part, .4, edges=indices)
fixed = finish(m.rotate(m.cylinder(6, 14), 39, (1, -3, 2)))
"""
        nodes = capture(source + "result = m.translate(fixed, 0, 0, Lift)")
        self.assertNotIn("untraced_parameters", nodes[-2])
        self.assertEqual(len(nodes[-2]["params"]["selected_edges"]), 2)
        nodes = capture(source + """
moving = finish(m.translate(m.cylinder(Lift, 14), 40, 0, 0))
result = m.union(fixed, moving)
""")
        # The shared predicate remains a control dependency of the result.
        self.assertEqual(nodes[-1]["untraced_parameters"], ["Lift"])
        _, moving = [n for n in nodes if n["op"] == "fillet"]
        self.assertEqual(moving["untraced_parameters"], ["Lift"])

    def test_dynamic_list_access_and_temporary_overrides(self):
        for target in ("globals", "Model.edges", "Model.subshapes", "Shape.center_of_mass"):
            selections = []
            for lift in (1, 2):
                before = after = ""
                if target == "globals":
                    after = "def trim(items):\n    items[:] = items[:Lift]\ntrim(globals()['ids'])"
                else:
                    before = f"saved = cad.{target}\n"
                    if target.startswith("Shape"):
                        before += """def measure(edge):
    x,y,z = saved.fget(edge)
    return x,y,z * (3 - 2 * Lift)
cad.Shape.center_of_mass = property(measure)"""
                    else:
                        before += f"""def reorder(self, *args):
    seq = saved(self, *args)
    return seq[Lift:] + seq[:Lift]
cad.{target} = reorder"""
                    after = f"cad.{target} = saved"
                nodes = capture(f"""
blank = m.box(51, 19, 8)
{before}
ids = [i for i,e in enumerate(m.edges(blank)) if e.center_of_mass[2] > 1]
{after}
done = m.fillet(blank, .5, edges=ids)
result = m.translate(done, 0, 0, Lift)
""", lift)
                self.assertEqual(nodes[-2]["untraced_parameters"], ["Lift"])
                selections.append(nodes[-2]["params"]["edges"])
            self.assertNotEqual(*selections)

    def test_other_operand_shadowed_and_parameterized_callbacks(self):
        for setup, expr in (
            ("alternate = m.box(51,19,8)", "[i for i,e in enumerate(m.edges(alternate)) if e.center_of_mass[2]>7]"),
            ("def score(i, threshold=Lift): return abs(edges[i].length-threshold)", "[min(range(len(edges)), key=score)]"),
            ("def choose(x): return [int(x)]", "choose(x=Lift)"),
            ("def choose(x): return [int(x)]", "choose(Lift)"),
            ("enum = enumerate\nenumerate = lambda seq: enum(seq[:int(Lift)])", "[i for i,e in enumerate(edges)]"),
            ("class Local:\n    def test(self,e): return e.length > Lift\nmath = Local()", "[i for i,e in enumerate(edges) if math.test(e)]"),
        ):
            with self.subTest(expr=expr):
                nodes = capture(f"""
blank = m.box(51,19,8)
edges = m.edges(blank)
{setup}
ids = {expr}
done = m.fillet(blank, .5, edges=ids)
result = m.translate(done, 0, 0, Lift)
""")
                self.assertEqual(nodes[-2]["untraced_parameters"], ["Lift"])

    def test_fixed_indices_in_helper_leave_later_equal_value_independent(self):
        nodes = capture("""
bar = m.box(51, 19, 8)
def round_over(part, point):
    ids = [k for k, side in enumerate(m.edges(part)) if math.dist(side.center_of_mass, point) < 0.001]
    assert len(ids) == 1
    return m.fillet(part, 1, edges=ids)
finished = round_over(bar, (25.5, 19, 8))
result = m.translate(finished, 0, 0, Lift)
""")
        self.assertNotIn("untraced_parameters", nodes[-2])
        self.assertEqual(nodes[-1]["direct_parameters"], {"z": "Lift"})

    def test_direct_index_selection(self):
        nodes = capture("""
blank = m.box(51, 19, 8)
indices = [k for k, side in enumerate(m.edges(blank)) if side.center_of_mass[2] > 7.9]
result = m.chamfer(blank, 0.5, edge_indices=indices)
""")
        self.assertNotIn("untraced_parameters", nodes[-1])
        self.assertEqual(len(nodes[-1]["params"]["selected_edges"]), 4)

    def test_unproven_filters_remain_uncertain(self):
        for setup, threshold, change in (
            ("", "Lift - .1", ""),
            ("cutoff = Lift - .1", "cutoff", ""),
            ("def limit(): return float(Lift) - .1", "limit()", ""),
            ("cutoff = 7.9\ndef update():\n    global cutoff\n    cutoff = Lift - .1\nupdate()", "cutoff", ""),
            ("", "7.9", "alias = ids\nalias[:] = alias[:int(Lift)]"),
            ("", "7.9", "if Lift > 0:\n    ids.reverse()"),
            ("", "7.9", "blank = m.box(51, 19, Lift)"),
            ("", "7.9", "globals()['ids'] = ids[:int(Lift)]"),
        ):
            with self.subTest(setup=setup, threshold=threshold, change=change):
                nodes = capture(f"""
blank = m.box(51, 19, 8)
{setup}
ids = [i for i, e in enumerate(m.edges(blank)) if e.center_of_mass[2] > {threshold}]
{change}
result = m.fillet(blank, .5, edges=ids)
""")
                self.assertEqual(nodes[-1]["untraced_parameters"], ["Lift"])

    def test_parametric_ancestor_and_helper_argument(self):
        for height, level in (("Lift", "7.9"), ("8", "Lift - .1")):
            with self.subTest(height=height, level=level):
                nodes = capture(f"""
blank = m.box(51, 19, {height})
part = m.translate(blank, 0, 0, 0)
def finish(body, threshold):
    ids = [i for i,e in enumerate(m.edges(body)) if e.center_of_mass[2] > threshold]
    return m.fillet(body, .5, edges=ids)
result = finish(part, {level})
""")
                self.assertEqual(nodes[-1]["untraced_parameters"], ["Lift"])
