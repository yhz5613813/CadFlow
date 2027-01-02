"""Standalone graph + source regression tests for rational surface weights."""
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from textwrap import indent
import unittest

import cadflow as cad
from cadflow.design import _CaptureReferences, _capture_inputs, _model_references


class SurfaceProjectionTests(unittest.TestCase):
    def capture(self, expression, *, setup="", second="w", unit=None, value=1.3, angle=False, height="Lift"):
        parameters = [dict(name="Lift", value=4.0), dict(name="Load", value=value)]
        if unit:
            parameters[1]["unit"] = unit
        if angle:
            parameters.append(dict(name="Phase", value=.43))
        source = f"""import cadflow as geom
Lift = 4.0
Load = {value}
Phase = .43
with geom.GraphSession():
    w = geom.var("Load", Load{f', unit={unit!r}' if unit else ''})
{indent(setup, '    ')}
    with geom.Workplane(origin=(-7, 6, 13), normal=(1, -3, 4), x_dir=(3, 1, 0)):
        patch = make_bezier_surface_rface(
            [[(0, 0, 0), (0, 7, {height})], [(8, 0, 1), (9, 6, 0)]],
            weights=[[{expression}, {second}], [1, 1]])
"""
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "surface.py"
            path.write_text(source, encoding="utf8")
            refs = _CaptureReferences({p["name"] for p in parameters}, path)

            def make_bezier_surface_rface(*args, **kwargs):
                fn = cad.make_bezier_surface_rface
                result = fn(*args, **kwargs)
                refs.append((result, cad.design_dependencies(fn, sys._getframe(1), refs.declared)))
                return result

            env = dict(make_bezier_surface_rface=make_bezier_surface_rface, __name__="__main__")
            inputs = _capture_inputs.set((refs.declared, str(path)))
            capture = _model_references.set(refs)
            try:
                exec(compile(source, str(path), "exec"), env)
            finally:
                _model_references.reset(capture)
                _capture_inputs.reset(inputs)
            record = cad.design_record(env["patch"], names=env, parameters=parameters, references=refs)
            return record["nodes"][0]

    def test_literal_projection_and_repeated_driver(self):
        for value in (1.3, 1.87):
            with self.subTest(value=value):
                node = self.capture("w * geom.cos(.43)", value=value)
                self.assertNotIn("untraced_parameters", node)
                self.assertEqual(node["params"]["weights"][0], [value * math.cos(.43), value])
                self.assertEqual(node["parameter_refs"], {"control_points.0.1.2": ["Lift"],
                                 "weights.0.0": ["Load"], "weights.0.1": ["Load"]})
                self.assertEqual(node["direct_parameters"], {"control_points.0.1.2": "Lift", "weights.0.1": "Load"})
                self.assertEqual(node["parameter_scales"], {"weights.0.0": dict(parameter="Load", op="multiply", constant=math.cos(.43))})

    def test_unit_weights_and_two_projections(self):
        for unit, value in (("1", 1.3), ("%", 130.0)):
            with self.subTest(unit=unit):
                node = self.capture("geom.sin(.61) * w", second="w / geom.cos(.43)", unit=unit, value=value)
                self.assertNotIn("untraced_parameters", node)
                self.assertEqual(node["params"]["weights"][0], [1.3 * math.sin(.61), 1.3 / math.cos(.43)])
                self.assertEqual(node["parameter_scales"], {
                    "weights.0.0": dict(parameter="Load", op="multiply", constant=math.sin(.61)),
                    "weights.0.1": dict(parameter="Load", op="multiply", constant=1 / math.cos(.43))})

    def test_dimensioned_driver_is_not_a_weight_rule(self):
        node = self.capture("w * geom.cos(.43)", unit="mm")
        self.assertEqual(node["parameter_refs"]["weights.0.0"], ["Load"])
        self.assertFalse(node.get("parameter_scales"))
        self.assertNotIn("weights.0.1", node.get("direct_parameters", {}))

    def assert_unknown(self, node):
        self.assertTrue({"Lift", "Load"} <= set(node["untraced_parameters"]))
        self.assertFalse(node.get("parameter_scales"))
        self.assertFalse(any(k.startswith("weights.") for k in node.get("direct_parameters", {})))

    def test_dynamic_angle_never_sampled(self):
        for expression in ("w * geom.cos(Phase)", "w * geom.cos(geom.var('Phase', Phase))", "w * geom.cos(Load)"):
            with self.subTest(expression=expression):
                node = self.capture(expression, angle=True)
                self.assert_unknown(node)
                if "Phase" in expression:
                    self.assertIn("Phase", node["parameter_refs"]["weights.0.0"])

    def test_alias_and_masked_module(self):
        for setup, expression in (
            ("project = geom.cos", "w * project(.43)"),
            ("alias = geom", "w * alias.cos(.43)"),
            ("import cadflow as alt\nalt = geom", "w * alt.cos(.43)"),
            ("from types import SimpleNamespace\nproxy = SimpleNamespace(cos=geom.cos)", "w * proxy.cos(.43)"),
            ("from types import SimpleNamespace\nimport cadflow as alt\nalt = SimpleNamespace(cos=lambda x: geom.cos(Phase))", "w * alt.cos(.43)"),
        ):
            with self.subTest(setup=setup):
                self.assert_unknown(self.capture(expression, setup=setup, angle=True))

    def test_raw_reuse_cannot_become_a_constant(self):
        node = self.capture("w * geom.cos(.43)", second="Load")
        self.assertNotIn("untraced_parameters", node)
        self.assertEqual(node["direct_parameters"]["weights.0.1"], "Load")
        self.assertEqual(node["parameter_scales"]["weights.0.0"]["constant"], math.cos(.43))
        for expr in ("w * Load * geom.cos(.43)", "w * geom.cos(.43) * Load", "w * geom.cos(Load / Load)"):
            with self.subTest(expr=expr):
                node = self.capture(expr, value=1.0)
                self.assertIn("Load", node["parameter_refs"]["weights.0.0"])
                self.assertNotIn("weights.0.0", node.get("parameter_scales", {}))
                self.assertNotIn("weights.0.0", node.get("direct_parameters", {}))

    def test_opaque_sibling_and_nonweight_calls_stay_unknown(self):
        self.assert_unknown(self.capture("w * geom.cos(.43)", second="mystery(Load)", setup="def mystery(x): return x"))
        self.assert_unknown(self.capture("w * geom.cos(.43)", height="Lift * geom.sin(.61)"))


if __name__ == "__main__":
    unittest.main()

