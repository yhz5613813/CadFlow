# README figure sources

These documentation figures were reviewed on 2026-09-05 against CadFlow
[`fb0e45d`](https://github.com/yhz5613813/CadFlow/tree/fb0e45d129645cbb21eb5cd715d200f6127e978a).
They describe the implemented SDK and its optional experimental Agent DSL, not
a bundled trained model or an autonomous-agent benchmark.

| Figure | Purpose | Editable source |
| --- | --- | --- |
| [Case hero](cadflow-hero.svg) | External caller, native geometry, feedback, and artifacts | [SVG](source/cadflow-hero.svg) |
| [Mechanism overview](cadflow-overview.svg) | Public API, typed graphs, and native execution | [SVG](source/cadflow-overview.svg) |
| [Native boundary](cadflow-native-boundary.svg) | Python workflows and session-owned native geometry | [SVG](source/cadflow-native-boundary.svg) |
| [Agent DSL](cadflow-agent-dsl.svg) | Revisioned state, bounded feedback, and preview | [SVG](source/cadflow-agent-dsl.svg) |
| [Geometry feedback](cadflow-geometry-feedback.svg) | Quick-start plate and actual inspection data | [SVG](source/cadflow-geometry-feedback.svg) |
| [Model gallery](cadflow-examples.svg) | Real example geometry | [SVG](source/cadflow-examples.svg) |
| [Smooth fillet](cadflow-smooth-fillet.png) | Circular vs. G2 fillet: zebra and mean curvature | [`examples/cadflow_class_a_fillet.py`](../../../examples/cadflow_class_a_fillet.py) (PNG rendered by `cadflow.surface_analysis.render_png`) |

## Formats and editing

The README-facing SVGs outline their text for consistent rendering without
installed fonts. Their CAD images are embedded PNGs; there are no remote image,
font, script, or stylesheet dependencies. Files in `source/` retain editable text
and vector layout, using Comic Sans MS and Menlo. Font files are not distributed.
The English and Chinese READMEs share the same approved figures and provide
localized captions and alternative text.

## Geometry provenance

The CAD images are conventional VTK renders of geometry exported by the public
CadFlow API. No generative image model was used to invent the mechanical shapes.

- **Mounting plate:** the [README quick start](../../../README.md#-quick-start),
  with design units in millimeters: `box(80, 50, 8)` minus a radius-6 cylinder
  translated to `(20, 25, -2)`. The native run returned volume
  `31095.221315766135 mm³`, 7 faces, 15 edges, 10 vertices, and 1 solid.
- **Reinforced bracket:**
  [`examples/cadflow_complex_mounting_bracket.py`](../../../examples/cadflow_complex_mounting_bracket.py).
  The generated shape has 1 solid and 50 faces; STEP reimport was checked.
- **Planetary reducer:**
  [`examples/16_compact_two_stage_planetary_reducer/`](../../../examples/16_compact_two_stage_planetary_reducer/).
  The source has 25 top-level components. Display-only translations separate
  the housing and axial groups; display colors distinguish components without
  changing source material records. Original assembly geometry is unchanged.
- **Ceramic cup:**
  [`examples/cadflow_ceramic_cup.py`](../../../examples/cadflow_ceramic_cup.py).
  This is an 18-solid composition, not a fused single manufacturing solid or a
  spline-surface demonstration.

The isolated rendering environment used macOS arm64, Python 3.13.15,
CadFlow 0.2.0, `cadquery-ocp==7.9.3.1`, and VTK 9.5.2. The figures' inspection
values are local geometry observations, not performance or generation scores.
Basic `validate()` reports do not establish manufacturability, collision
clearance, or numerical-simulation correctness. DXF labels refer to selected
planar-face profiles. Strict replay uses Model JSON; Scene packages do not
necessarily embed a source model.

The approved figures, editable SVGs, and demo media listed below are included here. Large CAD
exports, local runtime environments, rough layout candidates, and review-only
PDF/PNG duplicates are intentionally outside this documentation change.

## Demo videos

Updated on 2026-09-14 from the author's existing local CadFlow model viewers.
Both demonstrations were re-recorded at 1920 × 1080 with the original camera
and motion sequences. The videos contain no added titles, captions, footnotes,
or progress bar. Printed labels on the phone model are hidden for presentation.
The underlying model geometry and assembly motion are otherwise unchanged.

| Model | Full video | Animated preview | Duration |
| --- | --- | --- | --- |
| AUREL HAND R1 | [MP4](aurel-hand-r1.mp4) | [GIF](aurel-hand-r1.gif) | 25.8 s |
| AUREL ONE | [MP4](aurel-one.mp4) | [GIF](aurel-one.gif) | 27.2 s |

The MP4 files use H.264 at 30 fps. Looping GIF previews use the complete video
timeline at 640 × 360, 8 fps. The hand video shows joint motion and grasping
poses; the phone video shows the exterior, internal layout, exploded view,
and motherboard details. These are model demonstrations, not manufacturing
or numerical-simulation validation.

## Marine propeller and aero-engine blades

Added on 2026-12-06 from the author's existing presentation media. The original
MP4 files were extracted unchanged from slide 5 of the local presentation
`宙年演变-路演简版-10页-32比9-含论文与零件展示.pptx`, using its named video
relationships: `船舶螺旋桨_无字幕_1080p` and `航空发动机叶轮_无字幕_1080p`.

| Model | Full video | Animated preview | Duration |
| --- | --- | --- | --- |
| Marine propeller | [MP4](marine-propeller.mp4) | [GIF](marine-propeller-preview.gif) | 26 s |
| Aero-engine blade rotor | [MP4](aero-engine-blades.mp4) | [GIF](aero-engine-blades-preview.gif) | 26 s |

Both MP4 files are 1920 × 1080 H.264 at 30 fps, without audio or captions.
The lightweight looping GIF previews show the full sequence at 3× speed,
480 × 270, and 6 fps. The linked MP4 files retain the original timing.
The propeller video shows the blades, hub, and separated internal components;
the engine video shows the blade array from both sides and the central
components in an exploded view.

Original-video SHA-256 hashes:

- `marine-propeller.mp4`: `e211596f3577f620de49b643ae93b817dd6f350c95e3e5704f6b8f809cd6d8c5`
- `aero-engine-blades.mp4`: `906c3639a8703da91a68ecdcbe15ab59a023ebc51dd3fa912944c6ab800dc389`

## Robot anatomy and industrial lighting

Added on 2026-12-06 from the author's completed cloud CadFlow projects.
The models were constructed with CadFlow and rendered and animated in Blender.
The original videos show rotation, component separation, and reassembly on a
light-gray background, with silver, dark-metal, and brass finishes.

| Model | Full video | Animated preview | Duration |
| --- | --- | --- | --- |
| Robot anatomy | [MP4](robot-anatomy.mp4) | [GIF](robot-anatomy-preview.gif) | 4 s |
| Industrial lighting | [MP4](industrial-lighting.mp4) | [GIF](industrial-lighting-preview.gif) | 4 s |

Both MP4 files retain their original 960 × 600 resolution and 24 fps timing.
The GIF previews preserve the complete four-second sequence at the original
speed, 432 × 270, and 8 fps. The robot video shows the facial framework and
hand-and-foot joints; the lighting video shows three industrial fixtures.

Original-video SHA-256 hashes:

- `robot-anatomy.mp4`: `498847aa17f84ff3a45ff0254a078b34e1d04dc3e9b68f5bf230d19cb0d837ce`
- `industrial-lighting.mp4`: `6b095fb5904e5d616f0890722ca8a77534b085cbb21e432ec55167c11daef3ea`

## CadFlow Studio phone workflow

Recorded on 2026-09-14 in the separate CadFlow Studio application using the pi
harness and GPT-6. [Full video](cadflow-studio-phone.mp4),
[preview frame](cadflow-studio-phone.png). Duration: 133 seconds, with Chinese
chapter captions and no audio. The 1280 × 720 browser capture uses a variable
capture rate (approximately 1–5 fps); the edited output is 1920 × 1080 H.264
at 30 fps. Long agent waits are omitted, and title cards are added. The preview
is an unaltered frame from the finished video at 114.2 seconds.

The recording demonstrates actual GLB edits: rear-cover color `#2563EB`,
roughness `0.48`, metallicity `0.15`; six camera rings/ring lips in `#D4AF37`,
metallicity `0.90`, roughness `0.20`; then rear-cover opacity `0.22` with
`alphaMode: BLEND`. It also shows component visibility, viewport rotation,
side-by-side comparison, and saved verification reports.

Independent checks confirmed the intended material values and changed-node
sets for all three versions. Geometry/texture binary chunks, accessors,
buffer views, primitive geometry references, and node transforms were
unchanged. The original phone file was preserved byte for byte. This is a
material-editing and application-workflow demonstration, not a CAD/BREP
rebuild or a manufacturing-validation result.

Video SHA-256: `afe00140409aeaafb0083e970dc49e42961d1584c3d357d30c0f75b767da47fd`.
