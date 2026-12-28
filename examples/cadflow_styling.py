"""Generate a reproducible surface-design sample set using only the public SDK."""
from pathlib import Path
import json
import sys
import numpy as np
import cadflow as cad
from cadflow.styling import polygon_cap
from cadflow.studio.panel import Panel


def main(dest):
    dest.mkdir(parents=True,exist_ok=False)
    result={}
    with cad.Model() as m:
        for sides in (3,4,5,6):
            t=np.arange(sides)*np.pi*2/sides
            polygon=np.column_stack((30*np.cos(t),24*np.sin(t)))
            patch=polygon_cap(m,polygon,4,order=3)
            flat=m.face(m.polyline([(x,y,0.) for x,y in polygon],closed=True))
            path=dest/f'cap-{sides}.step'
            patch.export_step(str(path))
            face=m.faces(m.import_step(str(path)))[0]
            check=face.curvature_rate_with(flat,samples=65,rate_tolerance=1e-6)
            if not (check['ok'] and len(check['edges'])==sides and face.validate().ok
                    and abs(face.bbox[5]-4)<1e-5):
                raise ValueError(f'{path}: cap verification failed')
            result[path.name]={'area':face.area,'box':face.bbox,'checks':check}
        stock=m.box(12,14,30)
        stations=[(0,1),(.5,4),(1,1)]
        rounded=m.variable_fillet(stock,0,stations)
        path=dest/'variable-fillet.step'
        rounded.export_step(str(path))
        reread=m.import_step(str(path))
        if not reread.validate().ok or abs(reread.volume/rounded.volume-1)>1e-6:
            raise ValueError('fillet verification failed')
        result[path.name]={'stations':stations, 'before_mm3':rounded.volume, 'after_mm3':reread.volume}
    panel=Panel().run({'left':-3,'right':9,'crown':20},export=dest/'network')
    result['network']=panel['step_checks']
    (dest/'metrics.json').write_text(json.dumps(result,indent=2,allow_nan=False))


if __name__=='__main__':
    main(Path(sys.argv[1]))
