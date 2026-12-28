# Parametric projects and local Studio

`cadflow.project` adds a small, stateless run boundary on top of the public Model/Shape API. This repo contains a new SDK workbench, **not** the separate desktop Studio application. No service, model key or front-end build is required. Install the SDK with the `dynamics` extra using the normal CadFlow native build requirements. Run `python -m cadflow.studio` and open `http://127.0.0.1:8765/`. Without MuJoCo, use `--kinematic` and keep Motor test off.

## First run

The linear stage uses millimetres, +X travel and +Z up. Change **Joint travel** from 72 to 92 mm: the unpowered sweep crosses the end stop. Select the failing overlap check for its worst sampled pose. Reset, then change **Drive force** from 1 N to 0.1 N. The mechanism still fits, but the motor no longer reaches 65 mm in 0.3 s. Drag to orbit, scroll to zoom, click a part for volume and face count. The frame control steps through samples; playback is slowed for inspection. The default 31 frames are not a continuous collision proof.

For scripting and CI:

```sh
python -m cadflow.studio --out result
printf '%s\n' '{"stroke":92}' > blocked.json
python -m cadflow.studio --input blocked.json --out blocked
```

The CLI writes to a **new** directory. Exit 0 means all checks passed; failed engineering checks produce a report and exit 1. Treat exceptions as build errors. A failed design can still be exported for debugging; always inspect `report.json` → `ok`. The STEP files are individual validated solids in their initial positions, not a feature graph or motion recording. Each is reimported and checked for validity, single-solid topology and volume. Preserve your Python project and its parameters to edit the design. Rebuild using `project.run(previous_report['parameters'])`.

## Bring your own design

```python
from cadflow.project import Check, Motion, Parameter, Project, Scenario
from cadflow.studio import serve


def build(m, p):
    return {'slider': m.box(p['width'], 10, 4),
            'stop': m.translate(m.box(5, 10, 6), 40, 0, 0)}


def scenarios(p):
    move = Motion('slider', ('stop',), travel=30)
    return [Scenario('Slide', move, (Check('min_clearance_mm', '>=', 1),
                                    Check('max_overlap_mm3', '<=', 1e-6)))]


project = Project('Slider', {'width': Parameter('Width', 8, 5, 15)}, build, scenarios)
assert project.run()['ok']
assert not project.run({'width': 12})['ok']
serve(project)
```

Each build uses a fresh native session. Both callbacks receive independent copies of the same validated parameters. Only declare numeric controls; use `integer=True` for counts. Step is measured from the lower bound. A builder must return named, single-solid shapes from the supplied Model, in initial world coordinates. A scenario names the moving part and the explicit obstacles to include. Unlisted parts are visual only. No checks are implicit beyond geometry validation: include an overlap check if penetration must fail. Distance is zero for both touching and penetrating bodies. Overlap is measured using OCCT intersections. A sweep checks requested positions even beyond the first contact. Kinematic scans check the specified poses only. Driven checks reduce all solver states, not the playback subsample. The returned `frame` is the nearest playback index; `solver_step`, `time_s` and `position` identify the actual witness. Studio displays that pose when selecting the check. Changing the requested output count above the nominal integration count also refines the time step. Neither mode proves continuous clearance.

`Motion` supports one slide (mm) or hinge (deg) per independent scenario. The hinge origin is in world mm. Positions start at zero; travel is positive along a normalized axis. For a driven run, add `drive=Drive(effort=1, mass=0.35, seconds=0.3, damping=2)` to `Scenario` and import `Drive` from `cadflow.project`. Use `final_mm`, `peak_mm` for slides or `final_deg`, `peak_deg` for hinges, and comparisons `>=`, `>`, `<=`, `<`. The rigid solver uses SI (kg, s, N or N·m, damping in N·s/m or N·m·s/rad, gravity in m/s²). The recorded speed is mm/s or deg/s. Joint limits and contacts are compliant and may overshoot. Rigid proxies are regenerated at each build. `backend.proxies` records each box, vertical cylinder or compound of convex prisms. Straight principal-axis extrusions with matching cap and side tessellation retain through openings. Mesh approximation can affect tight fits. Other solids may use a reported `aabb-fallback`; `Drive(..., proxy="strict")` rejects this downgrade. The slider broad phase excludes only pairs whose exact CAD bounds cannot improve a recorded minimum or overlap. Remaining distances and intersections are evaluated on the B-reps. No continuum or multi-link solver, motion planning or manufacturing guarantee is implied.

## Local integration

Use `serve(project, port=8765)` from a trusted Python program. The loopback HTTP adapter accepts `GET /schema` for parameter definitions and `POST /run` with a JSON parameter object for the complete report plus indexed meshes. `POST /export` takes the same JSON and the returned `revision` as `If-Match`; it rebuilds and returns a ZIP or 409 if the report fingerprint differs. This is a result fingerprint, not a source-code identity. Stale requests cannot replace newer UI results. Parameter validation errors return 422. Never expose the local adapter publicly. No user-supplied Python runs over HTTP.

Test with `python -m pytest tests/test_studio_project.py`. With Playwright installed and the default demo running, `python tools/verify_studio.py http://127.0.0.1:8765 /path/to/chrome /path/to/new-results` drives the browser and captures desktop/mobile views and the exported ZIP.
