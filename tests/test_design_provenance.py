"""Trace actual GraphSession calls and inspect topology dependencies before execution."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from textwrap import indent
import unittest

import cadflow as cad
from cadflow.design import CAPTURE_ANALYSIS_REVISION, _CaptureReferences, _capture_inputs, _model_references


SPAN, LIFT, WIDTH = 80, 8, 24
INPUTS = dict(SPAN=SPAN, WIDTH=WIDTH, LIFT=LIFT)


def record(fn, refs):
    def capture(*args, **kwargs):
        value = fn(*args, **kwargs)
        source = cad.design_dependencies(fn, sys._getframe(1), INPUTS)
        if value is (args[0] if args else kwargs.get("shape")):
            source["identity"] = fn.__name__
        refs.append((value, source))
        return value
    return capture


def feature(shape, refs):
    parameters = [dict(name=k, value=v) for k, v in INPUTS.items()]
    return cad.design_record(shape, parameters=parameters, references=refs)["nodes"][-1]


class ProvenanceTests(unittest.TestCase):
    def test_literal_power_projections(self):
        def measure(x):
            return cad.design_dependencies(measure, sys._getframe(1), INPUTS)

        result = measure(SPAN / (2 ** 0.5))
        self.assertEqual(result["scales"]["x"], dict(parameter="SPAN", op="divide", constant=2 ** 0.5))
        result = measure((3.25 ** 0.5) * (WIDTH - SPAN) + 4)
        self.assertEqual(result["combinations"]["x"], ({"WIDTH": 3.25 ** 0.5, "SPAN": -(3.25 ** 0.5)}, 4))

    def test_opaque_projection_sources(self):
        import math
        from unittest.mock import patch

        def measure(x):
            return cad.design_dependencies(measure, sys._getframe(1), INPUTS)

        cases = [
            "k = 2\nout = measure(SPAN / (k ** 0.5))",
            "out = measure(SPAN * (2 ** LIFT))",
            "out = measure(SPAN * (WIDTH ** 0.5))",
            "out = measure(SPAN * (1e999 ** 0.5))",
            "out = measure(SPAN * (1e-300 ** 2.0))",
            "out = measure(SPAN * (1e300 ** 1.0) * 1e100)",
            "out = measure(SPAN / math.pi)",
            "out = measure(SPAN / math.sqrt(2))",
            "import math as m\nm = helper\nout = measure(SPAN / m.sqrt(2))",
            "escaped = math\nout = measure(SPAN / escaped.sqrt(2))",
            "out = measure(SPAN / math.sqrt(WIDTH))",
            "saved = math.sqrt\ndef sub(x):\n    setattr(math, 'sqrt', saved)\n    return saved(LIFT)\n"
            "setattr(math, 'sqrt', sub)\nout = measure(SPAN / math.sqrt(2))",
        ]
        class Helper:
            def sqrt(self, x):
                return math.sqrt(LIFT)

        with TemporaryDirectory() as tmp:
            for i, script in enumerate(cases):
                with self.subTest(script=script), patch.object(math, "sqrt", math.sqrt):
                    path = Path(tmp) / f"projection{i}.py"
                    source = "import math\nSPAN = 80\nWIDTH = 24\nLIFT = 8\n" + script
                    path.write_text(source, encoding="utf8")
                    ns = dict(measure=measure, helper=Helper())
                    exec(compile(source, str(path), "exec"), ns)
                    result = ns["out"]
                    self.assertIn("SPAN", result["refs"]["x"])
                    for field in ("direct", "scales", "affines", "combinations"):
                        self.assertNotIn("x", result.get(field, {}), result)

    def test_clean_math_imports_keep_argument_origins_without_folding(self):
        def measure(x):
            return cad.design_dependencies(measure, sys._getframe(1), INPUTS)

        cases = [
            ("import math", "math.sqrt(LIFT) + max(2, WIDTH)", {"LIFT", "WIDTH"}),
            ("import math as m", "m.atan2(WIDTH, SPAN) * m.pi", {"WIDTH", "SPAN"}),
            ("from math import sin as s, tau as turn", "s(LIFT / turn)", {"LIFT"}),
            ("import math", "SPAN / math.sqrt(2)", {"SPAN"}),
            ("from math import pi", "SPAN * pi", {"SPAN"}),
        ]
        with TemporaryDirectory() as tmp:
            for i, (imports, expression, expected) in enumerate(cases):
                with self.subTest(expression=expression):
                    path = Path(tmp) / f"clean_math{i}.py"
                    source = f"{imports}\nSPAN = 80\nWIDTH = 24\nLIFT = 8\nout = measure({expression})"
                    path.write_text(source, encoding="utf8")
                    ns = dict(measure=measure)
                    exec(compile(source, str(path), "exec"), ns)
                    result = ns["out"]
                    self.assertEqual(set(result["refs"]["x"]), expected)
                    self.assertNotIn("unknown_paths", result)
                    for field in ("direct", "scales", "affines", "combinations"):
                        self.assertNotIn("x", result.get(field, {}), result)

    def test_math_origins_remain_opaque_after_rebinding_or_restore(self):
        import math
        from unittest.mock import patch

        def measure(x, y):
            return cad.design_dependencies(measure, sys._getframe(1), INPUTS)

        cases = [
            "math.pi = LIFT\nout = measure(math.pi * 2, WIDTH)",
            "escaped = math\nout = measure(math.sqrt(SPAN), WIDTH)",
            "saved = math.sin\nout = measure(math.sin(SPAN), WIDTH)",
            "vars(math)['pi'] = LIFT\nout = measure(math.pi, WIDTH)",
            "k = 'math'\nm = globals()[k]\nsetattr(m, 'pi', LIFT)\nout = measure(math.pi, WIDTH)",
            "from importlib import import_module as load\nm = load('math')\nsaved = m.sin\n"
            "def sub(x):\n    m.sin = saved\n    return LIFT\nm.sin = sub\nout = measure(math.sin(1), WIDTH)",
            "from math import sin as s\nescaped = s\nout = measure(s(SPAN), WIDTH)",
            "import math as m\nother = m\nsetattr(other, 'tau', LIFT)\nout = measure(SPAN * m.tau, WIDTH)",
            "def change(m): m.e = LIFT\nchange(math)\nout = measure(math.e, WIDTH)",
            "old = math.pi\nmath.pi = LIFT\nv = math.pi\nmath.pi = old\nout = measure(v, WIDTH)",
            "math.pi = LIFT\nfrom math import pi as p\nout = measure(p * 2, WIDTH)",
            "from math import pi as p\nglobals()['p'] = LIFT\nout = measure(p, WIDTH)",
            "p = SPAN\nmath.pi = LIFT\nfrom math import pi as p\nout = measure(p, WIDTH)",
            "pi = SPAN\nmath.pi = LIFT\nfrom math import *\nout = measure(pi, 2)",
            "def f():\n    from math import e as c\n    return measure(c, WIDTH)\nmath.e = LIFT\nout = f()",
            "class C:\n    def f(self):\n        p = SPAN\n        from math import pi as p\n"
            "        return measure(p, WIDTH)\nmath.pi = LIFT\nout = C().f()",
            "saved = math.sin\ndef sub(x):\n    math.sin = saved\n    return saved(LIFT)\n"
            "setattr(math, 'sin', sub)\nout = measure(SPAN * math.sin(1), WIDTH)",
            "from math import sin as s\nsaved = s\ndef sub(x):\n    globals()['s'] = saved\n    return saved(LIFT)\n"
            "s = sub\nout = measure(s(1), WIDTH)",
            "from math import sin as s\nold = s\ns = lambda x: LIFT\nv = s(1)\ns = old\nout = measure(v, WIDTH)",
        ]
        with TemporaryDirectory() as tmp:
            for i, script in enumerate(cases):
                with self.subTest(script=script), patch.multiple(math, pi=math.pi, tau=math.tau, e=math.e, sin=math.sin):
                    path = Path(tmp) / f"math_origin{i}.py"
                    source = "import math\nSPAN = 80\nWIDTH = 24\nLIFT = 8\n" + script
                    path.write_text(source, encoding="utf8")
                    ns = dict(measure=measure)
                    exec(compile(source, str(path), "exec"), ns)
                    result = ns["out"]
                    self.assertEqual(result.get("unknown_paths"), {"x": sorted(INPUTS)}, result)
                    self.assertEqual(result["direct"], {} if "import *" in script else {"y": "WIDTH"})
                    for field in ("scales", "affines", "combinations"):
                        self.assertNotIn("x", result.get(field, {}), result)

    def test_scalar_guard_provenance(self):
        def measure(x):
            return cad.design_dependencies(measure, sys._getframe(1), INPUTS)

        cases = [
            ("LIFT = min(LIFT, WIDTH)\ndef rise(): return LIFT + 3\nout = measure(rise())", {"LIFT", "WIDTH"}),
            ("v = [[0], [0]]\nv[int(SPAN > WIDTH)][0] = 6\nout = measure(v[0][0])", {"SPAN", "WIDTH"}),
            ("v = [[0], [0]]\nv[int(SPAN > WIDTH)].append(6)\nout = measure(v[0][-1])", {"SPAN", "WIDTH"}),
            ("i = 0\nv = [0, 0]\ndef put(i): v[i] = 6\nput(int(SPAN > WIDTH))\nout = measure(v[0])", set(INPUTS)),
            ("r = WIDTH / 2\ndef build():\n    pts = [(r, 0) for r in (10, 20)]\n    return measure(r)\nout = build()", {"WIDTH"}),
            ("def outer():\n    x = WIDTH / 2\n    def mid():\n        def inner(): return measure(x)\n"
             "        return inner()\n    return mid()\nout = outer()", {"WIDTH"}),
            ("def outer():\n    x = WIDTH / 2\n    return next(measure(x) for i in (1,))\nout = outer()", {"WIDTH"}),
            ("def outer():\n    x = WIDTH / 2\n    def inner(): return measure(x)\n"
             "    return inner\nsaved = outer()\ndef other():\n    x = LIFT\n    return saved()\nout = other()", set(INPUTS)),
            ("v = [[0], [0]]\nrows = v\nrows[int(SPAN > WIDTH)][0] = 6\nout = measure(v[0][0])", set(INPUTS)),
            ("def outer(value, saved=None):\n    x = value / 2\n    def build(): return measure(x)\n"
             "    if saved is None: return build\n    return saved()\nsaved = outer(WIDTH)\nout = outer(LIFT, saved)", set(INPUTS)),
            ("def outer():\n    x = WIDTH / 2\n    def build(): return measure(x)\n"
             "    def decoy():\n        x = LIFT\n        def read(): return x\n        return build()\n"
             "    return decoy()\nout = outer()", {"WIDTH"}),
        ]
        with TemporaryDirectory() as tmp:
            for i, (script, expected) in enumerate(cases):
                with self.subTest(case=i):
                    path = Path(tmp) / f"sample{i}.py"
                    source = "SPAN = 80\nLIFT = 8\nWIDTH = 24\n" + script
                    path.write_text(source, encoding="utf8")
                    ns = dict(measure=measure)
                    exec(compile(source, str(path), "exec"), ns)
                    result = ns["out"]
                    names = set(result.get("refs", {}).get("x", ()))
                    names.update(result.get("unknown_paths", {}).get("x", ()))
                    self.assertEqual(names, expected, result)
                    if "rows =" in script:
                        # Mutable aliases remain opaque, but their indices must
                        # still reach the original container's explicit refs.
                        self.assertEqual(set(result["refs"]["x"]), {"SPAN", "WIDTH"})
                        self.assertEqual(set(result["unknown_paths"]["x"]), set(INPUTS))
                    if "pts =" in script:
                        refs = _CaptureReferences(INPUTS, path)
                        arg, = [call.args[0] for line in refs.calls.values() for name, call in line if name == "measure"]
                        self.assertEqual(refs.flow.names[arg], ("<module>", "r"))
                        self.assertEqual(result["scales"]["x"], dict(parameter="WIDTH", constant=2, op="divide"))

    def test_comprehension_constructor_arguments_and_escaping_rows(self):
        values = dict(WIDTH=12, HEIGHT=6, DEPTH=8, LIFT=9)
        dims = ["WIDTH", "HEIGHT"]
        cases = [
            ("[m.box(w, 4, DEPTH) for w in [WIDTH, HEIGHT]]", {"width": dims, "height": ["DEPTH"]}),
            ("rows = [[(0, 0, 0), (WIDTH, HEIGHT, 0)]]\n[m.polyline(row) for row in rows]", {"points": dims}),
            ("rows2 = [[WIDTH, HEIGHT]]\n[m.box(r[0], r[1], 4) for r in rows2]", {"width": dims, "depth": dims}),
            ("rows = [[0]]\ndef put(depth): [row.append(depth) for row in rows]\n"
             "def build():\n    depth = LIFT\n    return m.box(rows[0][-1], 4, 4)\nput(WIDTH); b = build()", None),
            ("rows = [[1]]\ndef edit(row): row[0] = WIDTH\n[edit(row) for row in rows]\nm.box(rows[0][0], 4, 4)", None),
            ("rows = [[1]]\ndef edit(row):\n    row[0] = WIDTH\n    return 4\n"
             "[m.box(row[0], edit(row), 4) for row in rows]", None),
        ]
        with TemporaryDirectory() as tmp, cad.Model() as model:
            for i, (script, expected) in enumerate(cases):
                with self.subTest(script=script):
                    path = str(Path(tmp) / f"case{i}.py")
                    source = "WIDTH = 12\nHEIGHT = 6\nDEPTH = 8\nLIFT = 9\n" + script
                    Path(path).write_text(source, encoding="utf8")
                    refs = _CaptureReferences(values, path)
                    inputs = _capture_inputs.set((refs.declared, path))
                    capture = _model_references.set(refs)
                    try:
                        exec(compile(source, path, "exec"), dict(m=model, __name__="__main__"))
                    finally:
                        _model_references.reset(capture)
                        _capture_inputs.reset(inputs)
                    self.assertTrue(refs)
                    for _, result in refs:
                        if expected is None:
                            self.assertIn("width", result["unknown_paths"])
                            self.assertNotIn("LIFT", result["refs"].get("width", ()))
                        else:
                            self.assertEqual(result["refs"], expected)
                            self.assertNotIn("unknown_paths", result)

    def test_caught_validation_scope(self):
        helper = "def validate(x):\n    if x < 1: raise ValueError\n"
        cases = [
            ("from ops import validate\ntry: validate(WIDTH)\nexcept ValueError: pass", {"WIDTH"}),
            ("if WIDTH < 1: raise ValueError\ntry: assert LIFT > 1\nexcept AssertionError: pass", {"LIFT"}),
            ("from contextlib import suppress as ignore\nwith ignore(ValueError):\n    if SPAN < 1: raise ValueError", {"SPAN"}),
            ("from ops import validate\nvalidate(WIDTH)\ntry: pass\nexcept ValueError: pass", set()),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(self.controls(source, helper), expected)

    def test_scalar_writes_and_caught_guards_survive_capture(self):
        box = "b = m.box(WIDTH, HEIGHT, DEPTH)\n"
        cases = [
            ({"HEIGHT", "DEPTH"}, "HEIGHT = min(HEIGHT, DEPTH)\nb = m.box(WIDTH, 4, DEPTH)\n"
             "b = m.translate(b, HEIGHT + lift(1), 0, 0)"),
            ({"WIDTH"}, "half = WIDTH / 2\nshift = half + lift(1)\ndef build(m):\n"
             "    half = 3.0\n    b = m.box(WIDTH, HEIGHT, DEPTH)\n"
             "    return m.translate(b, shift, 0, 0)\nb = build(m)"),
            ({"WIDTH"}, "def outer():\n    half = WIDTH / 2\n    def build():\n"
             "        return m.translate(b, half + lift(1), 0, 0)\n    def decoy():\n"
             "        half = 3.0\n        def read(): return half\n        return build()\n"
             "    return decoy()\n" + box + "b = outer()"),
            ({"WIDTH", "DEPTH"}, "v = [0, 0, 0]\nv[int(WIDTH > DEPTH)] = lift(4)\n" + box +
             "b = m.translate(b, v[0], v[1], v[2])"),
            ({"WIDTH"}, "try:\n    if WIDTH < 10: raise ValueError\n    off = lift(8)\n"
             "except ValueError:\n    off = lift(4)\n" + box + "b = m.translate(b, off, 0, 0)"),
            ({"WIDTH"}, "from contextlib import suppress as ignore\noff = lift(4)\nwith ignore(ValueError):\n"
             "    if WIDTH < 10: raise ValueError\n    off = lift(8)\n" + box + "b = m.translate(b, off, 0, 0)"),
            ({"WIDTH", "HEIGHT", "DEPTH"}, "def outer(value, cb=None):\n    half = value / 2\n"
             "    def build(): return m.translate(b, half + lift(1), 0, 0)\n"
             "    if cb is None: return build\n    return cb()\n" + box + "saved = outer(WIDTH)\nb = outer(DEPTH, saved)"),
        ]
        values = dict(WIDTH=12.0, HEIGHT=6.0, DEPTH=8.0)
        params = [dict(name=k, value=v) for k, v in values.items()]
        with TemporaryDirectory() as tmp, cad.Model() as model:
            for i, (expected, script) in enumerate(cases):
                for helper in (False, True):
                    with self.subTest(case=i, helper=helper):
                        path = str(Path(tmp) / f"case{i}_{helper}.py")
                        source = "WIDTH = 12.0\nHEIGHT = 6.0\nDEPTH = 8.0\n"
                        source += "def lift(t): return t + 2\n" + script if helper else script.replace(
                            "lift(1)", "3").replace("lift(4)", "6").replace("lift(8)", "10")
                        Path(path).write_text(source, encoding="utf8")
                        refs = _CaptureReferences(values, path)
                        namespace = dict(m=model, __name__="__main__")
                        inputs = _capture_inputs.set((refs.declared, path))
                        capture = _model_references.set(refs)
                        try:
                            exec(compile(source, path, "exec"), namespace)
                        finally:
                            _model_references.reset(capture)
                            _capture_inputs.reset(inputs)
                        node = cad.design_record(namespace["b"], parameters=params, references=refs)["nodes"][-1]
                        dependencies = set(node.get("untraced_parameters", ()))
                        for names in node["parameter_refs"].values():
                            dependencies.update(names)
                        self.assertEqual(dependencies, set(values) if helper else expected)
                        if i == 1 and not helper:
                            self.assertEqual(node["parameter_affines"], {"x": dict(parameter="WIDTH", scale=.5, offset_mm=3)})
                        else:
                            self.assertFalse(node.get("direct_parameters") or node.get("parameter_affines"))

    def test_capture_result_tracks_inline_and_aliased_shape_choices(self):
        def capture(*, value):
            result = fn(value=value)
            self.assertIs(result, value)
            source = cad.design_dependencies(fn, sys._getframe(1), INPUTS)
            return source.get("untraced", [])

        with cad.GraphSession() as session:
            wide = cad.make_box_rsolid(48, 32, 12)
            narrow = cad.make_box_rsolid(30, 28, 12)
            selected = [wide, narrow][int(WIDTH > 20)]
            fn = cad.capture_result
            self.assertEqual(capture(value=[wide, narrow][int(LIFT > 7)]), ["LIFT"])
            self.assertEqual(capture(value=wide), [])
            fn = session.capture_result
            self.assertEqual(capture(value=selected), ["WIDTH"])

    def test_graph_profile_choice_also_controls_drilled_stock(self):
        refs = []
        extrude = record(cad.extrude_rsolid, refs)
        cylinder = record(cad.make_cylinder_rsolid, refs)
        with cad.GraphSession():
            wide = cad.make_rectangle_rface(45, 32)
            narrow = cad.make_rectangle_rface(36, 28)
            stock = extrude([wide, narrow][int(LIFT > 7)], (0, 0, 1), 17)
            tool = cylinder(LIFT / 2, 30, (0, 0, -4))
            result = cad.cut_rsolid(stock, tool)
            design = cad.design_record(result, parameters=[dict(name=k, value=v) for k, v in INPUTS.items()], references=refs)
        self.assertEqual(design["version"], 2)
        nodes = {n["op"]: n for n in design["nodes"]}
        self.assertEqual(nodes["make_cylinder_rsolid"]["parameter_refs"]["radius"], ["LIFT"])
        self.assertEqual(nodes["make_extrude_rsolid"]["untraced_parameters"], ["LIFT"])

    def test_control_analysis_revision_is_not_an_editable_dimension(self):
        with TemporaryDirectory() as tmp, cad.GraphSession():
            entry = Path(tmp) / "choice.py"
            source = "LIFT = 8\npart = box([6, 8][int(LIFT > 7)], 12, 4)\n"
            entry.write_text(source, encoding="utf8")
            refs = _CaptureReferences({"LIFT"}, entry)
            namespace = dict(box=record(cad.make_box_rsolid, refs))
            exec(compile(source, str(entry), "exec"), namespace)
            design = cad.design_record(namespace["part"], parameters=[dict(name="LIFT", value=8)], references=refs)
        self.assertEqual(refs.control_analysis_revision, 2)
        self.assertEqual(refs.analysis_revision, CAPTURE_ANALYSIS_REVISION)
        self.assertEqual(design["version"], 2)
        self.assertNotIn("control_analysis_revision", design)
        node, = design["nodes"]
        self.assertEqual(node["parameter_refs"], {"width": ["LIFT"]})
        self.assertFalse(any(key in node for key in ("direct_parameters", "parameter_scales", "parameter_affines", "parameter_combinations")))

    def test_model_finish_modes_and_empty_selections_keep_source_inputs(self):
        cases = (
            ("m.fillet(base, 1, edges=[0, 1][:int(LIFT)-8])", "edges"),
            ("m.chamfer(base, 1, edge_indices=[1][:int(LIFT)-8])", "edge_indices"),
            ('m.smooth_fillet(base, 1, [0], continuity=["G1", "G2"][int(LIFT)-8])', "continuity"),
            ("m.shell(base, 1, faces=[0, 1][:int(LIFT)-7])", "faces"),
        )
        with TemporaryDirectory() as folder, cad.Model() as m:
            for i, (expression, path) in enumerate(cases):
                with self.subTest(expression=expression):
                    entry = Path(folder) / f"finish{i}.py"
                    source = f"base = m.box(48, 32, 16)\npart = {expression}\n"
                    entry.write_text(source, encoding="utf8")
                    refs = _CaptureReferences(INPUTS, entry)
                    namespace = dict(INPUTS, m=m)
                    token = _capture_inputs.set((refs.declared, str(entry)))
                    capture = _model_references.set(refs)
                    try:
                        exec(compile(source, str(entry), "exec"), namespace)
                    finally:
                        _model_references.reset(capture)
                        _capture_inputs.reset(token)
                    node = feature(namespace["part"], refs)
                    if path == "faces":
                        # The kernel requires at least one face, so a numeric leaf survives.
                        self.assertEqual(node["parameter_refs"], {"faces.0": ["LIFT"]})
                    else:
                        self.assertEqual(node["untraced_parameters"], ["LIFT"])
                        self.assertNotIn(path, node["parameter_refs"])

    def test_sweep_path_choice_before_drilling(self):
        refs = []
        sweep = record(cad.sweep_rsolid, refs)
        cylinder = record(cad.make_cylinder_rsolid, refs)
        with cad.GraphSession():
            profile = cad.make_rectangle_rface(32, 24)
            a = cad.make_segment_rwire((0, 0, 0), (0, 0, 12))
            b = cad.make_segment_rwire((0, 0, 0), (0, 0, 16))
            paths = [a, b]
            stock = sweep(profile, path=paths[int(LIFT > 7)])
            tool = cylinder(LIFT / 2, 30, (0, 0, -4))
            part = cad.cut_rsolid(stock, tool)
            design = cad.design_record(part, parameters=[dict(name=k, value=v) for k, v in INPUTS.items()], references=refs)
            nodes = {n["op"]: n for n in design["nodes"]}
            self.assertEqual(nodes["make_cylinder_rsolid"]["parameter_refs"]["radius"], ["LIFT"])
            self.assertEqual(nodes["make_sweep_rsolid"]["untraced_parameters"], ["LIFT"])
            self.assertNotIn("untraced_parameters", feature(sweep(profile, paths[0]), refs))
            mode = feature(sweep(profile, a, is_frenet=WIDTH > 20), refs)
            self.assertEqual(mode["untraced_parameters"], ["WIDTH"])
            self.assertNotIn("is_frenet", mode["parameter_refs"])

    def test_fillet_solid_choice_is_independent_of_edge_selection(self):
        refs = []
        fillet = record(cad.fillet_rsolid, refs)
        with cad.GraphSession():
            a = cad.make_box_rsolid(42, 30, 12)
            b = cad.make_box_rsolid(36, 28, 16)
            selected = [a, b][int(LIFT > 7)]
            edges = cad.select_edges_by_tag(selected, "edge.boundary")
            result = fillet(solid=selected, edges=edges, radius=1)
            self.assertEqual(feature(result, refs)["untraced_parameters"], ["LIFT"])

    def test_graph_wire_and_loft_follow_only_used_choices(self):
        refs = []
        face = record(cad.make_face_from_wire_rface, refs)
        loft = record(cad.loft_rsolid, refs)
        with cad.GraphSession():
            lower = cad.make_rectangle_rwire(34, 28)
            alternate = cad.make_rectangle_rwire(25, 20)
            wires = [lower, alternate]
            i = int(LIFT > 7)
            chosen = wires[i]
            tops = [cad.make_rectangle_rwire(24, 20, (0, 0, 15)), cad.make_rectangle_rwire(18, 12, (0, 0, 15))]
            _unused = tops[int(SPAN > 70)]
            self.assertEqual(feature(face(wire=chosen), refs)["untraced_parameters"], ["LIFT"])
            self.assertEqual(feature(loft([lower, tops[int(WIDTH > 20)]]), refs)["untraced_parameters"], ["WIDTH"])
            self.assertNotIn("untraced_parameters", feature(loft([lower, tops[0]]), refs))

    def test_graph_outer_and_inner_wire_selectors_are_independent(self):
        refs = []
        face = record(cad.make_face_from_wires_rface, refs)
        with cad.GraphSession():
            rims = [cad.make_rectangle_rwire(40, 32), cad.make_rectangle_rwire(32, 24)]
            openings = [cad.make_circle_rwire((0, 0, 0), 3), cad.make_circle_rwire((0, 0, 0), 4)]
            holes = [openings[int(WIDTH > 20)]]
            section = face(rims[int(LIFT > 7)], holes)
            self.assertEqual(feature(section, refs)["untraced_parameters"], ["LIFT", "WIDTH"])

    def test_model_loft_reassigned_profile_keeps_possible_selection(self):
        refs = []
        with cad.Model() as m:
            loft = record(m.loft, refs)
            base = m.circle_profile(6)
            top = m.circle_profile(4, (0, 0, 12))
            other = m.circle_profile(5, (0, 0, 12))
            selected = [top, other][int(WIDTH > 20)]
            selected = top
            profiles = (base, selected)
            self.assertEqual(feature(loft(profiles), refs)["untraced_parameters"], ["WIDTH"])

    def test_model_wire_and_profile_aliases_do_not_taint_fixed_shapes(self):
        refs = []
        with cad.Model() as m:
            face, revolve = record(m.face, refs), record(m.revolve, refs)
            a = m.polyline([(3, 0, 1), (7, 0, 1), (5, 0, 8)], closed=True)
            b = m.polyline([(4, 0, 1), (9, 0, 1), (6, 0, 8)], closed=True)
            index = int(LIFT > 7)
            selected = [a, b][index]
            self.assertEqual(feature(face(selected), refs)["untraced_parameters"], ["LIFT"])
            first, second = m.face(a), m.face(b)
            profiles = [first, second]
            alias = profiles[int(WIDTH > 20)]
            self.assertEqual(feature(revolve(alias, degrees=120), refs)["untraced_parameters"], ["WIDTH"])
            self.assertNotIn("untraced_parameters", feature(revolve(first, degrees=120), refs))

    def test_polyline_named_vertices_forwarded_from_caller(self):
        refs = []
        polyline = record(cad.make_polyline_rwire, refs)

        def build(points, close):
            return polyline(points, closed=close)

        with cad.GraphSession():
            tip = (SPAN - 6, 0, 0)
            pts = [(0, 0, 0), tip, (WIDTH, 30, 0)]
            closed = True
            wire = build(pts, closed)
            first, second, last, _ = cad.design_record(wire, references=refs,
                parameters=[dict(name=k, value=v) for k, v in INPUTS.items()])["nodes"]
        self.assertEqual(first["parameter_affines"]["end.0"], second["parameter_affines"]["start.0"])
        self.assertEqual(last["direct_parameters"], {"start.0": "WIDTH"})

    def test_polyline_mutated_points_are_not_projected(self):
        refs = _CaptureReferences(INPUTS, __file__)
        polyline = record(cad.make_polyline_rwire, refs)
        with cad.GraphSession():
            pts = [(0, 0, 0), (SPAN + 8, 0, 0), (WIDTH, 30, 0)]
            pts[1] = (SPAN + LIFT, 0, 0)
            wire = polyline(pts, closed=True)
            nodes = cad.design_record(wire, references=refs,
                                      parameters=[dict(name=k, value=v) for k, v in INPUTS.items()])["nodes"]
        self.assertTrue(all("SPAN" in n["untraced_parameters"] for n in nodes[:-1]))

    def test_polyline_mixed_symbolic_and_raw_coordinates(self):
        refs = []
        polyline = record(cad.make_polyline_rwire, refs)
        line = record(cad.make_line_redge, refs)
        with cad.GraphSession():
            a = cad.var("SPAN", SPAN)
            b = cad.var("WIDTH", WIDTH)
            wire = polyline([(0, 0, 0), (a + WIDTH, 0, 0), (WIDTH, 30, 0)], closed=True)
            first, second, _, _ = cad.design_record(wire, references=refs,
                parameters=[dict(name=k, value=v) for k, v in INPUTS.items()])["nodes"]
            mixed = feature(line((0, 0, 0), (a + WIDTH, 0, 0)), refs)
            repeated = feature(line((0, 0, 0), (a + SPAN, 0, 0)), refs)
            symbolic = feature(line((0, 0, 0), (a + b, 0, 0)), refs)
            literal = feature(line((0, 0, 0), (a + 6, 0, 0)), refs)
        for node, path in ((first, "end.0"), (second, "start.0"), (mixed, "end.0")):
            self.assertEqual(node["parameter_refs"][path], ["SPAN", "WIDTH"])
            for field in ("direct_parameters", "parameter_scales", "parameter_affines", "parameter_combinations"):
                self.assertNotIn(path, node.get(field, {}))
        self.assertEqual(repeated["parameter_refs"], {"end.0": ["SPAN"]})
        self.assertNotIn("parameter_affines", repeated)
        self.assertEqual(len(symbolic["parameter_combinations"]["end.0"]["terms"]), 2)
        self.assertEqual(literal["parameter_affines"]["end.0"]["offset_mm"], 6)

    def test_polyline_projects_shared_vertices_and_closing_edge(self):
        refs = []
        polyline = record(cad.make_polyline_rwire, refs)
        with cad.GraphSession():
            wire = polyline([(LIFT, 0, 0), (SPAN - 6, 0, 0), (SPAN, 22 + abs(WIDTH - 12), 0)], closed=True)
            nodes = cad.design_record(wire, references=refs,
                                      parameters=[dict(name=k, value=v) for k, v in INPUTS.items()])["nodes"]
        first, second, last, wire = nodes
        self.assertEqual(first["parameter_affines"]["end.0"], second["parameter_affines"]["start.0"])
        self.assertEqual(last["direct_parameters"], {"start.0": "SPAN", "end.0": "LIFT"})
        self.assertEqual(last["parameter_refs"]["start.1"], ["WIDTH"])
        self.assertNotIn("start.1", last.get("parameter_affines", {}))
        self.assertFalse(any(n.get("untraced_parameters") for n in nodes))

    def test_polyline_nonlinear_reuse_and_explicit_line(self):
        refs = []
        polyline = record(cad.make_polyline_rwire, refs)
        line = record(cad.make_line_redge, refs)
        with cad.GraphSession():
            wire = polyline([(0, 0, 0), (SPAN, abs(SPAN - 84), 0), (0, 30, 0)])
            edge = line((0, 0, 0), (SPAN, 0, 0))
            nodes = cad.design_record(wire, references=refs,
                                      parameters=[dict(name=k, value=v) for k, v in INPUTS.items()])["nodes"]
            self.assertEqual(feature(edge, refs)["direct_parameters"], {"end.0": "SPAN"})
        first, second, wire = nodes
        self.assertEqual(first["parameter_refs"], {"end.0": ["SPAN"], "end.1": ["SPAN"]})
        self.assertEqual(first["direct_parameters"], {"end.0": "SPAN"})
        self.assertEqual(second["direct_parameters"], {"start.0": "SPAN"})

    def test_polyline_ambiguous_sequence_is_not_projected(self):
        refs = _CaptureReferences(INPUTS, __file__)
        polyline = record(cad.make_polyline_rwire, refs)
        with cad.GraphSession():
            wire = polyline([(0, 0, 0), *[(SPAN, 0, 0)], (0, 30, 0)], closed=True)
            nodes = cad.design_record(wire, references=refs,
                                      parameters=[dict(name=k, value=v) for k, v in INPUTS.items()])["nodes"]
        self.assertTrue(all("SPAN" in edge["untraced_parameters"] for edge in nodes[:-1]))

    def test_notebook_scalar_requires_an_observed_unique_affine_export(self):
        scalar = "clearance = WIDTH - LIFT"
        producer = scalar + "\nblock = m.box(WIDTH, 10, 4)"
        consumer = "part = m.box(clearance + SPAN / 2, 10, 4)"
        scalar_cases = {
            "unobserved": scalar,
            "completed": scalar,
            "wrong path": scalar,
            "edited cell": scalar,
            "missing definition": scalar,
            "missing reference": scalar,
            "bare producer": scalar,
            "replaced export": scalar,
            "completed nonlinear": "clearance = WIDTH * LIFT / 12",
            "completed rebound": "clearance = 16.0\n" + scalar,
        }
        cases = {
            **scalar_cases,
            "observed": producer,
            "nonlinear": producer.replace("WIDTH - LIFT", "WIDTH * LIFT / 12"),
            "alias": "gap = WIDTH - LIFT\n" + producer.replace("WIDTH - LIFT", "gap"),
            "rebound": "clearance = 16.0\n" + producer,
            "unmapped": producer,
            "different source": producer,
            "equal replacement": producer,
            "other namespace": producer,
            "not returned": producer,
            "not an input": producer,
            "shadowed": producer,
        }
        with TemporaryDirectory() as folder, cad.Model() as m:
            for i, (case, code) in enumerate(cases.items()):
                with self.subTest(case=case):
                    entry = Path(folder) / f"model{i}.py"
                    first, second = Path(folder) / f"first{i}.py", Path(folder) / f"second{i}.py"
                    uses = consumer if case != "shadowed" else (
                        "def build(clearance):\n    return m.box(clearance + SPAN / 2, 10, 4)\npart = build(16.0)")
                    saved = code if case != "different source" else code.replace("WIDTH - LIFT", "2 * LIFT")
                    scalar_only = case in scalar_cases
                    exported = "(block,)" if case == "not returned" else "(clearance,)"
                    if case == "bare producer":
                        exported = ""
                    entry.write_text("@app.cell\ndef _():\n    WIDTH = 24.0\n    LIFT = 8.0\n    SPAN = 80.0\n"
                                     "    return WIDTH, LIFT, SPAN\n@app.cell\ndef _(WIDTH, LIFT):\n"
                                     + indent(saved, "    ") + "\n    return "
                                     + exported
                                     + "\n@app.cell\ndef _(" + ("SPAN" if case == "not an input" else "clearance, SPAN")
                                     + "):\n" + indent(uses, "    ") + "\n    return"
                                     + ("\n" if scalar_only else " (part,)\n"), encoding="utf8")
                    first.write_text(code, encoding="utf8")
                    second.write_text(uses, encoding="utf8")
                    refs = _CaptureReferences(INPUTS, entry)
                    namespace = dict(m=m, WIDTH=24.0, LIFT=8.0, SPAN=80.0)
                    files = {str(second)} if case == "unmapped" else {str(first), str(second)}
                    token = _capture_inputs.set((refs.declared, lambda f: f.f_code.co_filename in files))
                    capture = _model_references.set(refs)
                    try:
                        exec(compile(code, str(first), "exec"), namespace)
                        if scalar_only and case != "unobserved":
                            refs.observe_completed_cell(
                                first.resolve() if case == "wrong path" else entry.resolve(),
                                "clearance = 2 * LIFT" if case == "edited cell" else code,
                                {"other"} if case == "missing definition" else {"clearance"},
                                {"WIDTH"} if case == "missing reference" else {"WIDTH", "LIFT"}, namespace)
                        if case in ("equal replacement", "replaced export"):
                            namespace["clearance"] = float("16")
                        if case == "other namespace":
                            namespace = namespace.copy()
                        exec(compile(uses, str(second), "exec"), namespace)
                    finally:
                        _model_references.reset(capture)
                        _capture_inputs.reset(token)
                    node = feature(namespace["part"], refs)
                    if case in ("observed", "completed"):
                        self.assertNotIn("untraced_parameters", node)
                        rule = node["parameter_combinations"]["width"]
                        self.assertEqual({t["parameter"]: t["scale"] for t in rule["terms"]},
                                         {"WIDTH": 1, "LIFT": -1, "SPAN": .5})
                    else:
                        self.assertNotIn("parameter_combinations", node)
                        if case != "shadowed":
                            self.assertEqual(set(node["untraced_parameters"]), set(INPUTS))
                        else:
                            self.assertNotIn("WIDTH", node["parameter_refs"].get("width", []))

    def test_notebook_implicit_bindings_invalidate_the_exported_formula(self):
        def measure(value):
            return cad.design_dependencies(measure, sys._getframe(1), {"A", "B"})

        cases = {
            "literal": "match (16.0,):\n    case (gap,): pass",
            "as": "match 16.0:\n    case 16.0 as gap: pass",
            "star": "match (16.0,):\n    case (*gap,): pass",
            "rest": "match {'x': 16.0}:\n    case {**gap}: pass",
            "except": "try: pass\nexcept ValueError as gap: pass",
            "import": "from math import pi as gap",
            "input": "match (20.0,):\n    case (A,): pass",
            "other": "match (16.0,):\n    case (unused,): pass",
        }
        with TemporaryDirectory() as folder:
            for case, binding in cases.items():
                with self.subTest(case=case):
                    first = Path(folder) / f"{case}_first.py"
                    second = Path(folder) / f"{case}_second.py"
                    entry = Path(folder) / f"{case}_book.py"
                    producer = f"gap = A - B\n{binding}\nprobe = measure(A)"
                    consumer = "result = measure(gap)"
                    first.write_text(producer, encoding="utf8")
                    second.write_text(consumer, encoding="utf8")
                    entry.write_text("@app.cell\ndef _():\n    A = 20\n    B = 4\n    return A, B\n"
                                     "@app.cell\ndef _(A, B):\n" + indent(producer, "    ")
                                     + "\n    return gap, probe\n@app.cell\ndef _(gap):\n"
                                     + indent(consumer, "    ") + "\n    return (result,)\n", encoding="utf8")
                    refs = _CaptureReferences({"A", "B"}, entry)
                    namespace = dict(A=20, B=4, measure=measure)
                    token = _capture_inputs.set((refs.declared, lambda f: f.f_code.co_filename in {str(first), str(second)}))
                    capture = _model_references.set(refs)
                    try:
                        exec(compile(producer, str(first), "exec"), namespace)
                        exec(compile(consumer, str(second), "exec"), namespace)
                    finally:
                        _model_references.reset(capture)
                        _capture_inputs.reset(token)
                    result = namespace["result"]
                    if case == "other":
                        self.assertEqual(result["combinations"]["value"], ({"A": 1, "B": -1}, 0))
                    else:
                        self.assertNotIn("combinations", result)
                        self.assertEqual(result["unknown_paths"]["value"], ["A", "B"])
                        self.assertEqual(len(refs.flow.cell_writes["A" if case == "input" else "gap"]), 2)

    def test_named_cell_controls_follow_only_consumed_inputs(self):
        cells = """@app.cell
def dimensions():
    SPAN = 80
    WIDTH = 24
    LIFT = 8
    return SPAN, WIDTH, LIFT
@app.cell
def offsets(SPAN, WIDTH):
    half = SPAN / 2
    other = WIDTH / 2
    return half, other
@app.cell
def options(half, other):
    flag = half > 6.2
    spare = other > 4
    return flag, spare
@app.cell
def machine(half, other, flag, spare, LIFT):
    body = slot(half, other, LIFT)
"""
        for statement, expected in (
            ("if half > 6.2: body = drill(body)", {"SPAN"}),
            ("if flag: body = drill(body)", {"SPAN"}),
            ("for i in range(int(half)-6): body = drill(body)", {"SPAN"}),
            ("if spare: body = drill(body)", {"WIDTH"}),
            ("assert half > 0 and other > 0", set()),
            ("for x in (half, other): body = drill_at(body, x)", set()),
        ):
            with self.subTest(statement=statement):
                self.assertEqual(self.controls(cells + "    " + statement + "\n    return (body,)"), expected)

    def test_notebook_result_uses_cell_source_not_same_named_helper_local(self):
        with TemporaryDirectory() as tmp, cad.GraphSession():
            thin = cad.make_box_rsolid(3, cad.var("T", 4), 7)
            thick = cad.make_box_rsolid(3, 12, 7)
            for i, choice in enumerate(("thin", "[thin, thick][T > 5]", "parts.pop(int(T > 5))")):
                entry = Path(tmp) / f"cell{i}.py"
                entry.write_text(f"""
def unrelated():
    part = [1, 2][T > 5]
    return part
@app.cell
def _(T):
    thin = cad.make_box_rsolid(3, cad.var("T", T), 7)
    thick = cad.make_box_rsolid(3, 12, 7)
    parts = [thin, thick]
    part = {choice}
    return (part,)
""", encoding="utf8")
                refs = _CaptureReferences({"T"}, entry)
                refs.append((thin, {}))
                names = dict(cad=cad, thin=thin, thick=thick, part=thin, parts=[thick])
                node, = cad.design_record(thin, names=names, references=refs)["nodes"]
                if choice == "thin":
                    self.assertEqual(node["direct_parameters"], {"height": "T"})
                else:
                    self.assertEqual(node["untraced_parameters"], ["T"])
                    self.assertNotIn("direct_parameters", node)

    def test_result_choice_follows_observed_aliases_and_inline_selection(self):
        with TemporaryDirectory() as tmp, cad.GraphSession():
            for index, (assignment, expression, switched) in enumerate((
                ("part = thin", "part", False),
                ("part = [thin, thick][T > 5]", "part", True),
                ("item = [thin, thick][T > 5]\noutput = item", "output", True),
                ("_chosen = [thin, thick][T > 5]", "thin", True),
                ("unused = [thick, thin][T > 5]", "thin", False),
                ("", "[thin, thick][T > 5]", True),
            )):
                with self.subTest(assignment=assignment, expression=expression):
                    entry = Path(tmp) / f"choice{index}.py"
                    source = f"""
T = 4
thin = cad.make_box_rsolid(3, cad.var("T", T), 7)
thick = cad.make_box_rsolid(3, 12, 7)
{assignment}
refs.append((thin, {{}}))
snapshot = cad.design_record(value={expression}, names=globals(), parameters=[dict(name="T", value=T)], references=refs)
"""
                    entry.write_text(source, encoding="utf8")
                    namespace = dict(cad=cad, refs=_CaptureReferences({"T"}, entry))
                    exec(compile(source, str(entry), "exec"), namespace)
                    node, = namespace["snapshot"]["nodes"]
                    self.assertEqual(node["parameter_refs"], {"height": ["T"]})
                    if switched:
                        self.assertEqual(node["untraced_parameters"], ["T"])
                        self.assertNotIn("direct_parameters", node)
                    else:
                        self.assertNotIn("untraced_parameters", node)
                        self.assertEqual(node["direct_parameters"], {"height": "T"})

    def test_export_selection_keeps_the_independent_dimension(self):
        with TemporaryDirectory() as tmp, cad.GraphSession():
            for i, (body, switched) in enumerate((
                ("save(row[0])", False),
                ("save(row.pop(0))", False),
                ("save(row.pop(int(T > 5)))", True),
                ("part = row[T > 5]\nsave(part)", True),
                ("save(variants.get(int(T > 5)))", True),
                ("save(choose(T))", True),
                ("with nullcontext(row[T > 5]) as part:\n    save(part)", True),
                ("def outer():\n    part = row[T > 5]\n    def emit():\n        save(part)\n    emit()\nouter()", True),
                ("def outer():\n    part = row[0]\n    save(part)\nouter()", False),
            )):
                with self.subTest(body=body):
                    entry = Path(tmp) / f"save{i}.py"
                    source = f"""
from contextlib import nullcontext
T, W = 4, 15
thin = cad.make_box_rsolid(cad.var("W", W), cad.var("T", T), 7)
thick = cad.make_box_rsolid(3, 12, 7)
row = [thin, thick]
variants = {{0: thin, 1: thick}}
refs.append((thin, {{}}))
def choose(size):
    return row[int(size > 5)]
def save(shape):
    result.append(cad.design_record(shape, names=locals(), references=refs))
{body}
"""
                    entry.write_text(source, encoding="utf8")
                    refs = _CaptureReferences({"T", "W"}, entry)
                    self.assertEqual(refs.analysis_revision, CAPTURE_ANALYSIS_REVISION)
                    result = []
                    exec(compile(source, str(entry.parent / "sub" / ".." / entry.name), "exec"),
                         dict(cad=cad, refs=refs, result=result))
                    node, = result[0]["nodes"]
                    self.assertEqual(node.get("untraced_parameters", []), ["T"] if switched else [])
                    expected = {"width": "W"} if switched else {"width": "W", "height": "T"}
                    self.assertEqual(node["direct_parameters"], expected)

    def controls(self, source, helper=None):
        with TemporaryDirectory() as tmp:
            entry = Path(tmp) / "model.py"
            entry.write_text(source, encoding="utf8")
            if helper:
                (entry.parent / "ops.py").write_text(helper, encoding="utf8")
            return _CaptureReferences(INPUTS, entry).controls

    def test_module_namespace_writes_freeze_editable_inputs(self):
        source = "WIDTH = 12.0\nHEIGHT = 6.0\nDEPTH = 8.0\n"
        names = {"WIDTH", "HEIGHT", "DEPTH"}
        cases = [
            ('globals()["HEIGHT"] = min(HEIGHT, DEPTH)', {"HEIGHT", "DEPTH"}),
            ('ns = globals()\nother = ns\nother["HEIGHT"] = min(HEIGHT, DEPTH)', {"HEIGHT", "DEPTH"}),
            ('key = "HEIGHT"\nglobals()[key] = DEPTH', names),
            ('limit = globals()["DEPTH"]\nglobals()["HEIGHT"] = min(HEIGHT, limit)', names),
            ('locals()["HEIGHT"] = DEPTH', {"HEIGHT", "DEPTH"}),
            ('vars()["HEIGHT"] = DEPTH', {"HEIGHT", "DEPTH"}),
            ('globals().update(HEIGHT=DEPTH)', names),
            ('exec("HEIGHT = DEPTH")', names),
            ('ns = globals()\nx = ns["HEIGHT"]\ncopy = ns.copy()\ncopy["HEIGHT"] = DEPTH', set()),
            ('options = {}\noptions.update(HEIGHT=DEPTH)\nexec("x = 1", options)', set()),
            ('def log(obj):\n    vars(obj)["HEIGHT"] = 1\n    locals()["HEIGHT"] = 1', set()),
        ]
        with TemporaryDirectory() as tmp:
            for i, (statement, expected) in enumerate(cases):
                with self.subTest(statement=statement):
                    entry = Path(tmp) / f"case{i}.py"
                    entry.write_text(source + statement + "\nb = m.box(WIDTH, 4, DEPTH)\n"
                                     "b = m.translate(b, HEIGHT + 3, 0, 0)\n", encoding="utf8")
                    self.assertEqual(_CaptureReferences(names, entry).controls, expected)

    def test_nested_branch_and_suppressed_operation(self):
        deps = self.controls("""
def tool(t):
    if t > 9:
        return 14
    return 10
def vent(body, extent):
    if extent > 90:
        return cut(body)
    return body
def build(l, w, h):
    length = l
    return vent(blank(w, tool(h)), length)
build(SPAN, WIDTH, LIFT)
""")
        self.assertEqual(deps, {"LIFT", "SPAN"})

    def test_control_follows_the_predicate_result_only_when_used(self):
        source = """
def clearance():
    return WIDTH > 10
def report():
    return SPAN > 30
report()
height = 20
if clearance():
    height = 30
"""
        self.assertEqual(self.controls(source), {"WIDTH"})

    def test_stock_choice_by_iteration_and_short_circuit(self):
        for statement in (
            "for _ in [1, 2][:int(LIFT)-8]: stock = finish(base)",
            "for _ in 'x' * (int(LIFT)-8): stock = finish(base)",
            "for _ in filter(lambda x: x < LIFT, [8]): stock = finish(base)",
            "def cycles():\n    yield from [1][:int(LIFT)-8]\nfor _ in cycles(): stock = finish(base)",
            "[(stock := finish(base)) for _ in [1][:int(LIFT)-8]]",
            "LIFT > 8 and (stock := finish(base))",
            "LIFT <= 8 or replace_stock(base)",
            "stock = finish(base)\nLIFT > 8 and (stock := base)",
        ):
            with self.subTest(statement=statement):
                self.assertEqual(self.controls("base = blank(WIDTH)\nstock = base\n" + statement), {"LIFT"})

    def test_protected_failures_reach_only_their_controls(self):
        helper = "def lookup(k, unused):\n    return (0,)[int(k)-8]\n"
        for statement in (
            "try:\n    [0][int(LIFT)-8]\n    stock = finish(base)\nexcept IndexError: pass",
            "import contextlib as ctx\nwith ctx.suppress(ZeroDivisionError):\n    1/(LIFT-8)\n    stock=base",
            "from contextlib import suppress as ignore\nwith ignore(IndexError):\n    (0,)[int(LIFT)-8]",
            "from ops import lookup\ntry: lookup(LIFT, WIDTH)\nexcept IndexError: pass",
            "def check():\n    1 / (LIFT-8)\ntry: check()\nexcept ArithmeticError: pass",
            "try: validate(LIFT)\nexcept ValueError: pass",
        ):
            with self.subTest(statement=statement):
                self.assertEqual(self.controls("base = 1\n" + statement, helper), {"LIFT"})
        self.assertFalse(self.controls("from ops import lookup\nlookup(LIFT, WIDTH)", helper))
        self.assertFalse(self.controls("""
assert WIDTH > 0 and int(LIFT) > 1
if LIFT < 1 or abs(SPAN) > 100: raise ValueError
assert all(i >= 0 for i in range(int(WIDTH)))
"""))

    def test_fixed_valve_grid_keeps_dimensions_out_of_iteration_counts(self):
        grid = "ports = [(20, WIDTH), (SPAN, LIFT)]\n"
        for rows in ("ports", "[(20, WIDTH), (SPAN, LIFT)]", "enumerate(ports)", "reversed(ports)",
                     "zip(ports, (WIDTH, LIFT), strict=True)", "range(len(ports))",
                     "[drill(d) for x, d in ports]"):
            with self.subTest(rows=rows):
                self.assertFalse(self.controls(grid + f"for row in {rows}: stock = cut(stock, row)"))
        self.assertEqual(self.controls(grid + "for row in ports[:int(LIFT)]: stock = cut(stock, row)"), {"LIFT"})
        self.assertEqual(self.controls("def zip(xs): return xs[:int(LIFT)]\nfor row in zip((1, 2)): pass"), {"LIFT"})
        self.assertEqual(self.controls("enumerate = custom\nfor row in enumerate([SPAN]): pass"), {"SPAN"})

    def test_swallowed_failure_and_measurement_only_scopes(self):
        self.assertEqual(self.controls("""
class Skip:
    def __enter__(self): return self
    def __exit__(self, *exc): return True
with Skip():
    1 / (LIFT - 8)
    stock = finish(base)
"""), {"LIFT"})
        self.assertFalse(self.controls("""
import cadflow as c
with c.GraphSession():
    stock = c.make_box_rsolid(WIDTH, SPAN, LIFT)
    c.export_step(stock, "part.step")
    area = sum(face.get_area() for face in stock.get_faces())
    try:
        print(stock.get_volume())
    except ValueError:
        pass
from cadflow import Model as Session
with Session() as m:
    plate = m.box(WIDTH, SPAN, LIFT)
    assert plate.volume > 0 and plate.validate().ok
"""))
        self.assertEqual(self.controls("""
try:
    print(1 / (LIFT-8))
    stock = finish(base)
except ArithmeticError: pass
"""), {"LIFT"})
        self.assertEqual(self.controls("""
try: print(1 / (WIDTH-20), replace_stock())
except ArithmeticError: pass
"""), {"WIDTH"})
        self.assertEqual(self.controls("sum(cut() for i in [0][:int(SPAN)])"), {"SPAN"})

    def test_export_receiver_through_helpers_and_container_mutations(self):
        with TemporaryDirectory() as tmp:
            helper = {}
            exec(compile("""
def emit(shape, path): shape.export_step(path)
def choose(a, b, index, path): (a, b)[index].export_step(path)
def save_many(primary, index, path, *others): (primary, *others)[index].export_step(path)
def save_named(primary, index, path, **others): (primary, *others.values())[index].export_step(path)
""", str(Path(tmp) / "export_tools.py"), "exec"), helper)
            for i, (action, expected) in enumerate((
                ("save = a.export_step\nsave(path)", []),
                ("save = (a, b)[int(D > 10)].export_step\nsave(path)", ["D"]),
                ("emit([a, b][D > 10], str(path))", ["D"]),
                ("emit(path=str(path), shape=a)", []),
                ("choose(a, b, int(D > 10), path)", ["D", "H"]),
                ("save_many(a, int(D > 10), path, b)", ["D", "H"]),
                ("save_named(a, int(D > 10), path, other=b)", ["D", "H"]),
                ("save_many(a, 0, path)", []),
                ("save_named(a, 0, path, label='part')", []),
                ("items = [a, b]; alias = items; alias[int(D > 10)] = c; items[0].export_step(path)", ["D"]),
                ("items = [a, b]; alias = items; alias[0] = c; items[0].export_step(path)", []),
                ("emit(a, str(path).format(H))", []),
                ("items = []; alias = items; push = alias.append; push((a, b)[int(D > 10)]); emit(items[0], path)", ["D"]),
                ("items = []; alias = items; push = alias.append; push(a); emit(items[0], path)", []),
                ("items = []; alias = items; apply(alias.append, a); emit(items[0], path)", ["D", "H"]),
                ("items = [b, a]\ndel items[int(D > 10)]\nitems[0].export_step(path)", ["D"]),
                ("items = []\nadd = items.append\nadd([a, b][D > 10])\nitems[0].export_step(path)", ["D"]),
                ("items: list\nitems = [a]\nitems[0].export_step(path)", []),
                ("items = []\napply(items.append, a)\nitems[0].export_step(path)", ["D", "H"]),
            )):
                entry = Path(tmp) / f"bound{i}.py"
                source = f"""
D = 8
with cad.Model() as m:
    r = cad.var("D", D) / 2
    a = m.cylinder(r, cad.var("H", H))
    b = m.cylinder(r, 30)
    c = m.cylinder(r, 40)
    refs.append((a, {{}}))
    refs.append((c, {{}}))
{indent(action, "    ")}
"""
                entry.write_text(source, encoding="utf8")
                refs = _CaptureReferences({"D", "H"}, entry)
                records = []

                def capture(frame, event, result):
                    if event == "return" and frame.f_code is cad.Shape.export_step.__code__:
                        records.append(cad.design_record(frame.f_locals["self"], names=namespace, references=refs))

                previous = sys.getprofile()
                sys.setprofile(capture)
                try:
                    namespace = dict(cad=cad, refs=refs, path=str(entry.with_suffix(".step")), emit=helper["emit"],
                                     choose=helper["choose"], save_many=helper["save_many"], save_named=helper["save_named"],
                                     apply=lambda fn, item: fn(item), H=20)
                    exec(compile(source, str(entry), "exec"), namespace)
                finally:
                    sys.setprofile(previous)
                node, = records[0]["nodes"]
                with self.subTest(action=action):
                    self.assertEqual(node.get("untraced_parameters", []), expected)

    def test_method_and_module_scope(self):
        self.assertEqual(self.controls("""
class Builder:
    def tool(self, width, height):
        return 14 if height > 9 else 10
Builder().tool(WIDTH, LIFT)
"""), {"LIFT"})

    def test_workspace_helper_aliases(self):
        helper = """
def vent(body, length):
    if length > 90:
        return cut(body)
    return body
raise AssertionError("source scan must not import this file")
"""
        for invocation in ("import ops as o\no.vent(blank(WIDTH), SPAN)",
                           "from ops import vent as add\nadd(blank(WIDTH), length=SPAN)"):
            with self.subTest(invocation=invocation):
                self.assertEqual(self.controls(invocation, helper), {"SPAN"})

    def test_accumulator_identity_guard(self):
        self.assertFalse(self.controls("""
body = None
for x in [5, 10]:
    s = cylinder(x, LIFT)
    body = s if body is None else union(body, s)
"""))

    def test_constructor_and_method_state(self):
        self.assertEqual(self.controls("""
class Cutter:
    def __init__(obj, t, w):
        obj.depth = t
        obj.width = w
    def tool(obj):
        return 14 if obj.depth > 9 else 10
Cutter(LIFT, WIDTH).tool()
"""), {"LIFT"})
        self.assertEqual(self.controls("""
class Plate:
    def __init__(self, length):
        self.extent = length
    def vent(self, stock):
        if self.extent > 90:
            return cut(stock)
        return stock
Plate(SPAN).vent(blank(WIDTH))
"""), {"SPAN"})

    def test_class_field_names_are_not_global_parameters(self):
        self.assertEqual(self.controls("""
class Selector:
    def __init__(self, WIDTH):
        self.SPAN = WIDTH
    def active(self):
        return 1 if self.SPAN > 6 else 0
class Other:
    def __init__(self, WIDTH):
        self.SPAN = WIDTH
Other(WIDTH)
Selector(LIFT).active()
"""), {"LIFT"})

    def test_imported_builder_and_unresolved_method(self):
        helper = """
class Tools:
    def __init__(self, model):
        self.model = model
    def drill(self, radius, t):
        height = 14 if t > 9 else 10
        return self.model.cylinder(radius, height)
"""
        source = """
from ops import Tools as Kit
import cadflow as cad
with cad.Model() as m:
    stock = m.box(SPAN, WIDTH, LIFT)
    k = Kit(m)
    k.drill(WIDTH, LIFT)
"""
        self.assertEqual(self.controls(source, helper), {"LIFT"})
        self.assertEqual(self.controls(source.replace("k.drill(WIDTH, LIFT)", "k.unknown(SPAN)"), helper), {"SPAN"})

    def test_nested_list_write_reaches_container(self):
        refs = []
        cylinder = record(cad.make_cylinder_rsolid, refs)
        with cad.GraphSession():
            grid = [[1], [5]]
            for row in grid:
                row.append(SPAN-10)
            node = feature(cylinder(2, LIFT, (grid[1][1], 0, 0)), refs)
            self.assertEqual(node["parameter_refs"].get("bottom_face_center.0"), ["SPAN"])
            self.assertEqual(node["direct_parameters"], {"height": "LIFT"})
            self.assertNotIn("untraced_parameters", node)

    def test_named_positions_and_default_radius(self):
        refs = []
        cylinder = record(cad.make_cylinder_rsolid, refs)

        def hole(x, height, radius=3.5):
            return cylinder(radius, height, (x, 7, -1))

        with cad.GraphSession():
            points = [10.0, 30.0]
            print(points)
            for x in points:
                node = feature(hole(x, LIFT), refs)
                self.assertNotIn("untraced_parameters", node)
                self.assertEqual(node["direct_parameters"], {"height": "LIFT"})

    def test_affine_formals_and_reassignment(self):
        refs = []
        cylinder = record(cad.make_cylinder_rsolid, refs)

        def build(l, h):
            return cylinder(4, h+2, (l/2, 8, -h), axis=(0, 0, -1))

        def changed(h):
            h = max(9, h)
            return cylinder(3, h+2)

        with cad.GraphSession():
            node = feature(build(SPAN, h=LIFT), refs)
            self.assertEqual(node["parameter_affines"]["height"], dict(parameter="LIFT", scale=1, offset_mm=2))
            self.assertEqual(node["parameter_scales"]["bottom_face_center.0"],
                             dict(parameter="SPAN", op="divide", constant=2))
            self.assertEqual(node["parameter_scales"]["bottom_face_center.2"]["constant"], -1)
            self.assertNotIn("untraced_parameters", node)
            guarded = feature(changed(LIFT), refs)
            self.assertEqual(guarded["parameter_refs"]["height"], ["LIFT"])
            self.assertNotIn("parameter_affines", guarded)

    def test_nested_formals_and_opaque_call(self):
        refs = []
        box = record(cad.make_box_rsolid, refs)
        move = record(cad.translate_shape, refs)

        class Builder:
            def build(self, depth, length):
                block = box(length, 25, depth)
                return move(block, (-length/2, 0, depth+2))

        def build(l, t):
            return Builder().build(t, l)

        def offset(h):
            return box(20, 20, h+1)

        with cad.GraphSession():
            shape = build(SPAN, LIFT)
            params = [dict(name=k, value=v) for k, v in INPUTS.items()]
            base, placement = cad.design_record(shape, parameters=params, references=refs)["nodes"]
            self.assertEqual(base["direct_parameters"], {"width": "SPAN", "depth": "LIFT"})
            self.assertEqual(placement["parameter_scales"]["vector.0"]["constant"], -.5)
            self.assertEqual(placement["parameter_affines"]["vector.2"]["offset_mm"], 2)
            unresolved = feature(offset(max(LIFT, 8)), refs)
            self.assertEqual(unresolved["parameter_refs"]["depth"], ["LIFT"])
            self.assertNotIn("parameter_affines", unresolved)

    def test_combined_lengths_through_formals_and_repeated_placements(self):
        refs = []
        cylinder = record(cad.make_cylinder_rsolid, refs)
        move = record(cad.translate_shape, refs)

        def drill(center, depth):
            return cylinder(2, depth, center, axis=(0, 0, -1))

        def place(length, inset, rise):
            pitch = length - 2 * inset
            center = (-(pitch / 2), 0, inset - rise)
            tool = drill(center, rise + inset)
            return move(tool, (pitch, 0, rise - inset + 3))

        with cad.GraphSession():
            copy = place(SPAN, rise=LIFT, inset=WIDTH)
        nodes = cad.design_record(copy, parameters=[dict(name=k, value=v) for k, v in INPUTS.items()],
                                  references=refs)["nodes"]
        base, shift = nodes
        self.assertEqual(base["parameter_combinations"]["bottom_face_center.0"], dict(
            terms=[dict(parameter="SPAN", scale=-.5), dict(parameter="WIDTH", scale=1)], offset_mm=0))
        self.assertEqual(shift["parameter_combinations"]["vector.0"], dict(
            terms=[dict(parameter="SPAN", scale=1), dict(parameter="WIDTH", scale=-2)], offset_mm=0))
        self.assertEqual(shift["parameter_combinations"]["vector.2"], dict(
            terms=[dict(parameter="LIFT", scale=1), dict(parameter="WIDTH", scale=-1)], offset_mm=3))

    def test_rounding_residue_does_not_create_a_driver(self):
        refs = []
        cylinder = record(cad.make_cylinder_rsolid, refs)
        with cad.GraphSession():
            tool = cylinder(2, LIFT, (SPAN*.3 - SPAN*.1 - SPAN*.2 + WIDTH, WIDTH + SPAN*1e-14, 0))
        result = feature(tool, refs)
        self.assertEqual(set(result["parameter_refs"]["bottom_face_center.0"]), {"SPAN", "WIDTH"})
        self.assertEqual(set(result["parameter_combinations"]), {"bottom_face_center.1"})

    def test_identity_angles_accumulate_without_replacing_the_input(self):
        refs = []
        box = record(cad.make_box_rsolid, refs)
        turn = record(cad.rotate_shape, refs)
        with cad.GraphSession():
            seed = box(SPAN, WIDTH, LIFT)
            turn(seed, 0, origin=(SPAN, 0, 0))
            turn(seed, WIDTH - WIDTH)
            turn(seed, 0 * SPAN)
            self.assertNotIn("untraced_parameters", feature(seed, refs))
            turn(seed, LIFT - 8)
            result = turn(shape=seed, angle=WIDTH - 24)
        self.assertIs(result, seed)
        node = feature(result, refs)
        self.assertEqual(node["untraced_parameters"], ["LIFT", "WIDTH"])
        self.assertEqual(node["parameter_refs"], {"width": ["SPAN"], "height": ["WIDTH"], "depth": ["LIFT"]})
        self.assertEqual(node["direct_parameters"], {"width": "SPAN"})

    def test_pattern_pop_tracks_the_selector_and_opaque_mutation(self):
        with TemporaryDirectory() as tmp, cad.GraphSession():
            for i, (mutation, index, unknown) in enumerate((
                ("", "", []), ("", "LIFT > 7", ["LIFT"]),
                ("change(copies)", "", sorted(INPUTS)),
            )):
                with self.subTest(mutation=mutation, index=index):
                    entry = Path(tmp) / f"pattern{i}.py"
                    source = f"""
copies = cad.linear_pattern_rsolidlist(seed, (0, 1, 0), 3, pitch)
{mutation}
moved = copies.pop({index})
row = repeat(moved, (1, 0, 0), 2, WIDTH)
"""
                    entry.write_text(source, encoding="utf8")
                    refs = _CaptureReferences(INPUTS, entry)
                    seed = cad.make_box_rsolid(2, 3, 4)
                    namespace = dict(INPUTS, cad=cad, seed=seed, pitch=cad.var("SPAN", SPAN),
                                     repeat=record(cad.linear_pattern_rsolidlist, refs), change=lambda xs: xs.reverse())
                    exec(compile(source, str(entry), "exec"), namespace)
                    refs.append((seed, {}))
                    refs.append((namespace["moved"], {}))
                    for shape in (namespace["moved"], namespace["row"][1]):
                        node = cad.design_record(shape, names=namespace, parameters=[
                            dict(name=k, value=v) for k, v in INPUTS.items()], references=refs)["nodes"][-1]
                        self.assertEqual(node.get("untraced_parameters", []), unknown)
                    if not unknown:
                        self.assertEqual(feature(namespace["row"][1], refs)["direct_parameters"]["vector.0"], "WIDTH")

    def test_pattern_uses_output_identity_and_local_spacing(self):
        refs = []
        pattern = record(cad.linear_pattern_rsolidlist, refs)

        def repeat(seed, length, inset):
            return pattern(seed, (-3, 4, 0), 4, spacing=(length - inset) / 2 + 1)

        with cad.GraphSession(), cad.Workplane(origin=(7, 3, 9), normal=(0, -1, 0)):
            seed = cad.make_cylinder_rsolid(2, 3)
            copies = repeat(seed, SPAN, WIDTH)
            copies.reverse()
            direct = pattern(seed, direction=(0, 0, 5), count=2, spacing=LIFT)
            shared = pattern(direct[1], (0, -1, 0), 3, LIFT / 2)
        self.assertEqual(feature(copies[-1], refs)["parameter_refs"], {})
        moved = feature(copies[1], refs)
        self.assertEqual(moved["frame"]["z_axis"], [0, -1, 0])
        self.assertEqual(moved["parameter_refs"], {"vector.0": ["SPAN", "WIDTH"], "vector.1": ["SPAN", "WIDTH"]})
        for path, factor in (("vector.0", -.6), ("vector.1", .8)):
            self.assertEqual(moved["parameter_combinations"][path], dict(offset_mm=2 * factor, terms=[
                dict(parameter="SPAN", scale=factor), dict(parameter="WIDTH", scale=-factor)]))
        self.assertEqual(feature(direct[1], refs)["direct_parameters"], {"vector.2": "LIFT"})
        self.assertEqual(feature(shared[2], refs)["parameter_scales"]["vector.1"]["constant"], -1)

    def test_pattern_preserves_structural_and_uncertain_inputs(self):
        refs = []
        pattern = record(cad.linear_pattern_rsolidlist, refs)
        with cad.GraphSession():
            seed = cad.make_box_rsolid(1, 2, 3)
            counted = pattern(seed, (1, 0, 0), LIFT, WIDTH)
            tilted = pattern(seed, (1, LIFT - 8, 0), 2, WIDTH)
            opaque = pattern(seed, tuple(iter((0, 1, 0))), 2, WIDTH)
            nonlinear = pattern(seed, (0, 1, 0), 2, WIDTH * LIFT)
        for copy in (counted[0], counted[-1]):
            self.assertEqual(feature(copy, refs)["untraced_parameters"], ["LIFT"])
        self.assertIn("LIFT", feature(tilted[1], refs)["untraced_parameters"])
        self.assertEqual(set(feature(opaque[1], refs)["untraced_parameters"]), set(INPUTS))
        move = feature(nonlinear[1], refs)
        self.assertEqual(move["parameter_refs"], {"vector.1": ["WIDTH", "LIFT"]})
        self.assertNotIn("parameter_combinations", move)

    def test_pattern_mixes_wrapped_and_numeric_sliders_without_guessing_constants(self):
        refs = []
        pattern = record(cad.linear_pattern_rsolidlist, refs)
        with cad.GraphSession():
            seed = cad.make_box_rsolid(1, 2, 3)
            height = cad.var("LIFT", LIFT, unit="cm")
            row = pattern(seed, (0, 0, -1), 3, (height + WIDTH) / 2 + 3)
            ambiguous = pattern(seed, (0, 0, -1), 3, (height + max(WIDTH, 24)) / 2 + 3)
            width = cad.var("WIDTH", WIDTH)
            shared = pattern(seed, (1, 0, 0), 2, width + WIDTH)
            clipped = pattern(seed, (1, 0, 0), 2, width + max(WIDTH, 24))
        copy = feature(row[2], refs)
        self.assertEqual(copy["params"]["vector"], [0, 0, -110])
        self.assertEqual(copy["parameter_combinations"]["vector.2"], dict(offset_mm=-6, terms=[
            dict(parameter="LIFT", scale=-1), dict(parameter="WIDTH", scale=-1)]))
        other = feature(ambiguous[2], refs)
        self.assertEqual(other["parameter_refs"]["vector.2"], ["LIFT", "WIDTH"])
        self.assertNotIn("parameter_combinations", other)
        self.assertEqual(feature(shared[1], refs)["parameter_scales"]["vector.0"]["constant"], 2)
        blocked = feature(clipped[1], refs)
        self.assertEqual(blocked["parameter_refs"], {"vector.0": ["WIDTH"]})
        for field in ("direct_parameters", "parameter_scales", "parameter_affines"):
            self.assertNotIn(field, blocked)

    def test_numeric_direction_cannot_freeze_a_symbolic_pitch(self):
        refs = []
        pattern = record(cad.linear_pattern_rsolidlist, refs)
        with cad.GraphSession():
            seed = cad.make_box_rsolid(1, 2, 3)
            row = pattern(seed, (LIFT, 1, 0), 2, cad.var("WIDTH", WIDTH))
            flat = pattern(seed, (LIFT - 8, 1, 0), 2, cad.var("pitch", 20))
        for copy, pitch in ((row[1], "WIDTH"), (flat[1], "pitch")):
            node = feature(copy, refs)
            self.assertEqual(set(node["untraced_parameters"]), {"LIFT", pitch})
            self.assertEqual(set(node["parameter_refs"]), {"vector.0", "vector.1"})
            for names in node["parameter_refs"].values():
                self.assertEqual(set(names), {"LIFT", pitch})
            for field in ("direct_parameters", "parameter_scales", "parameter_affines", "parameter_combinations"):
                self.assertNotIn(field, node)

    def test_ambiguous_assignment_and_loop_position_are_only_references(self):
        refs = []
        cylinder = record(cad.make_cylinder_rsolid, refs)

        def build(flag):
            if flag:
                position = SPAN - WIDTH
            else:
                position = SPAN + WIDTH
            return cylinder(2, LIFT, (position, 0, 0))

        with cad.GraphSession():
            for flag in (True, False):
                node = feature(build(flag), refs)
                self.assertEqual(set(node["parameter_refs"]["bottom_face_center.0"]), {"SPAN", "WIDTH"})
                self.assertNotIn("parameter_combinations", node)
            for x in (SPAN - WIDTH, WIDTH - SPAN):
                node = feature(cylinder(2, LIFT, (x, 0, 0)), refs)
                self.assertEqual(set(node["parameter_refs"]["bottom_face_center.0"]), {"SPAN", "WIDTH"})
                self.assertNotIn("parameter_combinations", node)

    def test_literal_loop_coefficients_are_local_to_the_active_iteration(self):
        refs = []
        cylinder = record(cad.make_cylinder_rsolid, refs)
        with cad.GraphSession():
            for row in (-3, -1, +2):
                for column in (1, 3):
                    if row == -1 and column == 1:
                        continue
                    cylinder(LIFT / 2, 20, (row * SPAN / 6, column * WIDTH / 4, 0))
                    if row == 2:
                        break
            cylinder(LIFT / 2, 20, (row * SPAN / 6, column * WIDTH / 4, 0))
        expected = [(-3, 1), (-3, 3), (-1, 3), (2, 1)]
        self.assertEqual(len(refs), len(expected) + 1)
        for (_, source), (r, c) in zip(refs, expected):
            self.assertEqual(source["affines"], {"bottom_face_center.0": (r / 6, 0),
                                                 "bottom_face_center.1": (c / 4, 0)})
            self.assertEqual(source["scales"]["radius"]["parameter"], "LIFT")
        self.assertNotIn("affines", refs[-1][1])

    def test_zero_loop_multiplier_only_removes_the_inactive_driver(self):
        refs = []
        cylinder = record(cad.make_cylinder_rsolid, refs)
        x, y, z = (f"bottom_face_center.{axis}" for axis in range(3))
        with cad.GraphSession():
            for i in (0, 1, 2):
                shape = cylinder(LIFT, 20, (i * WIDTH / 2, SPAN + i * WIDTH, SPAN + (WIDTH - WIDTH)))
                node = feature(shape, refs)
                self.assertEqual(node["parameter_refs"][z], ["SPAN", "WIDTH"])
                self.assertNotIn(z, node.get("parameter_combinations", {}))
                if i == 0:
                    self.assertNotIn(x, node["parameter_refs"])
                    self.assertEqual(node["parameter_refs"][y], ["SPAN"])
                    self.assertEqual(node["parameter_scales"][y], dict(parameter="SPAN", op="multiply", constant=1))
                else:
                    self.assertEqual(node["parameter_scales"][x]["constant"], i / 2)
                    self.assertEqual(node["parameter_combinations"][y]["terms"],
                                     [dict(parameter="SPAN", scale=1), dict(parameter="WIDTH", scale=i)])
            for dynamic in (int("0"),):
                shape = cylinder(LIFT, 20, (dynamic * WIDTH / 2, SPAN + dynamic * WIDTH, 0))
                node = feature(shape, refs)
                self.assertIn("WIDTH", node["parameter_refs"][x])
                self.assertIn("WIDTH", node["parameter_refs"][y])
                self.assertNotIn(y, node.get("parameter_scales", {}))

    def test_loop_coefficient_requires_the_original_integer_binding(self):
        refs = []
        cylinder = record(cad.make_cylinder_rsolid, refs)
        with cad.GraphSession():
            for flag in (True, 1):
                cylinder(LIFT, 20, (flag * SPAN / 2, 0, 0))
            for changed in (-1, 1):
                changed = -changed
                cylinder(LIFT, 20, (changed * SPAN / 2, 0, 0))
            other = int("1")
            for index in (1,):
                cylinder(LIFT, 20, (other * SPAN / 2, 0, 0))
                [[cylinder(LIFT, 20, (index * SPAN / 2, 0, 0)) for index in (-1, 1)] for _ in (1,)]
                [(lambda: cylinder(LIFT, 20, (index * SPAN / 2, 0, 0)))() for index in (-1, 1)]
        self.assertEqual(len(refs), 9)
        for _, source in refs:
            self.assertNotIn("affines", source)
            self.assertEqual(source["scales"], {})
            self.assertEqual(source["direct"], {"radius": "LIFT"})

    def test_literal_and_dependent_iteration(self):
        refs = []
        cylinder = record(cad.make_cylinder_rsolid, refs)
        with cad.GraphSession():
            fixed = (6, 17)
            for _, x in enumerate(fixed):
                node = feature(cylinder(2, LIFT, (x, 0, 0)), refs)
                self.assertNotIn("untraced_parameters", node)
            driven = [6, SPAN-5]
            for point in driven:
                node = feature(cylinder(2, LIFT, (point, 0, 0)), refs)
                self.assertEqual(node["parameter_refs"]["bottom_face_center.0"], ["SPAN"])
                self.assertEqual(node["direct_parameters"], {"height": "LIFT"})
                self.assertNotIn("parameter_affines", node)

    def test_fixed_operand_comprehension_keeps_constructor_dependencies(self):
        rows = "[(6, -1, 0), (5, 0, 4), (4, 1, 9)]"
        profiles = f"rings = [m.circle_profile(r, (x, 0, z)) for r, x, z in {rows}]"
        loft = "\npart = m.loft(rings, solid=True, ruled=False)"
        values = dict(A=1, B=2)

        def capture(script):
            with TemporaryDirectory() as folder, cad.Model() as model:
                entry = Path(folder) / "operands.py"
                entry.write_text(script, encoding="utf8")
                refs = _CaptureReferences(values, entry)
                inputs = _capture_inputs.set((refs.declared, str(entry)))
                token = _model_references.set(refs)
                namespace = dict(values, m=model, opaque=lambda x: x, __name__="__main__")
                try:
                    exec(compile(script, str(entry), "exec"), namespace)
                finally:
                    _model_references.reset(token)
                    _capture_inputs.reset(inputs)
                params = [dict(name=k, value=v) for k, v in values.items()]
                return cad.design_record(namespace["part"], parameters=params, references=refs)["nodes"]

        nodes = capture(profiles + loft)
        self.assertEqual(nodes[-1]["inputs"], [n["id"] for n in nodes[:-1]])
        self.assertFalse(any("untraced_parameters" in n for n in nodes))
        nodes = capture(profiles.replace("(x, 0, z)", "(x, B, z)") + loft)
        for node in nodes[:-1]:
            self.assertEqual(node["parameter_refs"]["center.1"], ["B"])
        self.assertNotIn("untraced_parameters", nodes[-1])

        alternate = "def alternate_profile(r, center):\n    return m.circle_profile(r + 1, center)\n"
        selected = alternate + "f = {1: m.circle_profile}.get(A, alternate_profile)\n"
        indirect = profiles.replace("m.circle_profile", "f")
        self.assertIn("A", capture(selected + indirect + loft)[-1]["untraced_parameters"])

        planes = "plane1 = m.workplane()\nplane2 = m.workplane(origin=(2, 0, 0))\n"
        on_plane = profiles.replace("m.circle_profile", "wp.circle_profile") + loft
        chosen = capture(planes + "wp = {1: plane1}.get(A, plane2)\n" + on_plane)
        self.assertIn("A", chosen[-1]["untraced_parameters"])
        fixed = capture("wp = m.workplane()\n" + on_plane)
        self.assertNotIn("untraced_parameters", fixed[-1])

        for script in (
            "f = opaque(m.circle_profile)\n" + indirect + loft,
            profiles.replace("r, x, z in", "r, A, z in").replace("(x, 0, z)", "(A, 0, z)") + loft,
            profiles + "\nrings = rings[::A]" + loft,
            profiles + "\nif A < 0: rings.reverse()" + loft,
            profiles[:-1] + " if A > 0]" + loft,
            profiles.replace(rows, f"opaque({rows})") + loft,
            profiles.replace("m.circle_profile(r, (x, 0, z))", "opaque(m.circle_profile(r, (x, 0, z)))") + loft,
            profiles + loft.replace("ruled=False", "ruled=bool(A < 0)"),
            f"part = m.polyline([(x, opaque(0), z) for r, x, z in {rows}])",
        ):
            with self.subTest(script=script):
                self.assertIn("A", capture(script)[-1].get("untraced_parameters", ()))


if __name__ == "__main__":
    unittest.main()
