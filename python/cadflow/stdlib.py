"""Standard-part domain facade."""

from __future__ import annotations

from math import dist, isfinite
from typing import Any, Sequence

from .bridge import attr, names
from .frame import WORLD_FRAME, Workplane, _dot, _unit, _vec
from .frontend import Model, Shape


def rectangular_tube(model: Model, start: Sequence[float], end: Sequence[float],
                     width: float, height: float, wall: float, *,
                     x_dir: Sequence[float] = (1, 0, 0),
                     start_normal: Sequence[float] | None = None,
                     end_normal: Sequence[float] | None = None) -> Shape:
    """Open rectangular tube between world-space section centers.

    Workplane x_dir sets the width direction. Each optional normal defines a
    joining plane through its endpoint, independent of the normal's sign.
    """
    if not all(isfinite(v) and v > 0 for v in (width, height, wall)) or 2 * wall >= min(width, height):
        raise ValueError("positive finite dimensions and 2 * wall < min(width, height) required")
    start, end = _vec(start, "start"), _vec(end, "end")
    length = dist(start, end)
    axis = _unit(tuple(b - a for a, b in zip(start, end)), "end - start")
    frame = Workplane(start, axis, x_dir, parent=WORLD_FRAME).frame

    def corners(z, normal, inset=0):
        n = axis if normal is None else _unit(normal, "end plane normal")
        projection = _dot(n, axis)
        if abs(projection) < 1e-10:
            raise ValueError("joining plane must cross the tube axis")
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            x, y = sx * (width / 2 - inset), sy * (height / 2 - inset)
            yield (x, y, z - _dot(n, frame.vector((x, y, 0))) / projection)

    def prism(points, span):
        wire = model.polyline([frame.point(p) for p in points], closed=True)
        return model.extrude(model.face(wire), *frame.vector((0, 0, span)))

    first, last = list(corners(0, start_normal)), list(corners(length, end_normal))
    spans = [b[2] - a[2] for a, b in zip(first, last)]
    if min(spans) <= 0:
        raise ValueError("joining planes cross within the section")
    margin = max(width, height)
    if start_normal is None and end_normal is None:
        outer = prism(first, length)
    else:
        # Extend past every corner before trimming, including the long side of a mitre.
        outer = prism(first, max(spans) + margin)
        outer = model.cut(outer, prism(last, max(spans) + 2 * margin))
    low = min(p[2] for p in first) - margin
    high = max(p[2] for p in last) + margin
    return model.cut(outer, prism(corners(low, None, wall), high - low))


def __getattr__(name: str) -> Any:
    # Standard parts are split into several legacy modules; resolve lazily.
    for domain in ("std.gear", "std.bearing", "std.fastener", "std.chain"):
        try:
            return attr(domain, name)
        except AttributeError:
            continue
    raise AttributeError(name)


def __dir__() -> list[str]:
    result = set(globals())
    for domain in ("std.gear", "std.bearing", "std.fastener", "std.chain"):
        result.update(names(domain))
    return sorted(result)
