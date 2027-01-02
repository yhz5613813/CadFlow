"""OCP-native surface construction, filling, lofting, and sewing helpers."""

from __future__ import annotations

from typing import Iterable, Mapping, Sequence

import numpy as np
from ocp_gordon import interpolate_curve_network
from OCP.Approx import Approx_ChordLength, Approx_IsoParametric
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_Sewing,
)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepFill import BRepFill
from OCP.BRepLib import BRepLib
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling, BRepOffsetAPI_ThruSections
from OCP.BSplSLib import BSplSLib
from OCP.GCE2d import GCE2d_MakeSegment
from OCP.Geom import Geom_BSplineCurve, Geom_BSplineSurface, Geom_BezierSurface, Geom_TrimmedCurve
from OCP.GeomAbs import (
    GeomAbs_BSplineCurve,
    GeomAbs_BezierCurve,
    GeomAbs_C0,
    GeomAbs_C2,
    GeomAbs_G1,
    GeomAbs_G2,
)
from OCP.GeomAPI import GeomAPI_PointsToBSplineSurface
from OCP.Precision import Precision
from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
from OCP.Standard import Standard_Failure
from OCP.TColgp import TColgp_Array1OfPnt, TColgp_Array2OfPnt
from OCP.TColStd import (
    TColStd_Array1OfInteger,
    TColStd_Array1OfReal,
    TColStd_Array2OfReal,
)
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_VERTEX, TopAbs_WIRE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import (
    TopoDS,
    TopoDS_Edge,
    TopoDS_Face,
    TopoDS_Shape,
    TopoDS_Shell,
    TopoDS_Vertex,
    TopoDS_Wire,
)
from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec

from cadflow._engine.geometry.kernel.ocp_topology import faces_of, wires_of

Point3 = tuple[float, float, float]
_UVRing = Sequence[tuple[float, float]]

_CONTINUITY = {
    "C0": GeomAbs_C0,
    "G1": GeomAbs_G1,
    "G2": GeomAbs_G2,
}


def _point(value: Sequence[float]) -> gp_Pnt:
    return gp_Pnt(float(value[0]), float(value[1]), float(value[2]))


def _point_grid(points: Sequence[Sequence[Sequence[float]]]) -> TColgp_Array2OfPnt:
    rows = len(points)
    columns = len(points[0])
    array = TColgp_Array2OfPnt(1, rows, 1, columns)
    for row_index, row in enumerate(points, start=1):
        for column_index, point in enumerate(row, start=1):
            array.SetValue(row_index, column_index, _point(point))
    return array


def _face_from_surface(surface) -> TopoDS_Face:
    builder = BRepBuilderAPI_MakeFace(surface, Precision.Confusion_s())
    if not builder.IsDone():
        raise ValueError("OCP could not create a face from the generated surface")
    return builder.Face()


def _weight_grid(weights: Sequence[Sequence[float]]) -> TColStd_Array2OfReal:
    result = TColStd_Array2OfReal(1, len(weights), 1, len(weights[0]))
    for i, row in enumerate(weights, 1):
        for j, weight in enumerate(row, 1):
            result.SetValue(i, j, float(weight))
    return result


def make_bezier_surface(
    control_points: Sequence[Sequence[Sequence[float]]],
    weights: Sequence[Sequence[float]] | None = None,
) -> TopoDS_Face:
    poles = _point_grid(control_points)
    if weights is None:
        surface = Geom_BezierSurface(poles)
    else:
        surface = Geom_BezierSurface(poles, _weight_grid(weights))
    return _face_from_surface(surface)


def _array1(values, cls=TColStd_Array1OfReal):
    result = cls(1, len(values))
    for i, value in enumerate(values, 1):
        result.SetValue(i, value)
    return result


def _uv_cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _uv_edges_meet(a, b, c, d):
    # Include endpoint contacts and collinear overlaps.
    for k in (0, 1):
        if max(a[k], b[k]) < min(c[k], d[k]) or max(c[k], d[k]) < min(a[k], b[k]):
            return False
    x, y = _uv_cross(a, b, c), _uv_cross(a, b, d)
    z, w = _uv_cross(c, d, a), _uv_cross(c, d, b)
    return min(x, y) <= 0 <= max(x, y) and min(z, w) <= 0 <= max(z, w)


def _uv_inside(p, edges):
    # Boundaries are already disjoint. Count rightward ray crossings.
    inside = False
    for a, b in edges:
        if (a[1] > p[1]) != (b[1] > p[1]) and (_uv_cross(a, b, p) > 0) == (b[1] > a[1]):
            inside = not inside
    return inside


def _uv_trim_loops(outer: _UVRing, holes: Sequence[_UVRing]):
    loops = []
    for index, ring in enumerate((outer, *holes)):
        name = f"uv_holes[{index - 1}]" if index else "uv_outer"
        edges = [(ring[i - 1], p) for i, p in enumerate(ring)]
        for i, (a, b) in enumerate(edges):
            prev = ring[i - 2]
            dot = (a[0] - prev[0]) * (b[0] - a[0]) + (a[1] - prev[1]) * (b[1] - a[1])
            if _uv_cross(prev, a, b) == 0 and dot <= 0:
                raise ValueError(f"{name} has a zero-length or backtracking UV edge")
            for j in range(i - 1):
                if j == 0 and i == len(edges) - 1:
                    continue  # Adjacent across the closing vertex.
                if _uv_edges_meet(a, b, *edges[j]):
                    raise ValueError(f"{name} intersects itself in UV")

        for j, previous in enumerate(loops):
            if any(_uv_edges_meet(a, b, c, d) for a, b in edges for c, d in previous):
                raise ValueError(f"{name} crosses or touches another UV boundary")
            if j == 0 and not _uv_inside(ring[0], previous):
                raise ValueError(f"{name} must lie strictly inside the outer UV boundary")
            if j and (_uv_inside(ring[0], previous) or _uv_inside(previous[0][0], edges)):
                raise ValueError("UV holes must not be nested")

        # Keep the material on the left, independent of the supplied winding.
        area2 = sum(_uv_cross(ring[0], a, b) for a, b in edges)
        if area2 == 0:
            raise ValueError(f"{name} has zero UV area")
        if (area2 < 0) != bool(index):
            edges = [(b, a) for a, b in reversed(edges)]
        loops.append(edges)
    return loops


def _collapsed_uv_side(surface, a, b):
    # A closed side can still trace a curve. Check the entire clamped pole row or column.
    u0, u1, v0, v1 = surface.Bounds()
    if a[0] == b[0] and a[0] in (u0, u1):
        i = 1 if a[0] == u0 else surface.NbUPoles()
        poles = (surface.Pole(i, j) for j in range(1, surface.NbVPoles() + 1))
    elif a[1] == b[1] and a[1] in (v0, v1):
        j = 1 if a[1] == v0 else surface.NbVPoles()
        poles = (surface.Pole(i, j) for i in range(1, surface.NbUPoles() + 1))
    else:
        return False
    first = next(poles)
    return all(pole.Distance(first) <= Precision.Confusion_s() for pole in poles)


def _uv_wire(surface, edges) -> TopoDS_Wire:
    wire = BRepBuilderAPI_MakeWire()
    for a, b in edges:
        segment = GCE2d_MakeSegment(gp_Pnt2d(*a), gp_Pnt2d(*b)).Value()
        builder = BRepBuilderAPI_MakeEdge(segment, surface)
        if not builder.IsDone():
            raise ValueError(f"OCP could not build UV trim edge {a} to {b}")
        edge = builder.Edge()
        if _collapsed_uv_side(surface, a, b):
            BRep_Builder().Degenerated(edge, True)
        elif not BRepLib.BuildCurve3d_s(edge, Precision.Confusion_s()):
            raise ValueError(f"OCP could not lift UV trim edge {a} to {b} onto the B-spline surface")
        wire.Add(edge)
        if not wire.IsDone():
            raise ValueError(f"OCP could not connect UV trim edge {a} to {b}")
    return wire.Wire()


def make_bspline_surface(
    control_points: Sequence[Sequence[Sequence[float]]],
    *,
    u_degree: int,
    v_degree: int,
    u_knots: Sequence[float],
    v_knots: Sequence[float],
    u_mults: Sequence[int],
    v_mults: Sequence[int],
    weights: Sequence[Sequence[float]] | None,
    uv_outer: _UVRing | None = None,
    uv_holes: Sequence[_UVRing] | None = None,
) -> TopoDS_Face:
    """Build a clamped nonperiodic patch with optional polylines in its knot domain."""
    if max(u_degree, v_degree) > Geom_BSplineSurface.MaxDegree_s():
        raise ValueError("B-spline surface degree exceeds the OCCT maximum")
    poles = _point_grid(control_points)
    ku, kv = _array1(u_knots), _array1(v_knots)
    mu, mv = _array1(u_mults, TColStd_Array1OfInteger), _array1(v_mults, TColStd_Array1OfInteger)
    if weights is None:
        surface = Geom_BSplineSurface(poles, ku, kv, mu, mv, u_degree, v_degree)
    else:
        surface = Geom_BSplineSurface(poles, _weight_grid(weights), ku, kv, mu, mv, u_degree, v_degree)
    if not uv_outer and not uv_holes:
        return _face_from_surface(surface)

    u0, u1, v0, v1 = surface.Bounds()
    corners = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    outer = uv_outer or corners
    boundary, *holes = _uv_trim_loops(outer, uv_holes or ())
    # After the simplicity check, either winding of the four corners is natural.
    # Let OCCT preserve shared seams and degenerated edges on the full domain.
    if len(outer) == 4 and all((u, v) in corners for u, v in outer):
        builder = BRepBuilderAPI_MakeFace(surface, Precision.Confusion_s())
    else:
        builder = BRepBuilderAPI_MakeFace(surface, _uv_wire(surface, boundary), True)
    if not builder.IsDone():
        raise ValueError("OCP could not build the outer B-spline face for UV trimming")
    for i, hole in enumerate(holes):
        builder.Add(_uv_wire(surface, hole))
        if not builder.IsDone():
            raise ValueError(f"OCP could not add uv_holes[{i}] to the B-spline face")
    result = builder.Face()
    if len(wires_of(result)) != 1 + len(holes) or not BRepCheck_Analyzer(result).IsValid():
        raise ValueError("UV trimming produced an invalid B-spline face")
    return result


def _fit_sites(grid, axis):
    steps = np.linalg.norm(np.diff(grid, axis=axis), axis=(1 - axis, 2))
    if not np.isfinite(steps).all() or steps.min() <= 0:
        raise ValueError("degenerate or non-finite surface grid spacing")
    if steps.max() <= 2 * steps.min():
        return np.linspace(0, 1, len(steps) + 1), True
    sites = np.r_[0.0, steps.cumsum()]
    sites /= sites[-1]
    if not (np.diff(sites) > 0).all():
        raise ValueError("surface grid spacing is below numerical precision")
    return sites, False


def _interpolate_grid(local, u, v, degree_max):
    """Clamped averaged knots, matching the independent native fallback."""
    def axis(sites):
        degree = min(3, degree_max, len(sites) - 1)
        interior = [sites[i:i + degree].mean() for i in range(1, len(sites) - degree)]
        knots = [0.0, *interior, 1.0]
        mults = [degree + 1, *([1] * len(interior)), degree + 1]
        return (degree, _array1(np.repeat(knots, mults)), _array1(knots),
                _array1(mults, TColStd_Array1OfInteger))

    du, fu, ku, mu = axis(u)
    dv, fv, kv, mv = axis(v)
    poles = _point_grid(local)
    problem, = BSplSLib.Interpolate_s(du, dv, fu, fv, _array1(u), _array1(v), poles)
    if problem:
        raise ValueError("singular surface grid interpolation system")
    return Geom_BSplineSurface(poles, ku, kv, mu, mv, du, dv)


def _checked_fit(points, tolerance, degree_min, degree_max):
    # The legacy OCP backend also works without a loaded native library.
    # Keep its acceptance checks in sync with native/src/kernel/surfaces.cpp.
    if degree_max > Geom_BSplineSurface.MaxDegree_s():
        raise ValueError("surface fitting degree exceeds the OCCT maximum")
    grid = np.asarray(points, dtype=float)
    origin = grid[0, 0]
    local = grid - origin
    u, regular_u = _fit_sites(local, 0)
    v, regular_v = _fit_sites(local, 1)
    radius = np.linalg.norm(local, axis=2).max()
    if not np.isfinite(radius) or np.linalg.matrix_rank(local.reshape(-1, 3)) < 2:
        raise ValueError("degenerate surface point grid")

    def accept(surface):
        if max(surface.UDegree(), surface.VDegree()) > degree_max:
            return False
        surface.IncreaseDegree(max(degree_min, surface.UDegree()), max(degree_min, surface.VDegree()))
        surface.Translate(gp_Vec(*origin))
        if surface.Bounds() != (0.0, 1.0, 0.0, 1.0):
            return False
        base = _point(origin)
        if not all(surface.Pole(i, j).Distance(base) <= 4 * radius
                   for i in range(1, surface.NbUPoles() + 1)
                   for j in range(1, surface.NbVPoles() + 1)):
            return False

        def within(us, vs, reference, limit):
            values = np.array([[surface.Value(a, b).Coord() for b in vs] for a in us])
            return (np.linalg.norm(values - reference, axis=2) <= limit).all()

        if not within(u, v, grid, tolerance):
            return False
        for axis, sites in enumerate((u, v)):
            start = grid[:-1] if axis == 0 else grid[:, :-1]
            delta = np.diff(grid, axis=axis)
            limit = 0.5 * np.linalg.norm(delta, axis=2) + tolerance
            for t in (0.25, 0.5, 0.75):
                mid = sites[:-1] + t * np.diff(sites)
                us, vs = (mid, v) if axis == 0 else (u, mid)
                if not within(us, vs, start + t * delta, limit):
                    return False
        a, b, c, d = grid[:-1, :-1], grid[1:, :-1], grid[:-1, 1:], grid[1:, 1:]
        diag = np.maximum(np.linalg.norm(a - d, axis=2), np.linalg.norm(b - c, axis=2))
        return within((u[1:] + u[:-1]) / 2, (v[1:] + v[:-1]) / 2,
                      (a + b + c + d) / 4, 0.5 * diag + tolerance)

    try:
        builder = GeomAPI_PointsToBSplineSurface(
            _point_grid(local), Approx_IsoParametric if regular_u and regular_v else Approx_ChordLength,
            degree_min, degree_max, GeomAbs_C2, tolerance,
        )
        if builder.IsDone() and accept(builder.Surface()):
            return builder.Surface()
    except (Standard_Failure, RuntimeError):
        pass  # Try the independent tensor interpolation below.
    surface = _interpolate_grid(local, u, v, degree_max)
    if not accept(surface):
        raise ValueError("unstable surface fit: point tolerance or local shape check failed")
    return surface


def fit_point_grid_surface(
    points: Sequence[Sequence[Sequence[float]]],
    *,
    tolerance: float,
    degree_min: int,
    degree_max: int,
    smoothing: tuple[float, float, float] | None,
) -> TopoDS_Face:
    if smoothing is None:
        return _face_from_surface(
            _checked_fit(points, tolerance, degree_min, degree_max)
        )
    # Explicit variational smoothing must not be replaced by interpolation.
    builder = GeomAPI_PointsToBSplineSurface(
        _point_grid(points),
        float(smoothing[0]),
        float(smoothing[1]),
        float(smoothing[2]),
        DegMax=int(degree_max),
        Continuity=GeomAbs_C2,
        Tol3D=float(tolerance),
    )
    if not builder.IsDone():
        raise ValueError("OCP B-spline point-grid fitting did not converge")
    return _face_from_surface(builder.Surface())


def make_ruled_face(edge_a: TopoDS_Edge, edge_b: TopoDS_Edge) -> TopoDS_Face:
    face = BRepFill.Face_s(edge_a, edge_b)
    if face.IsNull():
        raise ValueError("OCP ruled-surface construction returned a null face")
    return TopoDS.Face_s(face)


def make_loft_shell(
    sections: Sequence[TopoDS_Wire | TopoDS_Vertex], *, ruled: bool
) -> TopoDS_Shell:
    builder = BRepOffsetAPI_ThruSections(False, bool(ruled))
    builder.CheckCompatibility(True)
    for section in sections:
        if section.ShapeType() == TopAbs_VERTEX:
            builder.AddVertex(TopoDS.Vertex_s(section))
        elif section.ShapeType() == TopAbs_WIRE:
            builder.AddWire(TopoDS.Wire_s(section))
        else:
            raise TypeError("loft sections must contain only vertices or wires")
    builder.Build()
    if not builder.IsDone():
        raise ValueError(f"OCP surface loft failed with status {builder.GetStatus()}")
    shape = builder.Shape()
    if shape.ShapeType() == TopAbs_SHELL:
        return TopoDS.Shell_s(shape)
    shells = _extract(shape, TopAbs_SHELL, TopoDS.Shell_s)
    if len(shells) != 1:
        raise ValueError(
            f"surface loft must create exactly one shell, got {len(shells)}"
        )
    return shells[0]


def _zero_length_bspline(point: gp_Pnt, degree: int = 1) -> Geom_BSplineCurve:
    poles = TColgp_Array1OfPnt(1, 2)
    poles.SetValue(1, point)
    poles.SetValue(2, point)
    knots = TColStd_Array1OfReal(1, 2)
    knots.SetValue(1, 0.0)
    knots.SetValue(2, 1.0)
    multiplicities = TColStd_Array1OfInteger(1, 2)
    multiplicities.SetValue(1, degree + 1)
    multiplicities.SetValue(2, degree + 1)
    return Geom_BSplineCurve(poles, knots, multiplicities, degree)


def _gordon_curve(value: TopoDS_Edge | Sequence[float]):
    if isinstance(value, TopoDS_Edge):
        adaptor = BRepAdaptor_Curve(value)
        curve = BRep_Tool.Curve_s(value, 0.0, 1.0)
        if not (
            (adaptor.IsPeriodic() and adaptor.IsClosed())
            or adaptor.GetType() in {GeomAbs_BSplineCurve, GeomAbs_BezierCurve}
        ):
            curve = Geom_TrimmedCurve(
                curve, adaptor.FirstParameter(), adaptor.LastParameter()
            )
        return curve
    return _zero_length_bspline(_point(value))


def make_gordon_surface(
    profiles: Sequence[TopoDS_Edge | Sequence[float]],
    guides: Sequence[TopoDS_Edge | Sequence[float]],
    *,
    tolerance: float,
) -> TopoDS_Face:
    surface = interpolate_curve_network(
        [_gordon_curve(value) for value in profiles],
        [_gordon_curve(value) for value in guides],
        tolerance=float(tolerance),
    )
    return _face_from_surface(surface)


def make_filling_face(
    boundaries: Sequence[tuple[TopoDS_Edge, TopoDS_Face | None, str]],
    points: Sequence[Sequence[float]],
    *,
    settings: Mapping[str, object],
    holes: Sequence[TopoDS_Wire] = (),
) -> TopoDS_Face:
    builder = BRepOffsetAPI_MakeFilling(
        Degree=int(settings["degree"]),
        NbPtsOnCur=int(settings["points_per_curve"]),
        NbIter=int(settings["iterations"]),
        Anisotropie=bool(settings["anisotropic"]),
        Tol2d=float(settings["tolerance_2d"]),
        Tol3d=float(settings["tolerance_3d"]),
        TolAng=float(settings["angular_tolerance"]),
        TolCurv=float(settings["curvature_tolerance"]),
        MaxDeg=int(settings["max_degree"]),
        MaxSegments=int(settings["max_segments"]),
    )
    for edge, support, continuity in boundaries:
        order = _CONTINUITY[str(continuity)]
        if support is None:
            builder.Add(edge, order)
        else:
            builder.Add(edge, support, order)
    for point in points:
        builder.Add(_point(point))
    builder.Build()
    if not builder.IsDone():
        raise ValueError("OCP constrained surface filling did not converge")
    shape = builder.Shape()
    if shape.ShapeType() != TopAbs_FACE:
        faces = faces_of(shape)
        if len(faces) != 1:
            raise ValueError(
                f"surface filling must create exactly one face, got {len(faces)}"
            )
        face = faces[0]
    else:
        face = TopoDS.Face_s(shape)
    if holes:
        face_builder = BRepBuilderAPI_MakeFace(face)
        for hole in holes:
            face_builder.Add(hole)
        if not face_builder.IsDone():
            raise ValueError("OCP could not trim the filled surface with hole wires")
        face = face_builder.Face()
    return face


def _extract(shape: TopoDS_Shape, kind, caster):
    result = []
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        result.append(caster(explorer.Current()))
        explorer.Next()
    return result


def sew_faces(
    faces: Sequence[TopoDS_Face], *, tolerance: float
) -> TopoDS_Shell:
    sewing = BRepBuilderAPI_Sewing(float(tolerance))
    for face in faces:
        sewing.Add(face)
    sewing.Perform()
    shape = sewing.SewedShape()
    if shape.IsNull():
        raise ValueError("OCP sewing returned a null shape")
    if shape.ShapeType() == TopAbs_SHELL:
        return TopoDS.Shell_s(shape)
    if shape.ShapeType() == TopAbs_FACE:
        return shell_from_face(TopoDS.Face_s(shape))
    shells = _extract(shape, TopAbs_SHELL, TopoDS.Shell_s)
    if len(shells) == 1:
        return shells[0]
    raise ValueError(
        "faces do not sew into exactly one connected shell; "
        f"OCP produced {len(shells)} shell components"
    )


def shell_from_face(face: TopoDS_Face) -> TopoDS_Shell:
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    builder.Add(shell, face)
    return shell


def free_boundaries(
    shell: TopoDS_Shell, *, tolerance: float
) -> list[TopoDS_Wire]:
    analysis = ShapeAnalysis_FreeBounds(
        shell, float(tolerance), False, True
    )
    result: list[TopoDS_Wire] = []
    for shape in (analysis.GetClosedWires(), analysis.GetOpenWires()):
        result.extend(wires_of(shape))
    unique: list[TopoDS_Wire] = []
    for wire in result:
        if not any(wire.IsSame(existing) for existing in unique):
            unique.append(wire)
    return unique


def fill_shell_holes(
    shell: TopoDS_Shell,
    *,
    hole_indices: Sequence[int] | None,
    tolerance: float,
    settings: Mapping[str, object],
) -> TopoDS_Shell:
    boundaries = free_boundaries(shell, tolerance=tolerance)
    selected_indices = (
        list(range(len(boundaries)))
        if hole_indices is None
        else [int(index) for index in hole_indices]
    )
    patches: list[TopoDS_Face] = []
    for index in selected_indices:
        wire = boundaries[index]
        if not BRep_Tool.IsClosed_s(wire):
            raise ValueError(
                f"free boundary {index} is open and cannot be filled as a hole"
            )
        edges = _extract(wire, TopAbs_EDGE, TopoDS.Edge_s)
        patches.append(
            make_filling_face(
                [(edge, None, "C0") for edge in edges],
                (),
                settings=settings,
            )
        )
    return sew_faces([*faces_of(shell), *patches], tolerance=tolerance)
