"""Explicit workplane identity is capture evidence, never part of the v2 geometry."""

import unittest

import cadflow as cad
from cadflow.design import _CaptureReferences


class WorkplaneCaptureTests(unittest.TestCase):
    def setUp(self):
        self.refs = _CaptureReferences(set(), __file__)

    def capture(self, body, **options):
        record = cad.design_record(body, references=self.refs, **options)
        planes = self.refs.take_workplanes(body, record)
        self.assertEqual(record["version"], 2)
        self.assertNotIn("workplanes", record)
        for node in record["nodes"]:
            self.assertEqual(set(node["frame"]), {"origin", "x_axis", "y_axis", "z_axis"})
        return record, planes

    def test_named_world_and_unlabeled_model_records_are_identical(self):
        with cad.Model() as model:
            plane = cad.Workplane(model=model, label="基准")
            named = plane.circle_profile(3)
            plain = model.workplane().circle_profile(3)
            record, planes = self.capture(named)
            old, absent = self.capture(plain)
            self.assertEqual(record, old)
            self.assertEqual(planes, [{"id": "plane:1", "label": "基准", "features": [record["root"]]}])
            self.assertIsNone(absent)
            with plane:
                world = model.box(2, 3, 4)
            _, absent = self.capture(world, names={"Plane": world}, labels=[(world, "基准")])
            self.assertIsNone(absent)

    def test_graph_context_is_restored_and_does_not_name_boolean_or_inner_plane(self):
        with cad.GraphSession(), cad.Workplane(label="Support"):
            first = cad.make_box_rsolid(4, 5, 6)
            with cad.Workplane():
                other = cad.make_box_rsolid(4, 5, 6, (1, 0, 0))
            last = cad.make_box_rsolid(4, 5, 6, (2, 0, 0))
            result = cad.union_rsolid([first, other, last])
        record, planes = self.capture(result)
        self.assertEqual(len(planes), 1)
        self.assertEqual(planes[0]["label"], "Support")
        self.assertEqual(planes[0]["features"], [record["nodes"][i]["id"] for i in (0, 2)])
        self.assertIsNone(self.capture(other)[1])

    def test_coincident_planes_are_distinct_but_reused_features_are_not_duplicated(self):
        with cad.Model() as model:
            def pad(plane, x):
                wire = plane.polyline([(x, 0, 0), (x+5, 0, 0), (x+5, 3, 0), (x, 3, 0)], closed=True)
                return plane.extrude(model.face(wire), (0, 0, 4))

            pose = dict(origin=(3, -4, 2), normal=(2, 3, 5), x_dir=(-1, 4, 2))
            a, b, c = [model.workplane(**pose, label=name) for name in ("Seat", "Seat", "Joint")]
            base = pad(a, 0)
            shared = model.union(model.translate(base, 1, 0, 0), model.translate(base, 0, 1, 0))
            result = model.union(model.union(shared, pad(b, 2)), pad(c, 4))
            record, planes = self.capture(result)
            self.assertEqual([p["label"] for p in planes], ["Seat", "Seat", "Joint"])
            self.assertEqual(len({p["id"] for p in planes}), 3)
            sources = [n for n in record["nodes"] if n["op"] in ("polyline", "extrude")]
            self.assertTrue(all(n["frame"] == a.frame.to_dict() for n in sources))
            self.assertEqual([p["features"] for p in planes],
                             [[s["id"] for s in sources[i:i+2]] for i in range(0, len(sources), 2)])

    def test_sketch_owns_the_face_not_the_world_space_curves(self):
        with cad.Model() as model:
            plane = model.workplane(origin=(8, -3, 7), normal=(0, -1, 0), label="Support")
            with plane:
                ambient = model.sketch("Profile")
            for sketch, expected in [(plane.sketch("Profile"), True), (model.sketch(workplane=plane), True),
                                     (ambient, True), (model.sketch("Support"), False)]:
                for key, x, y in (("a", 0, 0), ("b", 8, 0), ("c", 0, 4)):
                    sketch = sketch.add_point(key, x, y).constrain_fix(key)
                sketch = sketch.add_line("ab", "a", "b").add_line("bc", "b", "c").add_line("ca", "c", "a")
                face = sketch.to_native_face(model, require_fully_constrained=True)
                record, planes = self.capture(face)
                if expected:
                    self.assertEqual(planes, [{"id": "plane:1", "label": "Support", "features": [record["root"]]}])
                else:
                    self.assertIsNone(planes)

    def test_graph_sketch_promotion_keeps_its_plane_independent_of_context(self):
        plane = cad.Workplane(origin=(8, -3, 7), normal=(2, 3, 5), x_dir=(-1, 4, 2), label="Mount")
        other = cad.Workplane(origin=(3, 5, 9), label="Other")
        sketch = plane.sketch("Profile")
        for key, x, y in (("a", 0, 0), ("b", 8, 0), ("c", 0, 4)):
            sketch = sketch.add_point(key, x, y).constrain_fix(key)
        sketch = sketch.add_line("ab", "a", "b").add_line("bc", "b", "c").add_line("ca", "c", "a")
        for promote in (sketch.to_face, sketch.to_wire):
            self.assertIsNotNone(promote(require_fully_constrained=True))
            with cad.GraphSession():
                outside = promote(require_fully_constrained=True)
                with other:
                    inside = promote(require_fully_constrained=True)
                for shape, context in ((outside, cad.Workplane()), (inside, other)):
                    record, planes = self.capture(shape)
                    node = record["nodes"][-1]
                    self.assertEqual(node["frame"], context.frame.to_dict())
                    self.assertEqual(node["params"]["sketch"]["plane"]["origin"], list(plane.frame.origin))
                    self.assertEqual(planes, [{"id": "plane:1", "label": "Mount", "features": [node["id"]]}])

    def test_failed_capture_and_mismatched_reads_clear_previous_evidence(self):
        with cad.Model() as model:
            named = model.workplane(label="First").circle_profile(2)
            other = model.workplane(label="Second").circle_profile(2)
            for wrong_body in (True, False):
                record = cad.design_record(named, references=self.refs)
                self.assertIsNone(self.refs.take_workplanes(other if wrong_body else named,
                                                           record if wrong_body else dict(record)))
                self.assertIsNone(self.refs.take_workplanes(named, record))
            record = cad.design_record(named, references=self.refs)
            with self.assertRaisesRegex(ValueError, "Missing design history"):
                cad.design_record(object(), references=self.refs)
            self.assertIsNone(self.refs.take_workplanes(named, record))
            record, planes = self.capture(other)
            self.assertEqual([p["label"] for p in planes], ["Second"])
            self.assertIsNone(self.refs.take_workplanes(other, record))

    def test_label_validation_does_not_truncate_or_replace_declared_text(self):
        for label, error, reason in [(42, TypeError, "string"), ("  ", ValueError, "blank"),
                                     ("a\nb", ValueError, "control"), ("\ud800", ValueError, "surrogate"),
                                     ("𠀀"*129, ValueError, "256 UTF-16")]:
            with self.subTest(label=repr(label)), self.assertRaisesRegex(error, reason):
                cad.Workplane(label=label)
        with cad.Model() as model:
            _, planes = self.capture(model.workplane(label="𠀀"*128).circle_profile(1))
            self.assertEqual(planes[0]["label"], "𠀀"*128)


if __name__ == "__main__":
    unittest.main()
