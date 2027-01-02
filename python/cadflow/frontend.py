"""The new Python-first CAD surface.

This layer intentionally contains no OCC imports. It uses opaque handles for
the native backend while compatibility-only operations remain in the bundled
Python engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from math import atan2, degrees, hypot, isclose, isfinite
from typing import Any, Mapping, Sequence

from .native import NativeSession, ShapeHandle
from .feedback import Diagnostic, OperationReport, OperationResult
from .frame import CoordinateFrame, WORLD_FRAME, Workplane, _dot
from .design import _Operation, _record

_RGB = tuple[float, float, float]


@dataclass(frozen=True)
class Shape:
    _session: NativeSession
    _handle: ShapeHandle
    _design: _Operation | None = field(default=None, init=False, compare=False, repr=False)
    _components: tuple[tuple[str, Shape], ...] = field(default=(), init=False, compare=False, repr=False)

    @property
    def components(self) -> dict[str, Shape]:
        """Direct named children in their current placement, or {} without group metadata."""
        return dict(self._components)

    def design_record(self, **metadata: Any) -> dict[str, Any]:
        """Return the portable construction DAG for this result, including its tools."""
        from .design import design_record
        return design_record(self, **metadata)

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

    def export_step(self, path: str, *, colors: Sequence[_RGB] | Mapping[str, _RGB] | None = None) -> None:
        """Supply sRGB triples in solid traversal order or keyed by every direct group name."""
        if colors is None:
            self._session.export_step(self._handle, path)
            return
        if isinstance(colors, Mapping):
            names = set(self.components)
            if not names:
                raise ValueError("Named STEP colors require a Model.group result")
            if names != colors.keys():
                raise ValueError(f"STEP component colors: missing {names - colors.keys()}, extra {colors.keys() - names}")
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from ._engine.geometry.kernel.ocp_export import write_colored_step

        with TemporaryDirectory() as folder:
            source = Path(folder) / "geometry.step"
            self._session.export_step(self._handle, source)
            if isinstance(colors, Mapping):
                colors = [colors[name] for name in self.step_component_names(str(source))]
            write_colored_step(source, path, colors)

    def step_component_names(self, path: str) -> list[str]:
        """Return direct group names in the supplied STEP's solid traversal order.

        Multi-solid components repeat their name. Raise ValueError if placed
        solid signatures do not give a complete one-to-one match.
        """
        if not self._components:
            raise ValueError("STEP component names require a Model.group result")
        model = Model(self._session)

        def signature(solid: Shape) -> tuple[float, ...]:
            return (*solid.center_of_mass, solid.volume, solid.area)

        expected = []
        for name, part in self._components:
            solids = model.subshapes(part, 2)
            if not solids:
                raise ValueError(f"STEP component {name!r} has no solids")
            expected.extend((name, signature(solid)) for solid in solids)
        count = self.topology["solids"]
        if count != len(expected):
            raise ValueError(f"STEP group has {count} unique solids for {len(expected)} component solids")
        restored = model.subshapes(model.import_step(path), 2)
        if len(restored) != count:
            raise ValueError(f"STEP round trip changed the solid count from {count} to {len(restored)}")

        ordered = []
        used = set()
        for index, solid in enumerate(restored):
            actual = signature(solid)
            matches = [i for i, (_, values) in enumerate(expected)
                       if all(isclose(a, b, rel_tol=1e-8, abs_tol=1e-6) for a, b in zip(actual, values))]
            if len(matches) != 1 or matches[0] in used:
                candidates = [expected[i][0] for i in matches]
                raise ValueError(f"Cannot uniquely match STEP solid {index} at {actual[:3]} to components {candidates}")
            used.add(matches[0])
            ordered.append(expected[matches[0]][0])
        return ordered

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

    @_record
    def box(self, width: float, depth: float, height: float) -> Shape:
        return Shape(self.session, self.session.box(width, depth, height))

    @_record
    def cylinder(self, radius: float, height: float) -> Shape:
        return Shape(self.session, self.session.cylinder(radius, height))

    @_record
    def sphere(self, radius: float) -> Shape:
        return Shape(self.session, self.session.sphere(radius))

    @_record
    def cone(self, radius1: float, radius2: float, height: float) -> Shape:
        return Shape(self.session, self.session.cone(radius1, radius2, height))

    def import_step(self, path: str) -> Shape:
        return Shape(self.session, self.session.import_step(path))

    def import_brep(self, path: str) -> Shape:
        return Shape(self.session, self.session.import_brep(path))

    def import_stl(self, path: str) -> Shape:
        return Shape(self.session, self.session.import_stl(path))

    @_record
    def polyline(
        self,
        points: Sequence[Sequence[float]],
        *,
        closed: bool = False,
    ) -> Shape:
        return Shape(self.session, self.session.polyline(points, closed=closed))

    @_record
    def circle_profile(
        self,
        radius: float,
        center: tuple[float, float, float] = (0, 0, 0),
        normal: tuple[float, float, float] = (0, 0, 1),
    ) -> Shape:
        return Shape(self.session, self.session.circle_profile(radius, center, normal))

    @_record
    def arc(
        self,
        start: Sequence[float],
        middle: Sequence[float],
        end: Sequence[float],
    ) -> Shape:
        return Shape(self.session, self.session.arc((start, middle, end)))

    @_record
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

    @_record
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

    @_record
    def closed_wire(self, curves: Sequence[Shape]) -> Shape:
        """Join connected curves into one exact loop, without sampling them."""
        curves = tuple(curves)
        self._same_model(*curves)
        return Shape(self.session, self.session.closed_wire([curve._handle for curve in curves]))

    @_record
    def face(self, wire: Shape) -> Shape:
        self._same_model(wire)
        return Shape(self.session, self.session.face(wire._handle))

    @_record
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

    @_record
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

    @_record
    def bspline(self, control_points, *, degree, knots, multiplicities, weights=None, periodic=False) -> Shape:
        return Shape(self.session, self.session.bspline(
            control_points, degree=degree, knots=knots,
            multiplicities=multiplicities, weights=weights, periodic=periodic))

    @_record
    def extrude(self, profile: Shape, x: float = 0, y: float = 0, z: float = 0) -> Shape:
        self._same_model(profile)
        return Shape(self.session, self.session.extrude(profile._handle, x, y, z))

    @_record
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

    @_record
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

    @_record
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

    @_record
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

    @_record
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

    @_record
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

    @_record
    def twisted_sweep(self, profile: Shape, distance: float, twist_degrees: float, *, origin=(0, 0, 0), axis=(0, 0, 1), guide_radius=1.0) -> Shape:
        self._same_model(profile)
        return Shape(self.session, self.session.twisted_sweep(
            profile._handle, distance, twist_degrees,
            origin=origin, axis=axis, guide_radius=guide_radius))

    @_record
    def ruled_surface(self, edge_a: Shape, edge_b: Shape) -> Shape:
        self._same_model(edge_a, edge_b)
        return Shape(self.session, self.session.ruled_surface(edge_a._handle, edge_b._handle))

    @_record
    def filling_surface(self, edges, *, tolerance: float = 1e-6) -> Shape:
        self._same_model(*edges)
        return Shape(self.session, self.session.filling_surface([edge._handle for edge in edges], tolerance=tolerance))

    @_record
    def gordon_surface(self, profiles, guides, *, tolerance: float = 1e-6) -> Shape:
        self._same_model(*profiles, *guides)
        return Shape(self.session, self.session.gordon_surface(
            [value._handle for value in profiles], [value._handle for value in guides], tolerance=tolerance))

    @_record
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

    @_record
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
        (tangent plane), or ``"G2"`` (curvature) continuity; pass a pair to
        choose per side. Cross sections are quintic Hermite curves built from
        the exact support position, tangent plane, and normal curvature, so
        G2 is matched analytically rather than by fitting. ``tension`` fixes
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
        orders = {"G0": 0, "G1": 1, "G2": 2}
        try:
            order_a, order_b = (orders[str(level).upper()] for level in levels)
        except KeyError:
            raise ValueError("continuity must be 'G0', 'G1', or 'G2'") from None
        return Shape(self.session, self.session.blend_surface(
            face_a._handle, edge_a._handle, face_b._handle, edge_b._handle,
            continuity_a=order_a, continuity_b=order_b,
            tension_a=0.0 if tensions[0] is None else float(tensions[0]),
            tension_b=0.0 if tensions[1] is None else float(tensions[1]),
            tolerance=tolerance, sections=sections, reverse_b=reverse_b,
        ))

    @_record
    def sew(self, faces, *, tolerance: float = 1e-6) -> Shape:
        self._same_model(*faces)
        return Shape(self.session, self.session.sew([value._handle for value in faces], tolerance=tolerance))

    @_record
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

    @_record
    def cut(self, body: Shape, tool: Shape) -> Shape:
        self._same_model(body, tool)
        return Shape(self.session, self.session.cut(body._handle, tool._handle))

    def interference_pairs(self, shapes: Sequence[Shape]) -> list[tuple[int, int]]:
        """Return zero-based pairs with common solid material, allowing boundary contact."""
        shapes = tuple(shapes)
        self._same_model(*shapes)
        if any(not part.topology["solids"] for part in shapes):
            raise ValueError("interference_pairs requires solid parts")
        bounds = [part.bbox for part in shapes]
        pairs = []
        for i, a in enumerate(bounds):
            for j in range(i + 1, len(bounds)):
                b = bounds[j]
                if any(min(a[k + 3], b[k + 3]) <= max(a[k], b[k]) for k in range(3)):
                    continue
                if self.intersect(shapes[i], shapes[j]).topology["solids"]:
                    pairs.append((i, j))
        return pairs

    def group(self, components: Mapping[str, Shape], *, materials: Mapping[str, str] | None = None,
              finishes: Mapping[str, str] | None = None) -> Shape:
        """Group occurrences without fusion. Record only explicitly declared materials and finishes."""
        def valid_text(value: str) -> bool:
            # Match Studio's JavaScript length and trim (BOM is whitespace, NEL isn't).
            return (isinstance(value, str) and len(value.encode("utf-16-le", "surrogatepass")) <= 512
                    and all(ord(c) >= 32 for c in value)
                    and any(c == "\x85" or (c != "\ufeff" and not c.isspace()) for c in value))

        requirement = "nonblank string of at most 256 UTF-16 code units without U+0000–001F"
        items = tuple(components.items())
        if not items or any(not valid_text(name) for name, _ in items):
            raise ValueError(f"group requires at least one component and a {requirement} for each name")
        params: dict[str, Any] = {"component_names": [name for name, _ in items]}
        for key, declarations in (("component_materials", materials), ("component_finishes", finishes)):
            if declarations is None:
                continue
            if not isinstance(declarations, Mapping):
                raise TypeError(f"{key} must map component names to designations")
            for name, value in declarations.items():
                if name not in components:
                    raise ValueError(f"{key}: unknown component {name!r}")
                if name in ("__proto__", "constructor", "prototype"):
                    raise ValueError(f"{key}: reserved key {name!r}")
                if not valid_text(value):
                    raise ValueError(f"{key}: expected a {requirement} for {name!r}")
            if declarations:
                params[key] = dict(declarations)
        result = self.compound([part for _, part in items])
        object.__setattr__(result, "_components", items)
        # Keep occurrence names paired with DAG inputs, even when two inputs share a node.
        operation = result._design
        object.__setattr__(result, "_design", replace(operation, params={**operation.params, **params}))
        return result

    @_record
    def compound(self, shapes: Sequence[Shape]) -> Shape:
        """Group placed shapes for export. Preserves individual bodies and does no Boolean fusion."""
        self._same_model(*shapes)
        return Shape(self.session, self.session.compound([shape._handle for shape in shapes]))

    @_record
    def union(self, left: Shape, right: Shape) -> Shape:
        self._same_model(left, right)
        return Shape(self.session, self.session.union(left._handle, right._handle))

    @_record
    def intersect(self, left: Shape, right: Shape) -> Shape:
        self._same_model(left, right)
        return Shape(self.session, self.session.intersect(left._handle, right._handle))

    def distance(self, left: Shape, right: Shape) -> float:
        self._same_model(left, right)
        return self.session.distance(left._handle, right._handle)

    def measure_along(self, first: Shape, second: Shape, direction: Sequence[float], *,
                      frame: CoordinateFrame = WORLD_FRAME) -> dict[str, Any]:
        """Measure directed envelope separation and spans in model units.

        The direction is local to frame. Native bounds after alignment are subject
        to kernel tolerances. A negative gap need not mean physical interference.
        """
        self._same_model(first, second)
        vector = frame.vector(direction)
        length = hypot(*vector)
        if not length or not isfinite(length):
            raise ValueError("direction must be finite and non-zero")
        x, y, z = unit = tuple(v / length for v in vector)
        offset = _dot(frame.origin, unit)
        radial = hypot(x, y)

        def interval(shape: Shape) -> dict[str, float]:
            handle = shape._handle
            if radial:
                axis = (y / radial, -x / radial, 0)
                handle = self.session.rotate(handle, (0, 0, 0), axis, degrees(atan2(radial, z)))
            # Native compounds use geometry-based optimal bounds, including for curved solids.
            bounds = self.session.bbox(self.session.compound([handle]))
            low, high = bounds[2], bounds[5]
            if not radial and z < 0:
                low, high = -high, -low
            return {"min": low - offset, "max": high - offset, "span": high - low}

        a, b = interval(first), interval(second)
        return {"first": a, "second": b, "signed_gap": b["min"] - a["max"]}

    @_record
    def translate(self, shape: Shape, x: float, y: float, z: float) -> Shape:
        self._same_model(shape)
        if shape._components:
            return self.group({name: self.translate(part, x, y, z) for name, part in shape._components})
        return Shape(self.session, self.session.translate(shape._handle, x, y, z))

    @_record
    def rotate(
        self,
        shape: Shape,
        degrees: float,
        axis: tuple[float, float, float] = (0, 0, 1),
        origin: tuple[float, float, float] = (0, 0, 0),
    ) -> Shape:
        self._same_model(shape)
        if shape._components:
            return self.group({name: self.rotate(part, degrees, axis, origin) for name, part in shape._components})
        return Shape(self.session, self.session.rotate(shape._handle, origin, axis, degrees))

    @_record
    def mirror(
        self,
        shape: Shape,
        normal: tuple[float, float, float],
        origin: tuple[float, float, float] = (0, 0, 0),
    ) -> Shape:
        self._same_model(shape)
        if shape._components:
            return self.group({name: self.mirror(part, normal, origin) for name, part in shape._components})
        return Shape(self.session, self.session.mirror(shape._handle, origin, normal))

    @_record
    def scale(
        self,
        shape: Shape,
        factor: float,
        center: tuple[float, float, float] = (0, 0, 0),
    ) -> Shape:
        self._same_model(shape)
        if shape._components:
            return self.group({name: self.scale(part, factor, center) for name, part in shape._components})
        return Shape(self.session, self.session.scale(shape._handle, factor, center))

    def workplane(
        self,
        origin: Sequence[float] = (0, 0, 0),
        normal: Sequence[float] = (0, 0, 1),
        x_dir: Sequence[float] = (1, 0, 0),
        *, label: str | None = None,
    ) -> Workplane:
        return Workplane(origin, normal, x_dir, model=self, label=label)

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
                "surface_analysis",
            ],
            "native_operations": sorted(
                operation for operation in (
                "box", "cylinder", "sphere", "cone", "polyline", "circle_profile",
                    "arc", "interpolate", "helix", "closed_wire", "face", "bspline", "extrude", "revolve",
                    "loft", "sweep", "fillet", "chamfer", "shell", "cut", "union",
                    "twisted_sweep", "ruled_surface", "filling_surface", "gordon_surface",
                    "sew", "shell_to_solid", "intersect", "translate", "rotate", "mirror", "scale",
                    "import_step", "import_brep", "import_stl", "subshapes", "free_boundaries",
                    "face_properties", "continuity", "continuity_with",
                    "curvature_samples", "curvature_mesh", "surface_quality",
                    "blend_surface", "smooth_fillet", "edges", "compound", "group", "measure_along",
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
