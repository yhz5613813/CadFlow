"""Four-patch control-point workbench. All geometry and acceptance run server-side."""
from hashlib import sha256
import json
from pathlib import Path
import numpy as np
from ..frontend import Model
from ..styling import Seam, fair_network, network_quality
from ..project import Parameter


class Panel:
    name = 'Surface network'
    parameters = {
        'crown': Parameter('中心高度', 12, -20, 24, .5),
        'left': Parameter('左肩高度', 4, -15, 15, .5),
        'right': Parameter('右肩高度', 4, -15, 15, .5),
        'strength': Parameter('光顺强度', 200, 1, 500, 1, ''),
    }

    @staticmethod
    def measure(shell):
        if not shell.validate().ok or shell.topology['faces'] != 4:
            raise ValueError('expected a valid four-face shell')
        edges = shell.continuity(samples=65)['edges']
        if len(edges) != 4 or not all(e['curvature_rate_samples']==65 for e in edges):
            raise ValueError('incomplete seam coverage')
        limits={'max_gap':1e-5, 'max_angle_degrees':1e-3,
                'max_curvature_gap':1e-5, 'max_curvature_rate_gap':1e-6}
        return [{'metric':key, 'limit':limit, 'actual':max(e[key] for e in edges),
                 'ok':all(e[key]<=limit for e in edges)} for key,limit in limits.items()]

    def run(self, values, *, preview=False, export=None):
        if not isinstance(values,dict) or values.keys()-self.parameters.keys():
            raise ValueError('unknown parameters')
        v={k:p.validate(values.get(k,p.default)) for k,p in self.parameters.items()}
        i,j=np.indices((8,8),dtype=float)
        nets=[np.stack((10*i+x,10*j+y,i*0),axis=-1) for x,y in ((0,0),(70,0),(0,70),(70,70))]
        joins=[Seam(0,'u1',1,'u0',3), Seam(2,'u1',3,'u0',3),
               Seam(0,'v1',2,'v0',3), Seam(1,'v1',3,'v0',3)]
        keys={'left':(0,3,7),'crown':(0,7,7),'right':(1,4,7)}
        pins={idx:(*nets[idx[0]][idx[1:]][:2],v[key]) for key,idx in keys.items()}
        result,weight=fair_network(nets,joins,pins=pins,lock_outer=2,strength=v['strength'])
        with Model() as model:
            shell=result.build(model)
            checks=self.measure(shell)
            quality=network_quality(shell)
            report={'project':self.name,'parameters':v,'checks':checks,'ok':quality['ok'] and all(c['ok'] for c in checks),
                    'quality':quality,'pole_fairness':weight,
                    'residual':result.residual,'bound_mm':result.bound,
                    'handles':{key:list(pins[idx]) for key,idx in keys.items()},
                    'parts':{'panel':{'bbox':shell.bbox, 'area':shell.area}},
                    'nets':[net.tolist() for net in result.nets]}
            report['revision']=sha256(json.dumps(report,sort_keys=True,allow_nan=False).encode()).hexdigest()[:16]
            if preview:
                mesh=shell.curvature_mesh(.08)
                report['meshes']={'panel':{'vertices':mesh.positions.ravel().tolist(),
                                           'normals':mesh.normals.ravel().tolist(),
                                           'triangles':mesh.triangles.ravel().tolist()}}
            if export is not None:
                if not report['ok']:
                    raise ValueError('network failed seam or quality checks')
                dest=Path(export);dest.mkdir(parents=True)
                path=dest/'panel.step';shell.export_step(str(path))
                reopened=model.import_step(str(path))
                report['step_checks']=self.measure(reopened)
                report['step_quality']=network_quality(reopened)
                if not report['step_quality']['ok']:
                    raise ValueError('STEP round trip failed surface quality checks')
                if not all(c['ok'] for c in report['step_checks']) or not np.isclose(shell.area,reopened.area,rtol=1e-6):
                    raise ValueError('STEP round trip exceeds seam or area tolerances')
                (dest/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False))
            return report
