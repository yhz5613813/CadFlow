"""Parametric rigid designs. A run owns one Model and never retains native handles."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
import operator
from pathlib import Path
from typing import Callable, Mapping

from .frontend import Model, Shape


def _number(value, label):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{label}: expected a finite number")
    return value


@dataclass(frozen=True)
class Parameter:
    label: str
    default: float
    minimum: float
    maximum: float
    step: float = 1
    unit: str = "mm"
    integer: bool = False

    def __post_init__(self):
        for field in (self.minimum, self.maximum, self.step):
            _number(field, self.label)
        if self.step <= 0 or self.minimum >= self.maximum:
            raise ValueError(f"{self.label}: invalid bounds or step")
        if self.integer and not all(float(x).is_integer() for x in (self.minimum, self.maximum, self.step)):
            raise ValueError(f"{self.label}: expected integral bounds and step")
        self.validate(self.default)

    def validate(self, value):
        _number(value, self.label)
        if not self.minimum <= value <= self.maximum:
            raise ValueError(f"{self.label}: outside [{self.minimum}, {self.maximum}]")
        ticks = (value - self.minimum) / self.step
        if not math.isclose(ticks, round(ticks), abs_tol=1e-8, rel_tol=0):
            raise ValueError(f"{self.label}: not on step {self.step}")
        if self.integer and not float(value).is_integer():
            raise ValueError(f"{self.label}: expected an integer")
        return int(value) if self.integer else float(value)


_OPERATORS = {">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt}


@dataclass(frozen=True)
class Check:
    metric: str
    op: str
    limit: float

    def __post_init__(self):
        _number(self.limit, self.metric)
        if self.op not in _OPERATORS:
            raise ValueError(f"unsupported comparison: {self.op}")

    def evaluate(self, metrics):
        if self.metric not in metrics:
            raise ValueError(f"unknown metric: {self.metric}")
        value = _number(metrics[self.metric], self.metric)
        return {**asdict(self), "actual": value, "ok": _OPERATORS[self.op](value, self.limit)}


@dataclass(frozen=True)
class Motion:
    """One world-axis slide (mm) or hinge (degrees) starting at zero."""
    part: str
    obstacles: tuple[str, ...]
    travel: float
    axis: tuple[float, float, float] = (1, 0, 0)
    kind: str = "slide"
    origin: tuple[float, float, float] = (0, 0, 0)

    def __post_init__(self):
        if self.kind not in ('slide', 'hinge') or _number(self.travel, 'travel') <= 0:
            raise ValueError('expected slide or hinge with positive travel')
        for vector in (self.axis, self.origin):
            if len(vector) != 3:
                raise ValueError('expected three coordinates')
            for x in vector:
                _number(x, 'coordinate')
        norm = math.hypot(*self.axis)
        if not norm or not math.isfinite(norm):
            raise ValueError('invalid motion axis')
        object.__setattr__(self, 'axis', tuple(x / norm for x in self.axis))
        if not self.obstacles or self.part in self.obstacles:
            raise ValueError('specify at least one distinct obstacle')

    @property
    def unit(self):
        return 'mm' if self.kind == 'slide' else 'deg'


@dataclass(frozen=True)
class Drive:
    """MuJoCo constant force (N) or torque (N m); mass in kg, duration in s."""
    effort: float
    mass: float
    seconds: float
    damping: float = 0.0
    gravity: tuple[float, float, float] = (0, 0, -9.81)
    proxy: str = "auto"

    def __post_init__(self):
        if self.proxy not in ('strict', 'auto'):
            raise ValueError('proxy must be auto or strict')
        _number(self.effort, 'effort')
        if _number(self.mass, 'mass') <= 0 or not 0 < _number(self.seconds, 'seconds') <= 30:
            raise ValueError('positive mass and duration in (0, 30] required')
        if _number(self.damping, 'damping') < 0 or len(self.gravity) != 3:
            raise ValueError('invalid damping or gravity')
        for x in self.gravity:
            _number(x, 'gravity')


@dataclass(frozen=True)
class Scenario:
    name: str
    motion: Motion
    checks: tuple[Check, ...]
    samples: int = 31
    drive: Drive | None = None

    def run(self, model, parts):
        if type(self.samples) is not int or not 2 <= self.samples <= 501 or not self.checks:
            raise ValueError('scenario requires checks and 2–501 samples')
        motion = self.motion
        missing = {motion.part, *motion.obstacles} - parts.keys()
        if missing:
            raise ValueError(f'unknown parts: {sorted(missing)}')
        if self.drive is None:
            frames = [{'position': motion.travel * i / (self.samples - 1)} for i in range(self.samples)]
            backend = {'engine': 'kinematic'}
        else:
            from .dynamics import trajectory
            frames, display_indices, backend = trajectory(motion, self.drive, parts, self.samples)

        shape = parts[motion.part]
        # All solver states enter the metric reduction. Use exact solid bounds
        # to rule out distant pairs only when no output pair data is needed.
        display = set(display_indices) if self.drive else set(range(len(frames)))
        boxes = {n: parts[n].bbox for n in (motion.part, *motion.obstacles)}
        best = math.inf
        for step, frame in enumerate(frames):
            q = frame['position']
            candidates = motion.obstacles
            if motion.kind == 'slide' and step not in display:
                a = boxes[motion.part]
                shift = tuple(x*q for x in motion.axis)
                def potentially_closer(name):
                    b = boxes[name]
                    lower = max(max(b[j]-a[j+3]-shift[j], a[j]+shift[j]-b[j+3]) for j in range(3))
                    return lower <= 1e-6 or lower < best
                candidates = tuple(filter(potentially_closer, candidates))
                if not candidates:
                    frame['pairs'] = []
                    continue
            if motion.kind == 'slide':
                moved = model.translate(shape, *(x * q for x in motion.axis))
            else:
                moved = model.rotate(shape, degrees=q, axis=motion.axis, origin=motion.origin)
            pairs = []
            for name in candidates:
                other = parts[name]
                gap = _number(moved.distance_to(other), 'distance')
                best = min(best, gap)
                volume = model.intersect(moved, other).volume if gap <= 1e-7 else 0.0
                pairs.append({'obstacle': name, 'clearance_mm': gap,
                              'overlap_mm3': _number(volume, 'intersection')})
            frame['pairs'] = pairs

        observations = [(i, p) for i, f in enumerate(frames) for p in f['pairs']]
        nearest = min(observations, key=lambda x: x[1]['clearance_mm'])
        worst = max(observations, key=lambda x: x[1]['overlap_mm3'])
        peak = max(range(len(frames)), key=lambda i: frames[i]['position'])
        metrics = {'min_clearance_mm': nearest[1]['clearance_mm'],
                   'max_overlap_mm3': worst[1]['overlap_mm3'],
                   f'peak_{motion.unit}': frames[peak]['position'],
                   f'final_{motion.unit}': frames[-1]['position']}
        witnesses = {'min_clearance_mm': nearest, 'max_overlap_mm3': worst,
                     f'peak_{motion.unit}': (peak, {}), f'final_{motion.unit}': (len(frames)-1, {})}
        results = []
        for check in self.checks:
            i, pair = witnesses[check.metric] if check.metric in witnesses else (0, {})
            # Keep playback cardinality stable, but never round the witness pose.
            index = min(range(len(display_indices)), key=lambda j: abs(display_indices[j]-i)) if self.drive else i
            witness = {'solver_step': i, 'time_s': frames[i]['time_s']} if self.drive else {}
            results.append({**check.evaluate(metrics), 'frame': index, 'part': motion.part,
                            'position': frames[i]['position'], **witness, **pair})
        if self.drive:
            frames = [frames[i] for i in display_indices]
        return {'spec': asdict(self), 'backend': backend, 'frames': frames, 'metrics': metrics,
                'checks': results, 'ok': all(c['ok'] for c in results)}


@dataclass(frozen=True)
class Project:
    name: str
    parameters: Mapping[str, Parameter]
    build: Callable[[Model, dict], Mapping[str, Shape]]
    scenarios: Callable[[dict], list[Scenario]]

    def run(self, values=None, *, preview=False, export=None):
        values = {} if values is None else values
        if not isinstance(values, dict) or values.keys() - self.parameters.keys():
            raise ValueError('expected a JSON object with declared parameter names only')
        params = {k: spec.validate(values.get(k, spec.default)) for k, spec in self.parameters.items()}
        with Model() as model:
            parts = dict(self.build(model, params.copy()))
            if not parts or any(not k.isidentifier() for k in parts):
                raise ValueError('expected parts with identifier names')
            descriptions = {}
            for name, part in parts.items():
                info = part.describe()
                if (not part.validate().ok or info['topology']['solids'] != 1 or
                        not info['volume'] > 0 or not info['area'] > 0 or
                        not all(b > a for a, b in zip(info['bbox'][:3], info['bbox'][3:]))):
                    raise ValueError(f'{name}: expected one valid solid')
                descriptions[name] = info
            runs = [scenario.run(model, parts) for scenario in self.scenarios(params.copy())]
            if not runs or len({r['spec']['name'] for r in runs}) != len(runs):
                raise ValueError('expected uniquely named scenarios')
            report = {'project': self.name, 'parameters': params, 'parts': descriptions,
                      'scenarios': runs, 'ok': all(r['ok'] for r in runs)}
            data = json.dumps(report, sort_keys=True, allow_nan=False, ensure_ascii=False).encode()
            report['revision'] = hashlib.sha256(data).hexdigest()[:16]
            if export is not None:
                dest = Path(export)
                dest.mkdir(parents=True, exist_ok=False)
                for name, part in parts.items():
                    path = dest / f'{name}.step'
                    part.export_step(str(path))
                    reopened = model.import_step(str(path))
                    if (not reopened.validate().ok or reopened.topology['solids'] != 1 or
                            not math.isclose(reopened.volume, part.volume, rel_tol=1e-6)):
                        raise ValueError(f'{name}: STEP round trip failed')
                (dest / 'report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf8')
            if preview:
                report['meshes'] = {name: part.mesh() for name, part in parts.items()}
            return report
