"""BREP inspection domain facade."""

from math import dist
from typing import Sequence

from .bridge import install
from .frame import WORLD_FRAME, Workplane
from .frontend import Model, Shape

install("inspect", globals())


def section(model: Model, part: Shape, point: Sequence[float], normal: Sequence[float]) -> Shape:
    """Intersect just this solid with a world-space plane. Inspect area and wires."""
    frame = Workplane(point, normal, parent=WORLD_FRAME).frame
    bounds = part.bbox
    radius = dist(frame.origin, bounds[:3]) + dist(bounds[:3], bounds[3:])
    corners = [frame.point((x, y, 0)) for x, y in
               ((-radius, -radius), (radius, -radius), (radius, radius), (-radius, radius))]
    return model.intersect(part, model.face(model.polyline(corners, closed=True)))
