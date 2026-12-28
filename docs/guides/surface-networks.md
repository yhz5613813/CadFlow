# Surface networks and reference checks

Run `python -m cadflow.studio` and open `/panel` for a four-patch demo. Drag the three height handles, change strength, undo or redo and inspect reflections. A handle pins a control point, not necessarily a point on the surface. The exported ZIP contains the four-face STEP and control nets, targets and measurements in `report.json`. The UI checks the four sewn seams before and after export. Zebra shading interpolates mesh normals; inspect the numerical seam tests independently.

## Joint fairing

```python
from cadflow.styling import Seam, solve_network
# A and B are U × V × 3 polynomial Bézier control nets in one frame.
result = solve_network([A, B], [Seam(0, 'u1', 1, 'u0', order=3)],
                       lock_outer=1, strength=10, max_deviation=2)
shell = result.build(model)
```

The solve minimizes weighted squared pole motion and a normalized integral of squared third partials over all patches at once. It constrains Bernstein coefficients of cross-boundary derivatives through order 0–3. `scale` relates opposing inward parameter velocities; `reverse=True` reverses the along-edge control order. Along-edge degrees must match. `pins={(patch,i,j): (x,y,z)}` sets world-space targets. `lock_outer` of 0 fixes unpaired boundary curves, 1–3 also fix corresponding derivatives, and -1 frees them. Inconsistent targets or a final pole displacement above the budget raise instead of silently degrading constraints. A dense solve is limited to 1200 poles. Check regularity and self-intersections separately. This is not general reparameterization of trimmed rational surfaces.

## Pole regularization and measured selection (surfacing.3)

`solve_network(..., pole_fairness=1.0)` adds squared second pole differences in U and V. Its matrix is scaled per patch to match the largest diagonal of the integrated term before weighting and normalization. A finite number from 0 to 1e6 is accepted. `0` restores the previous objective. Energies from different weights are not directly comparable. `strength=0` disables both smoothing terms, but not hard constraints.

`from cadflow.styling import fair_network, network_quality` provides an optional, more expensive OCCT-based selection. `result, weight = fair_network(nets, seams, pins=pins, lock_outer=2, strength=30)` tries weights 1, 4, 0.25, 0.1 and 0, stopping on a clean candidate. It rejects over-budget or defective candidates, prefers fewer face curvature oscillation warnings, then fewer total warnings. Ties keep the earlier candidate. This is a finite search, not proof of optimality. `network_quality(result.build(model))` reports warnings, errors, singular samples and self-intersection. It is not a seam test. Confirm seam coverage and continuity independently.

The Studio demo uses this search and defaults to strength 200 (formerly 20; old values remain selectable). A pass on geometric criteria may still have advisory styling warnings. Warnings are shown separately and retained in `quality` and `step_quality` in the export, along with `pole_fairness`. Geometry failures block export. The 21×21 curvature grid can miss defects between samples; inspect reflections and use denser checks for critical work.

`python tools/verify_styling_networks.py new-output` creates nine networks plus a C2 negative control and checks STEP readback. Add `--extended` for different sizes and edit locations. Use `--weight 0` for legacy or `--weight 1` for the single-solve default. Use a fresh output directory per invocation. Warning counts are separate from pass/fail.

## Caps and variable radii

`polygon_cap(model, polygon_xy, 4, order=3)` builds a polynomial surface cropped to an ordered strictly convex polygon, with 4 mm height at its vertex centroid and vanishing derivatives up to third order on the XY plane at each edge. Negative heights work. The OCCT degree limit requires `sides*(order+1) <= 25`. This is **not** filling a space curve between arbitrary curved supports. Verify tight bounds and continuity after exchange. Imported single-span high-degree polynomial B-spline faces use supplemental UV hull subdivision where supported. Trim hulls can still be conservative.

`model.variable_fillet(stock, edge=0, stations=[(0,1),(.5,4),(1,1)])` uses an OCCT tangent contour. Station parameters run from 0 to 1 in the kernel's spine orientation. Supply 2–128 increasing stations with positive radii. This is a rolling G1 round, not the G3 bridge or a zero-radius corner network. The native implementation checks the completed B-rep. Mass queries use adaptive OCCT integration to reduce representation-dependent volume drift.

## Reproduction

Use `python examples/cadflow_styling.py out` to generate the caps, radius law and asymmetric network. `python tools/verify_surface_exchange.py part.step new-output` measures re-export loss using fresh CadFlow sessions and bidirectional samples against exact faces. The distance statistic is sampled, not a certified maximum; source and output are both measured in OCCT. Native authoring parity requires a separate reference run in the original CAD application. `python tools/verify_panel.py http://127.0.0.1:8765 /path/to/chrome new-ui-results` runs the browser workflow with Playwright.
