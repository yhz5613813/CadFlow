<p align="center">
  <img src="docs/assets/cadflow-logo.png" width="168" alt="CadFlow logo">
</p>

<h1 align="center">CadFlow</h1>

<p align="center">
  <strong>CAD infrastructure for agents</strong>
</p>

<p align="center">
  An Agentic CAD Infra framework for building programmable geometry and obtaining structured feedback
</p>

<p align="center">
  <sub>Developed by</sub><br>
  <img src="docs/assets/coserve-ai-logo.png" width="220" alt="Coserve AI">
</p>

<p align="center">
  <a href="https://www.python.org/"><img alt="Python 3.10–3.13" src="https://img.shields.io/badge/Python-3.10--3.13-3776AB?logo=python&logoColor=white"></a>
  <img alt="C++ 17" src="https://img.shields.io/badge/C++-17-00599C?logo=cplusplus&logoColor=white">
  <img alt="OpenCascade 7.9.3" src="https://img.shields.io/badge/OpenCascade-7.9.3-334155">
  <img alt="Platforms Windows x64, Linux x86-64, and macOS arm64" src="https://img.shields.io/badge/Platforms-Windows%20x64%20%7C%20Linux%20x86--64%20%7C%20macOS%20arm64-555555">
  <a href="http://119.28.82.252/"><img alt="Documentation" src="https://img.shields.io/badge/Docs-Online-2563EB?logo=readthedocs&logoColor=white"></a>
  <a href="https://github.com/zion-zion-zion/CadFlow-Harness"><img alt="CadFlow-Harness repository" src="https://img.shields.io/badge/CadFlow--Harness-GitHub-181717?logo=github&logoColor=white"></a>
  <a href="LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-0F766E"></a>
  <img alt="Version 0.2.0" src="https://img.shields.io/badge/Version-0.2.0-2563EB">
  <img alt="Status Alpha" src="https://img.shields.io/badge/Status-Alpha-F59E0B">
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README_zh.md">简体中文</a>
</p>

<p align="center">
  <a href="#latest-news">📰 Latest News</a> ·
  <a href="#demo-videos">🎬 Demo videos</a> ·
  <a href="#-why-cadflow">🧭 Why CadFlow</a> ·
  <a href="#-quick-start">🚀 Quick start</a> ·
  <a href="#-capabilities">🧰 Capabilities</a> ·
  <a href="#roadmap">🗺️ Roadmap</a> ·
  <a href="#-architecture">🏗️ Architecture</a> ·
  <a href="#-agent-workflows">🤖 Agent workflows</a>
</p>

---

<a id="latest-news"></a>

## 📰 Latest News

### 2026-11-24 · Class-A surfaces: G2 blends and fillets

- New surface analysis: `Shape.continuity()` classifies every shared edge as G0/G1/G2, plus curvature maps, zebra renders, and `surface_quality()` diagnostics.
- New `Model.smooth_fillet(...)` rounds edges with curvature-continuous (G2) transitions, including n-sided corner patches where rounds meet, and `Model.blend_surface(...)` bridges two faces with G0/G1/G2 continuity. See [class-A surfaces](#class-a-surfaces) below.

### 2026-09-03 · v0.2.0 - Validated 2D machining DXF workflow

- Added native `Shape.export_dxf(...)` support for selected planar faces, including closed outer and inner machining loops, millimeter units, exact line and circular-arc preservation, adaptive approximation with a configurable chord-tolerance target, and atomic file replacement.
- Read the [DXF machining-profile guide](docs/guides/dxf-profile-export.md) for the API contract and validation workflow.

CadFlow is a CAD SDK for **programmatic modeling and geometry-grounded agents**. CadFlow is not a text-to-3D model or an LLM application. It is the deterministic Agentic CAD Infra beneath those systems: Python programs and agents describe modeling intent; CadFlow builds and measures the geometry, then returns actionable facts to the caller.

<a id="demo-videos"></a>

## 🎬 Demo videos

Two models built locally with CadFlow: a dexterous robotic hand and a smartphone. Click either animated preview to open its full-resolution MP4.

<table>
  <tr>
    <th width="50%">AUREL HAND R1 · Dexterous hand</th>
    <th width="50%">AUREL ONE · Smartphone</th>
  </tr>
  <tr>
    <td align="center"><a href="docs/assets/readme/aurel-hand-r1.mp4"><img src="docs/assets/readme/aurel-hand-r1.gif" width="100%" alt="AUREL HAND R1 dexterous hand: rotating structure view, finger flexion, and grasping poses"></a></td>
    <td align="center"><a href="docs/assets/readme/aurel-one.mp4"><img src="docs/assets/readme/aurel-one.gif" width="100%" alt="AUREL ONE smartphone: exterior, internal components, exploded view, and motherboard details"></a></td>
  </tr>
  <tr>
    <td>Joint motion, finger flexion, and grasping poses.<br><a href="docs/assets/readme/aurel-hand-r1.mp4">▶ Full video · 25.8 s · 1080p</a></td>
    <td>Exterior design, internal layout, exploded view, and motherboard details.<br><a href="docs/assets/readme/aurel-one.mp4">▶ Full video · 27.2 s · 1080p</a></td>
  </tr>
</table>

### Marine propeller and aero-engine blades

Rotating and exploded views of a marine propeller assembly and an aero-engine blade rotor. Click either animated preview to open the full-resolution MP4.

<table>
  <tr>
    <th width="50%">Marine propeller</th>
    <th width="50%">Aero-engine blade rotor</th>
  </tr>
  <tr>
    <td align="center"><a href="docs/assets/readme/marine-propeller.mp4"><img src="docs/assets/readme/marine-propeller-preview.gif" width="480" alt="Marine propeller: rotating views of the blades, hub, and separated internal components"></a></td>
    <td align="center"><a href="docs/assets/readme/aero-engine-blades.mp4"><img src="docs/assets/readme/aero-engine-blades-preview.gif" width="480" alt="Aero-engine blade rotor: front and rear views of the blade array, with an exploded view of the central components"></a></td>
  </tr>
  <tr>
    <td>Propeller blades, hub, and internal components.<br><a href="docs/assets/readme/marine-propeller.mp4">▶ Full video · 26 s · 1080p</a></td>
    <td>Blade array, rotor disk, and central components.<br><a href="docs/assets/readme/aero-engine-blades.mp4">▶ Full video · 26 s · 1080p</a></td>
  </tr>
</table>

### Robot anatomy and industrial lighting

Rotating, exploded, and reassembly views of robot components and three industrial light fixtures. Click either animated preview to open the full MP4.

<table>
  <tr>
    <th width="50%">Robot anatomy</th>
    <th width="50%">Industrial lighting</th>
  </tr>
  <tr>
    <td align="center"><a href="docs/assets/readme/robot-anatomy.mp4"><img src="docs/assets/readme/robot-anatomy-preview.gif" width="480" alt="Robot components: face structure, hand and foot joints, with rotating, exploded, and reassembly views"></a></td>
    <td align="center"><a href="docs/assets/readme/industrial-lighting.mp4"><img src="docs/assets/readme/industrial-lighting-preview.gif" width="480" alt="Three industrial light fixtures in rotating, exploded, and reassembly views"></a></td>
  </tr>
  <tr>
    <td>Face structure and articulated hand and foot assemblies.<br><a href="docs/assets/readme/robot-anatomy.mp4">▶ Full video · 4 s</a></td>
    <td>Three light fixtures with component and assembly views.<br><a href="docs/assets/readme/industrial-lighting.mp4">▶ Full video · 4 s</a></td>
  </tr>
</table>

### CadFlow Studio · Phone editing workflow

A recorded workflow in the separate CadFlow Studio app, using pi and GPT-6: select phone components, change the rear-cover color, adjust camera-ring metallicity and roughness, make the rear cover transparent, inspect internal components, and compare the result with the original model.

[![CadFlow Studio showing the edited transparent phone beside the original model](docs/assets/readme/cadflow-studio-phone.png)](docs/assets/readme/cadflow-studio-phone.mp4)

[▶ Watch the full Studio demo · 2 min 13 s · Chinese captions](docs/assets/readme/cadflow-studio-phone.mp4)

The recording demonstrates GLB material edits and viewport interactions; it does not recompute CAD/BREP geometry. Model files, edit scripts, and verification reports are saved as separate project artifacts. Long agent waits are omitted. See [recording details](docs/assets/readme/README.md#cadflow-studio-phone-workflow).


## 🧭 Why CadFlow

### A CAD boundary designed for agents

`Shape.describe()`, `Shape.validate()`, `Model.capabilities()`, `Model.preflight()`, and `Model.apply()` return structured, JSON-safe reports. An agent can reason about operation support, invalid topology, solid count, bounds, volume, and recovery hints instead of scraping arbitrary console output.

### Native geometry without leaking kernel objects

Python sees lightweight `(session_token, shape_id)` handles—not `TopoDS_Shape` instances crossing an ABI boundary. The C++ session owns geometry and performs expensive construction, boolean, tessellation, measurement, and exchange work close to OpenCascade.

### Editable and replayable engineering state

CadFlow supports direct session modeling, typed batch graphs, replayable Model JSON, semantic tags, source mapping, and lineage. The result remains inspectable Python and structured data rather than an opaque mesh-generation step.

### One path from model to artifact

The same package covers construction, topology inspection, BREP comparison, STEP/STL exchange, GLB preview, assemblies, and validated Scene archives. Modeling and delivery share the same geometry source of truth.

## 🚀 Quick start

```python
import cadflow as cad


with cad.Model() as model:
    plate = model.box(80, 50, 8)

    bore = model.cylinder(radius=6, height=12)
    bore = model.translate(bore, 20, 25, -2)
    part = model.cut(plate, bore)

    report = part.validate()
    if not report.ok:
        raise RuntimeError(report.to_dict())

    print(part.describe())
    part.export_step("mounting_plate.step")
    part.export_preview_glb("mounting_plate.glb")
```

`cadflow.Model` owns the native session, and every returned `cadflow.Shape` belongs to that session. The final shape can be queried, validated, tessellated, or exported without exposing OpenCascade objects to application code.

Use the API layer that matches the workflow:

| API | Best for |
| --- | --- |
| `cadflow.Model` / `cadflow.Shape` | Interactive construction, inspection, and export |
| `cadflow.Graph` | Typed multi-operation plans executed through one native call |
| Domain modules | Sketching, assemblies, Scene archives, serialization, inspection, and standard parts |
| `cadflow.compat` | The complete compatibility surface while native migration continues |

New integrations should begin with `cadflow.Model` or `cadflow.Graph` and use public domain modules for higher-level workflows.

## 🧰 Capabilities

| Area | Current scope |
| --- | --- |
| Solid modeling | Box, cylinder, sphere, cone, profiles, faces, extrude, revolve, loft, sweep, fillet, chamfer, and shell |
| Geometry operations | Exact OCCT booleans, rigid transforms, scale, sewing, shell-to-solid conversion, and subshape extraction |
| Curves and surfaces | Lines, arcs, splines, helices, Bezier surfaces, fitted B-spline surfaces, ruled/filling/Gordon surfaces, twisted sweeps, G2 blend surfaces, and curvature-continuous fillets |
| Sketch and context | Immutable coordinate frames, workplanes, declarative sketches, constraints, and `py-slvs` solving |
| Inspection | Volume, area, length, center of mass, distance, bounds, topology counts, normals, curvature, free boundaries, BREP comparison, G0/G1/G2 edge continuity, zebra and curvature maps, and surface quality checks |
| Exchange and preview | STEP import/export, planar-face DXF profiles, BREP/STL import, STL export, native mesh buffers, and validated triangle GLB previews |
| Product structure | Assemblies, connectors, constraint reports, semantic tags, source mapping, lineage, materials, and standard parts |
| Artifacts | Model JSON, strict replay, schema validation, and portable Scene archives containing renderable geometry and structured metadata |

Geometry-heavy operations increasingly run in the native C++ session. Constraints, assemblies, semantics, diagnostics, serialization, and other structured-data workflows intentionally remain in Python where moving them across the ABI would add complexity without removing a geometry bottleneck.

<a id="class-a-surfaces"></a>

### Class-A surfaces

A circular fillet is only tangent-continuous (G1): curvature jumps from the face's value to `1/R` at each trim line, which shows as a kink in reflections. `smooth_fillet` keeps the circular fillet's trim lines and topology but rebuilds every round, miter, and corner as a curvature-continuous (G2) surface, and the continuity report measures it.

```python
import cadflow as cad

with cad.Model() as model:
    cube = model.box(12.0, 12.0, 12.0)
    smooth = model.smooth_fillet(cube, 3.0)          # every edge, 3 mm setback
    levels = {edge["level"] for edge in smooth.continuity()["edges"]}
    print(levels, smooth.surface_quality()["issues"])   # {'G2'} []
```

<p align="center">
  <img src="docs/assets/readme/cadflow-smooth-fillet.png" width="80%" alt="Rounded 12 mm cube, OCCT circular fillet on the left and CadFlow smooth_fillet on the right. Top row: zebra stripes, which bend sharply at the circular fillet's trim lines and flow smoothly across the smooth fillet's. Bottom row: mean curvature, which jumps abruptly at the circular fillet's trim lines and spherical corners, and fades in gradually on the smooth fillet.">
</p>

| Case (measured with `Shape.continuity()`) | Circular fillet | `smooth_fillet` |
| --- | --- | --- |
| Box edge | G1, curvature 0 vs 1/R | G2 |
| Plane meets a B-spline side | G1, curvature 0.500 vs 0.141 | G2, 0.141 vs 0.141 |
| Box corner, three rounds | 9 G1 | 15 G2 |
| All 12 box edges | 48 G1 | 96 G2 |
| Triangular, pentagonal, and hexagonal prisms, all edges | G1 | all G2 |

`Model.blend_surface(face_a, edge_a, face_b, edge_b, continuity="G2")` bridges two face boundaries with a G2 blend, and `filling_surface` builds exact Coons patches from three or four boundary edges. The figure is reproduced by [`examples/cadflow_class_a_fillet.py`](examples/cadflow_class_a_fillet.py). The [class-A surfacing guide](docs/guides/class-a-surfacing.md) covers the method and current limits, and the [surface analysis guide](docs/guides/surface-analysis.md) covers the inspection tools.

<a id="roadmap"></a>

## 🗺️ Roadmap

CadFlow is under active development. Our planned work focuses on the following directions:

- [x] Cross-platform deployment: Windows x64, Linux x86_64, and macOS arm64.
- [ ] Open-source the companion agentic model, together with its training data and training code.
- [ ] Add CUDA acceleration.

## 🏗️ Architecture

<p align="center">
  <img src="docs/assets/readme/cadflow-native-boundary.svg" width="100%" alt="CadFlow ownership boundary: Python retains Model, Shape, Graph, and engineering workflows; calls and handles cross the C ABI to a C++ Session that owns native geometry, while facts and buffers return to Python.">
</p>

The primary path is: **Python frontend → stable C ABI → C++ Session / ShapeHandle → OpenCascade**. Higher-level orchestration remains in Python, while geometry ownership and compute-intensive work stay native.

<details>
<summary>End-to-end program, geometry, and artifact flow</summary>

<p align="center">
  <img src="docs/assets/readme/cadflow-overview.svg" width="100%" alt="A mechanism-focused overview of Python API calls and typed operation graphs converging on CadFlow's native geometry engine, producing engineering artifacts and returning structured feedback to the external caller.">
</p>

</details>

Read [ARCHITECTURE.md](ARCHITECTURE.md) for the framework model.

## 🤖 Agent workflows

CadFlow provides a stable execution and feedback boundary for CAD agents.

```text
natural-language task
        ↓
agent writes a Python modeling program
        ↓
CadFlow builds and inspects deterministic geometry
        ↓
structured diagnostics ──→ targeted source repair
        ↓
validated CAD / Scene artifact
```

The repository includes progressively disclosed [CAD Skills](skills/) for rigid-part modeling, flexible geometry, STEP/BREP reconstruction, validated export, and real-time preview. They give an agent task-specific workflows and exact API references without loading the entire CAD surface into every prompt.

**CadFlow-Harness** is a separate application built on this boundary. It adds an LLM harness, project workspaces, execution and repair loops, live progress, a browser viewer, and run records; CadFlow remains responsible for geometry, measurements, exchange, and Scene compilation.

> [!NOTE]
> [`agent_dsl/`](agent_dsl/) is an isolated experimental layer for a compact, stateful command protocol. It can significantly reduce token consumption during generation, and we will continue to improve it in future releases.

<p align="center">
  <img src="docs/assets/readme/cadflow-agent-dsl.svg" width="100%" alt="The optional experimental Agent DSL compiles incremental commands into revisioned model state, returns bounded JSON facts, and publishes revision-safe Scene previews. Rollback restores checkpoint content into a new revision rather than rewinding revision numbers.">
</p>

The DSL wrapper is not installed with the core SDK. Its checkpoints restore model content while revision numbers continue to advance; full Model JSON remains an explicit export. See the [Agent DSL documentation](agent_dsl/README.md).

## 📦 Installation

### Requirements

- Windows x64, Linux x86_64, or Apple Silicon macOS 12 and newer
- Python 3.10 through 3.13 on Linux; Windows x64 verified with CPython 3.12; Python 3.13 for macOS arm64 wheels
- For source builds: CMake 3.16 or newer and a C++17 compiler
- Source-build toolchains: MSVC x64 and matching OCCT import libraries on Windows; Python development headers on Linux; Xcode Command Line Tools on macOS

### Windows x64 deployment

The Windows build has been verified locally with CPython 3.12 x64 and OCCT 7.9.3,
including native modeling and STEP/STL/GLB/DXF export. Install a Windows wheel
that matches your Python version and architecture. With the built wheel
`cadflow-0.2.0-cp312-cp312-win_amd64.whl` in the current directory, run in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install .\cadflow-0.2.0-cp312-cp312-win_amd64.whl
.\.venv\Scripts\python.exe -c "import cadflow; s = cadflow.NativeSession(); print(s.version); s.close()"
```

The backend version should contain `occt-7.9.3`. A prebuilt wheel does not require
a compiler at runtime. The Windows wheel above is a locally validated build;
it is not currently distributed by this repository's release workflow.

### Linux and macOS source builds

On Ubuntu or Debian:

```bash
sudo apt update
sudo apt install build-essential cmake python3-dev python3-venv
```

`python3-venv` provides the virtual-environment support used below.

On macOS, install Xcode Command Line Tools and make CMake available. Homebrew is
one option for CMake, but is not required:

```bash
xcode-select --install
brew install cmake
```

Clone the repository and install the OpenCascade runtime before building CadFlow:

```bash
git clone https://github.com/yhz5613813/CadFlow.git
cd CadFlow

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip setuptools wheel
python -m pip install "cadquery-ocp==7.9.3.1"
python -m pip install --no-build-isolation .
```

Installing `cadquery-ocp` first exposes the matching OpenCascade 7.9.3 headers and shared libraries to CMake. `--no-build-isolation` allows the source build to discover them in the active environment.

Verify the Python package and compiled backend:

```bash
python - <<'PY'
import cadflow

with cadflow.Model() as model:
    box = model.box(2, 3, 4)
    print("CadFlow", cadflow.__version__, "box volume:", box.volume)
PY
```

The expected volume is `24.0`.

For PNG rendering and image inspection, install the optional runtime tools:

```bash
python -m pip install vtk pillow
```

## 🗂️ Repository map

```text
CadFlow/
├── python/cadflow/          Public Python frontend and domain facades
├── python/cadflow/_engine/  Bundled complete Python feature layer
├── native/                  C++17 session, kernel, exchange, and graph runtime
├── scene-contract/          Cross-language Scene schemas and validators
├── skills/                  Agent-oriented CAD workflows and API references
├── examples/                Parts, assemblies, flexible models, and reconstructions
├── docs/                    Architecture, guides, and generated API documentation
├── agent_dsl/               Optional experimental stateful Agent wrapper
└── tests/                   Native, packaging, compatibility, and workflow tests
```

Start exploring with:

- [Modern Python frontend](docs/guides/modern-frontend.md)
- [Architecture and native ownership](ARCHITECTURE.md)
- [Native migration matrix](MIGRATION_MATRIX.md)
- [Engineering guides](docs/guides/)
- [API reference](docs/api/)
- [Standard parts](docs/stdlib/)
- [Flexible modeling](docs/flexible-modeling.md)
- [Examples](examples/)
- [Scene Contract](scene-contract/)

## 🧪 Build and test

For contributors working on the native backend, use the source-build environment
above with its virtual environment active. Install the test, visualization, and
packaging dependencies before building and running the regression suite:

```bash
python -m pip install --no-build-isolation ".[test,inspect]" build vtk pillow
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j2
python -m pytest -q
python -m build --wheel --no-isolation
```

The default build uses matching OCCT 7.9.3 headers and libraries when available. A macOS build requires CPython 3.13, Apple Silicon, and fails if the matching OCCT installation is missing instead of silently producing a fallback wheel. Use `-DCADFLOW_USE_OCCT=OFF` for an explicit analytic fallback or `-DCADFLOW_WITH_STEP=OFF` for a smaller native build without STEP writing. The compatibility STEP API remains available through `cadflow.compat`.

For 2D manufacturing, select a planar face and export its outer boundary and
holes with `face.export_dxf("profile.dxf")`. See the
[DXF machining-profile guide](docs/guides/dxf-profile-export.md) for the output
contract and validation requirements.

Built wheels contain `libcadflow_core`, the stable public header under `cadflow/include/`, and platform-relative runtime paths to OCCT libraries supplied by `cadquery-ocp`. On macOS, wheel builds default to arm64 and deployment target 12.0. Set `CADFLOW_CORE_LIBRARY` only when deliberately using an externally built core.

## 🙏 Thanks

CadFlow is built on [Open CASCADE Technology (OCCT)](https://dev.opencascade.org/), which provides its robust CAD geometry foundation. We also thank the [SimpleCADAPI](https://github.com/NiJingzhe/SimpleCADAPI) project for its open-source work and inspiration.

## ✉️ Contact

Email: [yihongzhu23@mails.ucas.ac.cn](mailto:yihongzhu23@mails.ucas.ac.cn)

WeChat:

<img src="docs/assets/wechat-contact.jpg" width="320" alt="WeChat contact QR code">

## 📄 License

CadFlow is available under the [MIT License](LICENSE). See [NOTICE-OCCT.md](NOTICE-OCCT.md) for OpenCascade notices.
