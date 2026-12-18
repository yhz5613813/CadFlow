"""An exact hemispherical lid wall in millimetres; no handle or separate rim."""
from __future__ import annotations

from math import isclose, pi
from pathlib import Path

import cadflow as cad


def build_model(model: cad.Model, radius: float = 120, wall: float = 2) -> cad.Shape:
    if not 0 < wall < radius:
        raise ValueError("Expected 0 < wall < radius")
    inner = radius - wall
    # Local sketch Y points along world +Z. The two arcs are defined CCW;
    # the inner arc is traversed in reverse to close the material section.
    plane = model.workplane(normal=(0, -1, 0))
    section = plane.sketch("lid")
    points = {"centre": (0, 0), "rim": (radius, 0), "top": (0, radius),
              "inside_top": (0, inner), "inside_rim": (inner, 0)}
    for name, (x, y) in points.items():
        section = section.add_point(name, x, y).constrain_fix(name)
    section = (section.add_arc("outer", "rim", "top", "centre")
               .add_line("axis", "top", "inside_top")
               .add_arc("inner", "inside_rim", "inside_top", "centre")
               .add_line("lip", "inside_rim", "rim"))
    face = section.to_native_face(model, require_fully_constrained=True)
    lid = model.revolve(face, axis=(0, 0, 1))
    expected = (2 * pi / 3) * (radius**3 - inner**3)
    if (not lid.validate().ok or lid.topology["solids"] != 1
            or not isclose(lid.volume, expected, rel_tol=1e-7)):
        raise ValueError("Expected one closed, constant-thickness hemispherical wall")
    return lid


if __name__ == "__main__":
    from cadflow.inspect import brep

    path = Path("domed_lid.step")
    with cad.Model() as model:
        build_model(model).export_step(str(path))
    result = brep.inspect_step_rsummary(path)
    if not (result["valid"] and result["body_count"] == 1
            and result["surface_type_statistics"] == {"SPHERE": 2, "PLANE": 1}):
        raise ValueError("STEP must preserve two spheres and the planar rim")
    print(path.resolve(), result["bounding_box"]["size"], result["surface_type_statistics"])
