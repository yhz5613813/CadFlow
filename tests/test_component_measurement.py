"""Public native grouping, occurrence identity and directed envelope queries."""

import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

import cadflow as cad


def box_colors(path):
    """Follow actual STEP style and box vertex references, independent of entity order."""
    entities = dict(re.findall(r"(#\d+) = ([^;]+);", path.read_text()))

    def descendants(root, kind):
        pending = [root]
        visited = set()
        while pending:
            key = pending.pop()
            if key in visited:
                continue
            visited.add(key)
            value = entities[key]
            if value.startswith(kind):
                yield value
            else:
                pending.extend(re.findall(r"#\d+", value))

    result = {}
    for item in entities.values():
        if item.startswith("STYLED_ITEM("):
            style, solid = re.findall(r"#\d+", item)
            color, = descendants(style, "DRAUGHTING_PRE_DEFINED_COLOUR")
            vertices = descendants(solid, "VERTEX_POINT")
            points = [entities[re.search(r"#\d+", vertex)[0]] for vertex in vertices]
            x_min = min(float(point.split("(")[-1].split(",")[0]) for point in points)
            result[x_min] = color.split("'")[1]
    return result


class ComponentMeasurementTests(unittest.TestCase):
    def setUp(self):
        self.model = cad.Model()
        self.addCleanup(self.model.close)

    def test_occurrences_reorder_isolation_and_recomposition(self):
        m = self.model
        part = m.box(2, 3, 4)
        other = m.translate(part, 2, 0, 0)
        pair = m.group({"right": other, "left": part})
        self.assertEqual(pair.topology["solids"], 2)
        parts = pair.components
        self.assertIs(parts.pop("left"), part)
        self.assertEqual(m.group(parts).topology["solids"], 1)
        self.assertEqual(len(pair.components), 2)
        parts["left"] = part
        reordered = m.group(dict(reversed(parts.items())))
        for group in (pair, reordered):
            nodes = group.design_record()["nodes"]
            node = nodes[-1]
            inputs = dict(zip(node["params"]["component_names"], node["inputs"]))
            operations = {item["id"]: item["op"] for item in nodes}
            self.assertEqual(operations[inputs["right"]], "translate")
            self.assertEqual(operations[inputs["left"]], "box")
            self.assertIs(group.components["left"], part)
            self.assertAlmostEqual(group.volume, 2 * part.volume)
        repeated = m.group({"copy A": part, "copy B": part}).design_record()["nodes"][-1]
        self.assertEqual(repeated["params"]["component_names"], ["copy A", "copy B"])
        self.assertEqual(repeated["inputs"][0], repeated["inputs"][1])
        self.assertEqual(m.compound([part, other]).components, {})
        self.assertEqual(m.cut(pair, m.cylinder(0.5, 5)).components, {})

    def test_directed_intervals_and_independent_changes(self):
        m = self.model
        a = m.box(2, 3, 4)
        b = m.translate(m.box(5, 1, 1), 6, 0, 0)
        for first, second, axis, gap, spans in (
            (a, b, (3, 0, 0), 4, (2, 5)),
            (a, b, (-1, 0, 0), -11, (2, 5)),
            (b, a, (-1, 0, 0), 4, (5, 2)),
            (a, m.translate(b, -4, 0, 0), (1, 0, 0), 0, (2, 5)),
            (a, m.translate(b, -5, 20, 0), (1, 0, 0), -1, (2, 5)),
            (a, m.translate(m.box(7, 1, 1), 6, 0, 0), (1, 0, 0), 4, (2, 7)),
            (b, a, (0, 0, -2), -4, (1, 4)),
        ):
            result = m.measure_along(first, second, axis)
            self.assertAlmostEqual(result["signed_gap"], gap)
            self.assertAlmostEqual(result["first"]["span"], spans[0])
            self.assertAlmostEqual(result["second"]["span"], spans[1])

    def test_rotated_nested_groups_in_local_frame(self):
        m = self.model
        part = m.box(2, 12, 8)
        pair = m.group({"one": part, "two": m.translate(part, 0, 14, 0)})
        assembly = m.group({"pair": pair, "end": m.translate(part, 7, 0, 0)})
        # A 60 degree rotation about (1,1,1) maps X to (2,2,-1)/3.
        moved = m.translate(m.rotate(assembly, 60, (1, 1, 1)), 9, -3, 5)
        frame = cad.CoordinateFrame(origin=(9, -3, 5), x_axis=(2, 2, -1), y_axis=(-1, 2, 2))
        a, b = moved.components["pair"], moved.components["end"]
        self.assertEqual(len(a.components), 2)
        record = moved.design_record()
        result = m.measure_along(a, b, (1, 0, 0), frame=frame)
        self.assertAlmostEqual(result["first"]["min"], 0)
        self.assertAlmostEqual(result["first"]["span"], 2)
        self.assertAlmostEqual(result["second"]["max"], 9)
        self.assertAlmostEqual(result["signed_gap"], 5)
        self.assertEqual(moved.design_record(), record)
        flipped = m.scale(m.mirror(assembly, (1, 0, 0)), 2)
        result = m.measure_along(flipped.components["pair"], flipped.components["end"], (-1, 0, 0))
        self.assertAlmostEqual(result["signed_gap"], 10)

    def test_curved_geometry_and_invalid_arguments(self):
        m = self.model
        sphere = m.sphere(3)
        result = m.measure_along(sphere, sphere, (1, -2, 4))
        self.assertAlmostEqual(result["first"]["span"], 6, places=5)
        for vector in ((0, 0, 0), (1, 2), (0, math.nan, 1), (1, 2, math.inf)):
            with self.assertRaises(ValueError):
                m.measure_along(sphere, sphere, vector)
        for parts in ({}, {" ": sphere}):
            with self.assertRaises(ValueError):
                m.group(parts)
        with cad.Model() as other:
            foreign = other.box(1, 1, 1)
            with self.assertRaises(ValueError):
                m.group({"foreign": foreign})
            with self.assertRaises(ValueError):
                m.measure_along(sphere, foreign, (1, 0, 0))

    def test_step_solid_selection_without_history(self):
        m = self.model
        part = m.box(2, 3, 4)
        source = m.group({"end": m.translate(part, 5, 0, 0), "start": part})
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "pair.step")
            source.export_step(path)
            imported = m.import_step(path)
        self.assertEqual(imported.components, {})
        left, right = sorted(m.subshapes(imported, 2), key=lambda s: s.center_of_mass[0])
        first = m.group({"selected": left})
        self.assertIs(first.components["selected"], left)
        result = m.measure_along(first, m.compound([right]), (1, 0, 0))
        self.assertAlmostEqual(result["signed_gap"], 3)
        self.assertAlmostEqual(result["first"]["span"], 2)

    def test_explicit_occurrence_declarations_survive_transforms_and_export(self):
        m = self.model
        part = m.box(1, 2, 3)
        parts = {"moving": m.translate(part, 4, 0, 0), "fixed": part}
        materials = {"fixed": "aluminium"}
        finishes = {"moving": "powder coated"}
        pair = m.group(parts, materials=materials, finishes=finishes)
        materials.clear()
        finishes.clear()
        placed = m.scale(m.mirror(m.rotate(m.translate(pair, 2, 0, 0), 90), (1, 0, 0)), 2)
        with TemporaryDirectory() as folder:
            placed.export_step(str(Path(folder) / "pair.step"), colors=dict.fromkeys(parts, (1, 0, 0)))
        for shape in (pair, placed):
            nodes = json.loads(json.dumps(shape.design_record()))["nodes"]
            group, = [node for node in nodes if node["op"] == "compound"]
            self.assertEqual(group["params"], {
                "component_names": ["moving", "fixed"],
                "component_materials": {"fixed": "aluminium"},
                "component_finishes": {"moving": "powder coated"},
            })
        undeclared = m.group(parts, finishes={}).design_record()["nodes"][-1]
        self.assertEqual(undeclared["params"], {"component_names": list(parts)})
        for field in ("materials", "finishes"):
            with self.assertRaisesRegex(ValueError, "unknown component"):
                m.group(parts, **{field: {"absent": "declared"}})
            for value in (" ", 42):
                with self.assertRaisesRegex(ValueError, "nonblank string"):
                    m.group(parts, **{field: {"fixed": value}})
            with self.assertRaises(TypeError):
                m.group(parts, **{field: "invalid"})

    def test_group_text_matches_portable_record_limits(self):
        m = self.model
        part = m.box(1, 2, 3)
        limit = "\U00020000" * 128
        for reserved in ("__proto__", "constructor", "prototype"):
            parts = {reserved: part, limit: part}
            group = m.group(parts, materials={limit: reserved}, finishes={limit: limit})
            params = group.design_record()["nodes"][-1]["params"]
            self.assertEqual(params["component_names"], [reserved, limit])
            self.assertEqual(params["component_materials"], {limit: reserved})
            self.assertEqual(params["component_finishes"], {limit: limit})
            for field in ("materials", "finishes"):
                with self.assertRaisesRegex(ValueError, "reserved key"):
                    m.group(parts, **{field: {reserved: "finish"}})
        for invalid in ("x" * 300, limit + "x", "a\nb", "a\x00", "a\x1f", " \ufeff"):
            with self.assertRaisesRegex(ValueError, "256 UTF-16"):
                m.group({invalid: part})
            for field in ("materials", "finishes"):
                with self.assertRaisesRegex(ValueError, "256 UTF-16"):
                    m.group({"part": part}, **{field: {"part": invalid}})

    def test_component_colors_follow_split_solids_and_transforms(self):
        m = self.model
        split = m.cut(m.box(8, 2, 3), m.translate(m.box(2, 4, 5), 3, -1, -1))
        other = m.translate(m.box(2, 2, 3), 12, 0, 0)
        colors = {"other": (0, 1, 0), "split": (1, 0, 0)}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "group.step"
            for parts in ({"split": split, "other": other}, {"other": other, "split": split}):
                group = m.translate(m.group(parts), 1, 0, 0)
                record = group.design_record()
                compound, transform = record["nodes"][-2:]
                self.assertEqual(compound["params"]["component_names"], list(parts))
                self.assertEqual(transform["op"], "translate")
                self.assertEqual(transform["inputs"], [compound["id"]])
                group.export_step(str(path), colors=colors)
                self.assertEqual(box_colors(path), {1: "red", 6: "red", 13: "green"})
                self.assertEqual(group.design_record(), record)
            raw = m.compound([other, split])
            raw.export_step(str(path), colors=[(1, 0, 0), (0, 1, 0), (0, 1, 0)])
            self.assertEqual(box_colors(path), {12: "red", 0: "green", 5: "green"})

    def test_step_names_follow_the_file_even_after_reordering_or_replacement(self):
        m = self.model
        part = m.box(1, 2, 3)
        pair = m.group({"first": part, "second": m.translate(part, 5, 0, 0)})
        placed = m.translate(m.rotate(pair, 90), 10, 20, 0)
        first, second = placed.components.values()
        with TemporaryDirectory() as folder:
            path = str(Path(folder) / "placed.step")
            m.compound([second, first]).export_step(path)
            self.assertEqual(placed.step_component_names(path), ["second", "first"])
            placed.export_step(path, colors={"first": (1, 0, 0), "second": (0, 1, 0)})
            self.assertEqual(placed.step_component_names(path), ["first", "second"])
            pair.export_step(path)
            with self.assertRaisesRegex(ValueError, "uniquely match"):
                placed.step_component_names(path)
            part.export_step(path)
            with self.assertRaisesRegex(ValueError, "solid count"):
                pair.step_component_names(path)
            with self.assertRaisesRegex(ValueError, "Model.group"):
                part.step_component_names(path)

    def test_component_colors_refuse_ambiguous_or_incomplete_assignments(self):
        m = self.model
        a = m.box(1, 2, 3)
        colors = {"a": (1, 0, 0), "b": (0, 1, 0)}
        pair = m.group({"a": a, "b": m.translate(a, 4, 0, 0)})
        with TemporaryDirectory() as folder:
            path = Path(folder) / "rejected.step"
            for shape, palette, reason in (
                (m.compound([a]), colors, "Model.group"),
                (pair, {"a": colors["a"]}, "missing"),
                (pair, dict(colors, extra=(0, 0, 0)), "extra"),
                (pair, dict(colors, b=(2, 0, 0)), "sRGB"),
                (m.group({"a": a, "b": m.faces(a)[0]}), colors, "no solids"),
                (m.group({"a": a, "b": a}), colors, "unique solids"),
                (m.group({"a": m.compound([a, a])}), {"a": colors["a"]}, "solid count"),
                (m.group({"a": a, "b": m.box(1, 2, 3)}), colors, "uniquely match"),
            ):
                with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                    shape.export_step(str(path), colors=palette)
                self.assertFalse(path.exists())
