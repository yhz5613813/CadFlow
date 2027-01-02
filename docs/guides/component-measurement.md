# Named components and directed measurements

Use occurrence names unique within each group. Keep the names when rebuilding
or reordering a group. A component may itself contain several solids.

```python
import cadflow as cad

with cad.Model() as model:
    block = model.box(2, 3, 4)
    pair = model.group({"fixed": block, "moving": model.translate(block, 5, 0, 0)})
    parts = pair.components
    frame = cad.CoordinateFrame(origin=(1, 0, 0))
    reading = model.measure_along(parts["fixed"], parts["moving"], (1, 0, 0), frame=frame)
    assert abs(reading["signed_gap"] - 3) < 1e-6
    parts["moving"] = model.translate(parts["moving"], 1, 0, 0)
    adjusted = model.group(parts, materials={"fixed": "aluminium"}, finishes={"moving": "powder coated"})
```

`components` returns a copy of the direct child mapping. Each value is an
independently usable Shape in its current placement. Regroup any nonempty
subset without fusion. Translation, rotation, mirroring and scaling preserve
named groups. Boolean results, plain compounds and STEP imports have an empty
mapping. For a recorded group, zip the compound node's
`params["component_names"]` with its `inputs` to recover occurrences, even
when input IDs repeat. STEP alone does not carry this mapping. For imported
geometry use `model.subshapes(model.import_step(path), 2)` to get solids,
then group the selected shapes. Recheck the selection after file changes.

`measure_along` accepts two Shapes in the same model. It normalizes the
direction in the supplied frame (world by default) and measures native
geometry bounds after alignment. Both `first` and `second` contain `min`
and `max` relative to the frame origin and `span = max - min`, in model
units. Allow for kernel tolerances. The ordered `signed_gap` equals
`second.min - first.max`. Swap the shapes when reversing the direction to
measure the same facing ends. Negative values can reflect reversed order or
overlapping projections. Even zero gap does not establish physical contact.

## Material and finish declarations

Use optional `materials` and `finishes` mappings for explicit designations.
Each key must name a direct component. Names and designations must be nonblank
strings of at most 256 UTF-16 code units without U+0000–U+001F. Only keys of
the material and finish mappings exclude `__proto__`, `constructor` and
`prototype`. Missing declarations stay unknown. The compound node in
`adjusted.design_record()` stores the following `params` for the example.

```json
{
  "component_names": ["fixed", "moving"],
  "component_materials": {"fixed": "aluminium"},
  "component_finishes": {"moving": "powder coated"}
}
```

Empty mappings are omitted. Follow the inputs of transform nodes to the
original compound. When constructing a new group from selected components,
pass the applicable declarations again. Keep the design record alongside
STEP for these declarations. Display colors never supply material or finish.

## STEP display colors

Inside the model context above, export by direct occurrence name:

```python
adjusted.export_step("pair.step", colors={"moving": (0.8, 0.3, 0.1), "fixed": (0.2, 0.4, 0.6)})
```

Provide exactly one sRGB triple in [0, 1] for each direct child. Its color
applies to all its solids, including split bodies and nested groups. The
palette is supplied at export and carries no physical material information.
The exporter matches each intermediate STEP solid to a unique source solid
by center of mass, volume and area within numerical tolerances. It raises
`ValueError` for missing or extra names, empty components, changed counts
or ambiguous matches, including coincident copies. Distinct solids with
indistinguishable measurements also require a different selection.

The existing `colors=[rgb1, rgb2, ...]` form still follows STEP traversal
order and does not check component ownership.
