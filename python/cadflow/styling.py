"""Small polynomial styling networks: hard jet constraints and smooth plane caps."""
from __future__ import annotations
from dataclasses import dataclass
from math import comb, factorial, isfinite
import numpy as np
from .fairing import _basis


@dataclass(frozen=True)
class Seam:
    a: int
    side_a: str
    b: int
    side_b: str
    order: int = 2
    reverse: bool = False
    scale: float = 1.0


@dataclass(frozen=True)
class NetworkResult:
    nets: tuple[np.ndarray, ...]
    bound: float
    residual: float
    energy_before: float
    energy_after: float

    def build(self, model, tolerance=1e-5):
        faces = [model.bezier_surface(net.tolist()) for net in self.nets]
        if any(not f.validate().ok or not f.area > 0 for f in faces):
            raise ValueError('network contains invalid faces')
        shell = model.sew(faces, tolerance=tolerance)
        if not shell.validate().ok or shell.topology['faces'] != len(faces):
            raise ValueError('sewing failed')
        return shell


def _rows(grid, side):
    if side not in ('u0','u1','v0','v1'):
        raise ValueError('expected u0, u1, v0 or v1')
    rows = grid if side[0] == 'u' else grid.T
    return rows if side[1] == '0' else rows[::-1]


def _energy(shape, pole_fairness):
    def gram(n):
        x, w = np.polynomial.legendre.leggauss(n)
        for d in range(4):
            b = _basis(n-1,d,(x+1)/2)
            yield (b.T*(w/2)) @ b
    a, b = (list(gram(n)) for n in shape)
    integrated = sum(comb(3,d)*np.kron(a[d],b[3-d]) for d in range(4))
    if pole_fairness == 0:
        return integrated
    # High-frequency pole motion can be nearly invisible to the integral.
    # Penalize second differences in both directions, leaving affine nets
    # unchanged. Scale per patch to preserve the meaning of strength.
    nu, nv = shape
    du = np.diff(np.eye(nu), n=2, axis=0)
    dv = np.diff(np.eye(nv), n=2, axis=0)
    discrete = np.kron(du.T @ du, np.eye(nv)) + np.kron(np.eye(nu), dv.T @ dv)
    return integrated + pole_fairness * (integrated.diagonal().max() / discrete.diagonal().max()) * discrete


def solve_network(nets, seams, *, pins=None, lock_outer=0, strength=1.0, max_deviation=None,
                  pole_fairness=1.0):
    """Simultaneously solve all shared Bézier jets and absolute control-point targets.

    lock_outer=0 fixes unpaired boundaries; -1 frees them. scale is the ratio
    of the inward derivative magnitudes on sides b and a. Equal along-edge
    degrees are required. Reject incompatible constraints, never relax them.
    pole_fairness controls discrete bending regularization (0 restores v2).
    """
    if isinstance(pole_fairness, (bool, np.bool_)) or not isinstance(pole_fairness, (int, float, np.integer, np.floating)) or not 0 <= pole_fairness <= 1e6:
        raise ValueError('pole_fairness must be finite and in [0, 1e6]')
    nets = tuple(np.asarray(a, dtype=float) for a in nets)
    seams = tuple(seams)
    if not nets or any(a.ndim!=3 or a.shape[2]!=3 or min(a.shape[:2])<4 or max(a.shape[:2])>26
                       or not np.isfinite(a).all() for a in nets):
        raise ValueError('expected finite 4–26 by 4–26 polynomial nets')
    if type(lock_outer) is not int or not -1<=lock_outer<=3 or not isfinite(strength) or strength<0:
        raise ValueError('invalid boundary lock or strength')
    if max_deviation is not None and (not isfinite(max_deviation) or max_deviation<0):
        raise ValueError('invalid deviation limit')
    points=np.vstack([a.reshape(-1,3) for a in nets]); size=len(points)
    if size>1200:
        raise ValueError('dense solve is limited to 1200 poles')
    indices=[]; start=0; penalty=np.zeros((size,size))
    for net in nets:
        stop=start+net.size//3
        indices.append(np.arange(start,stop).reshape(net.shape[:2]))
        penalty[start:stop,start:stop]=_energy(net.shape[:2], pole_fairness)
        start=stop
    penalty/=np.max(np.diag(penalty))
    center=points.mean(axis=0); x=points-center
    paired=set(); rows=[]; targets=[]
    for seam in seams:
        if (type(seam.order) is not int or not 0<=seam.order<=3 or not isfinite(seam.scale)
                or seam.scale<=0 or seam.a==seam.b):
            raise ValueError('invalid seam')
        sides=[]
        for part,side in ((seam.a,seam.side_a),(seam.b,seam.side_b)):
            if type(part) is not int or not 0<=part<len(nets) or (part,side) in paired:
                raise ValueError('unknown or already paired edge')
            paired.add((part,side)); sides.append(_rows(indices[part],side))
        a,b=sides
        if a.shape[1]!=b.shape[1]:
            raise ValueError('edge degrees differ')
        if seam.reverse:
            b=b[:,::-1]
        for d in range(seam.order+1):
            # Equality of the Bernstein coefficients of the entire derivative
            # curve, including the vertices. The inward parameters oppose.
            eq=np.zeros((a.shape[1],size))
            for grid,factor in ((a,-(-seam.scale)**d),(b,1)):
                n=len(grid)-1
                for j in range(d+1):
                    eq[np.arange(grid.shape[1]),grid[j]]=factor*factorial(n)/factorial(n-d)*(-1)**(d-j)*comb(d,j)
            eq/=np.linalg.norm(eq,axis=1)[:,None]
            rows.extend(eq); targets.extend(np.zeros((len(eq),3)))
    fixed={}
    for i,grid in enumerate(indices):
        for side in ('u0','u1','v0','v1'):
            if (i,side) not in paired:
                for idx in _rows(grid,side)[:lock_outer+1].flat:
                    fixed[idx]=x[idx]
    for (part,i,j),target in (pins or {}).items():
        if not (0<=part<len(nets) and 0<=i<nets[part].shape[0] and 0<=j<nets[part].shape[1]):
            raise ValueError('pin outside net')
        idx=indices[part][i,j]; value=np.asarray(target,dtype=float)
        if value.shape!=(3,) or not np.isfinite(value).all():
            raise ValueError('invalid target')
        if idx in fixed and not np.array_equal(value,points[idx]):
            raise ValueError('pin conflicts with outer boundary lock')
        fixed[idx]=value-center
    for idx,value in fixed.items():
        row=np.zeros(size); row[idx]=1; rows.append(row); targets.append(value)
    system=np.eye(size)+strength*penalty
    y=np.linalg.solve(system,x)
    residual=0.
    if rows:
        # Whiten the quadratic metric; least squares tolerates redundant
        # constraints at multi-patch vertices without squaring conditioning.
        a=np.array(rows); b=np.array(targets)
        L=np.linalg.cholesky(system)
        H=np.linalg.solve(L,a.T).T
        correction=np.linalg.lstsq(H,b-a@y,rcond=None)[0]
        y+=np.linalg.solve(L.T,correction)
        residual=float(np.abs(a@y-b).max())
        if residual>1e-9*max(1.,float(np.abs(x).max())):
            raise ValueError('incompatible seam or pin constraints')
    if not np.isfinite(y).all():
        raise ValueError('non-finite solution')
    changed=y+center
    bound=float(np.linalg.norm(changed-points,axis=1).max())
    if max_deviation is not None and bound>max_deviation:
        raise ValueError('deviation budget exceeded')
    energy=lambda v: max(0.,float(np.sum(v*(penalty@v))))
    return NetworkResult(tuple(changed[g] for g in indices),bound,residual,energy(x),energy(y))


def network_quality(shell):
    """Keep geometric defects separate from advisory styling diagnostics."""
    q = shell.surface_quality(samples=21, check_self_intersection=True)
    intersection = q['self_intersection']
    singular = sum(f['curvature']['singular_samples'] for f in q['faces'])
    warnings = [i for i in q['issues'] if i['severity'] == 'warning']
    errors = [i for i in q['issues'] if i['severity'] == 'error']
    ok = (len(q['faces']) == shell.topology['faces'] and not errors and not singular
          and intersection['checked'] and not intersection['interfering_pairs'])
    return dict(ok=ok, warnings=warnings, errors=errors, singular_samples=singular,
                self_intersection=intersection)


def fair_network(nets, seams, *, pins=None, lock_outer=0, strength=1.0, max_deviation=None):
    """Select a feasible solve by native diagnostics. Return (network, pole_fairness).

    Prefer fewer curvature oscillations, then fewer remaining warnings. Never
    relax pins, seam constraints, displacement budget or the user's strength.
    """
    from .frontend import Model
    nets, seams = tuple(nets), tuple(seams)
    best = None
    if max_deviation is not None and (not isfinite(max_deviation) or max_deviation < 0):
        raise ValueError('invalid deviation limit')
    for weight in (1., 4., .25, .1, 0.):
        result = solve_network(nets, seams, pins=pins, lock_outer=lock_outer,
                               strength=strength, pole_fairness=weight)
        if max_deviation is not None and result.bound > max_deviation:
            continue
        with Model() as model:
            try:
                shell = result.build(model)
            except ValueError:
                continue
            quality = network_quality(shell)
        if not quality['ok']:
            continue
        warnings = quality['warnings']
        score = (sum(w['code'] == 'surface.curvature_oscillation' for w in warnings),
                 len(warnings))
        if best is None or score < best[0]:
            best = (score, result, weight)
        if not warnings or strength == 0:
            break
    if best is None:
        raise ValueError('no valid network within deviation budget')
    return best[1], best[2]


def polygon_cap(model, polygon, height, *, order=2):
    """Trim an exact polynomial dome tangent to the XY plane on all sides.

    Strictly convex XY polygon, height at vertex centroid. The product of
    signed distances raised to order+1 gives vanishing jets on every side.
    """
    pts=np.asarray(polygon,dtype=float)
    if (pts.ndim!=2 or pts.shape[1]!=2 or len(pts)<3 or not np.isfinite(pts).all()
            or type(order) is not int or not 0<=order<=3 or not isfinite(height)):
        raise ValueError('invalid cap input')
    power=order+1; degree=power*len(pts)
    if degree>25:
        raise ValueError('OCCT Bézier degree limit: sides times (order+1) must not exceed 25')
    low=pts.min(axis=0); high=pts.max(axis=0); mid=pts.mean(axis=0)
    margin=(high-low)*.01; low-=margin; high+=margin
    coeff=np.ones((1,1))
    for a,b in zip(pts,np.roll(pts,-1,axis=0)):
        axis=np.array([a[1]-b[1],b[0]-a[0]])
        scale=(mid-a)@axis
        if abs(scale)<1e-14 or np.count_nonzero(((pts-a)@axis)/scale>1e-10)!=len(pts)-2:
            raise ValueError('need a strictly convex ordered polygon')
        line=np.array([[((np.array([u,v])-a)@axis)/scale for v in (low[1],high[1])] for u in (low[0],high[0])])
        for _ in range(power):
            # Product in Bernstein form, avoiding ill-conditioned power conversion.
            n=len(coeff); t=np.arange(n+1)/n; temp=np.zeros((n+1,n+1))
            for i in range(2):
                for j in range(2):
                    uv=np.outer(t if i else 1-t,t if j else 1-t)
                    sl=np.s_[i:i+n,j:j+n];temp[sl]+=uv[sl]*coeff*line[i,j]
            coeff=temp
    u,v=np.meshgrid(*(np.linspace(l,h,degree+1) for l,h in zip(low,high)),indexing='ij')
    poles=np.stack((u,v,height*coeff),axis=2)
    surface=model.bezier_surface(poles.tolist())
    z=poles[:,:,2]; pad=max(1.,abs(height))
    wire=model.polyline([(x,y,float(z.min()-pad)) for x,y in pts],closed=True)
    tool=model.extrude(model.face(wire),0,0,float(np.ptp(z)+2*pad))
    trimmed=model.intersect(surface,tool)
    faces=model.faces(trimmed)
    if len(faces)!=1 or not trimmed.validate().ok or trimmed.topology['edges']!=len(pts):
        raise ValueError('cap trimming failed topology checks')
    return faces[0]
