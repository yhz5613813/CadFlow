"""Simplified, unthreaded fasteners owned by the supplied native Model.

Use cad.std.fastener.make_bolt_rsolid / make_nut_rsolid for legacy Solid
workflows. These native parts specify geometry only, without material,
grade, finish or fit assumptions. For example, with import cadflow as cad::

    with cad.Model() as m:
        plate = m.translate(m.box(24, 24, 8), -12, -12, 0)
        plate = m.cut(plate, m.translate(m.cylinder(3.5, 10), 0, 0, -1))
        bolt = cad.fastener.bolt(m, 6, 16, head_style="hex")
        pair = m.compound([plate, bolt])
        assert pair.validate().ok and pair.topology["solids"] == 2
        pair.export_step("pair.step", colors=[(.5, .6, .7), (.9, .7, .1)])
"""

from __future__ import annotations

import math
from typing import Mapping, Sequence

from ._engine.library.fastener import (
    _choice,
    _default_head_dimensions,
    _optional_positive,
    _positive_finite,
    _regular_polygon_points,
)
from .frame import CoordinateFrame, _unit, _vec
from .frontend import Model, Shape
from . import inspection

__all__ = ["bolt", "nut", "washer", "through_bolt"]


def _hex(model: Model, width: float, height: float) -> Shape:
    points = _regular_polygon_points(6, width / math.sqrt(3), 0, math.pi / 6)
    return model.extrude(model.face(model.polyline(points, closed=True)), z=height)


def bolt(model: Model, diameter: float, length: float, *, head_style: str,
         head_width: float | None = None, head_height: float | None = None) -> Shape:
    """Smooth shank from Z=0 to +length, head from -head_height to Z=0.

    Choose hex, cylindrical or countersunk. Width is across flats for hex,
    otherwise the outer diameter. Omitted head sizes use the legacy estimates.
    Length excludes the head even for countersunk bolts.
    """
    diameter = _positive_finite("diameter", diameter)
    length = _positive_finite("length", length)
    style = _choice("head_style", head_style, ("hex", "cylindrical", "countersunk"))
    width, height = _default_head_dimensions(diameter, style)
    width = _optional_positive("head_width", head_width, width)
    height = _optional_positive("head_height", head_height, height)
    if width <= diameter:
        raise ValueError("head_width must be greater than diameter")
    if style == "hex":
        head = _hex(model, width, height)
    elif style == "cylindrical":
        head = model.cylinder(width / 2, height)
    else:
        head = model.cone(width / 2, diameter / 2, height)
    return model.union(model.translate(head, 0, 0, -height), model.cylinder(diameter / 2, length))


def nut(model: Model, diameter: float, width: float, height: float) -> Shape:
    """Hex nut from Z=0 to +height, with through bore diameter and width across flats."""
    diameter = _positive_finite("diameter", diameter)
    width = _positive_finite("width", width)
    height = _positive_finite("height", height)
    if width <= diameter:
        raise ValueError("width must be greater than diameter")
    return model.cut(_hex(model, width, height), model.cylinder(diameter / 2, height))


def washer(model: Model, inner_diameter: float, outer_diameter: float, thickness: float) -> Shape:
    """Flat annular washer from Z=0 to +thickness."""
    inner = _positive_finite("inner_diameter", inner_diameter)
    outer = _positive_finite("outer_diameter", outer_diameter)
    thickness = _positive_finite("thickness", thickness)
    if outer <= inner:
        raise ValueError("outer_diameter must be greater than inner_diameter")
    return model.cut(model.cylinder(outer / 2, thickness), model.cylinder(inner / 2, thickness))


def through_bolt(model: Model, parts: Mapping[str, Shape], seat: Sequence[float],
                 axis: Sequence[float], diameter: float, length: float, *,
                 hole_diameter: float, head_style: str, head_width: float | None = None,
                 head_height: float | None = None) -> tuple[dict[str, Shape], Shape]:
    """Drill named solid targets and seat a separate flat-bearing bolt.

    The axis runs from the head seat toward the tip. Each pierced layer must
    contain a full, straight cylindrical plug with faces normal to the axis.
    Use explicit cutters for sloped entries, pilot holes or countersinks.
    """
    if not parts:
        raise ValueError("select at least one target part")
    seat, axis = _vec(seat, "seat"), _unit(axis, "axis")
    style = _choice("head_style", head_style, ("hex", "cylindrical"))
    diameter = _positive_finite("diameter", diameter)
    length = _positive_finite("length", length)
    hole = _positive_finite("hole_diameter", hole_diameter)
    width = _optional_positive("head_width", head_width, _default_head_dimensions(diameter, style)[0])
    if not diameter < hole < width:
        raise ValueError("require diameter < hole_diameter < head_width for clearance and seating")

    def place(shape):
        x, y, z = axis
        radial = math.hypot(x, y)
        if radial or z < 0:
            pivot = (-y / radial, x / radial, 0) if radial else (1, 0, 0)
            shape = model.rotate(shape, math.degrees(math.atan2(radial, z)), pivot)
        return model.translate(shape, *seat)

    hardware = place(bolt(model, diameter, length, head_style=style, head_width=width, head_height=head_height))
    bearing = inspection.section(model, hardware, seat, axis)
    # Probe beyond the entire selected stack so a short bolt cannot leave a blind hole.
    boxes = (part.bbox for part in parts.values())
    reach = max(math.dist(seat, box[:3]) + math.dist(box[:3], box[3:]) for box in boxes) + hole
    tool = place(model.translate(model.cylinder(hole / 2, 2 * reach), 0, 0, -reach))
    frame = CoordinateFrame(origin=seat)
    drilled = {}
    seated = False
    for name, part in parts.items():
        if part.topology["solids"] != 1:
            raise ValueError(f"{name}: select one solid per target")
        plugs = model.subshapes(model.intersect(part, tool), 2)  # OCCT solid
        if not plugs:
            raise ValueError(f"{name}: hole misses target or is already open")
        for plug in plugs:
            bounds = model.measure_along(plug, hardware, axis, frame=frame)["first"]
            expected = math.pi * (hole / 2) ** 2 * bounds["span"]
            if not math.isclose(plug.volume, expected, rel_tol=1e-6):
                raise ValueError(f"{name}: incomplete bore section (breakout, prior cut or sloped face)")
            if bounds["min"] < -1e-6 or bounds["max"] > length + 1e-6:
                raise ValueError(f"{name}: shank does not span the target")
        cut = model.cut(part, tool)
        if cut.topology["solids"] != 1 or not cut.validate().ok:
            raise ValueError(f"{name}: drilling split or invalidated the target")
        if model.intersect(cut, hardware).topology["solids"]:
            raise ValueError(f"{name}: fastener interferes with drilled target")
        seated = seated or model.intersect(bearing, cut).area > 0
        drilled[name] = cut
    if not seated:
        raise ValueError("bolt head has no bearing area on selected targets")
    return drilled, hardware
