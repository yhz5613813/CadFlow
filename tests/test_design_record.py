"""Public API checks for portable, single-result build history."""

import json
import math
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import cadflow as cad
from cadflow.design import _CaptureReferences, _capture_inputs, _model_references


THICKNESS = 7
SPAN = 0.1
LENGTH = 80
MARGIN = 11
RADIUS = 3
DECLARED = {"THICKNESS", "SPAN", "LENGTH", "MARGIN", "RADIUS"}


def traced(fn):
    def call(*args, **kwargs):
        refs = cad.design_dependencies(fn, sys._getframe(1), DECLARED)
        result = fn(*args, **kwargs)
        return result, [(result, refs)]
    return call


class DesignRecordTests(unittest.TestCase):
    def test_graph_projection_cannot_prove_an_opaque_source_angle(self):
        with cad.GraphSession() as session:
            base = cad.make_box_rsolid(2, 3, 4)
            move = traced(cad.translate_shape)
            result, refs = move(base, (cad.var("LENGTH", LENGTH) * cad.cos(SPAN),
                                       cad.var("LENGTH", LENGTH) * cad.sin(LENGTH),
                                       cad.var("LENGTH", LENGTH) * math.sin(LENGTH)))
            cad.capture_result(value=result)
        parameters = [dict(name="LENGTH", value=LENGTH), dict(name="SPAN", value=SPAN)]
        captured = cad.design_record(result, parameters=parameters, references=refs)["nodes"][-1]
        self.assertEqual(captured["parameter_refs"], {
            "vector.0": ["LENGTH", "SPAN"], "vector.1": ["LENGTH"], "vector.2": ["LENGTH"]})
        self.assertNotIn("parameter_scales", captured)
        self.assertNotIn("parameter_combinations", captured)
        # Graph JSON preserves the evaluated scalar arguments, not the source sliders.
        replayed, = cad.replay_model_json(cad.export_model_json(session), strict=True)
        graph = cad.design_record(replayed)
        self.assertEqual(graph, cad.design_record(result))
        scales = graph["nodes"][-1]["parameter_scales"]
        self.assertEqual(scales["vector.0"]["constant"], math.cos(SPAN))
        self.assertEqual(scales["vector.1"]["constant"], math.sin(LENGTH))
        self.assertEqual(scales["vector.2"]["constant"], math.sin(LENGTH))

    def test_unobserved_numeric_call_differs_from_a_traced_literal(self):
        from cadflow.design import _CaptureReferences

        refs = _CaptureReferences({"gap_width"}, __file__)
        params = [dict(name="gap_width", value=7)]
        with cad.Model() as model:
            blank = model.box(12, 20, 7)
            tool = model.cylinder(2, 10)
            result = model.cut(blank, tool)
            refs.append((blank, {}))
            nodes = result.design_record(parameters=params, references=refs)["nodes"]
            self.assertNotIn("untraced_parameters", nodes[0])
            self.assertEqual(nodes[1]["untraced_parameters"], ["gap_width"])
            self.assertNotIn("untraced_parameters", nodes[2])

    def test_source_affines_and_conservative_opaque_dependencies(self):
        parameters = [dict(name=name, value=globals()[name]) for name in DECLARED]

        def node(traced_result):
            shape, refs = traced_result
            return shape.design_record(parameters=parameters, references=refs)["nodes"][-1]

        def drill(radius, height, x, y):
            tool, refs = cylinder(radius, height)
            placed, more = translate(tool, x, y, -1)
            return placed.design_record(parameters=parameters, references=refs+more)["nodes"]

        with cad.Model() as model:
            cylinder, translate = traced(model.cylinder), traced(model.translate)
            depth = THICKNESS + 2
            alias = node(cylinder(RADIUS, depth))
            self.assertEqual(alias["parameter_affines"]["height"], dict(parameter="THICKNESS", scale=1, offset_mm=2))
            self.assertEqual(alias["direct_parameters"], {"radius": "RADIUS"})
            opaque = node(cylinder(RADIUS, max(THICKNESS+2, 10)))
            self.assertEqual(opaque["parameter_refs"]["height"], ["THICKNESS"])
            self.assertNotIn("parameter_affines", opaque)
            tool, move = drill(RADIUS, THICKNESS+2, LENGTH/2, MARGIN)
            self.assertEqual(tool["parameter_refs"], {"radius": ["RADIUS"], "height": ["THICKNESS"]})
            self.assertEqual(move["parameter_refs"], {"x": ["LENGTH"], "y": ["MARGIN"]})
            self.assertEqual(tool["direct_parameters"], {"radius": "RADIUS"})
            self.assertEqual(move["direct_parameters"], {"y": "MARGIN"})
            self.assertEqual(tool["parameter_affines"], {"height": dict(parameter="THICKNESS", scale=1, offset_mm=2)})
            self.assertEqual(move["parameter_scales"], {"x": dict(parameter="LENGTH", op="divide", constant=2)})

            a, b = cylinder(RADIUS, THICKNESS+2), cylinder(RADIUS+1, THICKNESS+3)
            for result, offset in ((a, 2), (b, 3)):
                feature = node(result)
                self.assertEqual(feature["parameter_refs"], {"radius": ["RADIUS"], "height": ["THICKNESS"]})
                if "parameter_affines" in feature:
                    self.assertEqual(feature["parameter_affines"]["height"]["offset_mm"], offset)
            for position in (MARGIN, LENGTH-MARGIN):
                moved = node(translate(a[0], position, -LENGTH/2, THICKNESS-THICKNESS))
                self.assertEqual(set(moved["parameter_refs"]["x"]), {"MARGIN", "LENGTH"})
                self.assertNotIn("z", moved["parameter_refs"])
                self.assertEqual(moved["parameter_scales"], {"y": dict(parameter="LENGTH", op="multiply", constant=-.5)})
                self.assertNotIn("parameter_affines", moved)
            moved = node(translate(a[0], LENGTH*2-7, 4-MARGIN, THICKNESS*-.5))
            self.assertEqual(moved["parameter_affines"]["x"], dict(parameter="LENGTH", scale=2, offset_mm=-7))
            self.assertEqual(moved["parameter_affines"]["y"], dict(parameter="MARGIN", scale=-1, offset_mm=4))
            self.assertEqual(moved["parameter_scales"]["z"]["constant"], -.5)
            unresolved = node(translate(a[0], LENGTH-MARGIN, LENGTH*LENGTH, 15/THICKNESS))
            self.assertEqual(unresolved["parameter_refs"], {"x": ["LENGTH", "MARGIN"], "y": ["LENGTH"], "z": ["THICKNESS"]})
            self.assertNotIn("parameter_affines", unresolved)
            rotate = traced(model.rotate)
            turn = node(rotate(a[0], LENGTH+5, origin=(MARGIN+2, 0, 0)))
            self.assertEqual(turn["parameter_refs"]["degrees"], ["LENGTH"])
            self.assertEqual(set(turn["parameter_affines"]), {"origin.0"})

    def test_affine_units_and_symbolic_arithmetic(self):
        with cad.Model() as model:
            box = traced(model.box)
            stock, refs = box(SPAN*2+1, SPAN+3, 20)
            raw = stock.design_record(parameters=[dict(name="SPAN", value=SPAN, unit="cm")], references=refs)["nodes"][0]
            self.assertEqual(raw["parameter_affines"]["width"], dict(parameter="SPAN", scale=.2, offset_mm=1))
            self.assertEqual(raw["parameter_affines"]["depth"], dict(parameter="SPAN", scale=.1, offset_mm=3))
            angular = stock.design_record(parameters=[dict(name="SPAN", value=SPAN, unit="deg")], references=refs)["nodes"][0]
            self.assertNotIn("parameter_affines", angular)
        with cad.GraphSession():
            t = cad.var("T", .8, unit="cm")
            q = cad.var("Q", .2, unit="cm")
            base = cad.make_box_rsolid((t+2)*3, 10-t/2, t+q)
            shifted = cad.translate_shape(base, (t-5, -t/2, t-t))
        base, shift = cad.design_record(shifted)["nodes"]
        self.assertEqual(base["parameter_affines"], {"width": dict(parameter="T", scale=3, offset_mm=6),
                                                      "height": dict(parameter="T", scale=-.5, offset_mm=10)})
        self.assertEqual(base["parameter_refs"]["depth"], ["T", "Q"])
        self.assertEqual(base["parameter_combinations"], {"depth": dict(
            terms=[dict(parameter="T", scale=1), dict(parameter="Q", scale=1)], offset_mm=0)})
        self.assertEqual(shift["parameter_affines"], {"vector.0": dict(parameter="T", scale=1, offset_mm=-5)})
        self.assertEqual(shift["parameter_scales"]["vector.1"]["constant"], -.5)
        self.assertNotIn("vector.2", shift["parameter_refs"])

    def test_source_combinations_in_local_profiles_and_transform_origins(self):
        parameters = [dict(name="SPAN", value=SPAN, unit="cm"), dict(name="LENGTH", value=LENGTH),
                      dict(name="MARGIN", value=MARGIN, unit="mm")]
        with cad.Model() as model:
            plane = model.workplane(origin=(3, 4, 5), normal=(0, -1, 0))
            polyline, rotate = traced(plane.polyline), traced(model.rotate)
            half = (LENGTH - MARGIN) / 2
            extent = -(-half + SPAN) + 3 * SPAN - 4
            points = [(0, 0, 0), (extent, 0, 0), (extent, half, 0)]
            profile, refs = polyline(points, closed=True)
            pivot = (MARGIN - LENGTH, SPAN + MARGIN, 0)
            turned, more = rotate(profile, LENGTH + MARGIN, axis=(0, 0, -1), origin=pivot)
            profile_node, turn = turned.design_record(parameters=parameters, references=refs + more)["nodes"]
        self.assertEqual(profile_node["frame"], plane.frame.to_dict())
        formulas = profile_node["parameter_combinations"]
        self.assertEqual(set(formulas), {"points.1.0", "points.2.0", "points.2.1"})
        self.assertEqual(formulas["points.1.0"], formulas["points.2.0"])
        path = "points.1.0"
        weights = {"LENGTH": .5, "MARGIN": -.5, "SPAN": .2}
        self.assertEqual(set(profile_node["parameter_refs"][path]), set(weights))
        self.assertEqual(formulas[path], dict(offset_mm=-4, terms=[
            dict(parameter=name, scale=weights[name]) for name in profile_node["parameter_refs"][path]]))
        self.assertEqual(set(turn["parameter_combinations"]), {"origin.0", "origin.1"})
        self.assertEqual(turn["parameter_combinations"]["origin.1"]["terms"],
                         [dict(parameter="SPAN", scale=.1), dict(parameter="MARGIN", scale=1)])
        self.assertEqual(turn["parameter_refs"]["degrees"], ["LENGTH", "MARGIN"])

    def test_symbolic_profiles_and_pattern_keep_canonical_lengths(self):
        width = cad.var("width", 2, unit="cm")
        gap = cad.var("gap", 2, unit="mm")
        x = 1 - (gap - width) / 2
        with cad.Model() as model:
            wire = model.polyline([(0, 0, 0), (x, 0, 0), (0, width + gap, 0)])
        with cad.GraphSession():
            edge = cad.make_line_redge((0, 0, 0), (x, width + gap, 0))
            stock = cad.make_cylinder_rsolid(gap, width, axis=(0, -1, 0))
            copies = cad.radial_pattern_rsolidlist(stock, (x, 0, 0), (0, 0, -1), 3, 270)
        expected = dict(terms=[dict(parameter="gap", scale=-.5), dict(parameter="width", scale=.5)], offset_mm=1)
        for shape, path in ((wire, "points.1.0"), (edge, "end.0"), (copies[1], "origin.0")):
            node = cad.design_record(shape)["nodes"][-1]
            self.assertEqual(node["parameter_refs"][path], ["gap", "width"])
            self.assertEqual(node["parameter_combinations"][path], expected)

    def test_linear_pattern_spacing_keeps_local_combination_per_copy(self):
        with cad.GraphSession(), cad.Workplane(origin=(4, 8, 3), normal=(0, -1, 0)):
            span = cad.var("span", 2, unit="cm")
            gap = cad.var("gap", 2, unit="mm")
            stock = cad.make_cylinder_rsolid(gap, span)
            copies = cad.linear_pattern_rsolidlist(stock, (-3, 0, 4), 3, (span - gap) / 2 + 1)

        first = cad.design_record(copies[0])["nodes"][-1]
        self.assertEqual(first["params"]["vector"], [0, 0, 0])
        self.assertEqual(first["parameter_refs"], {})
        for i, copy in enumerate(copies[1:], 1):
            base, move = cad.design_record(copy)["nodes"]
            self.assertEqual(move["op"], "make_translate_rshape")
            self.assertEqual(move["inputs"], [base["id"]])
            self.assertEqual(move["frame"]["z_axis"], [0, -1, 0])
            self.assertEqual(move["params"]["vector"], [-6 * i, 0, 8 * i])
            self.assertEqual(move["parameter_refs"], {"vector.0": ["span", "gap"], "vector.2": ["span", "gap"]})
            for path, factor in (("vector.0", -.6 * i), ("vector.2", .8 * i)):
                self.assertEqual(move["parameter_combinations"][path], dict(offset_mm=factor, terms=[
                    dict(parameter="span", scale=factor / 2), dict(parameter="gap", scale=-factor / 2)]))

    def test_linear_pattern_spacing_preserves_single_driver_and_nonlinear_evidence(self):
        with cad.GraphSession():
            pitch = cad.var("pitch", 5)
            slope = cad.var("slope", 0)
            stock = cad.make_box_rsolid(1, 2, 3)
            straight = cad.linear_pattern_rsolidlist(stock, (0, 7, 0), 3, pitch)
            reverse = cad.linear_pattern_rsolidlist(stock, (0, 0, -2), 2, pitch + 1)
            tilted = cad.linear_pattern_rsolidlist(stock, (1, slope, cad.const(0)), 2, pitch)
            with self.assertRaises(ValueError):
                cad.linear_pattern_rsolidlist(stock, (1, 0, 0), 2, pitch - 5)

        direct = cad.design_record(straight[1])["nodes"][-1]
        scaled = cad.design_record(straight[2])["nodes"][-1]
        affine = cad.design_record(reverse[1])["nodes"][-1]
        self.assertEqual(direct["direct_parameters"], {"vector.1": "pitch"})
        self.assertEqual(scaled["parameter_scales"], {"vector.1": dict(parameter="pitch", op="multiply", constant=2)})
        self.assertEqual(affine["parameter_affines"], {"vector.2": dict(parameter="pitch", scale=-1, offset_mm=-1)})
        move = cad.design_record(tilted[1])["nodes"][-1]
        self.assertEqual(move["params"]["vector"], [5, 0, 0])
        self.assertEqual(move["parameter_refs"], {"vector.0": ["pitch", "slope"], "vector.1": ["pitch", "slope"]})
        for field in ("direct_parameters", "parameter_scales", "parameter_affines", "parameter_combinations"):
            self.assertNotIn(field, move)

    def test_combinations_require_complete_unambiguous_length_evidence(self):
        parameters = [dict(name=name, value=globals()[name]) for name in DECLARED]
        with cad.Model() as model:
            box = traced(model.box)
            branch = LENGTH + MARGIN if LENGTH > 0 else LENGTH - MARGIN
            invalid, refs = box(branch, LENGTH * MARGIN, LENGTH + MARGIN - MARGIN)
            node = invalid.design_record(parameters=parameters, references=refs)["nodes"][0]
            self.assertNotIn("parameter_combinations", node)
            for key in ("width", "depth", "height"):
                self.assertEqual(set(node["parameter_refs"][key]), {"LENGTH", "MARGIN"})
            shape, refs = box(LENGTH + MARGIN, LENGTH / MARGIN, max(LENGTH, MARGIN))
            for override in (dict(unit="deg"), dict(unit="cm", unit_scale=1), dict(value=MARGIN + .01)):
                changed = [dict(p, **override) if p["name"] == "MARGIN" else p for p in parameters]
                node = shape.design_record(parameters=changed, references=refs)["nodes"][0]
                self.assertNotIn("parameter_combinations", node)
                self.assertEqual(node["parameter_refs"]["width"], ["LENGTH", "MARGIN"])
            node = shape.design_record(parameters=parameters, references=refs)["nodes"][0]
            self.assertEqual(set(node["parameter_combinations"]), {"width"})
            refs[0][1]["untraced"] = ["MARGIN"]
            node = shape.design_record(parameters=parameters, references=refs)["nodes"][0]
            self.assertNotIn("parameter_combinations", node)
            self.assertEqual(node["untraced_parameters"], ["MARGIN"])

    def test_single_literal_zero_multiplier_is_not_a_driver(self):
        parameters = [dict(name="LENGTH", value=LENGTH), dict(name="MARGIN", value=MARGIN)]
        with cad.GraphSession():
            stock = cad.make_box_rsolid(2, 3, 4)
            move = traced(cad.translate_shape)
            raw, refs = move(stock, (0 * LENGTH, LENGTH * 0.0, LENGTH - 80))
            uncertain, other = move(stock, (LENGTH + MARGIN * 0, LENGTH * (LENGTH - 80), 0))
            pitch = cad.var("pitch", 30)
            symbolic = cad.translate_shape(stock, (pitch * 0, 0 * pitch, pitch - 30))
        node = cad.design_record(raw, parameters=parameters, references=refs)["nodes"][-1]
        self.assertEqual(node["parameter_refs"], {"vector.2": ["LENGTH"]})
        node = cad.design_record(uncertain, parameters=parameters, references=other)["nodes"][-1]
        self.assertEqual(node["parameter_refs"], {"vector.0": ["LENGTH", "MARGIN"], "vector.1": ["LENGTH"]})
        node = cad.design_record(symbolic)["nodes"][-1]
        self.assertEqual(node["parameter_refs"], {"vector.2": ["pitch"]})

    def test_symbolic_zero_angle_survives_in_the_graph(self):
        with cad.GraphSession():
            stock = cad.make_box_rsolid(2, 3, 4)
            self.assertIs(cad.rotate_shape(stock, 0), stock)
            angle = cad.var("angle", 0)
            self.assertIs(cad.rotate_shape(stock, 0 * angle), stock)
            self.assertIs(cad.rotate_shape(stock, angle - angle), stock)
            turned = cad.rotate_shape(stock, angle)
        base, rotation = cad.design_record(turned)["nodes"]
        self.assertEqual(rotation["inputs"], [base["id"]])
        self.assertEqual(rotation["direct_parameters"], {"angle": "angle"})

    def test_symbolic_combinations_require_distinct_nonzero_terms(self):
        inputs = [cad.var(f"dimension{i}", 1) for i in range(17)]
        x, y = inputs[:2]
        with cad.Model() as model:
            stock = model.box(sum(inputs[:16]), sum(inputs), x + y - y)
            moved = model.translate(stock, x * y, x / (y + 1), x + y * 0)
        base, move = moved.design_record()["nodes"]
        self.assertEqual(set(base["parameter_combinations"]), {"width"})
        self.assertEqual(len(base["parameter_combinations"]["width"]["terms"]), 16)
        self.assertEqual(len(base["parameter_refs"]["depth"]), 17)
        self.assertNotIn("parameter_combinations", move)
        self.assertEqual(move["parameter_refs"], {k: ["dimension0", "dimension1"] for k in "xyz"})

    def test_multistage_cancellation_keeps_references_without_spurious_drivers(self):
        x, y = cad.var("x", 1), cad.var("y", 12)
        with cad.Model() as model:
            solid = model.box(10*x - 9.9*x - 0.1*x + y, (100*x - 99.9*x)/2 - 0.05*x + 8, 1e-8*x + y)
            box = traced(model.box)
            from_source, refs = box(10*SPAN - 9.9*SPAN - 0.1*SPAN + MARGIN,
                                    (10 - 9.9 - 0.1)*SPAN + MARGIN, 1e-8*SPAN + MARGIN)
        node = solid.design_record()["nodes"][0]
        self.assertEqual(node["parameter_refs"]["width"], ["x", "y"])
        self.assertNotIn("parameter_affines", node)
        self.assertEqual(set(node["parameter_combinations"]), {"height"})
        inputs = [dict(name="SPAN", value=SPAN), dict(name="MARGIN", value=MARGIN)]
        base = from_source.design_record(parameters=inputs, references=refs)["nodes"][0]
        self.assertEqual(set(base["parameter_refs"]["width"]), {"SPAN", "MARGIN"})
        self.assertEqual(set(base["parameter_refs"]["depth"]), {"SPAN", "MARGIN"})
        self.assertEqual(set(base["parameter_combinations"]), {"height"})

    def test_combination_tolerance_uses_contributions_and_rejects_missing_terms(self):
        with cad.Model() as model:
            box = traced(model.box)
            shape, refs = box(1000 * LENGTH - 7000 * MARGIN, 2, 3)
            x = cad.var("x", 4)
            y = cad.var("y", 4)
            mixed, mixed_refs = box(x + y + THICKNESS, 2, 3)
        for delta, accepted in ((1e-11, True), (1e-10, False)):
            parameters = [dict(name="LENGTH", value=LENGTH), dict(name="MARGIN", value=MARGIN + delta)]
            node = shape.design_record(parameters=parameters, references=refs)["nodes"][0]
            self.assertEqual("parameter_combinations" in node, accepted)
        node = mixed.design_record(parameters=[dict(name="THICKNESS", value=THICKNESS)],
                                   references=mixed_refs)["nodes"][0]
        self.assertEqual(node["parameter_refs"]["width"], ["x", "y", "THICKNESS"])
        self.assertNotIn("parameter_combinations", node)

    def test_traced_var_aliases_use_canonical_units_and_preserve_ambiguous_branches(self):
        parameters = [dict(name="SPAN", value=SPAN), dict(name="MARGIN", value=MARGIN)]
        with cad.Model() as model:
            box = traced(model.box)
            a = cad.var("SPAN", SPAN, unit="cm")
            b = cad.var(name="MARGIN", default=MARGIN, unit="mm")
            choice = a + b if MARGIN else b - a
            shape, refs = box(a + b, choice, SPAN + MARGIN)
        node = shape.design_record(parameters=parameters, references=refs)["nodes"][0]
        self.assertEqual(node["parameter_refs"]["depth"], ["SPAN", "MARGIN"])
        rules = node["parameter_combinations"]
        self.assertEqual(set(rules), {"width", "height"})
        self.assertEqual(rules["width"]["terms"][0], dict(parameter="SPAN", scale=1))
        self.assertEqual(rules["height"]["terms"][0], dict(parameter="SPAN", scale=.1))

    def test_surface_grid_coordinates_and_weights_have_different_dimensions(self):
        parameters = [dict(name="MARGIN", value=MARGIN), dict(name="THICKNESS", value=THICKNESS)]
        with cad.Model() as model:
            bezier_surface = traced(model.bezier_surface)
            lift = MARGIN - THICKNESS
            grid = [[(0, 0, 0), (0, 20, lift)], [(12, 0, -lift / 2), (12, 20, 0)]]
            surface, refs = bezier_surface(grid, weights=[[1, (MARGIN + THICKNESS) / 18], [1, 1]])
        node = surface.design_record(parameters=parameters, references=refs)["nodes"][0]
        self.assertEqual(set(node["parameter_combinations"]), {"points.0.1.2", "points.1.0.2"})
        self.assertEqual(node["parameter_refs"]["weights.0.1"], ["MARGIN", "THICKNESS"])

    def test_script_input_coordinates_and_local_shadowing(self):
        with cad.Model() as model:
            plane = model.workplane(normal=(0, 1, 0))
            extrude = traced(plane.extrude)
            prism, refs = extrude(plane.circle_profile(3), (THICKNESS/2, THICKNESS+2, THICKNESS))
            declarations = [dict(name="THICKNESS", value=THICKNESS)]
            node = prism.design_record(parameters=declarations, references=refs)["nodes"][-1]
            self.assertEqual(node["parameter_refs"], {k: ["THICKNESS"] for k in "xyz"})
            self.assertEqual(node["direct_parameters"], {"z": "THICKNESS"})
            self.assertEqual(node["parameter_scales"], {"x": dict(parameter="THICKNESS", op="divide", constant=2)})
            self.assertEqual(node["frame"], plane.frame.to_dict())

            box = traced(model.box)
            def factory(THICKNESS):
                def make():
                    return box(THICKNESS, 7, THICKNESS + 2)
                return make()

            shape, refs = factory(THICKNESS)
            self.assertEqual(refs[0][1]["refs"], {"width": ["THICKNESS"], "height": ["THICKNESS"]})
            self.assertFalse(refs[0][1]["direct"])
            _, constant = factory(7)
            self.assertFalse(constant[0][1])
            shape, refs = box(THICKNESS, 7, THICKNESS + 2)
            record = shape.design_record(parameters=declarations, references=refs)
            self.assertEqual(record["nodes"][0]["parameter_refs"], {"width": ["THICKNESS"], "height": ["THICKNESS"]})
            self.assertEqual(record["nodes"][0]["direct_parameters"], {"width": "THICKNESS"})

    def test_indirect_inputs_cannot_disappear_or_become_drivers(self):
        parameters = [dict(name=name, value=globals()[name]) for name in DECLARED]

        def node(pair):
            shape, refs = pair
            return shape.design_record(parameters=parameters, references=refs)["nodes"][0]

        def depth():
            return THICKNESS + 2

        def opaque_depth():
            result = globals()["THICKNESS"] + 2
            return result

        def grow():
            x = LENGTH
            for _ in range(3):
                yield cylinder(RADIUS, x)
                x += MARGIN

        def series():
            x = LENGTH
            for _ in range(2):
                yield cylinder(RADIUS, x)
                x = x + MARGIN

        with cad.Model() as model:
            cylinder = traced(model.cylinder)
            for result in [*grow(), *series()]:
                item = node(result)
                self.assertEqual(set(item["parameter_refs"]["height"]), {"LENGTH", "MARGIN"})
                self.assertEqual(item["direct_parameters"], {"radius": "RADIUS"})
                self.assertNotIn("untraced_parameters", item)
            xs = []
            xs.append(LENGTH-10)
            cfg = {}
            cfg["h"] = THICKNESS+2
            mutated = node(cylinder(xs[0], cfg["h"]))
            self.assertEqual(mutated["parameter_refs"], {"radius": ["LENGTH"], "height": ["THICKNESS"]})
            self.assertNotIn("untraced_parameters", mutated)
            self.assertNotIn("direct_parameters", mutated)
            known = node(cylinder(RADIUS, depth()))
            self.assertEqual(known["parameter_refs"]["height"], ["THICKNESS"])
            self.assertNotIn("untraced_parameters", known)
            self.assertNotIn("parameter_affines", known)
            nonlinear = node(cylinder(RADIUS, math.sqrt(THICKNESS) + max(2, MARGIN)))
            self.assertEqual(set(nonlinear["parameter_refs"]["height"]), {"THICKNESS", "MARGIN"})
            self.assertNotIn("untraced_parameters", nonlinear)
            opaque = node(cylinder(RADIUS, opaque_depth()))
            self.assertEqual(opaque["direct_parameters"], {"radius": "RADIUS"})
            self.assertEqual(set(opaque["untraced_parameters"]), DECLARED)
            dims = (RADIUS, THICKNESS+2)
            kw = {"radius": RADIUS, "height": THICKNESS+2}
            cyl = cylinder
            for result in (cylinder(*dims), cylinder(**kw), cyl(RADIUS, THICKNESS+2)):
                item = node(result)
                if "untraced_parameters" in item:
                    self.assertFalse(hasattr(sys._getframe().f_code, "co_positions"))
                    self.assertEqual(set(item["untraced_parameters"]), DECLARED)
                else:
                    self.assertEqual(item["parameter_refs"], {"radius": ["RADIUS"], "height": ["THICKNESS"]})
                    self.assertEqual(item["parameter_affines"]["height"]["offset_mm"], 2)
            gen = (cylinder(RADIUS, z) for z in (7, THICKNESS+2))
            for pair in gen:
                self.assertEqual(node(pair)["parameter_refs"]["height"], ["THICKNESS"])

    def test_frame_inputs_survive_normalization_and_session_exit(self):
        with cad.GraphSession():
            t = cad.var("rise", 2)
            slope = cad.var("slope", 1)
            with cad.Workplane(origin=(0, 0, t+1), normal=(0, slope, 1)):
                with cad.Workplane(origin=(3, 1, 0)):
                    part = cad.make_box_rsolid(10, 20, t)
            with cad.Workplane(origin=(0, 0, 4)):
                fixed = cad.make_box_rsolid(10, 20, t)
        record = cad.design_record(part)
        self.assertEqual({p["name"] for p in record["parameters"]}, {"rise", "slope"})
        self.assertEqual(record["nodes"][0]["untraced_parameters"], ["rise", "slope"])
        self.assertNotIn("untraced_parameters", cad.design_record(fixed)["nodes"][0])
        with cad.Model() as model:
            plane = model.workplane(origin=(t, 0, 0))
            disk = plane.circle_profile(3)
        self.assertEqual(disk.design_record()["nodes"][0]["untraced_parameters"], ["rise"])

    def test_reused_unit_input_preserves_raw_numbers_and_canonical_vars(self):
        with cad.Model() as model:
            box = traced(model.box)
            stock, refs = box(SPAN, SPAN / 2, SPAN * 3)
            length = cad.var("SPAN", SPAN, unit="cm")
            moved = model.translate(stock, length, 0, length * 0.3)
            record = moved.design_record(parameters=[dict(name="SPAN", value=SPAN)], references=refs)
            base, shift = record["nodes"]
            self.assertEqual(record["parameters"], [dict(name="SPAN", value=SPAN, unit="cm", unit_scale=10)])
            self.assertEqual(base["params"], dict(width=SPAN, depth=SPAN/2, height=SPAN*3))
            self.assertNotIn("direct_parameters", base)
            self.assertEqual(base["parameter_scales"]["width"], dict(parameter="SPAN", op="divide", constant=10))
            self.assertEqual(base["parameter_scales"]["depth"]["constant"], 20)
            self.assertEqual(base["parameter_scales"]["height"]["constant"], 0.3)
            self.assertEqual(shift["direct_parameters"], {"x": "SPAN"})
            self.assertEqual(shift["parameter_scales"]["z"]["constant"], 0.3)
            self.assertEqual(shift["params"]["z"], 0.3)
        with cad.GraphSession():
            make_box_rsolid = traced(cad.make_box_rsolid)
            shape, refs = make_box_rsolid(SPAN, SPAN * 0.3, THICKNESS + 2)
        graph = cad.design_record(shape, references=refs, parameters=[
            dict(name="SPAN", value=SPAN, unit="cm"), dict(name="THICKNESS", value=THICKNESS)])
        node = graph["nodes"][0]
        self.assertEqual(node["parameter_refs"]["depth"], ["THICKNESS"])
        self.assertEqual(node["parameter_scales"]["width"]["constant"], 10)
        self.assertEqual(node["parameter_scales"]["height"]["constant"], 0.03)
        self.assertNotIn("direct_parameters", node)

    def test_v2_names_and_section_ids_fit_utf16_and_remain_distinct(self):
        with cad.Model() as model:
            a = model.box(2, 3, 4)
            b = model.box(1, 1, 5)
            result = model.cut(a, b)
            label = "零件" * 128
            labels = [(a, label), (b, label), (result, "  ")]
            record = result.design_record(labels=labels)
            self.assertEqual(result.design_record(labels=labels), record)
            self.assertNotIn("label", record["nodes"][-1])
            self.assertEqual(len({node["id"] for node in record["nodes"]}), 3)
            for node in record["nodes"]:
                self.assertLessEqual(len(node["id"].encode("utf-16-le")), 512)
            named = result.design_record(names={"𠀀" * 150: result})["nodes"][-1]
            self.assertLessEqual(len(named["label"].encode("utf-16-le")), 512)
            self.assertEqual(named["id_source"], "name")

    def test_shared_tools_named_results_and_parameter_edits(self):
        def build(width):
            with cad.Model() as model:
                model.sphere(8)
                stock = model.box(cad.var("width", width), 30, 5)
                tool = model.cylinder(cad.var("diameter", 0.4, unit="cm") / 2, 7)
                drilled = model.cut(stock, model.translate(tool, 8, 8, -1))
                other = model.cut(drilled, model.translate(tool, 18, 8, -1))
                boss = model.cylinder(cad.var("outer", 4), 5)
                part = model.union(other, model.translate(boss, 14, 20, 5))
                self.assertTrue(part.validate().ok)
                self.assertEqual(part.topology["solids"], 1)
                self.assertAlmostEqual(part.volume, width * 30 * 5 + math.pi * 40)
                return part.design_record(names={"stock": stock, "tool": tool, "part": part})

        first, edited = build(30), build(40)
        self.assertEqual([n["id"] for n in first["nodes"]], [n["id"] for n in edited["nodes"]])
        self.assertEqual(json.loads(json.dumps(first, allow_nan=False)), first)
        nodes = first["nodes"]
        self.assertEqual(len(nodes), 9)
        self.assertEqual(nodes[0]["direct_parameters"], {"width": "width"})
        self.assertEqual(nodes[0]["id_source"], "name")
        self.assertEqual(nodes[1]["parameter_scales"]["radius"], {"parameter": "diameter", "op": "divide", "constant": 2})
        self.assertNotIn("direct_parameters", nodes[1])
        self.assertEqual(first["parameters"][1]["unit_scale"], 10)
        self.assertEqual([n["role"] for n in nodes if "role" in n], ["hole", "hole", "boss"])
        self.assertEqual(nodes[2]["inputs"], nodes[4]["inputs"])
        self.assertEqual(nodes[2]["id_source"], "auto")
        self.assertEqual(first["root"], nodes[-1]["id"])

    def test_local_arc_profile_and_world_transforms(self):
        with cad.Model() as model:
            plane = model.workplane(origin=(7, -5, 11), normal=(0, 1, 0))
            arc = plane.arc((3, 0, 0), (0, 3, 0), (-3, 0, 0))
            points = [[-3, 0, 0], [3, 0, 0]]
            line = plane.polyline(points)
            points[0][0] = 99
            face = model.face(model.closed_wire([arc, line]))
            part = plane.extrude(face, (0, 0, 6))
            self.assertAlmostEqual(part.volume, math.pi * 27)
            rotated = model.rotate(part, 30, axis=(0, 1, 0), origin=(1, 2, 3))
            transformed = model.scale(model.mirror(rotated, (1, 0, 0)), 2)
            self.assertAlmostEqual(transformed.volume, part.volume * 8)
            nodes = transformed.design_record()["nodes"]
            self.assertEqual(nodes[0]["frame"], plane.frame.to_dict())
            self.assertEqual(nodes[0]["params"]["middle"], [0, 3, 0])
            self.assertEqual(nodes[1]["params"]["points"][0], [-3, 0, 0])
            self.assertEqual(nodes[4]["frame"], plane.frame.to_dict())
            self.assertEqual(nodes[4]["params"], dict(x=0, y=0, z=6))
            self.assertEqual(nodes[5]["frame"]["origin"], [0, 0, 0])
            self.assertEqual(nodes[5]["params"]["origin"], [1, 2, 3])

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

    def test_exact_spline_data_and_ordered_surface_profiles(self):
        with cad.Model() as model:
            curve = model.bspline([(0, 0, 0), (2, 4, 0), (5, 0, 0)], degree=2,
                                  knots=[0, 1], multiplicities=[3, 3], weights=[1, 0.6, 1])
            params = curve.design_record()["nodes"][0]["params"]
            self.assertEqual(params["weights"], [1, 0.6, 1])
            self.assertEqual(params["multiplicities"], [3, 3])
            sections = [model.circle_profile(r, (0, 0, z)) for z, r in [(0, 5), (6, 3), (10, 6)]]
            skin = model.loft(sections, solid=False)
            self.assertGreater(skin.area, 0)
            nodes = skin.design_record()["nodes"]
            self.assertEqual(nodes[-1]["inputs"], [n["id"] for n in nodes[:-1]])
            self.assertFalse(nodes[-1]["params"]["solid"])
            path = model.interpolate([(0, 0, 0), (0, 0, 2), (0, 0, 5)])
            sweep = model.sweep(sections[0], path, solid=False)
            self.assertEqual([n["op"] for n in sweep.design_record()["nodes"]], ["circle_profile", "interpolate", "sweep"])

    def test_graph_session_keeps_expressions_and_frames_after_exit(self):
        def build():
            with cad.GraphSession():
                with cad.Workplane(origin=(4, 8, 0), normal=(0, 1, 0)):
                    w = cad.var("width", 20)
                    base = cad.make_box_rsolid(w, w + 10, 6)
                    tool = cad.make_cylinder_rsolid(2, 8, bottom_face_center=(w / 4, 0, -1))
                    part = cad.cut_rsolid(base, tool)
            return cad.design_record(part, names={"base": base, "part": part})

        record = build()
        self.assertEqual(build(), record)
        base, tool, cut = record["nodes"]
        self.assertEqual(base["frame"]["z_axis"], [0, 1, 0])
        self.assertEqual(base["direct_parameters"], {"width": "width"})
        self.assertEqual(base["parameter_refs"]["height"], ["width"])
        self.assertEqual(tool["parameter_scales"]["bottom_face_center.0"]["constant"], 4)
        self.assertEqual(cut["inputs"], [base["id"], tool["id"]])

    def test_solved_profile_keeps_its_datum_and_world_space_curves(self):
        with cad.Model() as model:
            plane = model.workplane(origin=(8, -3, 7), normal=(0, -1, 0))
            sketch = plane.sketch("mount")
            for name, x, y in (("a", 0, 0), ("b", 8, 0), ("c", 0, 4)):
                sketch = sketch.add_point(name, x, y).constrain_fix(name)
            sketch = sketch.add_line("ab", "a", "b").add_line("bc", "b", "c").add_line("ca", "c", "a")
            face = sketch.to_native_face(model, require_fully_constrained=True)
            self.assertAlmostEqual(face.area, 16)
            curve, support = face.design_record()["nodes"]
            self.assertEqual(support["frame"], plane.frame.to_dict())
            self.assertEqual(support["params"]["sketch"], "mount")
            self.assertEqual(curve["frame"]["origin"], [0, 0, 0])
            self.assertIn([8, -3, 7], curve["params"]["points"])

    def test_graph_curve_and_extrusion_preserve_each_operand(self):
        with cad.GraphSession():
            stock = cad.make_box_rsolid(12, 12, 5)
            circle = cad.make_circle_rface((0, 0, -1), cad.var("radius", 2))
            tool = cad.extrude_rsolid(circle, direction=(0, 0, 1), distance=7)
            part = cad.cut_rsolid(stock, tool)
        nodes = cad.design_record(part)["nodes"]
        self.assertEqual([n["op"] for n in nodes], ["make_box_rsolid", "make_circle_redge",
                         "make_wire_from_edges_rwire", "make_face_from_wire_rface", "make_extrude_rsolid", "make_cut_rsolid"])
        self.assertEqual(nodes[1]["direct_parameters"], {"radius": "radius"})
        self.assertEqual(nodes[-1]["role"], "hole")

    def test_rejects_incomplete_history_and_conflicting_declarations(self):
        with cad.Model() as model:
            stock = model.box(cad.var("W", 10), 10, 2)
            with self.assertRaisesRegex(ValueError, "Conflicting parameter"):
                stock.design_record(parameters=[dict(name="W", value=11)])
            with self.assertRaisesRegex(ValueError, "Missing design history"):
                model.translate(model.faces(stock)[0], 1, 2, 3).design_record()


if __name__ == "__main__":
    unittest.main()
