"""Reference-free styling qualification; inputs are dimensions and design targets only."""
from pathlib import Path
from collections import Counter
from math import factorial
import json,sys
import numpy as np
import cadflow as cad
from cadflow.styling import Seam, solve_network, fair_network

LIMITS={'max_gap':1e-5,'max_angle_degrees':1e-3,'max_curvature_gap':1e-5,'max_curvature_rate_gap':1e-6}


def audit(shell, n):
    report=shell.continuity(samples=129, position_tolerance=LIMITS['max_gap'])
    q=shell.surface_quality(samples=21,check_self_intersection=True)
    edges=report['edges'];summary=report['summary']
    observed={k:max(e[k] for e in edges) for k in LIMITS}
    errors=[e['code'] for e in q['issues'] if e['severity']=='error']
    warnings=Counter(e['code'] for e in q['issues'] if e['severity']=='warning')
    singular=sum(f['curvature']['singular_samples'] for f in q['faces'])
    checked=q['self_intersection']['checked'];hits=q['self_intersection']['interfering_pairs']
    ok=(shell.validate().ok and shell.topology['faces']==n*n and len(edges)==2*n*(n-1)
        and summary['free']==4*n and not summary['non_manifold'] and not errors and not singular
        and checked and not hits and all(e['curvature_rate_samples']==129 for e in edges)
        and all(observed[k]<=tol for k,tol in LIMITS.items()))
    return dict(ok=bool(ok),area=shell.area,maxima=observed,faces=shell.topology['faces'],
                seams=len(edges),free_edges=summary['free'],singular=singular,intersections=hits,
                errors=errors,warnings=warnings)


def run(n,width,length,lift,twist,order,out,edit=(4,4),weight=None):
    # Regular X/Y grid. Z starts at zero everywhere. No STEP or sample input.
    i,j=np.indices((8,8),dtype=float)
    nets=[]; joins=[]; pins={}
    for y in range(n):
        for x in range(n):
            idx=x+y*n
            nets.append(np.stack(((i/7+x)*width/n,(j/7+y)*length/n,i*0),axis=2))
            if x:joins.append(Seam(idx-1,'u1',idx,'u0',order))
            if y:joins.append(Seam(idx-n,'v1',idx,'v0',order))
            if x and y:
                z=lift*np.sin(np.pi*x/n)*np.sin(np.pi*y/n)+twist*(2*x/n-1)*(2*y/n-1)
                pins[idx,0,0]=(width*x/n,length*y/n,z)
    # Asymmetric local edit in the first patch in addition to the crown pins.
    a,b=edit
    pins[0,a,b]=(*nets[0][a,b,:2],lift*.15+twist*.2)
    if weight is None:
        result, selected = fair_network(nets,joins,pins=pins,lock_outer=2,strength=30)
    else:
        selected = weight
        result = solve_network(nets,joins,pins=pins,lock_outer=2,strength=30,pole_fairness=weight)
    pole_error=max(float(np.linalg.norm(result.nets[k][a,b]-target)) for (k,a,b),target in pins.items())
    # Independent of OCCT: verify all control coefficients of all transversal
    # derivative curves. Include seam endpoints and multiway intersections.
    jet_errors=[]
    for d in range(4):
        worst=0.
        for s in joins:
            axis=0 if s.side_a=='u1' else 1
            left=np.diff(result.nets[s.a],n=d,axis=axis).take(-1,axis)
            right=np.diff(result.nets[s.b],n=d,axis=axis).take(0,axis)
            worst=max(worst,float(np.linalg.norm(left-right,axis=1).max())*factorial(7)/factorial(7-d))
        jet_errors.append(worst)
    name=f'{n}x{n}-{width}-{length}-{lift}-{twist}-C{order}'
    path=out/(name+'.step')
    with cad.Model() as m:
        shell=result.build(m);before=audit(shell,n);shell.export_step(str(path))
    with cad.Model() as m:
        check=m.import_step(str(path));after=audit(check,n)
    ok=before['ok'] and after['ok'] and pole_error<1e-8 and max(jet_errors)<1e-7 and abs(after['area']/before['area']-1)<1e-6
    return dict(name=name,selected_weight=selected,order=order,passed=bool(ok),jet_errors=jet_errors,pin_error=pole_error,
                constraints=result.residual,move_mm=result.bound,before=before,after=after)


def main(out,extended=False,weight=None):
    out.mkdir(exist_ok=False,parents=True)
    cases=[(2,140,140,12,0),(2,140,140,-12,4),(2,250,180,16,-8),
           (3,600,420,30,0),(3,600,420,30,12),(3,650,385,-20,8),
           (4,1200,850,50,0),(4,1200,850,50,-22),(4,1350,990,-38,18)]
    edits=[(4,4)]*len(cases)
    if extended:
        cases=[(2,94,172,8,-3),(2,317,123,-11,6),(2,511,246,29,11),
               (3,384,289,13,-9),(3,722,480,-36,17),(3,890,303,27,20),
               (4,904,638,45,14),(4,1460,732,-56,-13),(4,1840,1100,71,-35)]
        edits=[(3,5),(6,4),(5,3),(5,5),(3,4),(6,6),(4,5),(5,6),(4,3)]
    rows=[run(*c,3,out,e,weight) for c,e in zip(cases,edits)]
    negative=run(*cases[4],2,out,edits[4],weight)
    summary=dict(edits=edits,pole_fairness=weight,limits=LIMITS,passed=sum(r['passed'] for r in rows),cases=rows,negative=negative)
    (out/'result.json').write_text(json.dumps(summary,indent=2,allow_nan=False))
    for r in rows+[negative]:print(r['name'],r['passed'],r['jet_errors'][-1],r['after']['maxima'],r['after']['warnings'])
    return int(summary['passed']!=len(rows) or negative['passed'] or negative['after']['maxima']['max_curvature_rate_gap']<=LIMITS['max_curvature_rate_gap'])

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    parser.add_argument('--extended', action='store_true')
    parser.add_argument('--weight', type=float, help='fixed pole fairness instead of native selection; 0 for legacy')
    args = parser.parse_args()
    raise SystemExit(main(args.out, args.extended, args.weight))
