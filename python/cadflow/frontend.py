"""The new Python-first CAD surface.

This layer intentionally contains no OCC imports. It uses opaque handles for
the native backend while compatibility-only operations remain in the bundled
Python engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, Sequence

from .native import NativeSession, ShapeHandle
from .feedback import Diagnostic, OperationReport, OperationResult
from .frame import Workplane


@dataclass(frozen=True)
class Shape:
    _session: NativeSession
    _handle: ShapeHandle

    @property
    def kind(self) -> str:
        return self._session.kind(self._handle)

    @property
    def volume(self) -> float:
        return self._session.volume(self._handle)

    @property
    def area(self) -> float:
        return self._session.area(self._handle)

    @property
    def length(self) -> float:
        return self._session.length(self._handle)

    @property
    def center_of_mass(self) -> tuple[float, float, float]:
        return self._session.center_of_mass(self._handle)

    def distance_to(self, other: "Shape") -> float:
        if other._session is not self._session:
            raise ValueError("both shapes must belong to the same Model")
        return self._session.distance(self._handle, other._handle)

    @property
    def bbox(self) -> tuple[float, float, float, float, float, float]:
        return self._session.bbox(self._handle)

    @property
    def topology(self) -> dict[str, int]:
        return self._session.topology(self._handle)

    def mesh(self, deflection: float = 0.1) -> dict[str, list[float] | list[int]]:
        return self._session.mesh(self._handle, deflection)

    def preview_mesh_buffer(self, deflection: float = 0.35) -> bytes:
        """Return a compact C++-generated mesh buffer for real-time preview."""
        return self._session.preview_mesh_buffer(self._handle, deflection)

    def preview_glb(self, deflection: float = 0.35) -> bytes:
        """Return a browser-ready GLB assembled from the native mesh buffer."""
        from .preview import preview_mesh_buffer_to_glb

        return preview_mesh_buffer_to_glb(self.preview_mesh_buffer(deflection))

    def export_preview_glb(self, path: str, deflection: float = 0.35) -> None:
        from pathlib import Path

        Path(path).write_bytes(self.preview_glb(deflection))

    def export_step(self, path: str) -> None:
        self._session.export_step(self._handle, path)

    def export_dxf(self, path: str, *, tolerance: float = 0.01) -> None:
        """Export this planar face's outer and inner machining contours to DXF."""
        self._session.export_dxf(self._handle, path, tolerance=tolerance)

    def face_properties(self, *, u: float = 0.5, v: float = 0.5) -> dict[str, tuple[float, ...]]:
        return self._session.face_properties(self._handle, u=u, v=v)

    def surface_metrics(self) -> dict[str, object]:
        """Return C++-measured properties needed by simulation preprocessors."""
        return self._session.surface_face_metrics(self._handle)

    def contact_metrics(self, other: "Shape") -> dict[str, object]:
        """Measure face-to-face proximity and relative orientation in C++."""
        if other._session is not self._session:
            raise ValueError("both faces must belong to the same Model")
        return self._session.surface_pair_metrics(self._handle, other._handle)

    def continuity(
        self,
        *,
        samples: int = 16,
        position_tolerance: float = 1e-3,
        angle_tolerance_degrees: float = 0.5,
        curvature_ratio_tolerance: float = 0.05,
    ) -> dict[str, object]:
        """Classify each edge shared by two faces as G2, G1, G0, or gap.

        G0 compares boundary positions, G1 the angle between oriented normals,
        and G2 the relative cross-boundary normal-curvature difference. Edge
        and face indices follow ``Model.faces`` and ``Model.fillet`` order.
        """
        return self._session.continuity_report(
            self._handle,
            samples=samples,
            position_tolerance=position_tolerance,
            angle_tolerance_degrees=angle_tolerance_degrees,
            curvature_ratio_tolerance=curvature_ratio_tolerance,
        )

    def continuity_with(
        self,
        other: "Shape",
        *,
        samples: int = 16,
        position_tolerance: float = 1e-3,
        angle_tolerance_degrees: float = 0.5,
        curvature_ratio_tolerance: float = 0.05,
    ) -> dict[str, object]:
        """Measure continuity where this face's boundary meets another face.

        The faces need not be sewn: coincident boundary edges are matched
        geometrically, and unsewn normals are compared as unoriented lines.
        """
        if other._session is not self._session:
            raise ValueError("both faces must belong to the same Model")
        return self._session.face_pair_continuity(
            self._handle,
            other._handle,
            samples=samples,
            position_tolerance=position_tolerance,
            angle_tolerance_degrees=angle_tolerance_degrees,
            curvature_ratio_tolerance=curvature_ratio_tolerance,
        )

    def curvature_rate_with(self, other: "Shape", *, rate_tolerance: float, samples: int = 64,
                            position_tolerance: float = 1e-5, angle_tolerance_degrees: float = 1e-3,
                            curvature_tolerance: float = 1e-5) -> dict:
        """Check sampled cross-boundary normal-section jets, not global C3.

        Absolute rate tolerance is in inverse model units squared. Refuse
        partial matches, singular samples and missing third derivatives.
        """
        if any(not isfinite(x) or x <= 0 for x in (rate_tolerance, curvature_tolerance)):
            raise ValueError("curvature and rate tolerances must be finite and positive")
        report = self.continuity_with(other, samples=samples, position_tolerance=position_tolerance,
                                      angle_tolerance_degrees=angle_tolerance_degrees)
        for edge in report['edges']:
            edge['rate_ok'] = (edge['valid_samples'] == samples == edge['curvature_rate_samples']
                               and edge['max_gap'] <= position_tolerance
                               and edge['max_angle_degrees'] <= angle_tolerance_degrees
                               and edge['max_curvature_gap'] <= curvature_tolerance
                               and edge['max_curvature_rate_gap'] <= rate_tolerance)
        report['ok'] = bool(report['edges']) and all(e['rate_ok'] for e in report['edges'])
        return report

    def curvature_samples(self, u_count: int = 16, v_count: int = 16) -> list[dict[str, object]]:
        """Exact principal curvatures and directions on this face's UV grid."""
        return self._session.curvature_samples(self._handle, u_count, v_count)

    def curvature_mesh(self, deflection: float = 0.1):
        """Tessellate and attach exact per-vertex curvature for visual analysis."""
        from .surface_analysis import parse_curvature_mesh_buffer

        return parse_curvature_mesh_buffer(
            self._session.curvature_mesh_buffer(self._handle, deflection)
        )

    def surface_quality(
        self, *, samples: int = 24, check_self_intersection: bool = False
    ) -> dict[str, object]:
        """Per-face definition, curvature, and defect diagnostics with hints."""
        return self._session.surface_quality_report(
            self._handle,
            samples=samples,
            check_self_intersection=check_self_intersection,
        )

    def export_stl(self, path: str, *, binary: bool = True) -> None:
        self._session.export_stl(self._handle, path, binary=binary)

    def describe(self, *, detail: str = "summary") -> dict[str, object]:
        """Return a JSON-safe shape summary for inspection and Agent feedback."""
        if detail not in {"summary", "mesh"}:
            raise ValueError("detail must be 'summary' or 'mesh'")
        result: dict[str, object] = {
            "kind": self.kind,
            "volume": self.volume,
            "area": self.area,
            "length": self.length,
            "center_of_mass": list(self.center_of_mass),
            "bbox": list(self.bbox),
            "topology": dict(self.topology),
        }
        if detail == "mesh":
            result["mesh"] = self.mesh()
        return result

    def validate(self) -> OperationReport:
        """Perform inexpensive, backend-neutral checks on a native shape."""
        diagnostics: list[Diagnostic] = []
        try:
            values = (*self.bbox, self.volume, self.area)
            if not all(isfinite(float(value)) for value in values):
                diagnostics.append(Diagnostic("error", "shape.non_finite", "Shape contains a non-finite measurement."))
            solids = int(self.topology.get("solids", 0))
            if self.kind not in {"wire", "face", "surface"} and solids != 1:
                diagnostics.append(Diagnostic(
                    "warning", "shape.multiple_solids",
                    f"Expected one solid, found {solids}.",
                    "Use a boolean union or select the intended solid explicitly.",
                ))
        except Exception as error:
            diagnostics.append(Diagnostic("error", "shape.query_failed", str(error)))
        status = "invalid" if any(item.severity == "error" for item in diagnostics) else "valid"
        return OperationReport("validate", status, output={"kind": self.kind}, diagnostics=tuple(diagnostics))


class Model:
    """Explicit-session frontend analogous to a small CAD model context."""

    def __init__(self, session: NativeSession | None = None) -> None:
        self.session = session or NativeSession()
        self._owns_session = session is None

    def box(self, width: float, depth: float, height: float) -> Shape:
        return Shape(self.session, self.session.box(width, depth, height))

    def cylinder(self, radius: float, height: float) -> Shape:
        return Shape(self.session, self.session.cylinder(radius, height))

    def sphere(self, radius: float) -> Shape:
        return Shape(self.session, self.session.sphere(radius))

    def cone(self, radius1: float, radius2: float, height: float) -> Shape:
        return Shape(self.session, self.session.cone(radius1, radius2, height))

    def import_step(self, path: str) -> Shape:
        return Shape(self.session, self.session.import_step(path))

    def import_brep(self, path: str) -> Shape:
        return Shape(self.session, self.session.import_brep(path))

    def import_stl(self, path: str) -> Shape:
        return Shape(self.session, self.session.import_stl(path))

    def polyline(
        self,
        points: Sequence[Sequence[float]],
        *,
        closed: bool = False,
    ) -> Shape:
        return Shape(self.session, self.session.polyline(points, closed=closed))

    def circle_profile(
        self,
        radius: float,
        center: tuple[float, float, float] = (0, 0, 0),
        normal: tuple[float, float, float] = (0, 0, 1),
    ) -> Shape:
        return Shape(self.session, self.session.circle_profile(radius, center, normal))

    def arc(
        self,
        start: Sequence[float],
        middle: Sequence[float],
        end: Sequence[float],
    ) -> Shape:
        return Shape(self.session, self.session.arc((start, middle, end)))

    def interpolate(
        self,
        points: Sequence[Sequence[float]],
        *,
        periodic: bool = False,
        tolerance: float = 1e-6,
    ) -> Shape:
        return Shape(
            self.session,
            self.session.interpolate(
                points,
                periodic=periodic,
                tolerance=tolerance,
            ),
        )

    def helix(
        self,
        pitch: float,
        height: float,
        radius: float,
        center: tuple[float, float, float] = (0, 0, 0),
        direction: tuple[float, float, float] = (0, 0, 1),
    ) -> Shape:
        return Shape(
            self.session,
            self.session.helix(pitch, height, radius, center, direction),
        )

    def closed_wire(self, curves: Sequence[Shape]) -> Shape:
        """Join connected curves into one exact loop, without sampling them."""
        curves = tuple(curves)
        self._same_model(*curves)
        return Shape(self.session, self.session.closed_wire([curve._handle for curve in curves]))

    def face(self, wire: Shape) -> Shape:
        self._same_model(wire)
        return Shape(self.session, self.session.face(wire._handle))

    def bezier_surface(
        self,
        points: Sequence[Sequence[Sequence[float]]],
        *,
        weights: Sequence[Sequence[float]] | None = None,
    ) -> Shape:
        return Shape(
            self.session,
            self.session.bezier_surface(points, weights=weights),
        )

    def fair_bezier_surface(self, points, *, max_deviation: float, preserve: int = 2,
                            strength: float = 1.0) -> Shape:
        """Fair a polynomial Bézier patch, locking all four boundary jets."""
        from .fairing import fair_bezier_net
        result = fair_bezier_net(points, max_deviation=max_deviation, preserve=preserve,
                                 strength=strength)
        return self.bezier_surface(result.poles.tolist())

    def fit_surface(
        self,
        points: Sequence[Sequence[Sequence[float]]],
        *,
        tolerance: float = 1e-3,
        degree_min: int = 3,
        degree_max: int = 8,
    ) -> Shape:
        """Fit a rectangular grid within the requested 3D point tolerance.

        The OCCT backend checks the fitted points and samples between them.
        If approximation is unstable it tries tensor-product interpolation
        within the degree bounds, or raises NativeError rather than relaxing
        the tolerance. Unevenly spaced grids may have nonuniform UV sites.
        """
        return Shape(
            self.session,
            self.session.fit_surface(
                points,
                tolerance=tolerance,
                degree_min=degree_min,
                degree_max=degree_max,
            ),
        )

    def bspline(self, control_points, *, degree, knots, multiplicities, weights=None, periodic=False) -> Shape:
        return Shape(self.session, self.session.bspline(
            control_points, degree=degree, knots=knots,
            multiplicities=multiplicities, weights=weights, periodic=periodic))

    def extrude(self, profile: Shape, x: float, y: float, z: float) -> Shape:
        self._same_model(profile)
        return Shape(self.session, self.session.extrude(profile._handle, x, y, z))

    def revolve(
        self,
        profile: Shape,
        degrees: float = 360.0,
        axis: tuple[float, float, float] = (0, 0, 1),
        origin: tuple[float, float, float] = (0, 0, 0),
    ) -> Shape:
        self._same_model(profile)
        return Shape(
            self.session,
            self.session.revolve(profile._handle, origin, axis, degrees),
        )

    def variable_fillet(self, shape: Shape, edge: int, stations: Sequence[tuple[float,float]]) -> Shape:
        """G1 rolling fillet. Supply increasing (relative spine parameter, radius) pairs."""
        self._same_model(shape)
        return Shape(self.session, self.session.variable_fillet(shape._handle, edge, stations))

    def fillet(
        self,
        shape: Shape,
        radius: float,
        edge_indices: Sequence[int] | None = None,
        *,
        edges: Sequence[int] | None = None,
    ) -> Shape:
        self._same_model(shape)
        return Shape(
            self.session,
            self.session.fillet(
                shape._handle, radius, edge_indices, edges=edges
            ),
        )

    def chamfer(
        self,
        shape: Shape,
        distance: float,
        edge_indices: Sequence[int] | None = None,
        *,
        edges: Sequence[int] | None = None,
    ) -> Shape:
        self._same_model(shape)
        return Shape(
            self.session,
            self.session.chamfer(
                shape._handle, distance, edge_indices, edges=edges
            ),
        )

    def shell(
        self,
        shape: Shape,
        thickness: float,
        face_indices: Sequence[int] | None = None,
        *,
        tolerance: float = 1e-3,
        faces: Sequence[int] | None = None,
    ) -> Shape:
        self._same_model(shape)
        return Shape(
            self.session,
            self.session.shell(
                shape._handle,
                thickness,
                face_indices,
                tolerance=tolerance,
                faces=faces,
            ),
        )

    def loft(
        self,
        profiles: Sequence[Shape],
        *,
        solid: bool = True,
        ruled: bool = False,
    ) -> Shape:
        self._same_model(*profiles)
        return Shape(
            self.session,
            self.session.loft(
                [profile._handle for profile in profiles],
                solid=solid,
                ruled=ruled,
            ),
        )

    def sweep(
        self,
        profile: Shape,
        path: Shape,
        *,
        solid: bool = True,
        frenet: bool = False,
    ) -> Shape:
        self._same_model(profile, path)
        return Shape(
            self.session,
            self.session.sweep(
                profile._handle,
                path._handle,
                solid=solid,
                frenet=frenet,
            ),
        )

    def twisted_sweep(self, profile: Shape, distance: float, twist_degrees: float, *, origin=(0, 0, 0), axis=(0, 0, 1), guide_radius=1.0) -> Shape:
        self._same_model(profile)
        return Shape(self.session, self.session.twisted_sweep(
            profile._handle, distance, twist_degrees,
            origin=origin, axis=axis, guide_radius=guide_radius))

    def ruled_surface(self, edge_a: Shape, edge_b: Shape) -> Shape:
        self._same_model(edge_a, edge_b)
        return Shape(self.session, self.session.ruled_surface(edge_a._handle, edge_b._handle))

    def filling_surface(self, edges, *, tolerance: float = 1e-6) -> Shape:
        self._same_model(*edges)
        return Shape(self.session, self.session.filling_surface([edge._handle for edge in edges], tolerance=tolerance))

    def gordon_surface(self, profiles, guides, *, tolerance: float = 1e-6) -> Shape:
        self._same_model(*profiles, *guides)
        return Shape(self.session, self.session.gordon_surface(
            [value._handle for value in profiles], [value._handle for value in guides], tolerance=tolerance))

    def smooth_fillet(
        self,
        shape: Shape,
        setback: float,
        edges: Sequence[int] | None = None,
        *,
        continuity: str = "G2",
        tension: float | None = None,
        tolerance: float = 1e-6,
    ) -> Shape:
        """Round edges with a curvature-continuous blend instead of an arc.

        A circular fillet is only G1 against its neighbours: curvature jumps
        from 0 to 1/R at the trim lines, which shows as a highlight break. Here
        the circular fillet of radius ``setback`` only places the trim lines;
        each round face is replaced by a quintic blend matching the adjacent
        faces' tangent planes and (for ``"G2"``) normal curvature, and the end
        faces are re-bounded by the blend's end sections. ``tension`` fixes
        the handle-length factor; by default the factor minimizing curvature
        variation is chosen, which gives a single, central curvature peak
        whatever the corner angle. ``edges`` uses the
        ``fillet`` index order; empty means all edges. Rounds meeting at a
        vertex get an n-sided G2 corner patch; two rounds meeting at an angle
        are mitred. Tapered corners, unequal setbacks at a corner, and
        non-planar end faces are not supported yet.
        """
        self._same_model(shape)
        orders = {"G1": 1, "G2": 2}
        try:
            order = orders[str(continuity).upper()]
        except KeyError:
            raise ValueError("continuity must be 'G1' or 'G2'") from None
        return Shape(self.session, self.session.smooth_fillet(
            shape._handle, setback, edges,
            continuity=order, tension=0.0 if tension is None else float(tension),
            tolerance=tolerance,
        ))

    def blend_surface(
        self,
        face_a: Shape,
        edge_a: Shape,
        face_b: Shape,
        edge_b: Shape,
        *,
        continuity: str | tuple[str, str] = "G2",
        tension: float | tuple[float | None, float | None] | None = None,
        tolerance: float = 1e-6,
        sections: int = 0,
        reverse_b: bool | None = None,
    ) -> Shape:
        """Bridge a boundary edge of one face to a boundary edge of another.

        Each side meets its support face with ``"G0"`` (position), ``"G1"``
        (tangent plane), ``"G2"`` (curvature) or ``"G3"`` (normal-section
        curvature rate). Either G3 end selects seventh-degree sections instead
        of quintics. Verify both boundaries with ``curvature_rate_with``;
        interpolation and STEP translation introduce errors. ``tension`` fixes
        the handle-length factor per side (1.0 spaces the poles evenly along a
        straight bridge); ``None`` picks the factor that minimizes curvature
        variation over the whole blend. Sections double until the boundary
        deviates from the edges by less than ``tolerance``. Verify with
        ``blend.continuity_with(face)``.
        """
        self._same_model(face_a, edge_a, face_b, edge_b)
        levels = (continuity, continuity) if isinstance(continuity, str) else tuple(continuity)
        tensions = (
            (tension, tension) if tension is None or isinstance(tension, (int, float))
            else tuple(tension)
        )
        if len(levels) != 2 or len(tensions) != 2:
            raise ValueError("continuity and tension take one value or a pair")
        orders = {"G0": 0, "G1": 1, "G2": 2, "G3": 3}
        try:
            order_a, order_b = (orders[str(level).upper()] for level in levels)
        except KeyError:
            raise ValueError("continuity must be 'G0', 'G1', 'G2', or 'G3'") from None
        return Shape(self.session, self.session.blend_surface(
            face_a._handle, edge_a._handle, face_b._handle, edge_b._handle,
            continuity_a=order_a, continuity_b=order_b,
            tension_a=0.0 if tensions[0] is None else float(tensions[0]),
            tension_b=0.0 if tensions[1] is None else float(tensions[1]),
            tolerance=tolerance, sections=sections, reverse_b=reverse_b,
        ))

    def sew(self, faces, *, tolerance: float = 1e-6) -> Shape:
        self._same_model(*faces)
        return Shape(self.session, self.session.sew([value._handle for value in faces], tolerance=tolerance))

    def shell_to_solid(self, shell: Shape) -> Shape:
        self._same_model(shell)
        return Shape(self.session, self.session.shell_to_solid(shell._handle))

    def subshapes(self, shape: Shape, shape_type: int) -> tuple[Shape, ...]:
        self._same_model(shape)
        return tuple(Shape(self.session, value) for value in self.session.subshapes(shape._handle, shape_type))

    def faces(self, shape: Shape) -> tuple[Shape, ...]:
        """Return deterministic zero-based OCCT face handles for a shape."""
        return self.subshapes(shape, 4)

    def edges(self, shape: Shape) -> tuple[Shape, ...]:
        """Return unique edges in the zero-based order used by ``fillet``."""
        return self.subshapes(shape, 6)

    def free_boundaries(self, shape: Shape, *, tolerance: float = 1e-6) -> tuple[Shape, ...]:
        self._same_model(shape)
        return tuple(Shape(self.session, value) for value in self.session.free_boundaries(shape._handle, tolerance=tolerance))

    def cut(self, body: Shape, tool: Shape) -> Shape:
        self._same_model(body, tool)
        return Shape(self.session, self.session.cut(body._handle, tool._handle))

    def union(self, left: Shape, right: Shape) -> Shape:
        self._same_model(left, right)
        return Shape(self.session, self.session.union(left._handle, right._handle))

    def intersect(self, left: Shape, right: Shape) -> Shape:
        self._same_model(left, right)
        return Shape(self.session, self.session.intersect(left._handle, right._handle))

    def distance(self, left: Shape, right: Shape) -> float:
        self._same_model(left, right)
        return self.session.distance(left._handle, right._handle)

    def translate(self, shape: Shape, x: float, y: float, z: float) -> Shape:
        self._same_model(shape)
        return Shape(self.session, self.session.translate(shape._handle, x, y, z))

    def rotate(
        self,
        shape: Shape,
        degrees: float,
        axis: tuple[float, float, float] = (0, 0, 1),
        origin: tuple[float, float, float] = (0, 0, 0),
    ) -> Shape:
        self._same_model(shape)
        return Shape(self.session, self.session.rotate(shape._handle, origin, axis, degrees))

    def mirror(
        self,
        shape: Shape,
        normal: tuple[float, float, float],
        origin: tuple[float, float, float] = (0, 0, 0),
    ) -> Shape:
        self._same_model(shape)
        return Shape(self.session, self.session.mirror(shape._handle, origin, normal))

    def scale(
        self,
        shape: Shape,
        factor: float,
        center: tuple[float, float, float] = (0, 0, 0),
    ) -> Shape:
        self._same_model(shape)
        return Shape(self.session, self.session.scale(shape._handle, factor, center))

    def workplane(
        self,
        origin: Sequence[float] = (0, 0, 0),
        normal: Sequence[float] = (0, 0, 1),
        x_dir: Sequence[float] = (1, 0, 0),
    ) -> Workplane:
        return Workplane(origin, normal, x_dir, model=self)

    def sketch(self, name: str | None = None, *, workplane: Workplane | None = None):
        from .sketch_api import SketchDocument
        if workplane is not None and getattr(workplane, "_model", self) not in {None, self}:
            raise ValueError("workplane belongs to another Model")
        return SketchDocument.create(name, frame=workplane.frame if workplane else None)

    def capabilities(self) -> dict[str, object]:
        """Describe available operations without exposing private handles."""
        return {
            "frontend": [
                "primitives", "profiles", "sketch", "workplane", "features",
                "booleans", "transforms", "inspection", "exchange", "feedback",
                "surface_analysis", "fair_bezier_surface", "curvature_rate_with",
            ],
            "native_operations": sorted(
                operation for operation in (
                "box", "cylinder", "sphere", "cone", "polyline", "circle_profile",
                    "arc", "interpolate", "helix", "closed_wire", "face", "bspline", "extrude", "revolve",
                    "loft", "sweep", "fillet", "variable_fillet", "chamfer", "shell", "cut", "union",
                    "twisted_sweep", "ruled_surface", "filling_surface", "gordon_surface",
                    "sew", "shell_to_solid", "intersect", "translate", "rotate", "mirror", "scale",
                    "import_step", "import_brep", "import_stl", "subshapes", "free_boundaries",
                    "face_properties", "continuity", "continuity_with",
                    "curvature_samples", "curvature_mesh", "surface_quality",
                    "blend_surface", "smooth_fillet", "edges",
                ) if self.session is not None
            ),
            "selection": {"indices": True, "semantic": False},
            "units": "caller-defined consistent numeric units",
        }

    def preflight(self, operation: str, *args: object, **kwargs: object) -> OperationReport:
        """Check common Agent mistakes before invoking a native operation."""
        diagnostics: list[Diagnostic] = []
        for value in (*args, *kwargs.values()):
            if isinstance(value, Shape) and value._session is not self.session:
                diagnostics.append(Diagnostic("error", "session.mismatch", "All shapes must belong to this Model."))
        if operation in {"fillet", "chamfer"}:
            selection = kwargs.get("edges", kwargs.get("edge_indices"))
            if selection is None and len(args) > 2:
                selection = args[2]
            if selection is not None:
                try:
                    count = int(self._shape_from_args(args).topology.get("edges", 0))
                    indices = [int(index) for index in selection]
                except (TypeError, ValueError) as error:
                    diagnostics.append(Diagnostic(
                        "error", "selection.invalid", str(error),
                        "Pass a sequence of zero-based edge indices.",
                    ))
                    indices = []
                    count = 0
                invalid = [index for index in indices if index < 0 or index >= count]
                if invalid:
                    diagnostics.append(Diagnostic(
                        "error", "selection.index_out_of_range",
                        f"Edge indices out of range: {invalid}.",
                        "Query shape.topology before selecting edges.",
                    ))
        if operation == "shell":
            thickness = kwargs.get("thickness", args[1] if len(args) > 1 else None)
            if thickness is not None and float(thickness) <= 0:
                diagnostics.append(Diagnostic("error", "parameter.invalid", "Shell thickness must be positive."))
        status = "ready" if not diagnostics else "blocked"
        return OperationReport(operation, status, diagnostics=tuple(diagnostics))

    def apply(self, operation: str, *args: object, **kwargs: object) -> OperationResult:
        """Invoke a named Model operation and return its result with a report."""
        preflight = self.preflight(operation, *args, **kwargs)
        if not preflight.ok:
            return OperationResult(None, preflight)
        try:
            value = self._apply_target(operation, args, kwargs)
            if isinstance(value, Shape):
                output = value.describe()
            elif isinstance(value, OperationReport):
                output = value.to_dict()
            else:
                output = {"value": value}
            report = OperationReport(operation, "success", output=output)
            return OperationResult(value, report)
        except Exception as error:
            report = OperationReport(
                operation, "failed",
                diagnostics=(Diagnostic("error", "operation.failed", str(error)),),
            )
            return OperationResult(None, report)

    def _apply_target(self, operation: str, args: tuple[object, ...], kwargs: dict[str, object]):
        query_names = {"kind", "volume", "area", "length", "center_of_mass", "bbox", "topology", "describe", "validate"}
        if operation in query_names:
            shape = self._shape_from_args(args)
            value = getattr(shape, operation)
            if callable(value):
                return value(**kwargs)
            if kwargs:
                raise TypeError(f"query '{operation}' does not accept keyword arguments")
            return value
        target = getattr(self, operation)
        return target(*args, **kwargs)

    @staticmethod
    def _shape_from_args(args: tuple[object, ...]) -> Shape:
        for value in args:
            if isinstance(value, Shape):
                return value
        raise ValueError("operation requires a Shape argument")

    def close(self) -> None:
        if self._owns_session:
            self.session.close()

    def _same_model(self, *shapes: Shape) -> None:
        if any(not isinstance(shape, Shape) for shape in shapes):
            raise TypeError("expected cad.Shape; use sketch.to_native_face(model) for native features")
        if any(shape._session is not self.session for shape in shapes):
            raise ValueError("all shapes must belong to this Model")

    def __enter__(self) -> "Model":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def native_model() -> Model:
    return Model()


def legacy_api() -> Any:
    """Return the complete pre-refactor API for compatibility operations."""
    from .legacy import api

    return api()
