#include "kernel/surfaces.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>

#ifdef CADFLOW_WITH_OCCT
#include <Approx_ParametrizationType.hxx>
#include <BRepBuilderAPI_MakeFace.hxx>
#include <BSplSLib.hxx>
#include <GeomAPI_PointsToBSplineSurface.hxx>
#include <GeomAbs_Shape.hxx>
#include <Geom_BezierSurface.hxx>
#include <Geom_BSplineSurface.hxx>
#include <Precision.hxx>
#include <TColStd_Array1OfInteger.hxx>
#include <TColStd_Array1OfReal.hxx>
#include <TColStd_Array2OfReal.hxx>
#include <TColgp_Array2OfPnt.hxx>
#include <TopoDS_Face.hxx>
#include <gp_Pnt.hxx>
#include <gp_Vec.hxx>
#endif

namespace cadflow::kernel {
namespace {

using core::Shape;
using core::ShapeId;

void validate_grid(const double* xyz, std::size_t rows, std::size_t columns) {
    if (!xyz) {
        throw std::invalid_argument("surface point grid is null");
    }
    if (rows < 2 || columns < 2) {
        throw std::invalid_argument("surface point grid must be at least 2 by 2");
    }
    if (rows > std::numeric_limits<int>::max() / columns) {
        throw std::invalid_argument("surface point grid is too large");
    }
    for (std::size_t i = 0; i < rows * columns * 3; ++i) {
        if (!std::isfinite(xyz[i])) {
            throw std::invalid_argument("surface point grid coordinates must be finite");
        }
    }
}

#ifdef CADFLOW_WITH_OCCT
TColgp_Array2OfPnt point_grid(
    const double* xyz, std::size_t rows, std::size_t columns) {
    TColgp_Array2OfPnt output(1, rows, 1, columns);
    for (std::size_t row = 0; row < rows; ++row) {
        for (std::size_t column = 0; column < columns; ++column) {
            const std::size_t offset = (row * columns + column) * 3;
            output.SetValue(
                static_cast<int>(row + 1),
                static_cast<int>(column + 1),
                gp_Pnt(xyz[offset], xyz[offset + 1], xyz[offset + 2]));
        }
    }
    return output;
}

// Use uniform sites for regularly sampled grids. For uneven spacing use the
// chord length of each entire row/column, not that of an arbitrary boundary.
TColStd_Array1OfReal fit_sites(const TColgp_Array2OfPnt& grid, bool along_u, bool& uniform) {
    const int count = along_u ? grid.NbRows() : grid.NbColumns();
    const int width = along_u ? grid.NbColumns() : grid.NbRows();
    TColStd_Array1OfReal sites(1, count);
    sites(1) = 0.0;
    double shortest = std::numeric_limits<double>::max(), longest = 0.0;
    for (int i = 2; i <= count; ++i) {
        double squared = 0.0;
        for (int j = 1; j <= width; ++j) {
            squared += along_u ? grid(i, j).SquareDistance(grid(i - 1, j))
                               : grid(j, i).SquareDistance(grid(j, i - 1));
        }
        const double step = std::sqrt(squared);
        if (!(step > 0.0) || !std::isfinite(step)) {
            throw std::invalid_argument("degenerate or non-finite surface grid spacing");
        }
        shortest = std::min(shortest, step);
        longest = std::max(longest, step);
        sites(i) = sites(i - 1) + step;
    }
    const bool regular = longest <= 2.0 * shortest;
    uniform = uniform && regular;
    for (int i = 2; i <= count; ++i) {
        sites(i) = regular ? static_cast<double>(i - 1) / (count - 1) : sites(i) / sites(count);
        if (!(sites(i) > sites(i - 1))) {
            throw std::invalid_argument("surface grid spacing is below numerical precision");
        }
    }
    return sites;
}

// Clamped knot averaging (The NURBS Book, A9.1). Low-degree tensor
// interpolation avoids the ill-conditioned high-degree approximation solve.
struct InterpolationAxis {
    int degree;
    TColStd_Array1OfReal knots, flat;
    TColStd_Array1OfInteger mults;

    InterpolationAxis(const TColStd_Array1OfReal& sites, int degree_max)
        : degree(std::min({3, degree_max, sites.Length() - 1})),
          knots(1, sites.Length() - degree + 1),
          flat(1, sites.Length() + degree + 1),
          mults(1, knots.Length()) {
        int k = 1;
        for (int i = 1; i <= knots.Length(); ++i) {
            const bool end = i == 1 || i == knots.Length();
            if (end) {
                knots(i) = i == 1 ? 0.0 : 1.0;
            } else {
                double sum = 0.0;
                for (int j = 0; j < degree; ++j) sum += sites(i + j);
                knots(i) = sum / degree;
            }
            mults(i) = end ? degree + 1 : 1;
            for (int j = 0; j < mults(i); ++j) flat(k++) = knots(i);
        }
    }
};

Handle(Geom_BSplineSurface) interpolate_grid(
    const TColgp_Array2OfPnt& grid, const TColStd_Array1OfReal& u,
    const TColStd_Array1OfReal& v, int degree_max) {
    const InterpolationAxis a(u, degree_max), b(v, degree_max);
    TColgp_Array2OfPnt poles(grid);
    int problem = 0;
    BSplSLib::Interpolate(a.degree, b.degree, a.flat, b.flat, u, v, poles, problem);
    if (problem) throw std::runtime_error("singular surface grid interpolation system");
    return new Geom_BSplineSurface(poles, a.knots, b.knots, a.mults, b.mults, a.degree, b.degree);
}

bool stable_fit(
    const Handle(Geom_BSplineSurface)& surface, const TColgp_Array2OfPnt& grid,
    const TColStd_Array1OfReal& u, const TColStd_Array1OfReal& v, double tolerance,
    const gp_Pnt& origin, double radius) {
    double u0, u1, v0, v1;
    surface->Bounds(u0, u1, v0, v1);
    if (u0 != 0.0 || u1 != 1.0 || v0 != 0.0 || v1 != 1.0) return false;
    // A non-rational spline lies in the convex hull of its poles. Reject
    // runaway control nets before making a face or requesting tessellation.
    for (int i = 1; i <= surface->NbUPoles(); ++i) {
        for (int j = 1; j <= surface->NbVPoles(); ++j) {
            if (!(surface->Pole(i, j).Distance(origin) <= 4.0 * radius)) return false;
        }
    }
    // A point at a known parameter is an upper bound on closest distance.
    // Test the final world-space result, not just the two 1D solver residuals.
    for (int i = 1; i <= grid.NbRows(); ++i) {
        for (int j = 1; j <= grid.NbColumns(); ++j) {
            const gp_Pnt& p = grid(i, j);
            if (!(surface->Value(u(i), v(j)).Distance(p) <= tolerance)) return false;
            // Even exact interpolation can oscillate between data sites.
            // Check grid lines and cell interiors against the local chords.
            const auto follows = [&](int r, int c) {
                const gp_Pnt& q = grid(r, c);
                const double limit = 0.5 * p.Distance(q) + tolerance;
                for (double t : {0.25, 0.5, 0.75}) {
                    const gp_Pnt sample = surface->Value(u(i) + t * (u(r) - u(i)),
                                                         v(j) + t * (v(c) - v(j)));
                    const gp_Pnt chord(p.XYZ() + (q.XYZ() - p.XYZ()) * t);
                    if (!(sample.Distance(chord) <= limit)) return false;
                }
                return true;
            };
            if (i < grid.NbRows() && !follows(i + 1, j)) return false;
            if (j < grid.NbColumns() && !follows(i, j + 1)) return false;
            if (i < grid.NbRows() && j < grid.NbColumns()) {
                const auto& a = grid(i + 1, j);
                const auto& b = grid(i, j + 1);
                const auto& q = grid(i + 1, j + 1);
                const gp_Pnt center((p.XYZ() + a.XYZ() + b.XYZ() + q.XYZ()) * 0.25);
                const gp_Pnt sample = surface->Value((u(i) + u(i + 1)) * 0.5, (v(j) + v(j + 1)) * 0.5);
                if (!(sample.Distance(center) <= 0.5 * std::max(p.Distance(q), a.Distance(b)) + tolerance))
                    return false;
            }
        }
    }
    return true;
}

Handle(Geom_BSplineSurface) checked_fit(
    const TColgp_Array2OfPnt& grid, double tolerance, int degree_min, int degree_max) {
    if (degree_max > Geom_BSplineSurface::MaxDegree()) {
        throw std::invalid_argument("surface fitting degree exceeds the OCCT maximum");
    }
    bool uniform = true;
    const auto u = fit_sites(grid, true, uniform);
    const auto v = fit_sites(grid, false, uniform);
    const gp_Pnt origin = grid(1, 1);
    TColgp_Array2OfPnt local(grid);
    double radius = 0.0;
    gp_Vec baseline;
    bool has_area = false;
    for (int i = 1; i <= grid.NbRows(); ++i) {
        for (int j = 1; j <= grid.NbColumns(); ++j) {
            local(i, j).ChangeCoord() -= origin.XYZ();
            const gp_Vec delta(local(i, j).XYZ());
            if (radius == 0.0) baseline = delta;
            has_area |= baseline.CrossSquareMagnitude(delta) > 0.0;
            radius = std::max(radius, delta.Magnitude());
        }
    }
    if (!has_area || !std::isfinite(radius)) {
        throw std::invalid_argument("degenerate surface point grid");
    }
    const auto accept = [&](const Handle(Geom_BSplineSurface)& surface) {
        if (surface.IsNull() || surface->UDegree() > degree_max || surface->VDegree() > degree_max)
            return false;
        // OCCT may return linear spans for two-point directions. Exact degree
        // elevation keeps the requested range without changing the geometry.
        surface->IncreaseDegree(std::max(degree_min, surface->UDegree()),
                                std::max(degree_min, surface->VDegree()));
        surface->Translate(gp_Vec(origin.XYZ()));
        return stable_fit(surface, grid, u, v, tolerance, origin, radius);
    };
    try {
        GeomAPI_PointsToBSplineSurface builder(
            local, uniform ? Approx_IsoParametric : Approx_ChordLength,
            degree_min, degree_max, GeomAbs_C2, tolerance);
        if (builder.IsDone() && accept(builder.Surface())) return builder.Surface();
    } catch (const Standard_Failure&) {
        // Retry independently of OCCT's adaptive approximation.
    }
    auto fallback = interpolate_grid(local, u, v, degree_max);
    if (accept(fallback)) return fallback;
    throw std::runtime_error("unstable surface fit: point tolerance or local shape check failed");
}

ShapeId store_surface(
    core::Session& session,
    const double* xyz,
    std::size_t rows,
    std::size_t columns,
    const Handle(Geom_Surface)& surface) {
    BRepBuilderAPI_MakeFace builder(surface, Precision::Confusion());
    if (!builder.IsDone()) {
        throw std::runtime_error("OCCT could not create a face from the surface");
    }
    Shape output {
        Shape::Kind::Surface,
        static_cast<double>(rows),
        static_cast<double>(columns),
    };
    output.points.assign(xyz, xyz + rows * columns * 3);
    output.native = builder.Face();
    return core::store(session, std::move(output));
}
#endif

}  // namespace

core::ShapeId make_bezier_surface(
    core::Session& session,
    const double* xyz,
    std::size_t rows,
    std::size_t columns,
    const double* weights) {
    validate_grid(xyz, rows, columns);
    if (weights) {
        for (std::size_t index = 0; index < rows * columns; ++index) {
            if (!(weights[index] > 0.0)) {
                throw std::invalid_argument("Bezier surface weights must be positive");
            }
        }
    }
#ifdef CADFLOW_WITH_OCCT
    const TColgp_Array2OfPnt points = point_grid(xyz, rows, columns);
    Handle(Geom_Surface) surface;
    if (weights) {
        TColStd_Array2OfReal weight_grid(1, rows, 1, columns);
        for (std::size_t row = 0; row < rows; ++row) {
            for (std::size_t column = 0; column < columns; ++column) {
                weight_grid.SetValue(
                    static_cast<int>(row + 1),
                    static_cast<int>(column + 1),
                    weights[row * columns + column]);
            }
        }
        surface = new Geom_BezierSurface(points, weight_grid);
    } else {
        surface = new Geom_BezierSurface(points);
    }
    return store_surface(session, xyz, rows, columns, surface);
#else
    Shape output {
        Shape::Kind::Surface,
        static_cast<double>(rows),
        static_cast<double>(columns),
    };
    output.points.assign(xyz, xyz + rows * columns * 3);
    return core::store(session, std::move(output));
#endif
}

core::ShapeId fit_point_grid_surface(
    core::Session& session,
    const double* xyz,
    std::size_t rows,
    std::size_t columns,
    double tolerance,
    int degree_min,
    int degree_max) {
    validate_grid(xyz, rows, columns);
    if (!(tolerance > 0.0) || !std::isfinite(tolerance)) {
        throw std::invalid_argument("surface fitting tolerance must be positive and finite");
    }
    if (degree_min < 1 || degree_max < degree_min) {
        throw std::invalid_argument("surface fitting degree range is invalid");
    }
#ifdef CADFLOW_WITH_OCCT
    const TColgp_Array2OfPnt points = point_grid(xyz, rows, columns);
    return store_surface(session, xyz, rows, columns,
                         checked_fit(points, tolerance, degree_min, degree_max));
#else
    Shape output {
        Shape::Kind::Surface,
        static_cast<double>(rows),
        static_cast<double>(columns),
    };
    output.points.assign(xyz, xyz + rows * columns * 3);
    return core::store(session, std::move(output));
#endif
}

}  // namespace cadflow::kernel
