---
name: cadflow-validate-export
description: Validate CadFlow geometry, mesh, and contact-simulation results; replay model JSON; check topology and files; and produce trustworthy STEP/STL/DXF/OBJ/JSON/PNG/BREP deliverables. Use after CAD, static flexible-material, or face-contact generation when output must be tested, rendered, exported, or reported with measured evidence.
---

# CadFlow Validation and Export

Use this skill as the final quality gate. It does not create geometry by itself;
it verifies the result produced by a modeling skill and refuses unsupported or
unmeasured claims.

## Required validation sequence

1. Identify the artifact type: rigid `Shape`, replayable `ModelResult`, static
   `FlexibleMesh`, or `ContactSimulationModel`. Record source script,
   environment, units, and output directory.
2. Validate geometry before export. For solids check validity, one-solid
   topology, volume, area, bbox extents, and expected feature dimensions. For
   flexible meshes check finite arrays, index bounds, unit normals, triangle
   area, panel ranges, deterministic rebuild, and watertightness when thick.
3. If graph/model JSON exists, import and replay it independently. Compare
   result count and measured geometry; do not trust only a successful parser.
4. Export requested files. Verify each file exists, is non-empty, has the
   expected header/format, and can be parsed or reopened when a parser exists.
5. Render requested views. Check PNG signature, dimensions, non-zero content,
   and that all requested views are present.
6. Write a concise report with pass/fail status, measured values, tolerances,
   file sizes, and residual risks.

For a `ContactSimulationModel`, run its semantic validation and native analysis
before exporting the package. Check every component/material/surface/law/pair
reference, face BREP hash, assembly transform, oriented normal, initial gap,
candidate count, and explicit unit string. Read `references/checklists.md` for
the package gate.

## Public boundaries

- Use `import cadflow as cad`.
- Use public `cadflow.flexible` for flexible meshes and public modeling,
  serialization, and inspection APIs for rigid geometry.
- Use public `cadflow.simulation` for face-contact validation and package
  export. Do not load the native library or OCP directly in user scripts.
- Do not repair a bad result by editing private native code during validation.
- Do not call a static mesh watertight merely because it renders; inspect edge
  multiplicities and triangle orientation.

## Closed-solid gate

```python
assert final_shape.validate().to_dict()["ok"]
assert final_shape.topology["solids"] == 1
assert final_shape.volume > 0.0
lower = final_shape.bbox[:3]
upper = final_shape.bbox[3:]
assert all(u > l for l, u in zip(lower, upper))
```

Query expected dimensions and tolerances explicitly. A valid shape with the
wrong dimensions is a failed deliverable.

## Surface-quality gate

An open BREP patch may have zero solids and zero span along an axis. Check
its expected face and free-boundary counts, finite positive area and design
envelope instead of applying the closed-solid gate. For a smooth turned wall,
check the STEP carrier types and sections, not just the number of bodies:
fusing many rings can still leave a stepped wall.

For fitted grids, **before tessellation**, compare bounds and a bounded set
of `face.curvature_samples()` positions to the design, including between
input sites. Stop on non-finite values or implausible excursions. Report the
maximum site error and tolerance only when point correspondence or distances
are known; equal UV steps are not generally the original grid parameters.
Check the reopened STEP separately. A single face has no joins to certify:
zero gaps on zero checked edges is not evidence of G2 smoothness.

For freeform or styled surfaces, and whenever smoothness is part of the
request, measure it instead of judging a render:

```python
report = final_shape.continuity()
assert report["summary"]["gap"] == 0
smooth_edges = [e for e in report["edges"] if e["edge_index"] in required_smooth]
assert all(e["level"] in {"G1", "G2"} for e in smooth_edges)
quality = final_shape.surface_quality()
assert not [i for i in quality["issues"] if i["severity"] == "error"]
```

Report each required boundary's level with its `max_angle_degrees` and
`max_curvature_ratio`. A round fillet is G1, not G2. Attach a zebra render
(`cadflow.surface_analysis.render_png(mesh, path, mode="zebra")`) when
smoothness is claimed. See `docs/guides/surface-analysis.md`.

## Flexible-mesh gate

```python
import numpy as np

assert np.all(np.isfinite(mesh.vertices))
assert np.allclose(np.linalg.norm(mesh.normals, axis=1), 1.0, atol=1e-5)
assert int(mesh.triangles.max()) < mesh.vertex_count
points = mesh.vertices[mesh.triangles]
areas = 0.5 * np.linalg.norm(
    np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]), axis=1
)
assert float(areas.min()) > 1e-9
if any(panel.material.thickness > 0 for panel in mesh.panels):
    assert mesh.is_watertight
```

## Export gate

For rigid shapes use `export_step` and `export_stl`. Export a 2D machining DXF
only from the intended planar face, then verify every `LWPOLYLINE` is closed,
outer and inner loop counts match the part, `$INSUNITS` is millimeters, and
the profile bounds match the selected face. For flexible meshes use
`write_obj`, `write_stl`, and `write_json`. Ensure the parent directory exists.
Check STL triangle count and expected binary length when applicable:

```python
import struct
with open(stl_path, "rb") as handle:
    handle.seek(80)
    count = struct.unpack("<I", handle.read(4))[0]
assert stl_path.stat().st_size == 84 + 50 * count
```

For PNG, verify the eight-byte PNG signature, width/height from the IHDR, and
that the file is not an empty placeholder.

## Reporting

Report exact paths and measurements. Separate:

- measured facts (counts, bounds, area, file sizes);
- assumptions (units, coordinate frame, inferred dimensions);
- validation status;
- unresolved risks (e.g. no physical cloth simulation, approximate folds, or
  unsupported external CAD features).
