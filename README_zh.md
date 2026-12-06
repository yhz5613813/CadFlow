<p align="center">
  <img src="docs/assets/cadflow-logo.png" width="168" alt="CadFlow logo">
</p>

<h1 align="center">CadFlow</h1>

<p align="center">
  <strong>面向智能体的 CAD 基础设施</strong>
</p>

<p align="center">
  提供一个Agentic CAD Infra框架，构建可编程几何、获取结构化反馈
</p>

<p align="center">
  <sub>由 Coserve AI 开发</sub><br>
  <img src="docs/assets/coserve-ai-logo.png" width="220" alt="Coserve AI">
</p>

<p align="center">
  <a href="https://www.python.org/"><img alt="Python 3.10–3.13" src="https://img.shields.io/badge/Python-3.10--3.13-3776AB?logo=python&logoColor=white"></a>
  <img alt="C++ 17" src="https://img.shields.io/badge/C++-17-00599C?logo=cplusplus&logoColor=white">
  <img alt="OpenCascade 7.9.3" src="https://img.shields.io/badge/OpenCascade-7.9.3-334155">
  <img alt="支持 Windows x64、Linux x86-64 和 macOS arm64" src="https://img.shields.io/badge/Platforms-Windows%20x64%20%7C%20Linux%20x86--64%20%7C%20macOS%20arm64-555555">
  <a href="http://119.28.82.252/"><img alt="在线文档" src="https://img.shields.io/badge/Docs-Online-2563EB?logo=readthedocs&logoColor=white"></a>
  <a href="https://github.com/zion-zion-zion/CadFlow-Harness"><img alt="CadFlow-Harness 仓库" src="https://img.shields.io/badge/CadFlow--Harness-GitHub-181717?logo=github&logoColor=white"></a>
  <a href="LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-0F766E"></a>
  <img alt="Version 0.2.0" src="https://img.shields.io/badge/Version-0.2.0-2563EB">
  <img alt="Status Alpha" src="https://img.shields.io/badge/Status-Alpha-F59E0B">
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README_zh.md">简体中文</a>
</p>

<p align="center">
  <a href="#latest-news">📰 最新动态</a> ·
  <a href="#demo-videos">🎬 视频演示</a> ·
  <a href="#why-cadflow">🧭 核心优势</a> ·
  <a href="#quick-start">🚀 快速开始</a> ·
  <a href="#capabilities">🧰 能力概览</a> ·
  <a href="#roadmap">🗺️ 未来规划</a> ·
  <a href="#architecture">🏗️ 系统架构</a> ·
  <a href="#agent-workflows">🤖 Agent 工作流</a>
</p>

---

<a id="latest-news"></a>

## 📰 最新动态

### 2026-11-24 · A 级曲面：G2 桥接曲面与曲率连续圆角

- 新增曲面分析：`Shape.continuity()` 把每条公共边判定为 G0/G1/G2，另有曲率图、斑马纹渲染和 `surface_quality()` 质量诊断。
- 新增 `Model.smooth_fillet(...)`，生成曲率连续（G2）的圆角，多个圆角相交的顶点处生成 n 边角区补面；新增 `Model.blend_surface(...)`，在两个面之间生成 G0/G1/G2 桥接曲面。详见下文 [A 级曲面](#class-a-surfaces)。

### 2026-09-03 · v0.2.0 - 经过验证的二维加工 DXF 工作流

- 新增原生 `Shape.export_dxf(...)` 平面面导出能力，支持闭合外轮廓和内轮廓、毫米单位、直线与圆弧的精确保留、基于可配置弦距容差目标的自适应近似，以及原子文件替换。
- 阅读 [DXF 加工轮廓指南](docs/guides/dxf-profile-export.md)，了解 API 约定和完整验证流程。

CadFlow 是面向**程序化建模与几何驱动智能体**的 CAD SDK。CadFlow 不是 Text-to-3D 模型，也不是 LLM 应用。它是这些系统下方的确定性 Agentic CAD Infra：Python 程序或智能体描述建模意图，CadFlow 构建并测量几何，将可操作的事实反馈给调用方。

<a id="demo-videos"></a>

## 🎬 视频演示

使用 CadFlow 在本地构建的两个模型：灵巧手与手机。点击动图预览可打开完整分辨率的 MP4 视频。

<table>
  <tr>
    <th width="50%">AUREL HAND R1 · 灵巧手</th>
    <th width="50%">AUREL ONE · 手机</th>
  </tr>
  <tr>
    <td align="center"><a href="docs/assets/readme/aurel-hand-r1.mp4"><img src="docs/assets/readme/aurel-hand-r1.gif" width="100%" alt="AUREL HAND R1 灵巧手：结构旋转观察、手指屈伸与抓握姿态演示"></a></td>
    <td align="center"><a href="docs/assets/readme/aurel-one.mp4"><img src="docs/assets/readme/aurel-one.gif" width="100%" alt="AUREL ONE 手机：外观、内部组件、拆解视图与主板细节演示"></a></td>
  </tr>
  <tr>
    <td>展示关节运动、手指屈伸与抓握姿态。<br><a href="docs/assets/readme/aurel-hand-r1.mp4">▶ 完整视频 · 25.8 秒 · 1080p</a></td>
    <td>展示外观设计、内部布局、拆解视图与主板细节。<br><a href="docs/assets/readme/aurel-one.mp4">▶ 完整视频 · 27.2 秒 · 1080p</a></td>
  </tr>
</table>

### 船舶螺旋桨与航空发动机叶片

展示船舶螺旋桨装配体与航空发动机叶轮的旋转视图和拆解细节。点击动图预览可打开完整分辨率的 MP4 视频。

<table>
  <tr>
    <th width="50%">船舶螺旋桨</th>
    <th width="50%">航空发动机叶轮</th>
  </tr>
  <tr>
    <td align="center"><a href="docs/assets/readme/marine-propeller.mp4"><img src="docs/assets/readme/marine-propeller-preview.gif" width="480" alt="船舶螺旋桨：旋转展示桨叶、轮毂和拆分的内部组件"></a></td>
    <td align="center"><a href="docs/assets/readme/aero-engine-blades.mp4"><img src="docs/assets/readme/aero-engine-blades-preview.gif" width="480" alt="航空发动机叶轮：叶片阵列的正反面视图及中心组件拆解展示"></a></td>
  </tr>
  <tr>
    <td>展示桨叶、轮毂及内部组件。<br><a href="docs/assets/readme/marine-propeller.mp4">▶ 完整视频 · 26 秒 · 1080p</a></td>
    <td>展示叶片阵列、轮盘及中心组件。<br><a href="docs/assets/readme/aero-engine-blades.mp4">▶ 完整视频 · 26 秒 · 1080p</a></td>
  </tr>
</table>

### 机器人结构与工业灯具

展示机器人部件和三款工业灯具的旋转、分解与回装过程。点击动图预览可打开完整 MP4 视频。

<table>
  <tr>
    <th width="50%">机器人结构</th>
    <th width="50%">工业灯具</th>
  </tr>
  <tr>
    <td align="center"><a href="docs/assets/readme/robot-anatomy.mp4"><img src="docs/assets/readme/robot-anatomy-preview.gif" width="480" alt="机器人面部骨架、手足关节的旋转、分解与回装演示"></a></td>
    <td align="center"><a href="docs/assets/readme/industrial-lighting.mp4"><img src="docs/assets/readme/industrial-lighting-preview.gif" width="480" alt="三款工业灯具的旋转、分解与回装演示"></a></td>
  </tr>
  <tr>
    <td>展示面部骨架与手足关节装配结构。<br><a href="docs/assets/readme/robot-anatomy.mp4">▶ 完整视频 · 4 秒</a></td>
    <td>展示三款灯具的部件与装配细节。<br><a href="docs/assets/readme/industrial-lighting.mp4">▶ 完整视频 · 4 秒</a></td>
  </tr>
</table>

### CadFlow Studio · 手机编辑工作流

在独立的 CadFlow Studio 应用中，通过 pi 和 GPT-6 实际操作：选择手机零部件、修改后盖颜色、调整摄像头装饰环的金属度与粗糙度、设置后盖透明度、查看内部组件，并将修改结果与原始模型并排对比。

[![CadFlow Studio 中修改后的透明手机与原始模型并排对比](docs/assets/readme/cadflow-studio-phone.png)](docs/assets/readme/cadflow-studio-phone.mp4)

[▶ 观看 Studio 完整演示 · 2 分 13 秒 · 中文字幕](docs/assets/readme/cadflow-studio-phone.mp4)

本视频展示 GLB 材质编辑和视口交互，未重新计算 CAD/BREP 几何。模型文件、修改脚本和验证报告均作为独立项目文件保存，视频已剪去较长的 Agent 等待过程。详见[录制说明](docs/assets/readme/README.md#cadflow-studio-phone-workflow)。


<a id="why-cadflow"></a>

## 🧭 为什么选择 CadFlow

### 为智能体设计的 CAD 执行边界

`Shape.describe()`、`Shape.validate()`、`Model.capabilities()`、`Model.preflight()` 和 `Model.apply()` 返回结构化、JSON-safe 的报告。智能体可以直接判断操作支持情况、无效拓扑、实体数量、包围盒、体积和修复建议，而不必解析不稳定的控制台文本。

### 原生几何计算，不泄漏内核对象

Python 侧只持有轻量的 `(session_token, shape_id)` 句柄，不会让 `TopoDS_Shape` 跨越 ABI 边界。C++ Session 管理几何对象，并在靠近 OpenCascade 的位置完成构造、布尔运算、三角化、测量和数据交换等高成本操作。

### 可编辑、可重放的工程状态

CadFlow 同时支持直接 Session 建模、类型化批处理图、可重放 Model JSON、语义标签、来源映射和谱系记录。最终结果保留为可检查的 Python 程序和结构化数据，而不是一次不透明的网格生成过程。

### 从建模到交付的一体化路径

同一个软件包覆盖几何构造、拓扑检查、BREP 对比、STEP/STL 交换、GLB 预览、装配和经过验证的 Scene 归档。建模、验证与交付共享同一个几何事实来源。

<a id="quick-start"></a>

## 🚀 快速开始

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

`cadflow.Model` 管理原生 Session，返回的每个 `cadflow.Shape` 都归属于该 Session。应用代码无需接触 OpenCascade 对象，即可查询、验证、三角化或导出最终 Shape。

根据工作流选择合适的 API 层：

| API | 适用场景 |
| --- | --- |
| `cadflow.Model` / `cadflow.Shape` | 交互式构造、检查与导出 |
| `cadflow.Graph` | 通过一次原生调用执行类型化的多操作计划 |
| 领域模块 | 草图、装配、Scene 归档、序列化、检查和标准件 |
| `cadflow.compat` | 原生迁移期间保持完整兼容功能面 |

新的集成应优先从 `cadflow.Model` 或 `cadflow.Graph` 开始，并通过公开领域模块使用更高层工作流。

<a id="capabilities"></a>

## 🧰 能力概览

| 领域 | 当前能力 |
| --- | --- |
| 实体建模 | 长方体、圆柱、球体、圆台、轮廓、面、拉伸、旋转、放样、扫掠、圆角、倒角和抽壳 |
| 几何操作 | 精确 OCCT 布尔运算、刚体变换、缩放、缝合、壳转实体和子形状提取 |
| 曲线与曲面 | 直线、圆弧、样条、螺旋线、Bezier 曲面、拟合 B-spline 曲面、直纹/填充/Gordon 曲面、扭转扫掠、G2 桥接曲面和曲率连续圆角 |
| 草图与上下文 | 不可变坐标系、工作平面、声明式草图、约束和 `py-slvs` 求解 |
| 几何检查 | 体积、面积、长度、质心、距离、包围盒、拓扑计数、法向、曲率、自由边界、BREP 对比、G0/G1/G2 边连续性、斑马纹与曲率图和曲面质量检查 |
| 数据交换与预览 | STEP 导入导出、平面面 DXF 加工轮廓、BREP/STL 导入、STL 导出、原生网格缓冲区和经过验证的三角形 GLB 预览 |
| 产品结构 | 装配、连接器、约束报告、语义标签、来源映射、谱系、材料和标准件 |
| 结构化产物 | Model JSON、严格重放、Schema 验证，以及包含可渲染几何和结构化元数据的便携式 Scene 归档 |

几何密集型操作正逐步迁移到原生 C++ Session。约束、装配、语义、诊断、序列化和其他结构化数据工作流则有意保留在 Python：将它们迁移到 ABI 另一侧只会增加复杂度，并不能消除几何计算瓶颈。

<a id="class-a-surfaces"></a>

### A 级曲面

普通圆角只有切线连续（G1）：在每条修剪线处，曲率从相邻面的值突跳到 `1/R`，在反光里表现为折痕。`smooth_fillet` 保留普通圆角的修剪线和拓扑，但把每个圆角面、斜接和角区都重建为曲率连续（G2）曲面，并由连续性报告实测验证。

```python
import cadflow as cad

with cad.Model() as model:
    cube = model.box(12.0, 12.0, 12.0)
    smooth = model.smooth_fillet(cube, 3.0)          # 全部棱，倒圆距离 3 mm
    levels = {edge["level"] for edge in smooth.continuity()["edges"]}
    print(levels, smooth.surface_quality()["issues"])   # {'G2'} []
```

<p align="center">
  <img src="docs/assets/readme/cadflow-smooth-fillet.png" width="80%" alt="12 mm 立方体全部棱倒圆，左为 OCCT 普通圆角，右为 CadFlow smooth_fillet。上排为斑马纹：普通圆角的条纹在修剪线处急折，smooth_fillet 的条纹平滑穿过。下排为平均曲率：普通圆角在修剪线和球面角处曲率突变，smooth_fillet 则逐渐过渡。">
</p>

| 情况（用 `Shape.continuity()` 实测） | 普通圆角 | `smooth_fillet` |
| --- | --- | --- |
| 盒子一条棱 | G1，曲率 0 对 1/R | G2 |
| 平面与 B-spline 侧面相交 | G1，曲率 0.500 对 0.141 | G2，0.141 对 0.141 |
| 盒子一个角，三个圆角相交 | 9 处 G1 | 15 处 G2 |
| 盒子全部 12 条棱 | 48 处 G1 | 96 处 G2 |
| 三棱柱、五棱柱、六棱柱，全部棱 | G1 | 全部 G2 |

`Model.blend_surface(face_a, edge_a, face_b, edge_b, continuity="G2")` 在两个面的边界之间生成 G2 桥接曲面；`filling_surface` 用三条或四条边界边生成精确的 Coons 补面。上图可由 [`examples/cadflow_class_a_fillet.py`](examples/cadflow_class_a_fillet.py) 复现。方法与当前限制见 [A 级曲面构造指南](docs/guides/class-a-surfacing.md)，检查工具见 [曲面分析指南](docs/guides/surface-analysis.md)。

<a id="roadmap"></a>

## 🗺️ 未来规划

CadFlow 正在持续开发。后续工作将重点围绕以下方向展开：

- [x] 支持跨平台部署：Windows x64、Linux x86_64 和 macOS arm64。
- [ ] 开源配套的 Agentic Model，以及对应的训练数据和训练代码。
- [ ] 支持 CUDA 加速。

<a id="architecture"></a>

## 🏗️ 系统架构

<p align="center">
  <img src="docs/assets/readme/cadflow-native-boundary.svg" width="100%" alt="CadFlow 所有权边界：Python 保留 Model、Shape、Graph 和工程工作流；调用与句柄经 C ABI 进入拥有原生几何的 C++ Session，几何事实和缓冲区返回 Python。">
</p>

核心路径为：**Python 前端 → 稳定 C ABI → C++ Session / ShapeHandle → OpenCascade**。高层编排保留在 Python，几何所有权和计算密集型任务则留在原生层。

<details>
<summary>展开查看程序、几何与交付物的完整流程</summary>

<p align="center">
  <img src="docs/assets/readme/cadflow-overview.svg" width="100%" alt="机制总览：Python API 调用与类型化操作图汇入 CadFlow 原生几何引擎，输出工程产物，并将结构化反馈返回外部调用方。">
</p>

</details>

如需了解框架模型，请阅读 [ARCHITECTURE.md](ARCHITECTURE.md)。

<a id="agent-workflows"></a>

## 🤖 Agent 工作流

CadFlow 为 CAD 智能体提供稳定的执行与反馈边界。

```text
自然语言 CAD 任务
        ↓
智能体编写 Python 建模程序
        ↓
CadFlow 构建并检查确定性几何
        ↓
结构化诊断 ──→ 有针对性的源码修复
        ↓
经过验证的 CAD / Scene 产物
```

仓库提供按需展开的 [CAD Skills](skills/)，覆盖刚性零件建模、柔性几何、STEP/BREP 重建、验证导出和实时预览。智能体可以只加载当前任务需要的工作流和准确 API 参考，而不必在每次提示中塞入完整 CAD 手册。

**CadFlow-Harness** 是基于这一边界构建的独立上层应用。它提供 LLM Harness、项目工作区、执行与修复循环、实时进度、浏览器 Viewer 和运行记录；CadFlow 则负责几何、测量、数据交换和 Scene 编译。

> [!NOTE]
> [`agent_dsl/`](agent_dsl/) 是用于紧凑有状态指令协议的隔离实验层，它可以大幅度减少生成过程的token消耗，我们将在后续版本逐步优化。

<p align="center">
  <img src="docs/assets/readme/cadflow-agent-dsl.svg" width="100%" alt="可选的实验性 Agent DSL 将增量指令编译为带版本的模型状态，返回有界 JSON 事实，并发布版本安全的 Scene 预览；回滚将检查点内容恢复为新版本，不会让版本号倒退。">
</p>

DSL 封装不随核心 SDK 安装。检查点恢复模型内容时，版本号仍继续递增；完整 Model JSON 需要显式导出。详见 [Agent DSL 文档](agent_dsl/README.md)。

## 📦 安装

### 环境要求

- Windows x64、Linux x86_64，或运行 macOS 12 及更高版本的 Apple Silicon Mac
- Linux 支持 Python 3.10 至 3.13；Windows x64 已使用 CPython 3.12 验证；macOS arm64 wheel 使用 Python 3.13
- 源码构建需要 CMake 3.16 或更高版本，以及支持 C++17 的编译器
- 源码构建工具链：Windows 使用 MSVC x64 和匹配的 OCCT 导入库；Linux 需要 Python 开发头文件；macOS 需要 Xcode Command Line Tools

### Windows x64 部署

Windows 构建已在 CPython 3.12 x64 与 OCCT 7.9.3 环境中完成本地验证，覆盖原生建模与 STEP/STL/GLB/DXF 导出。安装时请使用与 Python 版本及架构匹配的 Windows wheel。将已构建的 `cadflow-0.2.0-cp312-cp312-win_amd64.whl` 放在当前目录，然后在 PowerShell 中运行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install .\cadflow-0.2.0-cp312-cp312-win_amd64.whl
.\.venv\Scripts\python.exe -c "import cadflow; s = cadflow.NativeSession(); print(s.version); s.close()"
```

后端版本应包含 `occt-7.9.3`。使用预编译 wheel 运行时不需要编译器。上述 Windows wheel 已在本地验证，目前尚未通过仓库的发布工作流分发。

### Linux 与 macOS 源码构建

Ubuntu 或 Debian 用户可以执行：

```bash
sudo apt update
sudo apt install build-essential cmake python3-dev python3-venv
```

`python3-venv` 提供下文创建虚拟环境所需的支持。

在 macOS 上，需要安装 Xcode Command Line Tools 并确保 CMake 可用。Homebrew
可以用来安装 CMake，但不是硬性依赖：

```bash
xcode-select --install
brew install cmake
```

克隆仓库，并在构建 CadFlow 前安装 OpenCascade 运行时：

```bash
git clone https://github.com/yhz5613813/CadFlow.git
cd CadFlow

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip setuptools wheel
python -m pip install "cadquery-ocp==7.9.3.1"
python -m pip install --no-build-isolation .
```

先安装 `cadquery-ocp`，可以让 CMake 找到匹配的 OpenCascade 7.9.3 头文件和共享库。`--no-build-isolation` 允许源码构建发现当前环境中的这些文件。

验证 Python 包和编译后的后端：

```bash
python - <<'PY'
import cadflow

with cadflow.Model() as model:
    box = model.box(2, 3, 4)
    print("CadFlow", cadflow.__version__, "box volume:", box.volume)
PY
```

预期体积为 `24.0`。

如需 PNG 渲染和图片检查，请安装可选运行时工具：

```bash
python -m pip install vtk pillow
```


## 🗂️ 仓库结构

```text
CadFlow/
├── python/cadflow/          公开 Python 前端与领域 Facade
├── python/cadflow/_engine/  内置的完整 Python 功能层
├── native/                  C++17 Session、几何内核、数据交换与计算图运行时
├── scene-contract/          跨语言 Scene Schema 与验证器
├── skills/                  面向 Agent 的 CAD 工作流与 API 参考
├── examples/                零件、装配、柔性模型与重建示例
├── docs/                    架构、指南与自动生成的 API 文档
├── agent_dsl/               可选的实验性有状态 Agent 封装
└── tests/                   原生、打包、兼容性与工作流测试
```

推荐从以下内容开始探索：

- [现代 Python 前端](docs/guides/modern-frontend.md)
- [架构与原生所有权](ARCHITECTURE.md)
- [原生迁移矩阵](MIGRATION_MATRIX.md)
- [工程指南](docs/guides/)
- [API 参考](docs/api/)
- [标准件](docs/stdlib/)
- [柔性建模](docs/flexible-modeling.md)
- [示例](examples/)
- [Scene Contract](scene-contract/)

## 🧪 构建与测试

开发原生后端时，请先按上文准备源码构建环境并激活虚拟环境，再安装测试、
可视化和打包依赖，然后构建并运行回归测试：

```bash
python -m pip install --no-build-isolation ".[test,inspect]" build vtk pillow
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j2
python -m pytest -q
python -m build --wheel --no-isolation
```

默认构建会在可用时使用匹配的 OCCT 7.9.3 头文件和库。macOS 构建要求 Apple Silicon、Python 3.13；缺少匹配的 OCCT 时会直接失败，不会静默生成 fallback wheel。使用 `-DCADFLOW_USE_OCCT=OFF` 可以显式构建解析式 fallback；使用 `-DCADFLOW_WITH_STEP=OFF` 可以生成不包含原生 STEP 写入功能的较小构建。完整的兼容 STEP API 仍可通过 `cadflow.compat` 使用。

二维加工时，先选中一个平面面，再通过
`face.export_dxf("profile.dxf")` 导出外轮廓和孔。输出约定和检查方法见
[DXF 加工轮廓指南](docs/guides/dxf-profile-export.md)。

构建生成的 wheel 包含 `libcadflow_core`、`cadflow/include/` 下的稳定公共头文件，以及指向 `cadquery-ocp` 所提供 OCCT 动态库的平台相对运行时路径。macOS wheel 默认构建为 arm64，并以 macOS 12.0 为最低部署目标。只有明确使用外部编译的核心库时，才需要设置 `CADFLOW_CORE_LIBRARY`。

## 🙏 致谢

CadFlow 基于 [Open CASCADE Technology（OCCT）](https://dev.opencascade.org/) 构建，感谢其提供稳健的 CAD 几何基础；同时感谢 [SimpleCADAPI](https://github.com/NiJingzhe/SimpleCADAPI) 项目的开源工作与启发。

## ✉️ 联系方式

邮箱：[yihongzhu23@mails.ucas.ac.cn](mailto:yihongzhu23@mails.ucas.ac.cn)

微信：

<img src="docs/assets/wechat-contact.jpg" width="320" alt="微信联系人二维码">

## 📄 许可证

CadFlow 采用 [MIT License](LICENSE)。OpenCascade 相关声明见 [NOTICE-OCCT.md](NOTICE-OCCT.md)。
