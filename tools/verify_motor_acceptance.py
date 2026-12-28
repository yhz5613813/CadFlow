"""Compare the actual 31-frame Project decision to every 1 ms pose, all forces."""
import csv
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import sys

from cadflow import Model
from cadflow.studio.demo import linear_stage
from cadflow.dynamics import simulate


def evaluate(i):
    project = linear_stage()
    values = {k: v.default for k, v in project.parameters.items()}
    values.update(stop=110, force=i/20)
    scenario = project.scenarios(values)[1]
    with Model() as m:
        parts = project.build(m, values)
        run = scenario.run(m, parts)
        states, _ = simulate(scenario.motion, scenario.drive, parts, 301)
        expected = max(0, min(2, 74-max(s['position'] for s in states)))
        reached = states[-1]['position'] >= 65
        actual = run['metrics']['min_clearance_mm']
        assert abs(expected-actual) < 1e-6, (values, actual, expected)
        assert run['ok'] == (expected >= 1 and reached)
        return i/20, actual, expected, run['ok'], run['checks'][0]['solver_step']


if __name__ == '__main__':
    with ProcessPoolExecutor(4) as pool:
        rows = list(pool.map(evaluate, range(61)))
    with Path(sys.argv[1]).open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(('force_N','measured_gap_mm','oracle_gap_mm','passed','step'))
        writer.writerows(rows)
    print('61/61 agree, passes:', sum(r[3] for r in rows))
