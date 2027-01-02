"""GraphSession rectangle expansion with public and internal call evidence."""

import math
import sys
import unittest

import cadflow as cad


WIDTH = 56.0
HEIGHT = 92.0
TILT = 0.0
INPUTS = {"WIDTH": WIDTH, "HEIGHT": HEIGHT, "TILT": TILT}


def capture(build):
    references = []

    def observe(frame, event, result):
        if event != "return" or not hasattr(type(result), "_get_runtime"):
            return
        caller = frame.f_back
        while caller and caller.f_globals.get("__name__", "").startswith("cadflow."):
            caller = caller.f_back
        if caller and caller.f_code is build.__code__:
            fn = frame.f_globals.get(frame.f_code.co_name) if caller is frame.f_back else None
            references.append((result, cad.design_dependencies(fn, caller, INPUTS)))

    with cad.GraphSession():
        previous = sys.getprofile()
        sys.setprofile(observe)
        try:
            profile = build()
        finally:
            sys.setprofile(previous)
        parameters = [dict(name=k, value=v) for k, v in INPUTS.items()]
        return cad.design_record(profile, parameters=parameters, references=references)["nodes"]


class RectangleCaptureTests(unittest.TestCase):
    def test_primary_planes_and_shifted_center(self):
        def xy():
            return cad.make_rectangle_rface(width=WIDTH, height=HEIGHT, center=(42, -31, 8.5))

        def yz():
            return cad.make_rectangle_rwire(cad.var("WIDTH", WIDTH), HEIGHT, normal=(1, 0, 0))

        def xz():
            return cad.make_rectangle_rface(WIDTH, cad.var("HEIGHT", HEIGHT), normal=(0, -1, 0))

        for build, width, height in ((xy, 1, 0), (yz, 1, 2), (xz, 0, 2)):
            with self.subTest(build=build.__name__):
                nodes = capture(build)
                self.assertFalse(any(n.get("untraced_parameters") for n in nodes))
                for edge in nodes[:4]:
                    expected = {f"{side}.{axis}": [name] for side in ("start", "end")
                                for axis, name in ((width, "WIDTH"), (height, "HEIGHT"))}
                    self.assertEqual(edge["parameter_refs"], expected)
                    rules = edge.get("parameter_affines", {}) if build is xy else edge.get("parameter_scales", {})
                    self.assertEqual(rules.keys(), expected.keys())
                    for path, rule in rules.items():
                        self.assertEqual(abs(rule.get("scale", rule.get("constant"))), 0.5)
                        if build is xy:
                            self.assertEqual(rule["offset_mm"], -31 if path.endswith(".1") else 42)

    def test_oblique_projection(self):
        def build():
            return cad.make_rectangle_rface(WIDTH, HEIGHT, normal=(2, 3, 4))

        nodes = capture(build)
        self.assertFalse(any(n.get("untraced_parameters") for n in nodes))
        for edge in nodes[:4]:
            for end in ("start", "end"):
                for axis in (0, 1):
                    path = f"{end}.{axis}"
                    self.assertEqual(set(edge["parameter_refs"][path]), {"WIDTH", "HEIGHT"})
                    self.assertIn(path, edge["parameter_combinations"])
                self.assertEqual(edge["parameter_refs"][end + ".2"], ["HEIGHT"])

    def test_symbolic_width_off_origin(self):
        def build():
            return cad.make_rectangle_rface(cad.var("WIDTH", WIDTH), 92, center=(42, -31, 8.5))

        nodes = capture(build)
        self.assertFalse(any(n.get("untraced_parameters") for n in nodes))
        for edge in nodes[:4]:
            self.assertEqual(set(edge["parameter_refs"]), {"start.1", "end.1"})
            for side in ("start", "end"):
                rule = edge["parameter_affines"][side + ".1"]
                self.assertEqual(rule["parameter"], "WIDTH")
                self.assertEqual(abs(rule["scale"]), 0.5)
                self.assertEqual(rule["offset_mm"], -31)
                self.assertEqual(edge["params"][side][1], -31 + WIDTH * rule["scale"])

    def test_unproven_projection_keeps_uncertainty(self):
        def moving():
            return cad.make_rectangle_rface(WIDTH, HEIGHT, normal=(TILT, 0, 1))

        def opaque():
            return cad.make_rectangle_rwire(WIDTH, HEIGHT, center=(math.sin(WIDTH), 0, 0))

        for build in (moving, opaque):
            nodes = capture(build)
            unknown = {p for node in nodes for p in node.get("untraced_parameters", ())}
            self.assertTrue({"WIDTH", "HEIGHT"} <= unknown)
            if build is moving:
                self.assertIn("TILT", unknown)
