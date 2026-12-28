"""Import a supplied STEP and measure CadFlow's round-trip loss. No native CATIA required."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

import cadflow as cad
from cadflow.inspect import brep


def compare(path, out, samples):
    out.mkdir(parents=True, exist_ok=False)
    step = out / 'roundtrip.step'
    digest = sha256(path.read_bytes()).hexdigest()
    with cad.Model() as model:
        start = perf_counter()
        ref = model.import_step(str(path))
        before = {**ref.describe(), 'valid': ref.validate().ok}
        ref.export_step(str(step))
        elapsed = perf_counter() - start
    with cad.Model() as model:
        shape = model.import_step(str(step))
        after = {**shape.describe(), 'valid': shape.validate().ok}
    distances = brep.compare_boundary_distance_rdescriptor(
        target=str(path), current=str(step), linear_deflection=.025, max_samples=samples)
    distances.pop('target_model_path', None)
    distances.pop('current_model_path', None)
    report = {'source': path.name, 'sha256': digest, 'reexport_s': elapsed,
              'before': before, 'after': after, 'distance': distances,
              'abs_volume_delta': abs(before['volume']-after['volume']),
              'abs_area_delta': abs(before['area']-after['area']),
              'same_counts': before['topology']==after['topology']}
    (out/'report.json').write_text(json.dumps(report, indent=2, allow_nan=False))
    return report


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--samples',type=int,default=1024)
    args=parser.parse_args()
    print(json.dumps(compare(args.input,args.output,args.samples)))
