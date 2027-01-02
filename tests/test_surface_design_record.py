"""Per-coordinate design record checks for Bézier and B-spline surfaces."""

import linecache
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from textwrap import indent
import unittest
from unittest.mock import patch

import cadflow as cad


RISE = 8
DROP = 8
PITCH = 12
upper = True
PARAMETERS = [dict(name="RISE", value=RISE, unit="cm"), dict(name="DROP", value=DROP),
              dict(name="PITCH", value=PITCH)]


def traced(fn, references):
    def call(*args, **kwargs):
        result = fn(*args, **kwargs)
        references.append((result, cad.design_dependencies(fn, sys._getframe(1), {"RISE", "DROP", "PITCH"})))
        return result
    return call


def offset_pole(x, y, z):
    shifted = z + x / 2
    return (x, y, shifted)


class SurfaceDesignRecordTests(unittest.TestCase):
    def notebook_grid(self, cell, *, saved=None, extra="", recognized=True):
        from cadflow.design import _CaptureReferences, _capture_inputs, _model_references

        # The producer sees the whole notebook, while Python executes a cell
        # as a module in the shared namespace, with saved slider overrides.
        notebook = """@app.cell
def _():
    rise = 6  # ui: slider(1, 20)
    span = 8  # ui: slider(1, 20)
    return rise, span

@app.cell
def _(rise, span):
""" + indent(cell if saved is None else saved, "    ") + "\n    return (body,)\n" + extra
        with TemporaryDirectory() as tmp:
            entry, source = Path(tmp) / "notebook.py", Path(tmp) / "geometry.py"
            entry.write_text(notebook, encoding="utf8")
            source.write_text(cell, encoding="utf8")
            refs = _CaptureReferences({"rise", "span"}, entry)

            def make_bezier_surface_rface(control_points, *, weights=None):
                return cad.design_dependencies(make_bezier_surface_rface, sys._getframe(1), refs.declared)

            namespace = dict(make_bezier_surface_rface=make_bezier_surface_rface, rise=8, span=8, hidden=8)
            inputs = _capture_inputs.set((refs.declared, lambda f: recognized and f.f_code.co_filename == str(source)))
            capture = _model_references.set(refs)
            try:
                exec(compile(cell, str(source), "exec"), namespace)
            finally:
                _model_references.reset(capture)
                _capture_inputs.reset(inputs)
            return namespace["body"]

    def test_notebook_grid_helper_reads_declared_cell_input(self):
        left, right = self.notebook_grid("""def net(width):
    return [[(width*i/2, rise*j, i-j) for j in range(2)] for i in range(3)]
left = make_bezier_surface_rface(net(-span))
right = make_bezier_surface_rface(net(span))
body = left, right
""")
        for sign, source in ((-1, left), (1, right)):
            self.assertNotIn("unknown_paths", source)
            checks = source["grid_checks"]
            for i in range(3):
                for j in range(2):
                    path = f"control_points.{i}.{j}"
                    self.assertEqual(checks[path + ".0"], ({"span": sign * i / 2} if i else {}, 0))
                    self.assertEqual(checks[path + ".1"], ({"rise": 1} if j else {}, 0))
                    self.assertEqual(checks[path + ".2"], ({}, i - j))

    def test_notebook_grid_helper_respects_local_shadowing(self):
        source = self.notebook_grid("""def net(rise):
    return [[(rise*i, span*j, 0) for j in range(2)] for i in range(2)]
body = make_bezier_surface_rface(net(8))
""")
        self.assertEqual(source["grid_checks"]["control_points.1.1.0"], ({}, 8))
        self.assertEqual(source["refs"], {f"control_points.{i}.1.1": ["span"] for i in range(2)})

    def test_notebook_grid_helper_pairs_stations_and_local_formulas(self):
        source = self.notebook_grid("""def net(width):
    step = width / 4
    levels = (rise / 2, width / 2, 4)
    stations = tuple(zip(range(1, 6, 2), levels, strict=True))
    return tuple([(i*step, j*3, h + k*step) for j, k in zip(range(3), (1, 0))] for i, h in stations)
body = make_bezier_surface_rface(net(span))
""")
        self.assertNotIn("unknown_paths", source)
        checks = source["grid_checks"]
        self.assertEqual(checks["control_points"], 3)
        for row, i in enumerate((1, 3, 5)):
            self.assertEqual(checks[f"control_points.{row}"], 2)
            for j in range(2):
                path = f"control_points.{row}.{j}"
                self.assertEqual(checks[path + ".0"], ({"span": i / 4}, 0))
                self.assertEqual(checks[path + ".1"], ({}, j * 3))
                terms = ({"rise": .5}, {"span": .5}, {})[row]
                if j == 0:
                    terms["span"] = terms.get("span", 0) + .25
                self.assertEqual(checks[path + ".2"], (terms, 4 if row == 2 else 0))

    def test_notebook_grid_helper_enumerates_paired_dimensions(self):
        source = self.notebook_grid("""def net(xs, heights, step):
    return [[(x + i*step, j*5, h) for j in range(2)]
            for i, (x, h) in enumerate(zip(xs, heights, strict=True), start=1)]
body = make_bezier_surface_rface(net((0, span, 20), (rise, span, rise), span/4))
""")
        self.assertNotIn("unknown_paths", source)
        checks = source["grid_checks"]
        self.assertEqual(checks["control_points"], 3)
        for row, (scale, offset, height) in enumerate(((.25, 0, "rise"), (1.5, 0, "span"), (.75, 20, "rise"))):
            for j in range(2):
                path = f"control_points.{row}.{j}"
                self.assertEqual(checks[path + ".0"], ({"span": scale}, offset))
                self.assertEqual(checks[path + ".1"], ({}, j * 5))
                self.assertEqual(source["direct"][path + ".2"], height)

    def test_notebook_grid_helper_unpacks_rows_without_capturing_inputs(self):
        source = self.notebook_grid("""def net(rows, offsets, first):
    return tuple([(x, y, rise + i*span) for i, y in enumerate((0, 6), first)]
                 for (x, rise), [span, _] in zip(rows, offsets))
body = make_bezier_surface_rface(net(((0, span), (12, rise)), [(rise, 2), (span, 3)], -1))
""")
        self.assertNotIn("unknown_paths", source)
        checks = source["grid_checks"]
        for row, (height, step) in enumerate((("span", "rise"), ("rise", "span"))):
            self.assertEqual(checks[f"control_points.{row}.0.2"], ({height: 1, step: -1}, 0))
            self.assertEqual(checks[f"control_points.{row}.1.2"], ({height: 1}, 0))

    def test_nested_grid_slices_preserve_coordinate_and_weight_order(self):
        source = self.notebook_grid("""stations = ((0, rise), (span/2, 0), (span, span))
factors = [4, 1, 3, 2, 5, 6]
net = [[(x, rise*(j+1)/2, z) for x, z in stations[::-1]] for j in range(2)]
body = make_bezier_surface_rface(net, weights=[list(factors[-1:0:-2]) for j in range(2)])
""")
        self.assertNotIn("unknown_paths", source)
        checks = source["grid_checks"]
        for j in range(2):
            row = f"control_points.{j}"
            self.assertEqual(source["direct"][row + ".0.0"], "span")
            self.assertEqual(source["direct"][row + ".0.2"], "span")
            self.assertEqual(source["direct"][row + ".2.2"], "rise")
            self.assertEqual(checks[row + ".1.0"], ({"span": .5}, 0))
            self.assertEqual(checks[row + ".1.1"], ({"rise": (j + 1) / 2}, 0))
            self.assertEqual([checks[f"weights.{j}.{i}"] for i in range(3)], [({}, 6), ({}, 2), ({}, 1)])

    def test_transpose_sliced_grid_preserves_pole_and_weight_order(self):
        source = self.notebook_grid("""rows = [[(i, j, h) for j in range(3)] for i, h in enumerate((0, rise, span, 0))]
weights = ((1, 2, 3), (4, 5, 6))
body = make_bezier_surface_rface(list(zip(*rows[1:-1], strict=True)), weights=tuple(zip(*weights)))
""")
        checks = source["grid_checks"]
        self.assertEqual(checks["control_points"], 3)
        for i in range(3):
            for j, name in enumerate(("rise", "span")):
                path = f"control_points.{i}.{j}"
                self.assertEqual(checks[path + ".0"], ({}, j + 1))
                self.assertEqual(checks[path + ".1"], ({}, i))
                self.assertEqual(source["direct"][path + ".2"], name)
                self.assertEqual(checks[f"weights.{i}.{j}"], ({}, 3*j + i + 1))

    def test_signed_grid_indices_and_descending_range(self):
        source = self.notebook_grid("""levels = (rise, span)
body = make_bezier_surface_rface([[(levels[-1], levels[+0], levels[i]) for j in range(2)]
                                  for i in range(-1, -3, -1)])
""")
        for i, name in enumerate(("span", "rise")):
            for j in range(2):
                path = f"control_points.{i}.{j}"
                self.assertEqual([source["direct"][f"{path}.{k}"] for k in range(3)], ["span", "rise", name])

    def test_fixed_index_selects_one_cubic_pole(self):
        for target in ("(1, 1)", "selected"):
            with self.subTest(target=target):
                source = self.notebook_grid(f"""selected = (1, 1)
body = make_bezier_surface_rface([
    [(10*i, 10*j, rise if (i, j) == {target} else 0) for j in range(4)] for i in range(4)])
""")
                path = "control_points.1.1.2"
                self.assertEqual(source["refs"], {path: ["rise"]})
                self.assertEqual(source["direct"], {path: "rise"})
                for i in range(4):
                    for j in range(4):
                        terms = {"rise": 1} if (i, j) == (1, 1) else {}
                        self.assertEqual(source["grid_checks"][f"control_points.{i}.{j}.2"], (terms, 0))

    def test_fixed_iterator_indices_keep_surface_bindings(self):
        from cadflow.design import _CaptureReferences, _capture_inputs, _model_references

        cases = [
            ("""body = m.bezier_surface([
    [(x, j, rise if row == 1 else 0) for j in range(2)]
    for row, x in enumerate((0, span/3, 2*span/3, span))])
""", {"points.1.0.2": "rise", "points.3.1.0": "span"}),
            ("""body = m.bezier_surface([
    [(k, j, z if k != 0 else 0) for j in range(2)]
    for k, z in zip(range(4), (0, rise, drop, 0))])
""", {"points.1.0.2": "rise", "points.2.1.2": "drop"}),
        ]
        values = dict(span=12, rise=8, drop=8)
        parameters = [dict(name=name, value=value) for name, value in values.items()]
        with TemporaryDirectory() as tmp, cad.Model() as model:
            for index, (source, expected) in enumerate(cases):
                with self.subTest(source=source):
                    path = Path(tmp) / f"surface{index}.py"
                    path.write_text(source, encoding="utf8")
                    refs = _CaptureReferences(values, path)
                    namespace = dict(values, m=model, __name__="__main__")
                    inputs = _capture_inputs.set((refs.declared, str(path)))
                    capture = _model_references.set(refs)
                    try:
                        exec(compile(source, str(path), "exec"), namespace)
                    finally:
                        _model_references.reset(capture)
                        _capture_inputs.reset(inputs)
                    self.assertEqual(refs.controls, set())
                    record = cad.design_record(namespace["body"], names=namespace, parameters=parameters, references=refs)
                    node = record["nodes"][0]
                    self.assertNotIn("untraced_parameters", node)
                    for key, name in expected.items():
                        self.assertEqual(refs[0][1]["direct"][key], name)
                        self.assertEqual(node["parameter_refs"][key], [name])
                        self.assertEqual(node["direct_parameters"][key], name)

    def test_fixed_iterator_indices_preserve_dynamic_controls(self):
        from cadflow.design import _CaptureReferences

        cases = [
            ("[x if i == limit else 0 for i, x in enumerate((0, span))]", {"limit"}),
            ("[i if x else 0 for i, x in enumerate((0, span))]", {"span"}),
            ("[x if i else 0 for i, x in enumerate((0, 1), start=limit)]", {"limit"}),
            ("[x if i else 0 for i, x in zip((0, limit), (1, 2))]", {"limit"}),
            ("[x if limit else 0 for limit, x in enumerate((0, span))]", set()),
            ("[[x if i else 0 for i in (0, limit)] for i, x in enumerate((0, span))]", {"limit"}),
            ("[x for i, x in enumerate((0, span)) for i in (0, limit) if i]", {"limit"}),
            ("i = limit\n[x if i else 0 for i, x in enumerate((0, span))]\ny = 1 if i else 0", {"limit"}),
            ("enumerate = custom\n[x if i else 0 for i, x in enumerate((0, span))]", {"span"}),
            ("def f(zip):\n    return [x if i else 0 for i, x in zip(range(2), (0, span))]", {"span"}),
            ("from ops import *\n[x if i else 0 for i, x in zip(range(2), (0, span))]", {"span"}),
        ]
        with TemporaryDirectory() as tmp:
            for index, (source, expected) in enumerate(cases):
                with self.subTest(source=source):
                    path = Path(tmp) / f"controls{index}.py"
                    path.write_text(source, encoding="utf8")
                    self.assertEqual(_CaptureReferences({"span", "limit"}, path).controls, expected)

    def test_fixed_index_signed_comparisons_in_nested_helpers(self):
        source = self.notebook_grid("""def height(index, target, a, b):
    return a if index != target else b
def pole(i, j, target, a, b):
    h = height((i, j), target, a, b)
    return (i, j, h + 1 if -1 <= i < +1 and j >= 0 else h)
def net(target, a, b):
    return [[pole(i, j, target, a, b) for j in range(-1, 3)] for i in range(-2, 2)]
body = make_bezier_surface_rface(net((-1, +1), rise, span))
""")
        for row, i in enumerate(range(-2, 2)):
            for col, j in enumerate(range(-1, 3)):
                path = f"control_points.{row}.{col}.2"
                name = "span" if (i, j) == (-1, 1) else "rise"
                self.assertEqual(source["refs"][path], [name])
                self.assertEqual(source["grid_checks"][path], ({name: 1}, int(-1 <= i < 1 and j >= 0)))

    def test_fixed_index_rejects_unproven_conditions(self):
        for condition in ("i == limit", "(i, j) == (limit, 1)", "abs(i) == 1", "i == 0 or limit > 1"):
            with self.subTest(condition=condition):
                source = self.notebook_grid(f"""def net(limit, h):
    return [[(i, j, h if {condition} else 8) for j in range(4)] for i in range(4)]
body = make_bezier_surface_rface(net(span, rise))
""")
                self.assertNotIn("grid_checks", source)
                self.assertFalse(source["direct"])

    def test_fixed_index_does_not_rebind_arguments_or_turn_lists_into_tuples(self):
        for target in ("(rise, 1)", "[1, 1]", "list((1, 1))"):
            with self.subTest(target=target):
                source = self.notebook_grid(f"""def net(target, h):
    return [[(rise, j, h if (rise, j) == target else 8) for j in range(4)] for rise in range(4)]
body = make_bezier_surface_rface(net({target}, span))
""")
                self.assertNotIn("grid_checks", source)
                self.assertFalse(source["direct"])

    def test_fixed_index_never_replays_a_condition_call(self):
        source, count = self.notebook_grid("""calls = []
def choose(i):
    calls.append(i)
    return i
grid = [[(i, j, rise if choose(i) == j else span) for j in range(4)] for i in range(4)]
body = make_bezier_surface_rface(grid), len(calls)
""")
        self.assertEqual(count, 16)
        self.assertNotIn("grid_checks", source)
        self.assertFalse(source["direct"])

    def test_grid_reorientation_rejects_mutation_and_dynamic_selection(self):
        cases = [
            ("alias = rows\nalias.reverse()", "list(zip(*rows))"),
            ("alias = rows\nalias.reverse()", "[rows[-1], rows[-2]]"),
            ("", "list(zip(*rows, strict=rise > 0))"),
            ("", "list(zip(*rows[span-8:]))"),
            ("", "[rows[-rise+7], rows[-2]]"),
            ("", "[rows[i] for i in range(1, -1, 7-span)]"),
        ]
        for setup, grid in cases:
            with self.subTest(setup=setup, grid=grid):
                source = self.notebook_grid(f"""rows = [[(i, j, h) for j in range(2)] for i, h in enumerate((rise, span))]
{setup}
body = make_bezier_surface_rface({grid})
""")
                # A literal outer list can still prove its length and a separate fixed row.
                self.assertNotIn("control_points.0", source.get("grid_checks", {}))
                self.assertFalse(any(path.startswith("control_points.0.") for path in source["direct"]))

    def test_grid_reorientation_bounds_expansion_before_selecting_one_value(self):
        for expr in ("list(zip(range(2), range(65537, 0, -1)))[0][0]",
                     "list(zip(*[row for i in range(300)]))[0][0]"):
            with self.subTest(expr=expr):
                source = self.notebook_grid(f"""def net(h):
    row = tuple(range(1024))
    x = {expr}
    return [[(i+x, j, h) for j in range(2)] for i in range(2)]
body = make_bezier_surface_rface(net(rise))
""")
                self.assertNotIn("grid_checks", source)
                self.assertIn("control_points", source["unknown_paths"])

    def test_grid_slices_reject_dynamic_indices_and_mutation(self):
        for setup, selection in (("step = -1", "[::step]"), ("", "[rise-8:]"),
                                 ("", "[:span]"), ("levels.reverse()", "[::-1]")):
            with self.subTest(setup=setup, selection=selection):
                source = self.notebook_grid(f"""levels = [rise, span]
{setup}
net = [[(i, j, h) for i, h in enumerate(levels{selection})] for j in range(2)]
body = make_bezier_surface_rface(net)
""")
                self.assertNotIn("grid_checks", source)
                self.assertFalse(source["direct"])

    def test_equal_input_values_cannot_hide_reordered_slice_copies(self):
        for selection in ("levels[::-1]", "levels[:]", "levels[::-1] if True else levels", "levels if False else list(levels)"):
            with self.subTest(selection=selection):
                source = self.notebook_grid(f"""def swap(items):
    items.reverse()
levels = [rise, span]
copy = {selection}
swap(copy)
net = [[(i, j, h) for i, h in enumerate(copy)] for j in range(2)]
body = make_bezier_surface_rface(net)
""")
                self.assertNotIn("grid_checks", source)
                self.assertFalse(source["direct"])

    def test_notebook_grid_helper_rejects_unproven_enumeration(self):
        cell = """def net(width):
    levels = [rise, width]
    {setup}
    return [[(x+i, j, h) for j in range(2)] for i, (x, h) in {items}]
body = make_bezier_surface_rface(net(span))
"""
        pairs = "zip(range(2), levels)"
        items = f"enumerate({pairs}, start=1)"
        shadow = "def enumerate(values, start):\n    return [(start, p) for p in reversed(list(values))]\n"
        cases = [
            cell.format(setup="", items=f"enumerate({pairs}, start=width)"),
            cell.format(setup="", items=f"enumerate({pairs}, True)"),
            cell.format(setup="saved = " + items, items="saved"),
            cell.format(setup="saved = " + pairs, items="enumerate(saved)"),
            cell.format(setup="levels.reverse()", items=items),
            cell.format(setup="", items="enumerate(zip(range(65537), levels))"),
            cell.replace("(x, h)", "(x, *h)").replace("j, h)", "j, h[0])").format(setup="", items=items),
            shadow + cell.format(setup="", items=items),
        ]
        for code in cases:
            with self.subTest(code=code):
                source = self.notebook_grid(code)
                self.assertIn("control_points", source["unknown_paths"])
                self.assertNotIn("grid_checks", source)

    def test_notebook_grid_helper_rejects_unproven_zip_sources(self):
        cell = """def net(width):
    levels = [rise, width]
    {setup}
    return [[(i, j, h) for j in range(2)] for i, h in {pairs}]
body = make_bezier_surface_rface(net(span))
"""
        pairs = "zip(range(2), levels)"
        shadow = "def zip(a, b):\n    return [(0, b[1]), (1, b[0])]\n"
        escape = "def expose(items):\n    items.reverse()\n"
        cases = [
            cell.format(setup="levels = [width, rise]", pairs=pairs),
            cell.format(setup="other = levels", pairs=pairs),
            cell.format(setup="pairs = " + pairs, pairs="pairs"),
            cell.format(setup="", pairs="zip(range(2), levels, strict=width > 0)"),
            escape + cell.format(setup="unused = expose(levels)", pairs=pairs),
            shadow + cell.format(setup="", pairs=pairs),
        ]
        for code in cases:
            with self.subTest(code=code):
                source = self.notebook_grid(code)
                self.assertIn("control_points", source["unknown_paths"])
                self.assertNotIn("grid_checks", source)

    def test_zip_cannot_reuse_equal_levels_after_bound_method_escape(self):
        source = self.notebook_grid("""levels = [rise, span]
flip = levels.reverse
flip()
body = make_bezier_surface_rface([[(i, j, h) for j in range(2)] for i, h in zip(range(2), levels)])
""")
        self.assertFalse(source["direct"])
        self.assertNotIn("grid_checks", source)
        self.assertIn("control_points", source["unknown_paths"])

    def test_zip_rejects_equal_levels_escaped_through_arguments(self):
        cases = [
            ("", "[levels]", "xs[0]"),
            ("", "*[levels]", "xs"),
            ("", "xs=(levels,)", "xs[0]"),
            ("", '{"k": levels}', 'xs["k"]'),
            ("", '**{**{"xs": [*(levels,)]}}', "xs[0]"),
            ('options = {"xs": levels}', "**options", "xs"),
            ("", "list([levels])", "xs[0]"),
            ("", "levels if rise == span else []", "xs"),
            ("", "[] if rise != span else levels", "xs"),
        ]
        for setup, argument, target in cases:
            with self.subTest(argument=argument):
                source = self.notebook_grid(f"""def expose(xs):
    {target}.reverse()
levels = [rise, span]
{setup}
expose({argument})
body = make_bezier_surface_rface([[(i, j, h) for j in range(2)] for i, h in zip(range(2), levels)])
""")
                self.assertFalse(source["direct"])
                self.assertNotIn("grid_checks", source)
                self.assertIn("control_points", source["unknown_paths"])

    def test_zip_preserves_levels_when_only_scalars_or_copies_escape(self):
        source = self.notebook_grid("""def expose(xs):
    xs.reverse()
levels = [rise, span]
expose([levels[0], {levels[1]}, (*levels,), {"k": sum(levels)}, [*levels]])
expose([*{"k": levels}])
expose(list(levels))
expose(list(zip(range(2), levels)))
options = {"xs": [levels[0] if levels else sum(levels)]}
expose(**options)
len([levels])
body = make_bezier_surface_rface([[(i, j, h) for j in range(2)] for i, h in zip(range(2), levels)])
""")
        self.assertNotIn("unknown_paths", source)
        self.assertEqual(source["direct"]["control_points.0.0.2"], "rise")
        self.assertEqual(source["direct"]["control_points.1.0.2"], "span")

    def test_notebook_grid_does_not_replay_stored_or_shadowed_zip(self):
        stored = """pairs = zip(range(3), (rise, span, rise))
next(pairs)
body = make_bezier_surface_rface([[(i, j, h) for j in range(2)] for i, h in pairs])
"""
        shadowed = """def build():
    zip = lambda a, b: [(0, b[1]), (1, b[0])]
    rows = [[(i, j, h) for j in range(2)] for i, h in zip(range(2), (rise, span))]
    del zip
    return make_bezier_surface_rface(rows)
body = build()
"""
        enumerated = """rows = enumerate(zip(range(3), (rise, span, rise)), start=1)
next(rows)
body = make_bezier_surface_rface([[(x+i, j, h) for j in range(2)] for i, (x, h) in rows])
"""
        for code in (stored, shadowed, enumerated):
            with self.subTest(code=code):
                source = self.notebook_grid(code)
                self.assertNotIn("grid_checks", source)
                self.assertFalse(source["direct"])

    def test_notebook_grid_helper_rejects_unproven_globals(self):
        cell = """def net(width):
    return [[(i*width, j*rise, 0) for j in range(2)] for i in range(2)]
body = make_bezier_surface_rface(net(span))
"""
        cases = [
            (cell.replace("j*rise", "j*hidden"), {}),
            (cell.replace("j*rise", "j*abs(rise)"), {}),
            ("rise = span\n" + cell, {}),
            ("rise = span\n" + cell, {"saved": cell}),
            ("span = rise\n" + cell, {}),
            ("globals()['rise'] = span\n" + cell, {}),
            (cell.replace("body =", "net = net\nbody ="), {}),
            (cell, {"extra": "\n@app.cell\ndef _():\n    rise = span\n"}),
            (cell, {"extra": "\nrise = 8\n"}),
            (cell, {"extra": "\nfrom other import *\n"}),
            (cell, {"extra": "\n@app.cell\ndef _(other):\n    net = other\n"}),
            (cell, {"saved": cell.replace("j*rise", "j*span")}),
            (cell, {"recognized": False}),
        ]
        for code, options in cases:
            with self.subTest(code=code, options=options):
                source = self.notebook_grid(code, **options)
                self.assertIn("control_points", source["unknown_paths"])
                self.assertNotIn("grid_checks", source)

    def test_indirect_writes_through_call_arguments_and_stored_rows(self):
        refs = []

        def raise_row(row):
            row[0] = (row[0][0], 0, DROP)
            return row

        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            original = [[(i, j, RISE) for j in range(2)] for i in range(2)]
            bezier_surface([raise_row(r) for r in original])
            bezier_surface(original)

            indexed = [[(i, j, RISE) for j in range(2)] for i in range(2)]
            named = {}
            named["first"] = indexed[0]
            named["first"][0] = (0, 0, DROP)
            bezier_surface(indexed)

            appended = [[(i, j, RISE) for j in range(2)] for i in range(2)]
            pairs = []
            pairs.append((appended[0], DROP))
            for edge, height in pairs:
                edge[0] = (0, 0, height)
            bezier_surface(appended)
        for (patch, source), kind in zip(refs[1:], ("comprehension", "dict", "append"), strict=True):
            with self.subTest(kind=kind):
                node = patch.design_record(parameters=PARAMETERS, references=[(patch, source)])["nodes"][0]
                names = node["parameter_refs"].get("points.0.0.2", []) + node.get("untraced_parameters", [])
                self.assertIn("DROP", names)
                self.assertFalse(node.keys() & {"direct_parameters", "parameter_scales", "parameter_affines"})

    def test_numeric_positions_do_not_escape(self):
        refs = []

        def hole(x, y=0):
            return translate(base, x, y, DROP)

        with cad.Model() as model:
            translate = traced(model.translate, refs)
            base = model.box(1, 1, 1)
            holes = [[10, 20], [90, 20]]
            for x, y in holes:
                hole(x, y)
            signs = [-1, 1]
            xs = [s*PITCH/2 for s in signs]
            for offset in xs:
                hole(offset)
        for i, (shape, source) in enumerate(refs):
            with self.subTest(i=i):
                node = shape.design_record(parameters=PARAMETERS, references=[(shape, source)])["nodes"][-1]
                self.assertNotIn("untraced_parameters", node)
                self.assertEqual(node["direct_parameters"], {"z": "DROP"})
                if i >= 2:
                    self.assertEqual(node["parameter_refs"]["x"], ["PITCH"])

    def test_scalar_arguments_do_not_mutate_their_lists(self):
        refs = []
        with cad.Model() as model:
            box = traced(model.box, refs)
            dims = [PITCH, DROP, 6]
            box(dims[0], dims[1], dims[2])

            def stock(width):
                return box(width, 3, RISE)

            widths = [PITCH, DROP]
            for width in widths:
                stock(width)
        for shape, source in refs:
            node = shape.design_record(parameters=PARAMETERS, references=[(shape, source)])["nodes"][0]
            self.assertNotIn("untraced_parameters", node)
            self.assertIn("PITCH", node["parameter_refs"]["width"])

    def test_mutated_formals_and_indirect_rows(self):
        refs = []
        def bump(row, *rest):
            row[0] = (0, 0, DROP)

        def change_rows(poles):
            for row in poles:
                row[0] = (row[0][0], 0, DROP)
            return bezier_surface(poles)

        def escape_row(poles):
            bump(poles[0])
            return bezier_surface(poles)

        def escape_grid(poles):
            replace(poles)
            return bezier_surface(poles)

        def replace(poles):
            bump(poles[0])

        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            a = [[(i, j, RISE) for j in range(2)] for i in range(2)]
            change_rows(a)
            b = [[(i, j, RISE) for j in range(2)] for i in range(2)]
            escape_row(b)
            c = [[(i, j, RISE) for j in range(2)] for i in range(2)]
            escape_grid(c)
            zipped = [[(i, j, RISE) for j in range(2)] for i in range(2)]
            for strip, height in zip(zipped, (DROP, RISE)):
                strip[0] = (strip[0][0], 0, height)
            bezier_surface(zipped)
            ends = [[(i, j, RISE) for j in range(2)] for i in range(2)]
            for end in (ends[0], ends[-1]):
                end[0] = (end[0][0], 0, DROP)
            bezier_surface(ends)
            cloned = [[(i, j, RISE) for j in range(2)] for i in range(2)]
            strips = [r for r in cloned]
            strips[0][0] = (0, 0, DROP)
            bezier_surface(cloned)
            first, second = [(0, 0, RISE), (0, 1, 0)], [(1, 0, 0), (1, 1, 0)]
            named = [first, second]
            bump(named[0])
            bezier_surface(named)
            spread = [[(i, j, RISE) for j in range(2)] for i in range(2)]
            bump(*spread)
            bezier_surface(spread)
        kinds = ("formal", "formal row", "formal grid", "zip", "ends", "copy", "named", "starred")
        for (shape, source), kind in zip(refs, kinds, strict=True):
            with self.subTest(kind=kind):
                node = shape.design_record(parameters=PARAMETERS, references=[(shape, source)])["nodes"][0]
                self.assertIn("DROP", node.get("untraced_parameters", []) + node["parameter_refs"].get("points.0.0.2", []))
                self.assertFalse(node.keys() & {"direct_parameters", "parameter_scales", "parameter_affines"})

    def test_mutations_cannot_reuse_equal_initial_poles(self):
        def bump(row):
            row[0][2] = DROP

        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            enumerated = [[[i, j, RISE] for j in range(2)] for i in range(2)]
            for _, row in enumerate(enumerated):
                row[0] = [row[0][0], 0, DROP]
            bezier_surface(enumerated)
            nested = [[[i, j, RISE] for j in range(2)] for i in range(2)]
            for strip in nested:
                for pole in strip:
                    pole[2] = DROP
            bezier_surface(nested)
            sliced = [[[i, j, RISE] for j in range(2)] for i in range(2)]
            edge = sliced[0]
            edge[0] = [0, 0, DROP]
            bezier_surface(sliced)
            copied = [[[i, j, RISE] for j in range(2)] for i in range(2)]
            rows = list(copied)
            rows[0][0][2] = DROP
            bezier_surface(copied)
            escaped = [[[i, j, RISE] for j in range(2)] for i in range(2)]
            bump(escaped[0])
            bezier_surface(escaped)
            wrapped = tuple([[i, j, RISE] for j in range(2)] for i in range(2))
            first = wrapped[0]
            first[0][2] = DROP
            bezier_surface(wrapped)
            deleted = [[(0, 0, RISE), (0, 1, 0)], [(0, 0, DROP), (0, 1, 0)], [(1, 0, 0), (1, 1, 0)]]
            del deleted[0]
            bezier_surface(deleted)
        kinds = ("enumerate", "nested", "edge", "copy", "opaque", "tuple", "delete")
        for (shape, source), kind in zip(refs, kinds, strict=True):
            with self.subTest(kind=kind):
                node = shape.design_record(parameters=PARAMETERS, references=[(shape, source)])["nodes"][0]
                names = node["parameter_refs"].get("points.0.0.2", []) + node.get("untraced_parameters", [])
                self.assertIn("DROP", names)
                self.assertFalse(node.keys() & {"direct_parameters", "parameter_scales", "parameter_affines"})

    def test_centered_scaled_and_forwarded_zero_terms(self):
        refs = []
        def build(pitch):
            grid = [[((i-1)*pitch, i*pitch + j*.3, pitch/2*i + DROP) for j in range(2)] for i in range(3)]
            return bezier_surface(grid)

        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            patch = build(PITCH)
        node = patch.design_record(parameters=PARAMETERS, references=refs)["nodes"][0]
        self.assertNotIn("points.1.0.0", node["parameter_refs"])
        self.assertNotIn("points.0.1.1", node["parameter_refs"])
        self.assertEqual(node["parameter_refs"]["points.0.0.2"], ["DROP"])
        self.assertEqual(node["parameter_scales"]["points.0.0.2"]["constant"], 1)
        self.assertEqual(node["parameter_combinations"]["points.2.0.2"]["terms"][1]["scale"], 1)

    def test_centered_helper_proves_equal_scales_without_matching_samples(self):
        def stations(span, rise, drop):
            middle = span / 2
            return [[(i*span/4-middle+9, j*3, rise/2-drop/2+i) for j in range(2)] for i in range(5)]

        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            bezier_surface(stations(PITCH, RISE, DROP))
        source = refs[0][1]
        self.assertNotIn("points.2.0.0", source["refs"])
        self.assertEqual(source["grid_checks"]["points.2.0.0"], ({}, 9))
        self.assertEqual(source["affines"]["points.3.1.0"], (.25, 9))
        self.assertEqual(set(source["refs"]["points.2.0.2"]), {"DROP", "RISE"})

        from cadflow.design import _linear
        import ast
        for expression in ("p*3/6 - p/2", "p*9007199254740993/9007199254740992 - p"):
            self.assertIn("p", _linear(ast.parse(expression, mode="eval").body, prune_zero=True)[0])

    def test_helper_expansion_is_bounded_even_for_small_output_grids(self):
        def shared(h):
            a = h+h+h+h
            b = a+a+a+a
            c = b+b+b+b
            d = c+c+c+c
            e = d+d+d+d
            f = e+e+e+e
            return [[(i, j, f) for j in range(2)] for i in range(2)]

        def wrapped(h):
            a = (h+h+h+h,)
            b = (a[0]+a[0]+a[0]+a[0],)
            c = (b[0]+b[0]+b[0]+b[0],)
            d = (c[0]+c[0]+c[0]+c[0],)
            e = (d[0]+d[0]+d[0]+d[0],)
            f = (e[0]+e[0]+e[0]+e[0],)
            return [[(i, j, f[0]) for j in range(2)] for i in range(2)]

        def lazy(h):
            unused = range(10_000_000)
            return [[(i, j, h) for j in range(2)] for i in range(2)]

        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            bezier_surface(shared(RISE))
            bezier_surface(wrapped(RISE))
            bezier_surface(lazy(RISE))
        self.assertEqual(len(refs), 3)
        for _, source in refs:
            self.assertIn("points", source["unknown_paths"])
            self.assertNotIn("grid_checks", source)

    def test_symbolic_zero_terms_and_weights(self):
        with cad.GraphSession():
            pitch = cad.var("pitch", 9)
            height = cad.var("height", 3)
            weight = cad.var("weight", 2)
            grid = [[(i*pitch + j*.3, j*10, i*pitch + height) for j in range(2)] for i in range(2)]
            patch = cad.make_bezier_surface_rface(grid, weights=[[weight, 1], [1, 1]])
        node = cad.design_record(patch)["nodes"][0]
        self.assertEqual(node["parameter_refs"].get("weights.0.0"), ["weight"])
        self.assertEqual(node["direct_parameters"]["weights.0.0"], "weight")
        self.assertNotIn("control_points.0.1.0", node["parameter_refs"])
        self.assertEqual(node["parameter_refs"]["control_points.0.0.2"], ["height"])
        self.assertIn("control_points.0.0.2", node["parameter_scales"])

    def test_bspline_script_weight_comprehension_shares_input_with_poles(self):
        refs = []
        with cad.GraphSession():
            make_bspline_surface_rface = traced(cad.make_bspline_surface_rface, refs)
            grid = [[(i, j, DROP + 1) for j in range(3)] for i in range(2)]
            weights = [[DROP, DROP / 2, (i + 1) * DROP / 4] for i in range(2)]
            patch = make_bspline_surface_rface(
                grid, u_degree=1, v_degree=2, u_knots=[0, 1], v_knots=[0, 1],
                u_mults=[2, 2], v_mults=[3, 3], weights=weights)
        node, = cad.design_record(patch, parameters=PARAMETERS, references=refs)["nodes"]
        self.assertEqual(node["direct_parameters"], {f"weights.{i}.0": "DROP" for i in range(2)})
        for i in range(2):
            self.assertEqual(node["parameter_scales"][f"weights.{i}.1"],
                             dict(parameter="DROP", op="divide", constant=2))
            self.assertEqual(node["parameter_scales"][f"weights.{i}.2"],
                             dict(parameter="DROP", op="multiply", constant=(i + 1) / 4))
        self.assertEqual(node["parameter_affines"], {
            f"control_points.{i}.{j}.2": dict(parameter="DROP", scale=1, offset_mm=1)
            for i in range(2) for j in range(3)})

    def test_bspline_weight_grid_shares_raw_and_symbolic_script_input(self):
        refs = []
        with cad.GraphSession():
            make_bspline_surface_rface = traced(cad.make_bspline_surface_rface, refs)
            w = cad.var("DROP", DROP, unit="1")
            grid = [[(i, j, 0) for j in range(3)] for i in range(2)]
            weights = [[value * (j + 1) / 4 for j in range(3)] for value in (DROP, w)]
            patch = make_bspline_surface_rface(
                grid, u_degree=1, v_degree=2, u_knots=[0, 1], v_knots=[0, 1],
                u_mults=[2, 2], v_mults=[3, 3], weights=weights)
        node, = cad.design_record(patch, parameters=PARAMETERS, references=refs)["nodes"]
        expected = {f"weights.{i}.{j}": dict(parameter="DROP", op="multiply", constant=(j + 1) / 4)
                    for i in range(2) for j in range(3)}
        self.assertEqual(node["parameter_refs"], {path: ["DROP"] for path in expected})
        self.assertEqual(node["parameter_scales"], expected)
        self.assertNotIn("untraced_parameters", node)

    def test_bezier_weight_scales_use_dimensionless_canonical_values(self):
        with cad.GraphSession():
            ratio = cad.var("ratio", 50, unit="%")
            grid = [[(i, j, 0) for j in range(3)] for i in range(2)]
            weights = [[ratio, ratio / 2, ratio * (i + 1) / 4] for i in range(2)]
            patch = cad.make_bezier_surface_rface(grid, weights=weights)
        node, = cad.design_record(patch)["nodes"]
        self.assertEqual(node["params"]["weights"], [[.5, .25, .125], [.5, .25, .25]])
        self.assertEqual(node["direct_parameters"], {f"weights.{i}.0": "ratio" for i in range(2)})
        for i in range(2):
            self.assertEqual(node["parameter_scales"][f"weights.{i}.1"],
                             dict(parameter="ratio", op="divide", constant=2))
            self.assertEqual(node["parameter_scales"][f"weights.{i}.2"],
                             dict(parameter="ratio", op="multiply", constant=(i + 1) / 4))

    def test_weight_projection_requires_a_literal_angle(self):
        with cad.GraphSession():
            tension = cad.var("Tension", 1.2)
            angle = cad.var("Angle", .47)
            grid = [[(0, 0, 0), (0, 8, 2)], [(9, 0, 3), (9, 8, 1)]]
            weights = [[tension * cad.cos(.47), tension],
                       [tension * cad.cos(angle), tension * cad.cos(tension)]]
            patch = cad.make_bezier_surface_rface(grid, weights=weights)
        node, = cad.design_record(patch)["nodes"]
        self.assertEqual(node["direct_parameters"], {"weights.0.1": "Tension"})
        self.assertEqual(node["parameter_scales"], {
            "weights.0.0": dict(parameter="Tension", op="multiply", constant=cad.cos(.47).evaluate())})
        self.assertEqual(set(node["parameter_refs"]["weights.1.0"]), {"Tension", "Angle"})
        self.assertEqual(node["parameter_refs"]["weights.1.1"], ["Tension"])

    def test_weight_rules_require_constant_factors_and_dimensionless_inputs(self):
        refs = []
        with cad.GraphSession():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            w = cad.var("DROP", DROP)
            grid = [[(i, j, RISE) for j in range(4)] for i in range(2)]
            weights = [[w, w * DROP, w / DROP, w + 1],
                       [RISE, DROP * PITCH, 64 / DROP, 8]]
            patch = make_bezier_surface_rface(grid, weights=weights)
        node, = cad.design_record(patch, parameters=PARAMETERS, references=refs)["nodes"]
        self.assertEqual(node["direct_parameters"], {"weights.0.0": "DROP"})
        self.assertEqual(node["parameter_scales"], {
            f"control_points.{i}.{j}.2": dict(parameter="RISE", op="divide", constant=10)
            for i in range(2) for j in range(4)})
        self.assertNotIn("parameter_affines", node)
        self.assertNotIn("parameter_combinations", node)
        paths = node["parameter_refs"]
        for j in range(4):
            self.assertEqual(paths[f"weights.0.{j}"], ["DROP"])
        self.assertEqual(paths["weights.1.0"], ["RISE"])
        self.assertEqual(set(paths["weights.1.1"]), {"DROP", "PITCH"})
        self.assertEqual(paths["weights.1.2"], ["DROP"])
        self.assertNotIn("weights.1.3", paths)

    def test_weight_selection_cannot_be_proven_by_equal_values(self):
        refs = []
        with cad.GraphSession():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            w = cad.var("PITCH", PITCH)
            grid = [[(i, j, 0) for j in range(2)] for i in range(2)]
            weights = [[w if PITCH == 12 else 12 for j in range(2)] for i in range(2)]
            patch = make_bezier_surface_rface(grid, weights=weights)
        node, = cad.design_record(patch, parameters=PARAMETERS, references=refs)["nodes"]
        self.assertEqual(node["parameter_refs"], {f"weights.{i}.{j}": ["PITCH"] for i in range(2) for j in range(2)})
        self.assertFalse(node.keys() & {"direct_parameters", "parameter_scales", "parameter_affines",
                                        "parameter_combinations"})

    def test_multiline_call_and_shadowed_comprehension_target(self):
        refs = []
        with cad.GraphSession():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            grid = [[(i, j, RISE if upper else DROP) for j in range(2)] for i, upper in enumerate((True, False))]
            patch = make_bezier_surface_rface(
                control_points=grid
            )
        node = cad.design_record(patch, parameters=PARAMETERS, references=refs)["nodes"][0]
        self.assertNotIn("untraced_parameters", node)
        self.assertEqual(node["direct_parameters"]["control_points.1.1.2"], "DROP")
        self.assertEqual(node["parameter_scales"]["control_points.0.1.2"]["parameter"], "RISE")

    def test_exact_surface_slopes_are_source_bound_and_consumed_once(self):
        from inspect import getsource
        from textwrap import dedent
        from cadflow.design import _CaptureReferences

        def build():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            alias = PITCH
            height = 2 * alias / 3
            return make_bezier_surface_rface([
                [(0, 0, height), (0, 4, height - 4)],
                [(2, 0, PITCH * (2 / 3)), (2, 4, PITCH * 0.6666666666666666)],
                [(4, 0, -5 + 1.125 * (alias - 7) / 5.5), (4, 4, (2 * alias) / 4)],
                [(6, 0, 4 - 2 * alias / 3), (6, 4, alias * 0.9166666666666666 / 3)],
                [(8, 0, alias / 3 * 5), (8, 4, 1 + alias / 9007199254740993)],
            ])

        with TemporaryDirectory() as tmp, cad.GraphSession():
            entry = Path(tmp) / "surface.py"
            entry.write_text(dedent(getsource(build)), encoding="utf8")
            refs = _CaptureReferences({"PITCH"}, entry)
            body = build()

        def snapshot(unit):
            return cad.design_record(body, parameters=[dict(name="PITCH", value=PITCH, unit=unit)], references=refs)

        record = snapshot("mm")
        node = record["nodes"][0]
        scales = node["parameter_scales"]
        for i, j in ((0, 0), (1, 0), (1, 1)):
            self.assertEqual(scales[f"control_points.{i}.{j}.2"], dict(parameter="PITCH", op="multiply", constant=2/3))
        self.assertEqual(node["parameter_affines"]["control_points.0.1.2"],
                         dict(parameter="PITCH", scale=2/3, offset_mm=-4))
        self.assertNotEqual(scales["control_points.4.0.2"]["constant"], 5/3)
        self.assertIn("control_points.4.1.2", node["parameter_affines"])
        expected = [dict(node=node["id"], path=f"control_points.{i}.{j}.2", parameter="PITCH",
                         numerator=n, denominator=d) for i, j, n, d in
                    ((0, 0, 2, 3), (0, 1, 2, 3), (2, 0, 9, 44), (3, 0, -2, 3))]
        self.assertCountEqual(refs.take_exact_slopes(body, record), expected)
        self.assertIsNone(refs.take_exact_slopes(body, record))
        record = snapshot("cm")
        self.assertIn(dict(expected[0], numerator=1, denominator=15), refs.take_exact_slopes(body, record))
        record = snapshot("mm")
        self.assertIsNone(refs.take_exact_slopes(body, record.copy()))
        self.assertIsNone(refs.take_exact_slopes(body, record))
        record = snapshot("mm")
        self.assertIsNone(refs.take_exact_slopes(object(), record))
        record = snapshot("mm")
        refs.control_analysis_revision = 1
        self.assertIsNone(refs.take_exact_slopes(body, record))
        refs.control_analysis_revision = 2
        refs.analysis_revision = 3
        record = snapshot("mm")
        self.assertIsNone(refs.take_exact_slopes(body, record))

    def test_source_slope_rejects_unsupported_operations(self):
        import ast
        from cadflow.design import _source_slope

        for expression in ("~x", "x // 3", "x * (2 ** 3)", "abs(x)", "x * y", "x / y"):
            with self.subTest(expression=expression):
                self.assertIsNone(_source_slope(ast.parse(expression, mode="eval").body, "x"))

    def test_exact_slopes_follow_verified_combination_terms_and_binary_units(self):
        from inspect import getsource
        from textwrap import dedent
        from cadflow.design import _CaptureReferences

        def build():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            span = PITCH
            mixed = (2 * span - RISE) / 3
            return make_bezier_surface_rface([
                [(0, 0, mixed + 4), (0, 4, PITCH / 3)],
                [(2, 0, RISE * (2 / 3) + span / 5), (2, 4, RISE * 0.6666666666666666 + span / 5)],
                [(4, 0, 25.4 * 2 * DROP / 5 + RISE / 3), (4, 4, 25.4 * 2 * DROP / 3)],
                [(6, 0, RISE * span / 3), (6, 4, RISE / (span + 1))],
            ])

        with TemporaryDirectory() as tmp, cad.GraphSession():
            entry = Path(tmp) / "surface.py"
            entry.write_text(dedent(getsource(build)), encoding="utf8")
            refs = _CaptureReferences({"PITCH", "RISE", "DROP"}, entry)
            body = build()

        parameters = [dict(name="PITCH", value=PITCH), dict(name="RISE", value=RISE), dict(name="DROP", value=DROP, unit="in")]
        record = cad.design_record(body, parameters=parameters, references=refs)
        node = record["nodes"][0]
        self.assertEqual(node["parameter_scales"]["control_points.0.1.2"],
                         dict(parameter="PITCH", op="divide", constant=3))
        mixed = node["parameter_combinations"]["control_points.0.0.2"]
        self.assertEqual(mixed["offset_mm"], 4)
        self.assertCountEqual(mixed["terms"], [dict(parameter="PITCH", scale=2/3), dict(parameter="RISE", scale=-1/3)])
        slopes = refs.take_exact_slopes(body, record)
        self.assertCountEqual([(s["path"], s["parameter"], s["numerator"], s["denominator"]) for s in slopes], [
            ("control_points.0.0.2", "PITCH", 2, 3), ("control_points.0.0.2", "RISE", -1, 3),
            ("control_points.1.0.2", "PITCH", 1, 5), ("control_points.1.1.2", "PITCH", 1, 5),
            ("control_points.2.0.2", "DROP", 2, 5), ("control_points.2.0.2", "RISE", 1, 3),
        ])
        self.assertNotEqual(node["parameter_scales"]["control_points.2.1.2"]["constant"], 2/3)

    def test_entire_grid_must_match_captured_source(self):
        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            bezier_surface([[(0, 0, DROP), (0, 1, 0)], [(1, 0, 0), (1, 1, PITCH)]])
            for grid in (
                [[(0, 0, DROP), (0, 1, 1)], [(1, 0, 0), (1, 1, PITCH)]],
                [[(0, 0, DROP), (0, 1, 0)], [(1, 0, 0), (1, 1, PITCH)], [(2, 0, 0), (2, 1, 0)]],
                [[(0, 0, DROP), (0, 1, 0)], [(1, 0, 0), (1, 1, PITCH+1)]],
            ):
                patch = model.bezier_surface(grid)
                node = patch.design_record(parameters=PARAMETERS, references=[(patch, refs[0][1])])["nodes"][0]
                self.assertIn("DROP", node.get("untraced_parameters", []))
                self.assertNotIn("direct_parameters", node)

    def test_surface_rejects_partial_graph_derivative_of_wrapped_slider(self):
        refs = []
        with cad.GraphSession():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            h = cad.var("DROP", DROP)
            span = cad.var("PITCH", PITCH)
            patch = make_bezier_surface_rface([
                [(0, 0, h / 3 + DROP / 3), (0, 1, h / 3 + 2)],
                [(1, 0, h / 3 + DROP / 3 + span), (1, 1, h / 3 + span)],
                [(2, 0, h / 3 + DROP * DROP), (2, 1, h)],
                [(3, 0, h / 3 - DROP / 3), (3, 1, h / 3)],
            ])
            opaque = make_bezier_surface_rface([
                [(0, 0, h / 3 + math.sin(DROP)), (0, 1, 2 * h)],
                [(1, 0, 0), (1, 1, 0)],
            ])
        node, = cad.design_record(patch, parameters=PARAMETERS, references=refs)["nodes"]
        other, = cad.design_record(opaque, parameters=PARAMETERS, references=refs)["nodes"]
        for surface, i in [(node, i) for i in range(4)] + [(other, 0)]:
            path = f"control_points.{i}.0.2"
            with self.subTest(path=path, opaque=surface is other):
                self.assertIn("DROP", surface["parameter_refs"][path])
                for field in ("direct_parameters", "parameter_scales", "parameter_affines", "parameter_combinations"):
                    self.assertNotIn(path, surface.get(field, {}))
        self.assertNotIn("untraced_parameters", node)
        self.assertEqual(node["parameter_affines"]["control_points.0.1.2"],
                         dict(parameter="DROP", scale=1/3, offset_mm=2))
        self.assertCountEqual(node["parameter_combinations"]["control_points.1.1.2"]["terms"],
                              [dict(parameter="DROP", scale=1/3), dict(parameter="PITCH", scale=1)])
        self.assertEqual(node["direct_parameters"]["control_points.2.1.2"], "DROP")
        self.assertEqual(node["parameter_scales"]["control_points.3.1.2"], dict(parameter="DROP", op="divide", constant=3))
        self.assertEqual(other["parameter_scales"]["control_points.0.1.2"], dict(parameter="DROP", op="multiply", constant=2))

    def test_symbolic_append_does_not_broadcast_to_literals(self):
        refs = []
        with cad.GraphSession():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            height = cad.var("DROP", DROP)
            grid = []
            for i in range(2):
                grid.append([(i, 0, height), (i, 1, 0)])
            patch = make_bezier_surface_rface(grid)
        node = cad.design_record(patch, parameters=PARAMETERS, references=refs)["nodes"][0]
        self.assertEqual(node["parameter_refs"], {f"control_points.{i}.0.2": ["DROP"] for i in range(2)})
        self.assertNotIn("untraced_parameters", node)

    def test_appended_grid_and_row_cannot_hide_partial_symbolic_derivatives(self):
        refs = []
        with cad.GraphSession():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            h = cad.var("DROP", DROP)
            renamed = cad.var("Height", DROP)
            grid, row, pure, mixed = [], [], [], []
            for i in range(2):
                grid.append([(h+i, h, h/3 + DROP/3), (h+i, h+1, h)])
                row.append((h, h+i, h/3 + DROP/3))
                pure.append([(h+i, h, h/3 + 2), (h+i, h+1, h)])
                mixed.append([(renamed+i, renamed, renamed/3 + DROP/3), (renamed+i, renamed+1, renamed)])
            make_bezier_surface_rface(grid)
            make_bezier_surface_rface([row, [(h+1, h, h), (h+1, h+1, h)]])
            make_bezier_surface_rface(pure)
            make_bezier_surface_rface(mixed)
        for (_, source), prefix in zip(refs, ("control_points", "control_points.0")):
            self.assertEqual(source["refs"][prefix], ["DROP"])
            self.assertNotIn("control_points.0.0.2", source["refs"])
            self.assertNotIn(prefix, source.get("symbolic_inputs", {}))
        whole, partial, symbolic, aliased = [
            cad.design_record(patch, parameters=PARAMETERS, references=[(patch, source)])["nodes"][0]
            for patch, source in refs]
        for node in (whole, partial):
            path = "control_points.0.0.2"
            self.assertEqual(node["parameter_refs"][path], ["DROP"])
            for field in ("direct_parameters", "parameter_scales", "parameter_affines", "parameter_combinations"):
                self.assertNotIn(path, node.get(field, {}))
            self.assertEqual(node["direct_parameters"]["control_points.1.1.2"], "DROP")
        self.assertIn("control_points.1.0.0", partial["parameter_affines"])
        self.assertEqual(symbolic["parameter_affines"]["control_points.0.0.2"],
                         dict(parameter="DROP", scale=1/3, offset_mm=2))
        path = "control_points.0.0.2"
        self.assertCountEqual(aliased["parameter_refs"][path], ["Height", "DROP"])
        self.assertNotIn(path, aliased.get("parameter_affines", {}))
        self.assertEqual(aliased["direct_parameters"]["control_points.1.1.2"], "Height")

    def test_append_keeps_raw_and_converted_uses_of_a_symbolic_input(self):
        refs = []
        with cad.GraphSession():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            height = cad.var("DROP", DROP)
            raw = []
            converted = []
            defaults = []
            for i in range(2):
                raw.append([(i, 0, height), (i, 1, DROP)])
                converted.append([(i, 0, height), (i, 1, float(height))])
                defaults.append([(i, 0, height), (i, 1, height.default)])
            make_bezier_surface_rface(raw)
            make_bezier_surface_rface(converted)
            make_bezier_surface_rface(defaults)
        for patch, source in refs:
            node = cad.design_record(patch, parameters=PARAMETERS, references=[(patch, source)])["nodes"][0]
            self.assertEqual(node["parameter_refs"]["control_points.1.1.2"], ["DROP"])
            self.assertNotIn("control_points.1.1.2", node.get("direct_parameters", {}))

    def test_nested_builds_with_literal_sizes_and_optional_weights(self):
        with cad.Model() as model:
            for rows, columns, rational in [(2, 4, True), (4, 3, False)]:
                for _ in range(2):
                    refs = []
                    bezier_surface = traced(model.bezier_surface, refs)
                    grid = [[(i * PITCH + j / 3, j * 6, DROP * .4 - j * .7 - 1.7)
                             for j in range(columns)] for i in range(rows)]
                    weights = [[1 + i * j / 10 for j in range(columns)] for i in range(rows)] if rational else None
                    patch = bezier_surface(grid, weights=weights)
                    node = patch.design_record(parameters=PARAMETERS, references=refs)["nodes"][0]
                    self.assertNotIn("untraced_parameters", node)
                    expected = {f"points.{i}.{j}.0": ["PITCH"] for i in range(1, rows) for j in range(columns)}
                    expected.update({f"points.{i}.{j}.2": ["DROP"] for i in range(rows) for j in range(columns)})
                    self.assertEqual(node["parameter_refs"], expected)
                    self.assertEqual(set(node["parameter_affines"]) | set(node["parameter_scales"]), set(expected))

    def test_graph_symbolic_poles_without_source_capture(self):
        with cad.GraphSession():
            lift = cad.var("lift", 2, unit="cm")
            gap = cad.var("gap", 20, unit="mm")
            patch = cad.make_bezier_surface_rface([
                [(0, 0, lift), (0, 12, gap / 2)],
                [(20, 0, lift - gap), (20, 12, 0)],
            ])
        record = cad.design_record(patch)
        node = record["nodes"][0]
        self.assertEqual(node["params"]["control_points"][0][0], [0, 0, 20])
        self.assertEqual({p["name"] for p in record["parameters"]}, {"lift", "gap"})
        self.assertEqual(node["direct_parameters"], {"control_points.0.0.2": "lift"})
        self.assertEqual(node["parameter_scales"]["control_points.0.1.2"], dict(parameter="gap", op="divide", constant=2))
        self.assertEqual(node["parameter_combinations"]["control_points.1.0.2"], dict(
            terms=[dict(parameter="lift", scale=1), dict(parameter="gap", scale=-1)], offset_mm=0))

    def test_convex_pole_interpolation_preserves_endpoint_and_mixed_bindings(self):
        for n, lower, upper in ((3, 1.237, 26.83), (4, 2.45, 13.75)):
            with self.subTest(n=n), cad.GraphSession():
                lo = cad.var("Lower", lower, unit="cm")
                hi = cad.var("Upper", upper, unit="mm")
                grid = [[(i, j, ((n-j)*lo + j*hi)/n) for j in range(n+1)] for i in range(2)]
                surface, = cad.design_record(cad.make_bezier_surface_rface(grid))["nodes"]
                for i in range(2):
                    for j in range(n+1):
                        path = f"control_points.{i}.{j}.2"
                        if j in (0, n):
                            name = "Lower" if j == 0 else "Upper"
                            self.assertEqual(surface["parameter_refs"][path], [name])
                            self.assertEqual(surface["parameter_scales"][path], dict(parameter=name, op="multiply", constant=1))
                        else:
                            self.assertEqual(surface["parameter_refs"][path], ["Lower", "Upper"])
                            self.assertEqual(surface["parameter_combinations"][path], dict(
                                terms=[dict(parameter="Lower", scale=(n-j)/n), dict(parameter="Upper", scale=j/n)], offset_mm=0))

                # A zero coefficient from subtraction must not certify an endpoint driver.
                control = [[(i, 0, lo), (i, 1, lo + (hi-lo)*n/n)] for i in range(2)]
                node, = cad.design_record(cad.make_bezier_surface_rface(control))["nodes"]
                path = "control_points.0.1.2"
                self.assertEqual(node["parameter_refs"][path], ["Lower", "Upper"])
                for field in ("direct_parameters", "parameter_scales", "parameter_affines", "parameter_combinations"):
                    self.assertNotIn(path, node.get(field, {}))

    def test_bspline_symbolic_poles_do_not_bind_equal_basis_values(self):
        with cad.GraphSession():
            lift = cad.var("lift", 2, unit="mm")
            pitch = cad.var("pitch", 3, unit="mm")
            patch = cad.make_bspline_surface_rface(
                [[(0, 0, 2), (0, 6, lift)], [(pitch, 0, lift + pitch), (pitch, 6, 0)],
                 [(6, 0, 1), (6, 6, 2)], [(10, 0, 0), (10, 6, 3)]],
                u_degree=2, v_degree=1, u_knots=[-3, 2, 7], v_knots=[0, 3],
                u_mults=[3, 1, 3], v_mults=[2, 2], weights=[[1, 2], [3, 1], [1, 1], [1, 1]])
        surface, = cad.design_record(patch)["nodes"]
        self.assertEqual(surface["op"], "make_bspline_surface_rface")
        self.assertEqual(surface["params"]["u_knots"], [-3, 2, 7])
        self.assertEqual(surface["parameter_refs"], {
            "control_points.0.1.2": ["lift"], "control_points.1.0.0": ["pitch"],
            "control_points.1.0.2": ["lift", "pitch"], "control_points.1.1.0": ["pitch"]})
        self.assertEqual(surface["parameter_combinations"]["control_points.1.0.2"],
                         dict(terms=[dict(parameter="lift", scale=1), dict(parameter="pitch", scale=1)], offset_mm=0))

    def test_bspline_reusable_basis_keeps_pole_and_structural_origins_distinct(self):
        refs = []
        def make_sheet():
            make_bspline_surface_rface = traced(cad.make_bspline_surface_rface, refs)
            basis = dict(u_degree=2, v_degree=1, u_knots=[0, PITCH, 20], v_knots=[0, 1],
                         u_mults=[3, 1, 3], v_mults=[2, 2])
            return make_bspline_surface_rface([
                [(0, 0, 0), (0, 7, DROP)], [(3, 0, 2), (3, 7, 6)],
                [(6, 0, 0), (6, 7, 1)], [(10, 0, 1), (10, 7, 2)]], **basis)
        with cad.GraphSession():
            patch = make_sheet()
        node, = cad.design_record(patch, parameters=PARAMETERS, references=refs)["nodes"]
        self.assertEqual(node["parameter_refs"], {"u_knots.1": ["PITCH"], "control_points.0.1.2": ["DROP"]})
        self.assertEqual(node["direct_parameters"], {"u_knots.1": "PITCH", "control_points.0.1.2": "DROP"})

    def test_reused_pole_helper_binds_each_call_and_coordinate(self):
        def control_net(pitch, levels, *, count):
            """Return two columns of poles at the specified pitch."""
            return tuple([(i * pitch, 7 * j, levels[j] / 2 + i) for j in range(2)] for i in range(count))

        refs = []
        with cad.GraphSession():
            make_bspline_surface_rface = traced(cad.make_bspline_surface_rface, refs)
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            count = 4
            levels = (RISE, DROP)
            poles = control_net(PITCH, levels, count=count)
            make_bspline_surface_rface(poles, u_degree=2, v_degree=1, u_knots=[0, 1, 2],
                                       v_knots=[0, 1], u_mults=[3, 1, 3], v_mults=[2, 2])
            make_bezier_surface_rface(control_points=control_net(PITCH / 2, (DROP, RISE), count=3))
        for (patch, source), rows, order in zip(refs, (4, 3), (("RISE", "DROP"), ("DROP", "RISE")), strict=True):
            node, = cad.design_record(patch, parameters=PARAMETERS, references=[(patch, source)])["nodes"]
            self.assertNotIn("untraced_parameters", node)
            expected = {f"control_points.{i}.{j}.0": ["PITCH"] for i in range(1, rows) for j in range(2)}
            expected.update({f"control_points.{i}.{j}.2": [order[j]] for i in range(rows) for j in range(2)})
            self.assertEqual(node["parameter_refs"], expected)
            self.assertEqual(node["parameter_scales"]["control_points.2.0.0"]["constant"], 2 if rows == 4 else 1)
            for j, name in enumerate(order):
                self.assertEqual(node["parameter_affines"][f"control_points.2.{j}.2"],
                                 dict(parameter=name, scale=.05 if name == "RISE" else .5, offset_mm=2))

    def test_local_net_expressions_survive_parameter_changes_and_placement(self):
        def section_row(x, heights):
            spacing: float = 4
            return [offset_pole(x, j * spacing, h) for j, h in enumerate(heights)]

        def spline_net(span, rise, drop, *, count):
            """Build a cubic patch from local section coordinates."""
            step = span / 3
            levels = (rise, 8, drop)
            stations = range(count)
            rows = tuple(section_row(i * step, levels) for i in stations)
            return rows

        for rise in (8, 11):
            parameters = [dict(PARAMETERS[0], value=rise), *PARAMETERS[1:]]
            refs = []
            with patch.object(sys.modules[__name__], "RISE", rise), cad.GraphSession():
                make_bspline_surface_rface = traced(cad.make_bspline_surface_rface, refs)
                translate_shape = traced(cad.translate_shape, refs)
                with cad.Workplane(origin=(1, 2, 3), normal=(0, 1, 0)):
                    net = spline_net(PITCH, RISE, DROP, count=4)
                    face = make_bspline_surface_rface(net, u_degree=3, v_degree=2, u_knots=[0, 1],
                                                      v_knots=[0, 1], u_mults=[4, 4], v_mults=[3, 3])
                    moved = translate_shape(face, (0, DROP, RISE / 2))
            surface, placement = cad.design_record(moved, parameters=parameters, references=refs)["nodes"]
            self.assertNotIn("untraced_parameters", surface)
            self.assertEqual(surface["frame"]["z_axis"], [0, 1, 0])
            self.assertEqual(placement["inputs"], [surface["id"]])
            self.assertEqual(placement["parameter_scales"]["vector.2"], dict(parameter="RISE", op="divide", constant=20))
            expected = {}
            self.assertEqual(len(surface["params"]["control_points"]), 4)
            for i in range(4):
                row = surface["params"]["control_points"][i]
                for j in range(3):
                    height = (rise, 8, DROP)[j]
                    self.assertEqual(row[j], [4*i, 4*j, height + 2*i])
                    if i:
                        expected[f"control_points.{i}.{j}.0"] = ["PITCH"]
                    names = (["RISE"], [], ["DROP"])[j] + (["PITCH"] if i else [])
                    if names:
                        expected[f"control_points.{i}.{j}.2"] = names
            self.assertEqual(surface["parameter_refs"], expected)
            self.assertEqual(surface["parameter_combinations"]["control_points.3.0.2"], dict(
                terms=[dict(parameter="RISE", scale=.1), dict(parameter="PITCH", scale=.5)], offset_mm=0))

    def test_helper_local_rows_keep_their_own_bindings(self):
        def section_pair(start, height):
            stop = start + 6
            low = [(start, j * 4, height) for j in range(3)]
            high = [(stop, j * 4, 8) for j in range(3)]
            return [low, high]

        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            bezier_surface(section_pair(PITCH, DROP))
            bezier_surface(section_pair(12, RISE))
        for (face, source), name in zip(refs, ("DROP", "RISE"), strict=True):
            node, = face.design_record(parameters=PARAMETERS, references=[(face, source)])["nodes"]
            self.assertNotIn("untraced_parameters", node)
            expected = {f"points.0.{j}.2": [name] for j in range(3)}
            if name == "DROP":
                expected.update({f"points.{i}.{j}.0": ["PITCH"] for i in range(2) for j in range(3)})
            self.assertEqual(node["parameter_refs"], expected)

    def test_literal_rows_from_helper_do_not_capture_caller_names(self):
        def pole_row(x, height):
            return [(x, 0, height), (x, 5, height + x)]

        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            patch = bezier_surface([pole_row(i * PITCH, h) for i, h in enumerate((RISE, DROP))])
        self.assertIs(patch, refs[0][0])
        node, = patch.design_record(parameters=PARAMETERS, references=refs)["nodes"]
        self.assertNotIn("untraced_parameters", node)
        self.assertEqual(node["direct_parameters"]["points.1.0.2"], "DROP")
        self.assertEqual(node["parameter_refs"]["points.0.1.2"], ["RISE"])
        self.assertEqual(node["parameter_combinations"]["points.1.1.2"], dict(
            terms=[dict(parameter="DROP", scale=1), dict(parameter="PITCH", scale=1)], offset_mm=0))

    def test_helper_return_is_not_proof_after_escape_or_rebinding(self):
        def matrix(h):
            return [[(i, j, h) for j in range(2)] for i in range(2)]

        def change(row):
            row[0] = (0, 0, DROP)

        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            shared = matrix(RISE)
            edge = shared[0]
            change(edge)
            bezier_surface(shared)
            escaped = matrix(RISE)
            change(escaped[0])
            bezier_surface(escaped)
            original = alias = matrix(RISE)
            change(alias[0])
            bezier_surface(original)
            packed = matrix(RISE)
            bundle = (packed,)
            change(bundle[0][0])
            bezier_surface(bundle[0])
            factory = matrix
            bezier_surface(factory(RISE))
        self.assertEqual(len(refs), 5)
        for patch, source in refs:
            node, = patch.design_record(parameters=PARAMETERS, references=[(patch, source)])["nodes"]
            self.assertIn("DROP", node["untraced_parameters"])
            self.assertFalse(node.keys() & {"direct_parameters", "parameter_scales", "parameter_affines",
                                           "parameter_combinations"})

    def test_helper_with_unproven_inputs_stays_opaque(self):
        def mutated(h):
            result = [[(i, j, h) for j in range(2)] for i in range(2)]
            result[0][0] = (0, 0, DROP)
            return result

        def conditional(a, b):
            return [[(i, j, a if i else b) for j in range(2)] for i in range(2)]

        def converted(h):
            return [[(i, j, abs(h)) for j in range(2)] for i in range(2)]

        def shadowed(h, range):
            return [[(i, j, h) for j in range(2)] for i in range(2)]

        def hidden(h):
            return [[(i, j, DROP) for j in range(2)] for i in range(2)]

        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            bezier_surface(mutated(RISE))
            bezier_surface(conditional(RISE, DROP))
            bezier_surface(converted(RISE))
            bezier_surface(shadowed(RISE, range))
            bezier_surface(hidden(RISE))
        self.assertEqual(len(refs), 5)
        for _, source in refs:
            self.assertIn("points", source["unknown_paths"])
            self.assertNotIn("grid_checks", source)

    def test_helper_locals_fail_closed_on_side_effects_aliases_and_rebinding(self):
        effects = []

        def changed_input(h):
            h = h + 1
            return [[(i, j, h) for j in range(2)] for i in range(2)]

        def changed_local(a, b):
            level = a / 2
            level = b / 2
            return [[(i, j, level) for j in range(2)] for i in range(2)]

        def choose_level(a, b):
            level = a if a > 0 else b
            return [[(i, j, level) for j in range(2)] for i in range(2)]

        def stored_alias(h):
            rows = [[(i, j, h) for j in range(2)] for i in range(2)]
            copy = rows
            return copy

        def stored_iterator(h):
            levels = ((h for j in range(2)),)
            row = tuple(levels[0])
            return [[(i, j, row[j]) for j in range(2)] for i in range(2)]

        def noisy_row(x, h):
            unused = effects.append(h)
            return [(x, j, h) for j in range(2)]

        def with_side_effect(h):
            rows = [noisy_row(i, h) for i in range(2)]
            return rows

        def clean_row(x, h):
            return [(x, j, h) for j in range(2)]

        def indirect(h):
            return [factory(i, h) for i in range(2)]

        def captured_constant(h):
            z = h + adjustment
            return [[(i, j, z) for j in range(2)] for i in range(2)]

        adjustment = 0
        factory = clean_row
        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            bezier_surface(changed_input(RISE))
            bezier_surface(changed_local(RISE, DROP))
            bezier_surface(choose_level(RISE, DROP))
            bezier_surface(stored_alias(RISE))
            bezier_surface(stored_iterator(RISE))
            bezier_surface(with_side_effect(RISE))
            bezier_surface(indirect(RISE))
            bezier_surface(captured_constant(RISE))
        self.assertEqual(effects, [RISE, RISE])
        self.assertEqual(len(refs), 8)
        for _, source in refs:
            self.assertIn("points", source["unknown_paths"])
            self.assertNotIn("grid_checks", source)

    def test_model_shared_lengths_and_distinct_equal_rows(self):
        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            translate = traced(model.translate, refs)
            grid = [[(i * PITCH, j * 7, h / 2 + j) for j in range(3)] for i, h in enumerate((RISE, DROP))]
            patch = bezier_surface(grid)
            moved = translate(patch, RISE, 0, DROP)
        record = moved.design_record(parameters=PARAMETERS, references=refs)
        self.assertEqual(record["version"], 2)
        surface, placement = record["nodes"]
        self.assertEqual(surface["op"], "bezier_surface")
        expected = {f"points.1.{j}.0": ["PITCH"] for j in range(3)}
        for i, name in enumerate(("RISE", "DROP")):
            for j in range(3):
                expected[f"points.{i}.{j}.2"] = [name]
        self.assertEqual(surface["parameter_refs"], expected)
        self.assertNotIn("untraced_parameters", surface)
        self.assertEqual(surface["parameter_affines"]["points.0.2.2"], dict(parameter="RISE", scale=.05, offset_mm=2))
        self.assertEqual(surface["parameter_affines"]["points.1.2.2"], dict(parameter="DROP", scale=.5, offset_mm=2))
        self.assertEqual(placement["inputs"], [surface["id"]])
        self.assertEqual(placement["parameter_scales"]["x"], dict(parameter="RISE", op="divide", constant=10))
        self.assertEqual(placement["direct_parameters"], {"z": "DROP"})

    def test_graph_indexed_rows_and_local_placement(self):
        refs = []
        with cad.GraphSession():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            translate_shape = traced(cad.translate_shape, refs)
            levels = (RISE, DROP)
            poles = tuple(tuple((i * PITCH, j * 7, levels[i] - PITCH) for j in range(3)) for i in range(2))
            with cad.Workplane(origin=(1, 2, 3), normal=(0, 1, 0)):
                patch = make_bezier_surface_rface(control_points=poles)
                moved = translate_shape(patch, (0, DROP, RISE / 2))
        surface, placement = cad.design_record(moved, parameters=PARAMETERS, references=refs)["nodes"]
        self.assertEqual(surface["op"], "make_bezier_surface_rface")
        self.assertEqual(surface["frame"]["z_axis"], [0, 1, 0])
        self.assertEqual(surface["params"]["control_points"][0][0], [0, 0, -4])
        self.assertNotIn("untraced_parameters", surface)
        self.assertEqual(len(surface["parameter_refs"]), 9)
        for i, name in enumerate(("RISE", "DROP")):
            for j in range(3):
                path = f"control_points.{i}.{j}.2"
                self.assertEqual(surface["parameter_refs"][path], [name, "PITCH"])
                self.assertEqual(surface["parameter_combinations"][path], dict(
                    terms=[dict(parameter=name, scale=.1 if i == 0 else 1), dict(parameter="PITCH", scale=-1)],
                    offset_mm=0))
        self.assertEqual(placement["op"], "make_translate_rshape")
        self.assertEqual(placement["inputs"], [surface["id"]])
        self.assertEqual(placement["direct_parameters"], {"vector.1": "DROP"})
        self.assertEqual(placement["parameter_scales"]["vector.2"], dict(parameter="RISE", op="divide", constant=20))

    def test_graph_sew_reuses_one_surface_in_ordered_placements(self):
        from inspect import getsource
        from textwrap import dedent
        from cadflow.design import _CaptureReferences

        # Capture only this producer. Other tests independently branch on the same sliders.
        with TemporaryDirectory() as tmp:
            entry = Path(tmp) / "sew.py"
            entry.write_text(dedent(getsource(self.test_graph_sew_reuses_one_surface_in_ordered_placements)), encoding="utf8")
            refs = _CaptureReferences({"DROP"}, entry)
        with cad.GraphSession():
            make_bezier_surface_rface = traced(cad.make_bezier_surface_rface, refs)
            translate_shape = traced(cad.translate_shape, refs)
            sew_faces_rshell = traced(cad.sew_faces_rshell, refs)
            patch = make_bezier_surface_rface([
                [(0, 0, 1), (0, 4, DROP), (0, 11, -2)],
                [(13, 0, 1), (13, 4, DROP), (13, 11, -2)],
            ])
            left = translate_shape(patch, (-13, 0, 0))
            right = translate_shape(patch, (13, 0, 0))
            sheet = sew_faces_rshell([right, patch, left], tolerance=2.5e-5)

        params = [dict(name="DROP", value=DROP)]
        record = cad.design_record(sheet, parameters=params, references=refs)
        source, positive, negative, join = record["nodes"]
        self.assertEqual(record["root"], join["id"])
        self.assertEqual(join["op"], "sew_faces_rshell")
        self.assertEqual(join["inputs"], [positive["id"], source["id"], negative["id"]])
        self.assertEqual(join["params"]["face_count"], 3)
        self.assertEqual(join["params"]["tolerance"], 2.5e-5)
        self.assertNotIn("input_refs", join["params"])
        self.assertFalse(join["parameter_refs"])
        self.assertFalse(any("untraced_parameters" in n for n in record["nodes"]))
        for placement, dx in ((positive, 13), (negative, -13)):
            self.assertEqual(placement["inputs"], [source["id"]])
            self.assertEqual(placement["params"]["vector"], [dx, 0, 0])
        self.assertEqual(source["direct_parameters"], {f"control_points.{i}.1.2": "DROP" for i in range(2)})

        refs.pop()
        missing = cad.design_record(sheet, parameters=params, references=refs)["nodes"][-1]
        self.assertEqual(missing["untraced_parameters"], ["DROP"])

    def shared_row_record(self, *, between="", setup="", receiver="m", observe=None, preview=False, session=None):
        from cadflow.design import _CaptureReferences, _capture_inputs, _model_references

        source = setup + """edge = [(0,0,rise), (0,4,rise+2), (0,9,rise-1)]
a = m.bezier_surface([[(-5,0,1), (-5,4,2), (-5,9,3)], edge])
""" + between + f"""b = {receiver}.bezier_surface([edge, [(span,0,1), (span,4,2), (span,9,3)]])
body = m.sew([a,b])
"""
        path = str(Path(__file__).resolve().with_name("shared_controls.py"))
        values = dict(rise=8, span=8)
        parameters = [dict(name=k, value=v) for k, v in values.items()]

        class Observations(_CaptureReferences):
            def append(self, item):
                super().append(item)
                if observe and "a" not in namespace:
                    observe(namespace, self)

        with patch.dict(linecache.cache, {path: (len(source), None, source.splitlines(True), path)}), cad.Model(session) as model:
            namespace = dict(values, m=model, __name__="__main__")
            refs = Observations(values, path)
            inputs = _capture_inputs.set((refs.declared, path))
            capture = _model_references.set(None if preview else refs)
            previous = sys.getprofile()

            def trace(frame, event, result):
                if event == "return" and frame.f_code in (cad.Model.bezier_surface.__wrapped__.__code__,
                                                           cad.Model.sew.__wrapped__.__code__):
                    fn = getattr(model, frame.f_code.co_name)
                    refs.append((result, cad.design_dependencies(fn, frame.f_back.f_back, refs.declared)))

            try:
                if preview:
                    sys.setprofile(trace)
                exec(compile(source, path, "exec"), namespace)
            finally:
                if preview:
                    sys.setprofile(previous)
                _model_references.reset(capture)
                _capture_inputs.reset(inputs)
            return cad.design_record(namespace["body"], names=namespace, parameters=parameters, references=refs)

    def test_shared_literal_row_requires_complete_real_surface_reads(self):
        for preview in (False, True):
            with self.subTest(preview=preview):
                left, right, join = self.shared_row_record(preview=preview)["nodes"]
                self.assertEqual(join["inputs"], [left["id"], right["id"]])
                for face, row in ((left, 1), (right, 0)):
                    self.assertNotIn("untraced_parameters", face)
                    self.assertEqual(face["direct_parameters"][f"points.{row}.0.2"], "rise")
                    for column, offset in ((1, 2), (2, -1)):
                        self.assertEqual(face["parameter_affines"][f"points.{row}.{column}.2"],
                                         dict(parameter="rise", scale=1, offset_mm=offset))
                self.assertEqual(right["direct_parameters"]["points.1.0.0"], "span")

    def test_shared_row_custom_session_restores_equal_pole_after_native_call(self):
        class Adjusted(cad.NativeSession):
            calls = 0

            def bezier_surface(self, points, *, weights=None):
                self.calls += 1
                if self.calls == 1:
                    return super().bezier_surface(points, weights=weights)
                row = points[0]
                original = row[0]
                row[0] = (*original[:2], self.elevation)
                try:
                    return super().bezier_surface(points, weights=weights)
                finally:
                    row[0] = original

        with Adjusted() as session:
            record = self.shared_row_record(session=session, setup="m.session.elevation = span\n")
            self.assertEqual(session.calls, 2)
        left, right, join = record["nodes"]
        self.assertEqual(join["inputs"], [left["id"], right["id"]])
        for face in (left, right):
            self.assertEqual(set(face["untraced_parameters"]), {"rise", "span"})
            self.assertNotIn("direct_parameters", face)
            self.assertNotIn("parameter_affines", face)

    def test_shared_literal_row_rejects_escapes_replacements_and_missing_observations(self):
        def replace_equal(namespace, refs):
            row = namespace["edge"]
            row[0] = tuple(list(row[0]))

        def forget_first(namespace, refs):
            refs.clear()

        proxy = """class Proxy:
    def bezier_surface(self, grid):
        return m.bezier_surface(grid)
other = Proxy()
"""
        cases = [dict(between=stmt + "\n") for stmt in (
            "alias = edge", "edge[0] = (0,0,span)", "edge.reverse(); edge.reverse()",
            "edge = [(0,0,span),(0,4,rise+2),(0,9,rise-1)]",
            "if span < 0: edge[0] = (0,0,span)", "unknown(edge)")]
        cases[-1]["setup"] = "def unknown(points): pass\n"
        cases.extend([dict(setup=proxy, receiver="other"), dict(observe=replace_equal), dict(observe=forget_first)])
        for case in cases:
            with self.subTest(case=case):
                left, right, _ = self.shared_row_record(**case)["nodes"]
                for face, row in ((left, 1), (right, 0)):
                    self.assertIn("rise", face.get("untraced_parameters", ()))
                    for rule in ("direct_parameters", "parameter_affines", "parameter_scales", "parameter_combinations"):
                        self.assertFalse(any(path.startswith(f"points.{row}.") for path in face.get(rule, {})))

    def test_model_sew_preserves_distinct_grids_and_shared_seam(self):
        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            sew = traced(model.sew, refs)
            seam = ((0, 0, 0), (0, 5, DROP), (0, 9, 1))
            left = bezier_surface([[(-7, 0, 2), (-7, 5, RISE), (-7, 9, 0)], seam])
            right = bezier_surface([seam, [(3, 0, 0), (4, 5, 8), (3, 9, 0)],
                                    [(PITCH, 0, 1), (PITCH, 5, RISE), (PITCH, 9, 0)]])
            sheet = sew(iter((right, left)), tolerance=PITCH / 1e6)
        parameters = [dict(name=p["name"], value=p["value"]) for p in PARAMETERS]
        second, first, join = sheet.design_record(parameters=parameters, references=refs)["nodes"]
        self.assertEqual(join["op"], "sew")
        self.assertEqual(join["inputs"], [second["id"], first["id"]])
        self.assertEqual(join["params"], {"tolerance": PITCH / 1e6})
        self.assertEqual(join["parameter_refs"], {"tolerance": ["PITCH"]})
        self.assertEqual(first["direct_parameters"], {"points.0.1.2": "RISE", "points.1.1.2": "DROP"})
        self.assertEqual(second["direct_parameters"]["points.0.1.2"], "DROP")
        self.assertEqual(second["direct_parameters"]["points.2.1.2"], "RISE")
        self.assertNotIn("points.1.1.2", second["parameter_refs"])

    def test_symbolic_sew_tolerance_survives_without_notebook_tracing(self):
        with cad.GraphSession():
            clearance = cad.var("clearance", 1e-5, unit="mm")
            patch = cad.make_bezier_surface_rface([[(0, 0, 0), (0, 5, 0)], [(8, 0, 0), (8, 5, 0)]])
            sheet = cad.sew_faces_rshell([patch, cad.translate_shape(patch, (8, 0, 0))], tolerance=clearance)
            cad.capture_result(value=sheet)
        join = cad.design_record(sheet)["nodes"][-1]
        self.assertEqual(join["parameter_refs"]["tolerance"], ["clearance"])

    def test_sew_distinguishes_shape_selection_from_pole_dimensions(self):
        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            sew = traced(model.sew, refs)
            seam = ((9, 0, DROP), (9, 5, DROP))
            base = bezier_surface([[(0, 0, 0), (0, 5, 0)], seam])
            low = bezier_surface([seam, [(PITCH, 0, 1), (PITCH, 5, 1)]])
            high = bezier_surface([seam, [(PITCH, 0, 5), (PITCH, 5, 5)]])
            faces = [base, low, high]
            by_test = sew([base, (low, high)[int(DROP > 10)]])
            by_index = sew([base, faces[1 + DROP // 10]])
            by_slice = sew(faces[:2 + DROP // 10])
            by_bound = sew([base, faces[min(2, 1 + DROP // 10)]])
            picked = [base]
            picked.append(faces[1 + DROP // 10])
            by_append = sew(iter(picked))
            literal = sew([base, low])
            fixed = [base]
            fixed.append(faces[1])
            by_constant = sew(iter(fixed))
            translate = traced(model.translate, refs)
            neighbor = translate(base, 9, 0, DROP)
            repeated = sew((base, neighbor))

        params = PARAMETERS[1:]
        for shape in (by_test, by_index, by_slice, by_bound, by_append):
            with self.subTest(selection=shape):
                join = shape.design_record(parameters=params, references=refs)["nodes"][-1]
                self.assertEqual(join.get("untraced_parameters"), ["DROP"])
                self.assertFalse(join["parameter_refs"])
        for shape in (literal, by_constant):
            nodes = shape.design_record(parameters=params, references=refs)["nodes"]
            self.assertFalse(any("untraced_parameters" in node for node in nodes), nodes)
            self.assertEqual(nodes[0]["direct_parameters"]["points.1.0.2"], "DROP")
            self.assertEqual(nodes[1]["direct_parameters"]["points.1.0.0"], "PITCH")
        nodes = repeated.design_record(parameters=params, references=refs)["nodes"]
        self.assertFalse(any("untraced_parameters" in node for node in nodes))
        self.assertEqual(nodes[1]["direct_parameters"], {"z": "DROP"})

    def test_selection_in_sewn_operands_and_exported_result(self):
        from cadflow.design import _CaptureReferences, _capture_inputs, _model_references

        # Keep control flow in each producer independent, including untaken branches.
        setup = """H = 8
N = 2
base = m.bezier_surface([[(0,0,0),(0,5,0)],[(9,0,H),(9,5,H)]])
low = m.bezier_surface([[(9,0,H),(9,5,H)],[(16,0,1),(16,5,1)]])
high = m.bezier_surface([[(9,0,H),(9,5,H)],[(16,0,5),(16,5,5)]])
faces = [base, low, high]
"""
        sheets = "left = m.sew([base, low])\nright = m.sew([base, high])\n"
        cases = [
            (None, "body = m.sew([base, low])"),
            (None, "parts = []\nfor face in (base, low):\n    parts.append(face)\nbody = m.sew(parts)"),
            (None, "def make(z):\n    return m.bezier_surface([[(9,0,z),(9,5,z)],[(16,0,1),(16,5,1)]])\n"
                   "body = m.sew([base, make(H)])"),
            (None, "def assemble(items):\n    return m.sew(items)\nbody = assemble([base, low])"),
            ("H", "def pick(z):\n    i = int(z > 10)\n    return faces[i+1]\nbody = m.sew([base, pick(H)])"),
            ("H", "body = m.sew([base, {0: low, 1: high}.get(int(H > 10))])"),
            ("H", "body = m.sew([base, [low, high].pop(int(H > 10))])"),
            ("H", "body = m.sew([base, (H > 10 and high) or low])"),
            ("H", "from itertools import islice\nbody = m.sew(islice(faces, 2 + H//10))"),
            ("H", "parts = [base]\nparts.extend(faces[1:2 + H//10])\nbody = m.sew(parts)"),
            ("H", "parts = list(faces)\ndel parts[2 - H//10]\nbody = m.sew(parts)"),
            ("H", "def prune(items, height):\n    items.pop(2 - height//10)\n"
                  "parts = [base, low, high]\nprune(parts, H)\nbody = m.sew(parts)"),
            ("H", "def prune(items, height):\n    items.pop(2 - height//10)\n"
                  "parts = [base, low, high]\nq = parts\nprune(q, H)\nbody = m.sew(parts)"),
            ("H", "def unrelated():\n    x = low\n    return x\nout = []\n"
                  "def assemble(x):\n    out.append(m.sew([base,x]))\n"
                  "list(map(assemble, [(low,high)[H//10]]))\nbody = out[0]"),
            ("H", "parts = [base, low]\nparts[1] = faces[1 + H//10]\nbody = m.sew(parts)"),
            ("H", "match H//10:\n    case 0: x = low\n    case _: x = high\nbody = m.sew([base,x])"),
            ("H", "match 1:\n    case 1 if H > 10: x = high\n    case _: x = low\nbody = m.sew([base,x])"),
            ("H", "choose = lambda: faces[1 + H//10]\nbody = m.sew([base, choose()])"),
            ("H", "def choose():\n    return high if H > 10 else low\n"
                  "def apply(cb):\n    return cb()\nbody = m.sew([base, apply(choose)])"),
            ("H", sheets + "body = (left, right)[int(H > 10)]"),
            ("H", sheets + "tagged = {0: left, 1: right}.get(int(H > 10))"),
            ("N", "body = m.sew([base] + [low] * (N-1))"),
        ]
        params = [dict(name="H", value=8), dict(name="N", value=2)]
        with TemporaryDirectory() as tmp, cad.Model() as model:
            for index, (selector, script) in enumerate(cases):
                with self.subTest(script=script):
                    path = str(Path(tmp) / f"producer{index}.py")
                    source = setup + script + "\n"
                    Path(path).write_text(source, encoding="utf8")
                    refs = _CaptureReferences({"H", "N"}, path)
                    namespace = {"m": model, "__name__": "__main__"}
                    inputs = _capture_inputs.set((refs.declared, path))
                    capture = _model_references.set(refs)
                    try:
                        exec(compile(source, path, "exec"), namespace)
                    finally:
                        _model_references.reset(capture)
                        _capture_inputs.reset(inputs)
                    shape = namespace.get("tagged", namespace.get("body"))
                    nodes = cad.design_record(shape, names=namespace, references=refs, parameters=params)["nodes"]
                    if selector:
                        self.assertIn(selector, nodes[-1].get("untraced_parameters", ()))
                    else:
                        self.assertFalse(any("untraced_parameters" in node for node in nodes), nodes)
                        self.assertEqual(nodes[0]["direct_parameters"]["points.1.0.2"], "H")

    def test_transform_and_boolean_track_only_the_operand_selector(self):
        refs = []
        with cad.Model() as model:
            box = traced(model.box, refs)
            translate = traced(model.translate, refs)
            cut = traced(model.cut, refs)
            body = box(30, 30, 30)
            small = box(PITCH, 4, 4)
            large = box(PITCH, 6, 6)
            tools = [small, large]
            index = DROP // 10
            chosen = tools[index]
            moved = translate(chosen, PITCH, 0, 0)
            result = cut(body, tools[index])
            fixed = translate(tools[0], PITCH, 0, 0)
        for shape in (moved, result):
            node = shape.design_record(parameters=PARAMETERS[1:], references=refs)["nodes"][-1]
            self.assertEqual(node.get("untraced_parameters"), ["DROP"])
        node = fixed.design_record(parameters=PARAMETERS[1:], references=refs)["nodes"][-1]
        self.assertNotIn("untraced_parameters", node)
        self.assertEqual(node["direct_parameters"], {"x": "PITCH"})

    def test_variadic_boolean_operand_selection(self):
        refs = []
        with cad.GraphSession():
            cut_rsolid = traced(cad.cut_rsolid, refs)
            stock = cad.make_box_rsolid(30, 30, 10)
            tools = [cad.make_box_rsolid(4, 4, 12), cad.make_box_rsolid(6, 6, 12)]
            cut_rsolid(stock, tools[DROP // 10])
            cut_rsolid(stock, tools[0])
        self.assertEqual(refs[0][1].get("untraced"), ["DROP"])
        self.assertNotIn("untraced", refs[1][1])

    def test_graph_sew_rejects_truncated_ordered_inputs(self):
        with cad.GraphSession() as session:
            patch = cad.make_bezier_surface_rface([[(0, 0, 0), (0, 5, 1)], [(7, 0, 0), (7, 5, 1)]])
            sheet = cad.sew_faces_rshell([patch, cad.translate_shape(patch, (7, 0, 0))])
            session.capture_result(value=sheet)
            node = session.graph.get_node(session.result_node_ids[0])
            node.params["input_refs"].pop()
            with self.assertRaisesRegex(ValueError, "Incomplete graph operands"):
                cad.design_record(sheet)

    def test_reordered_equal_values_do_not_prove_a_driver(self):
        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            grid = [[(0, 0, RISE), (0, 10, 0)], [(10, 0, DROP), (10, 10, 0)]]
            grid.reverse()
            patch = bezier_surface(grid)
        surface = patch.design_record(parameters=PARAMETERS, references=refs)["nodes"][0]
        self.assertEqual(set(surface["parameter_refs"]["points.0.0.2"]), {"RISE", "DROP"})
        self.assertFalse(surface.keys() & {"direct_parameters", "parameter_scales", "parameter_affines",
                                           "parameter_combinations"})

    def test_named_rows_and_unresolved_branch(self):
        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            edge = [(0, 10 * j, RISE) for j in range(3)]
            other = [(PITCH, 10 * j, DROP) for j in range(3)]
            chosen = RISE if PITCH > 0 else DROP
            patch = bezier_surface([edge, [(6, 0, 0), (6, 10, chosen), (6, 20, 0)], other])
        node = patch.design_record(parameters=PARAMETERS, references=refs)["nodes"][0]
        self.assertEqual(node["direct_parameters"]["points.2.1.2"], "DROP")
        self.assertEqual(node["parameter_scales"]["points.0.1.2"]["parameter"], "RISE")
        self.assertNotIn("points.0.1.1", node["parameter_refs"])
        self.assertEqual(set(node["parameter_refs"]["points.1.1.2"]), {"PITCH", "RISE", "DROP"})
        self.assertNotIn("parameter_combinations", node)

    def test_partially_consumed_iterator_does_not_replay_its_first_row(self):
        refs = []
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface, refs)
            rows = ([(x, 0, h), (x, 10, 0)] for x, h in ((0, RISE), (10, DROP), (20, RISE)))
            next(rows)
            patch = bezier_surface(tuple(rows))
        node = patch.design_record(parameters=PARAMETERS, references=refs)["nodes"][0]
        self.assertIn("DROP", node["parameter_refs"]["points.0.0.2"])
        self.assertFalse(node.keys() & {"direct_parameters", "parameter_scales"})


if __name__ == "__main__":
    unittest.main()
