# CadFlow Part API Reference

Use `import cadflow as cad`. Numeric arguments are unitless floats; choose one
consistent unit, normally millimetres, for the whole script.

## Current frontend

```python
with cad.Model() as model:
    box = model.box(width=20.0, depth=30.0, height=10.0)
    cylinder = model.cylinder(radius=3.0, height=14.0)
    profile = model.polyline(
        [(0, 0, 0), (20, 0, 0), (20, 10, 0), (0, 10, 0)],
        closed=True,
    )
    face = model.face(profile)
```

Common constructors include `box`, `cylinder`, `sphere`, `cone`, `polyline`,
`circle_profile`, `face`, `arc`, `interpolate`, `helix`, `bezier_surface`, and
`fit_surface`. Use `model.workplane(...).sketch(...)` for constrained planar
profiles.

`model.closed_wire(curves)` joins connected `model.arc`, `model.bspline`
and `model.polyline` curves from this session, rejecting open loops.
`sketch.to_native_face(model)` also preserves mixed line/arc/spline profiles.
Use this native face, not `sketch.to_face()`, with `model.revolve`.

For a smooth dome, revolve a closed meridian once (see
`examples/cadflow_domed_lid.py`) or clip a concentric sphere difference:

```python
r, wall = 120.0, 2.0  # example only; 0 < wall < r
shell = model.cut(model.sphere(r), model.sphere(r - wall))
upper = model.translate(model.box(2*r + 2, 2*r + 2, r + 1), -r - 1, -r - 1, 0)
lid = model.intersect(shell, upper)
```

For this unadorned half-shell expect one solid, two spherical faces and
one planar rim. Model real hardware separately, not construction rings.

## Point-grid fitting

Use `model.fit_surface(points, tolerance=tol, degree_min=3, degree_max=8)`
for an ordered rectangular grid of finite XYZ samples, not an unordered
point cloud. Adjacent rows and columns must follow the same directions.
For known sections use a smooth loft; for an explicit control net use
`model.bezier_surface(points)` instead. Its interior poles are not samples.

The OCCT backend checks the fit and can retry with tensor interpolation
within the degree bounds. Do not force a cubic or raise `tol` just because
a fit failed. Preserve the first failing input and report the error.

Before `mesh()`, `curvature_mesh()`, GLB, STL or rendering, compare finite
bounds, area and intermediate samples with the intended dimensions. Check
position as well as span. A smooth extremum can fall between samples; point
tolerance is not a bound on the difference between two bounding boxes.

For a single **known uniform-UV** patch, use the corresponding surface
points to bound the point-to-surface distances. Example for a modest grid:

```python
import math

def check_uniform_fit(face, points, tol):
    rows, cols = len(points), len(points[0])
    samples = face.curvature_samples(rows, cols)
    errors = [math.dist(sample["point"], p)
              for sample, p in zip(samples, (p for row in points for p in row), strict=True)]
    if not all(math.isfinite(d) and d <= tol for d in errors):
        raise ValueError("Check UV correspondence and fit tolerance before meshing")
    return max(errors)
```

Equal UV increments do **not** generally follow nonuniform input spacing.
Use known site parameters or a verified distance query in that case. If
correspondence is unknown, report the residual as unverified. Separately
inspect a denser, bounded UV grid for excursions between sites. Reopen the
STEP and check the intended boundaries, dimensions, area and surface type;
only reuse the same UV test if the parameterization was preserved.

## Features and transforms

```python
solid = model.extrude(face, x=0.0, y=0.0, z=10.0)
turned = model.revolve(face, degrees=360.0, axis=(0, 0, 1), origin=(0, 0, 0))
lofted = model.loft((profile_a, profile_b), solid=True, ruled=False)
swept = model.sweep(face, path, solid=True, frenet=False)
rounded = model.fillet(solid, radius=1.0, edges=(0, 1))
beveled = model.chamfer(solid, distance=0.5, edges=(0, 1))
hollow = model.shell(solid, thickness=1.0, faces=(0,), tolerance=1e-3)

cut_part = model.cut(body, tool)
joined = model.union(left, right)
common = model.intersect(left, right)
placed = model.translate(shape, x=dx, y=dy, z=dz)
rotated = model.rotate(shape, degrees=90.0, axis=(0, 0, 1), origin=(0, 0, 0))
mirrored = model.mirror(shape, normal=(1, 0, 0), origin=(0, 0, 0))
scaled = model.scale(shape, factor=2.0, center=(0, 0, 0))
```

## Hollow members and local sections

Use world-space section centers. Project `x_dir` onto the cross section to
orient the width (same convention as Workplane). Optional plane normals cut
through the endpoints in either sign. Omit them for square ends.

```python
run, rise, w, h, t = 40, 30, 10, 8, 1
end = (run, 0, rise)
brace = cad.stdlib.rectangular_tube(model, (0, 0, 0), end, w, h, t,
                                    x_dir=(0, 1, 0), start_normal=(0, 0, 1), end_normal=(1, 0, 0))
mid = cad.inspection.section(model, brace, (run / 2, 0, rise / 2), end)
assert len(model.subshapes(mid, 5)) == 2  # outer and inner wires
assert abs(mid.area - (w*h - (w-2*t)*(h-2*t))) < 1e-6
stop = model.translate(model.box(5, 40, 40), run, -20, rise-20)
rim = cad.inspection.section(model, brace, end, (1, 0, 0))
assert model.intersect(rim, stop).area > 0 and model.intersect(brace, stop).volume < 1e-6
```

`section(model, part, point, normal)` returns a planar Shape for that part
only. Sample a straight section away from holes. For a full joint compare the
contact area with the intended rim area. Zero distance alone includes edge contact.

## Fasteners and separate parts

For a fixed multi-body STEP, use shapes from one model. Omitted extrusion axes
default to zero. A compound preserves contact and individual solid identities.
A compound does not solve joint constraints or check interference.

For manual placement with `cad.fastener.bolt`, cut any required clearance holes
before positioning the bolt. With `cad.fastener.through_bolt`, pass the intended
**undrilled** single-solid targets. The helper drills each one and returns the
modified parts and a separate, positioned bolt.

```python
width, thickness = 24, 8
plate = model.box(width, width, thickness)
cap = model.translate(model.box(width, width, 4), 0, 0, thickness)
drilled, bolt = cad.fastener.through_bolt(
    model, {"plate": plate, "cap": cap}, seat=(width/2, width/2, 0), axis=(0, 0, 1),
    diameter=6, length=thickness+6, hole_diameter=7, head_style="hex")
assembly = model.group({**drilled, "bolt": bolt})
assert assembly.validate().ok and assembly.topology["solids"] == 3
assembly.export_step("assembly.step", colors={
    "plate": (0.5, 0.6, 0.7), "cap": (0.3, 0.5, 0.6), "bolt": (0.9, 0.7, 0.1)})
```

The axis points from the head seat to the tip. The helper checks full cylindrical
material in each pierced layer, shank reach, one valid solid per drilled part, bolt interference
and positive bearing area on at least one target. It leaves the inputs unchanged.
Check adjacent parts separately. Use `hex` or `cylindrical` on normal-entry
faces. For countersinks, sloped holes or existing bores use explicit tools and
`cad.fastener.bolt` with your own placement and contact checks.

For `model.group`, supply an sRGB triplet in [0, 1] for every direct component
name as shown above. Groups and compounds also accept a sequence of triplets
in solid traversal order. Colors are optional. Reopen the STEP to check solid
count and volume.

Use `cad.fastener` for native shapes. The legacy `cad.std.fastener.make_bolt_rsolid`
returns a legacy Solid. Choose `hex`, `cylindrical` or `countersunk` explicitly.
The head ends at Z=0 and the smooth shank runs to +length, excluding the head
even for countersunk bolts. Override estimated `head_width` (across flats or
diameter) and `head_height` when known. `cad.fastener.nut(model, diameter, width, height)`
uses bore diameter and width across flats. `cad.fastener.washer(model, inner_diameter,
outer_diameter, thickness)` and the nut start at Z=0 and extend along +Z.
Rotate and translate each part to its seat. These simplified shapes specify
no threads, material, grade or finish.

For a placed list of solid parts, `model.interference_pairs(parts)` returns
zero-based index pairs that share solid material. Boundary contact is allowed.
An empty result does not establish that the intended joints are connected.

## Sketch boundary

```python
with model.workplane(origin=(10, 0, 5), normal=(0, 1, 0)) as plane:
    sketch = plane.sketch("mounting_profile")
    sketch = (sketch.add_point("a", 0, 0)
                    .add_point("b", 20, 0)
                    .add_point("c", 20, 10)
                    .add_point("d", 0, 10))
    sketch = (sketch.add_line("ab", "a", "b")
                    .add_line("bc", "b", "c")
                    .add_line("cd", "c", "d")
                    .add_line("da", "d", "a"))
    sketch = sketch.constrain_fix("a")
    solve = sketch.inspect(strict=False)
    face = sketch.to_native_face(model, strict=False)
```

## Replayable graph boundary

```python
@cad.model(graph_id="drilled_block")
def build_model():
    body = cad.make_box_rsolid(width=10, height=6, depth=2)
    tool = cad.make_cylinder_rsolid(radius=1, height=4, bottom_face_center=(0, 0, -1))
    result = cad.cut_rsolid(body, tool)
    cad.capture_result(value=result)
    return result

result = build_model()
replayed = result.replay()
```

Use `cad.export_model_json`, `cad.import_model_json`, and
`cad.replay_model_json` for explicit interchange. Do not infer final outputs
from arbitrary graph leaves when `capture_result` can declare them.

## Inspection and export

Shape diagnostics are available as `kind`, `volume`, `area`, `length`,
`center_of_mass`, `bbox`, `topology`, `describe()`, `validate()`, and `mesh()`.
Always compare bbox extents (`xmax-xmin`, etc.), not only the origin.

For a 2D machining deliverable, select the intended planar face with
`model.faces(part)` and call `face.export_dxf(path, tolerance=0.01)`. This
exports the face's closed outer and inner boundaries, not a hidden-line view of
the complete solid.

For native face inspection, `model.faces(shape)` returns face handles;
`face.surface_metrics()` returns area, centroid, oriented normal, bounds,
surface type, and curvatures. Use the contact-simulation API rather than raw
face metrics when the result must remain attached to replayable assembly
components.

```python
assert final_part.validate().to_dict()["ok"]
assert final_part.topology["solids"] == 1
assert final_part.volume > 0.0
```

Export with `shape.export_step(path)` and
`shape.export_stl(path, binary=True)` after creating the parent directory.
