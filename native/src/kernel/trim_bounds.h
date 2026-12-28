#pragma once

#ifdef CADFLOW_WITH_OCCT
#include <BRepAdaptor_Curve2d.hxx>
#include <BRepAdaptor_Surface.hxx>
#include <BRepBndLib.hxx>
#include <Bnd_Box.hxx>
#include <Geom2d_BSplineCurve.hxx>
#include <Geom_BSplineSurface.hxx>
#include <Geom_BezierSurface.hxx>
#include <TopExp_Explorer.hxx>
#include <TopoDS.hxx>
#include <algorithm>
#include <cmath>
#include <vector>

namespace cadflow::kernel::trim_bounds {
// A STEP round trip can turn a trimmed Bezier graph into a single-span
// B-spline. AddOptimal may then report an extremum OUTSIDE the trim. Bound
// each scalar Bernstein polynomial over a superset of the actual UV region.
struct Line { double a, b, c; };
using Net = std::vector<double>;

inline void refine(const Net& poles, int nu, int nv, const std::vector<Line>& cuts,
                   double u, double v, double width, int depth, int& budget,
                   double& low, double& high) {
    for (const auto& cut : cuts) {
        const double upper = cut.a*u + cut.b*v + cut.c
            + width*(std::max(0.,cut.a)+std::max(0.,cut.b));
        if (upper < -1.e-10) return;
    }
    const auto limits = std::minmax_element(poles.begin(), poles.end());
    const double l = *limits.first, h = *limits.second;
    if (l >= low && h <= high) return;
    if (depth >= 16 || budget <= 0 || (l >= low-1.e-7 && h <= high+1.e-7)) {
        low = std::min(low,l); high = std::max(high,h); return;
    }
    // Interior extrema require both partials to vanish. Bernstein forward
    // differences enclose the partials on this whole parameter cell. Trim
    // boundary extrema were accounted for separately, before subdivision.
    bool inc_u=true, dec_u=true, inc_v=true, dec_v=true;
    for (int i=0;i<nu;++i) for (int j=0;j<nv;++j) {
        const int k=i*nv+j;
        if (i) { inc_u &= poles[k]>poles[k-nv]; dec_u &= poles[k]<poles[k-nv]; }
        if (j) { inc_v &= poles[k]>poles[k-1]; dec_v &= poles[k]<poles[k-1]; }
    }
    if (inc_u || dec_u || inc_v || dec_v) return;
    --budget;
    // Tensor-product de Casteljau split. A budget limit returns the entire
    // remaining control hull, never an estimate from a finite sample.
    auto split = [&](const Net& src, bool along_u) {
        Net left(src.size()), right(src.size());
        const int n = along_u ? nu : nv;
        for (int i=0; i<(along_u ? nv : nu); ++i) {
            auto idx = [&](int j) {return along_u ? j*nv+i : i*nv+j;};
            double row[26];
            for (int j=0;j<n;++j) row[j] = src[idx(j)];
            for (int k=0;k<n;++k) {
                left[idx(k)]=row[0]; right[idx(n-1-k)]=row[n-1-k];
                for (int j=0;j<n-1-k;++j) row[j]=(row[j]+row[j+1])*0.5;
            }
        }
        return std::make_pair(std::move(left),std::move(right));
    };
    const auto halves=split(poles,true);
    for (int i=0;i<2;++i) {
        const auto blocks=split(i ? halves.second : halves.first,false);
        for (int j=0;j<2;++j) {
            refine(j ? blocks.second : blocks.first,nu,nv,cuts,u+i*width/2,v+j*width/2,
                   width/2,depth+1,budget,low,high);
        }
    }
}

inline bool single_span_box(const TopoDS_Face& face, Bnd_Box& output) {
    BRepAdaptor_Surface s(face,false);
    if (s.GetType()!=GeomAbs_BSplineSurface || s.NbUKnots()!=2 || s.NbVKnots()!=2
        || s.IsUPeriodic() || s.IsVPeriodic() || s.IsURational() || s.IsVRational()
        || std::max(s.UDegree(),s.VDegree())<8) return false;
    const auto carrier=s.BSpline();
    const int nu=carrier->NbUPoles(), nv=carrier->NbVPoles();
    if (nu>26 || nv>26 || nu!=s.UDegree()+1 || nv!=s.VDegree()+1) return false;
    double u0,u1,v0,v1;
    carrier->Bounds(u0,u1,v0,v1);
    if (!(u1>u0 && v1>v0)) return false;
    auto normalize=[&](const gp_Pnt2d& p){return gp_Pnt2d((p.X()-u0)/(u1-u0),(p.Y()-v0)/(v1-v0));};
    std::vector<gp_Pnt2d> hull;
    std::vector<Line> cuts;
    Bnd_Box boundary;
    for (TopExp_Explorer it(face,TopAbs_EDGE);it.More();it.Next()) {
        const auto& edge=TopoDS::Edge(it.Current());
        BRepBndLib::AddOptimal(edge,boundary,false,false);
        BRepAdaptor_Curve2d curve(edge,face);
        const auto a=normalize(curve.Value(curve.FirstParameter()));
        const auto b=normalize(curve.Value(curve.LastParameter()));
        hull.push_back(a); hull.push_back(b);
        if (curve.GetType()==GeomAbs_BSplineCurve) {
            const auto spline=curve.BSpline();
            for (int k=1;k<=spline->NbPoles();++k) hull.push_back(normalize(spline->Pole(k)));
        } else if (curve.GetType()!=GeomAbs_Line) return false;
        if (cuts.size()>=64 || hull.size()>4096) return false;
        cuts.push_back({a.Y()-b.Y(),b.X()-a.X(),0});
    }
    if (boundary.IsVoid() || cuts.empty()) return false;
    // Slabs perpendicular to trim edge chords enclose every p-curve pole.
    // Occluded regions and holes can only make these bounds looser.
    const auto n=cuts.size();
    for (std::size_t i=0;i<n;++i) {
        auto& cut=cuts[i];
        double a=1e100,b=-1e100;
        for (const auto& pt:hull) {
            const double t=cut.a*pt.X()+cut.b*pt.Y();
            a=std::min(a,t);b=std::max(b,t);
        }
        cut.c=-a;
        cuts.push_back({-cut.a,-cut.b,b});
    }
    double low[3],high[3];
    boundary.Get(low[0],low[1],low[2],high[0],high[1],high[2]);
    for (int axis=0;axis<3;++axis) {
        Net z;
        bool up=true, down=true, right=true, left=true;
        for (int i=0;i<nu;++i) for (int j=0;j<nv;++j) {
            const double value=carrier->Pole(i+1,j+1).Coord(axis+1);
            if (i) {up &= value>=z[(i-1)*nv+j];down &= value<=z[(i-1)*nv+j];}
            if (j) {right &= value>=z.back();left &= value<=z.back();}
            z.push_back(value);
        }
        // A coordinate monotonic in one parameter attains extrema on a trim.
        if (up || down || right || left) continue;
        int budget=12000;
        refine(z,nu,nv,cuts,0,0,1,0,budget,low[axis],high[axis]);
    }
    output.Update(low[0],low[1],low[2],high[0],high[1],high[2]);
    return true;
}
} // namespace cadflow::kernel::trim_bounds
#endif
