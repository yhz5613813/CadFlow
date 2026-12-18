"""OCP-native surface construction, filling, lofting, and sewing helpers."""

from __future__ import annotations

from typing import Iterable, Mapping, Sequence

import numpy as np
from ocp_gordon import interpolate_curve_network
from OCP.Approx import Approx_ChordLength, Approx_IsoParametric
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_Sewing
from OCP.BRepFill import BRepFill
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling, BRepOffsetAPI_ThruSections
from OCP.BSplSLib import BSplSLib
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
from OCP.gp import gp_Pnt, gp_Vec

from cadflow._engine.geometry.kernel.ocp_topology import faces_of, wires_of

Point3 = tuple[float, float, float]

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


def make_bezier_surface(
    control_points: Sequence[Sequence[Sequence[float]]],
    weights: Sequence[Sequence[float]] | None = None,
) -> TopoDS_Face:
    poles = _point_grid(control_points)
    if weights is None:
        surface = Geom_BezierSurface(poles)
    else:
        weight_array = TColStd_Array2OfReal(
            1, len(weights), 1, len(weights[0])
        )
        for row_index, row in enumerate(weights, start=1):
            for column_index, weight in enumerate(row, start=1):
                weight_array.SetValue(row_index, column_index, float(weight))
        surface = Geom_BezierSurface(poles, weight_array)
    return _face_from_surface(surface)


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
    def array(values, cls=TColStd_Array1OfReal):
        result = cls(1, len(values))
        for i, value in enumerate(values, 1):
            result.SetValue(i, value)
        return result

    def axis(sites):
        degree = min(3, degree_max, len(sites) - 1)
        interior = [sites[i:i + degree].mean() for i in range(1, len(sites) - degree)]
        knots = [0.0, *interior, 1.0]
        mults = [degree + 1, *([1] * len(interior)), degree + 1]
        return (degree, array(np.repeat(knots, mults)), array(knots),
                array(mults, TColStd_Array1OfInteger))

    du, fu, ku, mu = axis(u)
    dv, fv, kv, mv = axis(v)
    poles = _point_grid(local)
    problem, = BSplSLib.Interpolate_s(du, dv, fu, fv, array(u), array(v), poles)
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
