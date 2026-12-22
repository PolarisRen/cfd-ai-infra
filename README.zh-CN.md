# CFDAutoPipe

[English](README.md) | [简体中文](README.zh-CN.md)

**一个确定性的本地 CFD 工作流工具包：配置校验、方案规划、运行记录、结构化结果、报告导出、文档规范化、社区问题/配方库，以及只读工作台。**

CFDAutoPipe 把数值工作流尽量显式化：先校验输入、生成可审阅的方案；重计算只在用户明确批准后执行；记录实际发生了什么；再导出可追溯的结果。外部助手可以通过 MCP 接口协调工作流，而核心本身不内嵌 LLM 或聊天服务。

## 包含什么

- **确定性执行辅助**：配置校验、规划、网格/求解器适配、运行快照、结构化结果和报告导出。
- **只读工作台 API/UI**：用于查看运行记录与证据，包括 `integrations/dsh/cfd-workbench-public/` 下的公开工作台 UI 插件（悬停帮助、公式解释、运行进度、知识/预检和实时流场观察）。
- **离线工程辅助**：边界层第一层网格高度估算、能力探测、工作流指南和 field-watch 辅助。
- **MCP 集成入口**：外部助手默认调用只读工具，重计算前必须请求用户明确批准。
- **社区问题与配方库**（`knowledge/problems/`、`knowledge/recipes/`）：带 JSON Schema、贡献模板、GitHub Issue 表单和离线校验器。种子卡目前是草案/提案，请以每张卡的状态和说明为准。示例几何 STL 二进制文件不随仓库分发，只包含它们的程序化生成问题与配方卡。
- **文档规范化与模板**（`cfdautopipe/case_documents.py`、`templates/documents/`）：只读分类、安全命名、元数据抽取和清单校验；不会启动 Office、浏览器或求解器。
- **离线测试与小示例**：不需要运行中的 Fluent 会话即可执行。

## 重要边界

- 真实网格划分或求解需要本机已授权安装的 ANSYS，并且必须得到用户明确批准。本仓库不再分发 ANSYS 软件、许可证文件或商业求解器输出。
- 离线估算、相邻 CFD 参考和社区卡片都不是实验验证。请始终阅读结果中的收敛性、不确定性和适用性说明；未经验证的贡献不得标记为 `verified`。
- 不要把涉密、私有、个人或第三方受版权保护的材料上传到 Issue、Pull Request 或仓库。详见 [CONTRIBUTING.md](CONTRIBUTING.md) 和 [SECURITY.md](SECURITY.md)。
- 项目仍在积极开发中；在正式版本发布前接口可能变化。

## 环境要求

- Python 3.10 或更高版本（主要测试平台为 Windows）。
- 核心依赖：PyYAML、NumPy、NiceGUI（见 `pyproject.toml`）。
- 可选 extras：`.[ansys]`、`.[prime]`、`.[mechanical]`、`.[mcp]`、`.[report]`、`.[viz]`、`.[dev]`（仅 pytest/ruff 等开发工具，不含 ANSYS 包）。ANSYS 相关包需要单独授权的本机安装，不随仓库分发。
- 文档元数据抽取可选使用 `python-docx`、`pypdf` 或 `PyPDF2`（如果已安装）；缺少这些包时会优雅降级。
- 公开 UI 插件是其宿主运行时使用的浏览器模块，不需要额外构建步骤或 JavaScript 包。其隔离浏览器 QA 使用本机 Node.js、Microsoft Edge 和 React 运行时（不随源码树分发）。
- **依赖版本说明（截至 2026-12-22）**：PyFluent 最新版本是 `ansys-fluent-core` **0.45.1**，要求 Python ≥3.12。本项目当前锁定 **0.42.1**（已针对 Fluent 2025 R1 验证）；在当前 Python 3.11 环境下，可安装的最高版本是 **0.43.1**。PyWorkbench（`ansys-workbench-core`）最新为 **0.15.0**（要求 Python ≥3.12），目前不是本项目的运行依赖。升级前应单独做兼容性回归。

## 快速开始

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .

# 只读环境探测与 dry-run 方案
.\.venv\Scripts\python.exe -m cfdautopipe detect
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples/pipe_flow.yaml

# 离线校验社区问题/配方库
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci

# 可选：审阅方案并明确批准后，才运行算例
.\.venv\Scripts\python.exe -m cfdautopipe run examples/pipe_flow.yaml
```

MCP 服务器入口为 `cfdautopipe-mcp`（先安装 `mcp` extra）。`examples/pipe_flow.yaml` 需要用户自行提供 CAD 文件；详见示例注释和包内配置参考。

### 无 ANSYS 开发（显式 fake 后端）

在没有 ANSYS 的机器上做缺陷修复、UI/CLI/MCP 调试与 CI，可只安装核心依赖与 `dev` extra（`pip install -e ".[dev]"`），并显式选择确定性的 fake 后端：

```powershell
python -m cfdautopipe run case.yaml --backend mock   # 或 --backend fake
$env:CFDAUTOPIPE_SOLVER_BACKEND = "fake"              # WebUI/MCP 子进程同样适用
python scripts/dev_env.py --print                     # 集中设置 .tmp/ 隔离开发路径
python scripts/dev_env.py --webui                     # 以 fake 后端启动工作台
python scripts/dev_env.py --run-yaml case.yaml --auto-mesh
python -u scripts/run_all_tests.py --jobs 4           # unit + fake-integration 层
```

`auto` 永远不会解析到 fake；无 ANSYS 时仍返回 `need_install`。模拟运行在快照、结果、报告、运行历史、工作台与任务进度中统一标记 `simulated` / `backend=fake`，并默认写入 `.tmp/` 隔离路径。fake 只验证编排与数据契约，不保证物理数值精度。完整指南（场景矩阵、覆盖范围、真实 Fluent 发版冒烟清单与 CI 分层）见 [docs/开发环境_无ANSYS.md](docs/开发环境_无ANSYS.md)。

## 仓库结构

| 路径 | 用途 |
|---|---|
| `cfdautopipe/` | 核心库、适配器、校验、快照、报告、文档辅助与 MCP 接口 |
| `webui/` | 只读工作台 UI 与 API |
| `integrations/dsh/cfd-workbench-public/` | 公开只读工作台 UI 插件变体 |
| `examples/` | 小示例配置（示例 STL 几何二进制文件不随仓库分发） |
| `cases/`、`templates/` | 通用算例索引/Schema，以及项目、问题、配方和文档模板 |
| `knowledge/problems/`、`knowledge/recipes/` | 社区问题与配方卡、Schema 和目录 |
| `docs/` | 公开技术参考、贡献与上传指南 |
| `tests/` | 离线单元与集成测试（本地求解器夹具不随仓库分发） |
| `scripts/` | 精选工具和离线校验脚本 |
| `.github/` | Issue/PR 模板，以及尚未启用的校验工作流草案 |

## 开发检查

```powershell
.\.venv\Scripts\python.exe -u scripts\run_all_tests.py
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
```

离线测试运行器会并发执行随仓库提供的 `tests/test_*.py`，并在 `output/` 下写出机器可读记录（该目录被 Git 忽略）。测试文件用 `# layer: unit|fake-integration|real-solver` 声明层级，默认只运行 `unit + fake-integration`；脚本可用退出码 77 显式记录跳过（缺少可选依赖或真实求解器包）。部分测试是需显式开启的慢测，或需要可选依赖/本地求解器夹具；前置条件不满足时会跳过。本仓库没有测试会在未显式选择的情况下启动求解器。详见 [docs/开发环境_无ANSYS.md](docs/开发环境_无ANSYS.md)。

## 安全

不要提交真实的 API key、token、cookie、私钥、个人绝对路径、主机名或私有运行日志。漏洞请按 [SECURITY.md](SECURITY.md) 中的方式私下报告。

## 许可证

Copyright (C) 2026 PolarisRen。

**代码与脚本**是自由软件：你可以依据 **GNU General Public License**（由 Free Software Foundation 发布，版本 3，或你选择的任何更高版本）的条款重新分发和/或修改它（SPDX：`GPL-3.0-or-later`）。它按“现状”提供，不附带任何担保；也不保证 MERCHANTABILITY 或 FITNESS FOR A PARTICULAR PURPOSE。完整许可证正文见 [LICENSE](LICENSE)。

**社区问题/配方卡、文档以及报告/论文模板**采用 **Creative Commons Attribution 4.0 International License**（SPDX：`CC-BY-4.0`），除非文件或卡片针对第三方材料另有说明。署名：*CFDAutoPipe contributors（维护者：PolarisRen）*。详见 [CONTENT_LICENSE.md](CONTENT_LICENSE.md)。代码许可证与内容许可证相互独立。第三方文献证据保留其原始权利；第三方依赖遵循各自的许可证（见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）。ANSYS、Fluent 及相关名称是 Ansys, Inc. 或其子公司的商标；本项目与 Ansys 没有关联，也不受其背书。
