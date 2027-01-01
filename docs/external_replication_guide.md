# 外部复现指南（v1.7.7）

> **目的**：让外部贡献者按可重复的步骤运行 CFDAutoPipe 的**离线/fake 流程**，并把结果、环境与差异提交为公开的复现报告。**这不是“已被验证”的声明**：截至 2027-01-01，外部独立复现尚无人完成；本指南提供流程，不保证任何复现结果、速度、LTS 或验收结论。真实求解需要本机商业许可与用户逐次审批，离线/fake 流程不需要 ANSYS/STAR 许可。

## 1. 先明确边界

- 当前版本为 **v1.7.7**；当前**没有验证级结果，也没有正式/签收级 GCI**。2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。
- 本项目不生成通用算例、不内置 LLM/AI 模型、不是求解器替代品，不是通用多物理场平台。真实运行依赖本机许可的 **Ansys Fluent** 或 **Siemens STAR-CCM+ 2306 受限子集**；本仓库不分发求解器、许可证或商业输出。
- 默认离线记录只覆盖 `unit + fake-integration` 层，`real-solver` 层默认不选；测试/规划/审批辅助不会自动启动真实求解器。fake 只验证编排与数据契约，不代表物理精度。
- **复现报告不会自动改变**知识卡/项目状态（如 `verified`、验证级、正式 GCI），也不能自评“独立验证完成”；这些判断需要维护者/领域审查者的独立流程。**外部独立复现目前尚无人完成。**
- 维护者的本地公开记录（2027-01-01 18:39:30：188 收集 / 187 通过 / 1 显式跳过 / 0 fail / 0 timeout / 86.6 s）不是外部独立复现；CI 工作流现包含完整离线回归步骤，但实际 GitHub Actions 结果需 push 后在 Actions 页面确认，不预写通过。

## 2. 环境要求

- Python **3.10 或更新版本**（CI 矩阵使用 Python 3.12；主测试平台为 Windows，同时在 Ubuntu 上运行离线测试）；Git；可选的 C 编译器/构建工具仅在安装某些依赖时需要。
- 离线/fake 复现**不需要** ANSYS、Fluent、STAR-CCM+、商业许可证或真实求解机。需要 `dev` 与 `report` extras 即可运行完整离线测试（其中浏览器/可选依赖缺失时会显式跳过）。
- 浏览器 UI 场景如提供本机 Node.js、Microsoft Edge 与 React 运行时，可执行更多无头 Edge QA；缺少时对应测试显式跳过，不影响纯静态/Node 语义/离线测试。本仓库不随源码分发 React 运行时。
- 真实求解复现（可选）：需要本机已安装并取得许可的 Fluent 或 STAR-CCM+ 2306、用户明确批准的逐次审批记录、足够的磁盘和资源；这些内容不随仓库分发，也不包含在此指南的离线命令中。

## 3. 可复现离线流程

以下命令在干净检出后运行；Windows PowerShell 使用 `.\.venv\Scripts\python.exe`，macOS/Linux 将解释器换成 `.venv/bin/python`。先检出你评审的公开 tag/commit，并记录实际版本和提交。

```powershell
# 1) 创建隔离环境并安装核心 + dev/report extras（不安装 ANSYS/STAR，不启动求解器）
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,report]"
.\.venv\Scripts\python.exe -m cfdautopipe --version

# 2) 离线入口、问题库与报告语言检查
.\.venv\Scripts\python.exe -m cfdautopipe --help
.\.venv\Scripts\python.exe -m cfdautopipe demo --offline
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci --json
.\.venv\Scripts\python.exe tests\test_problem_library.py
.\.venv\Scripts\python.exe tests\test_report_terms.py

# 3) 只读探测与 dry-run（若提供 YAML；pipe_flow 示例需要用户自备 CAD 文件）
.\.venv\Scripts\python.exe -m cfdautopipe detect
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples\pipe_flow.yaml

# 4) 完整离线回归（unit + fake-integration；默认不含 real-solver）
.\.venv\Scripts\python.exe -u scripts\run_all_tests.py --layers unit,fake-integration --jobs 4
```

第 4 步在 `output/test_run.json` 写出机器可读记录（被 Git 忽略）并向 stdout 打印摘要；请记录其中的 `when`、`total`、`pass`、`fail`、`timeout`、`skip`、`elapsed` 和失败/跳过文件名。`scripts/run_all_tests.py` 的默认层也是 `unit + fake-integration`；如需查看有哪些入口，可加 `--list`。可选依赖/浏览器运行时缺失时会显式跳过，不应把跳过写成通过。

**无 ANSYS 的交互演示（可选）**：旧 NiceGUI 原型可用 `python scripts/dev_env.py --webui` 以 fake 后端启动（旧版／遗留原型，仅作备用/功能对照，不是当前主工作台；当前主工作台是 DSH 只读工作台）。`python scripts/dev_env.py --print` 只设置 `.tmp/` 隔离路径。不要把旧 NiceGUI 原型的编辑/CLI 子进程能力当作当前 DSH 只读工作台的安全边界。

**可选真实求解复现**：只有在已有本机 Fluent/STAR 许可并取得逐次批准时才进行；先按示例/指南生成绑定本次 YAML/配置/输出目录/预算的审批记录，再运行。`real-solver` 层是独立的可选契约层，不在默认离线测试中；真实输出/日志可能受许可或保密限制，**不要上传**受限的 case、网格、求解器输出、许可证信息或私有路径。

## 4. 怎样提交复现结果

1. 在 Issues 页选择 **复现报告 / Reproduction report** 表单：[`.github/ISSUE_TEMPLATE/reproduction_report.yml`](../.github/ISSUE_TEMPLATE/reproduction_report.yml)。如果该链接在你的分支上不存在，请使用同一仓库的最新默认分支版本。
2. 在表单中提供：
   - 版本/tag/提交（公开标识即可）、操作系统、Python 版本、安装 extras 与必要的可选运行时（Node/Edge/React 是否可用）；
   - 执行的命令（最好可直接复制）、预期与实际结果；
   - `output/test_run.json` 的计数/耗时与非通过项摘要（只贴可公开的摘要，不上传私有日志）；
   - 是离线/fake 复现还是真实求解复现；真实求解只填求解器版本与公开可披露的工况摘要，**不要附许可证、私有算例或受限输出**；
   - 与当前文档/发布说明不一致之处、可复现性缺口和限制。
3. 复现报告是**贡献与问题线索**，不等于独立验证结论，不会自动把知识卡升为 `verified`、不会把项目升为验证级，也不会自动改变 `GCI`/收敛判断；如需提出文档或代码修复，请按 [CONTRIBUTING.md](../CONTRIBUTING.md) / [CONTRIBUTING.en.md](../CONTRIBUTING.en.md) 单独提交并遵守内容边界。
4. 支撑证据尽量只放公开、可复现的信息；受许可限制的真实求解结果可以只报告“环境可用/不可用、是否完成、公开摘要和限制”，并明确它不能被第三方在无许可环境下独立重放。

## 5. 哪些结论不能自评 / 不能由一次复现宣布

以下结论**不能**由提交者（或一次本地测试/一次 fake 运行）自行认证：

- 任何算例为**验证级**、统计收敛、网格无关、实验一致或可用于设计验收；
- 任何**正式/签收级 GCI** 或“GCI 已通过”；
- 知识卡/证据升级为 **`verified`**（知识库状态需要来源/引用审查与独立复核；复现报告不会绕过该流程）；
- “**已被独立第三方验证**”“外部复现已完成”或“AI 已验证”——截至 2027-01-01 尚无外部独立复现完成；
- **安全认证、合规认证、无漏洞、生产就绪、速度/LTS/SLA 保证**；
- 对厂商 MCP、MetaOpenFOAM、Foam-Agent 等外部工具的功能/版本/性能/优劣作未经核验的断言（见 [定位区别说明](differentiation_vs_vendor_mcp.md)）。

## 6. 当前不能做的事 / 已知限制

- 离线/fake 结果不能证明物理精度；真实 Fluent/STAR 求解依赖本机商业许可、环境与审批，且当前产品范围窄于研究记录。
- VOF/STAR URANS 是隔离研究原型，不是产品功能；Fluent 多相/VOF 计算仍被校验拒绝，STAR 2D/transient/multiphase 未进产品；当前没有验证级结果。
- 当前外部独立复现尚无人完成；本项目不承诺 LTS、固定响应时间、速度或 SLA，也没有漏洞赏金计划（见 [SECURITY.md](../SECURITY.md)）。
- 维护者会按能力处理复现报告和文档/代码问题，但不承诺每个环境/求解器版本都能复现；发现产品问题时请附最小、公开安全的复现信息。

## 相关文档

- [当前能力与边界](current_capabilities_and_limits.md) · [2027-01-01 项目状态](project_status_20270101.md) · [定位区别](differentiation_vs_vendor_mcp.md)
- [离线快速上手](tutorials/quickstart_offline_workflow.md) · [无 ANSYS 开发](开发环境_无ANSYS.md) · [README](../README.md) · [CONTRIBUTING.md](../CONTRIBUTING.md)

## English summary

The offline/fake workflow can be reproduced without ANSYS or STAR-CCM+ licences: create a venv, install `.[dev,report]`, run the offline demo/library/report-term checks and `python -u scripts/run_all_tests.py --layers unit,fake-integration --jobs 4`, then record the summary from `output/test_run.json`. Real Fluent/STAR-CCM+ reproduction is optional and requires local commercial licences and explicit per-run approval; never upload restricted solver output, licence data, private logs or personal paths. Submit public-safe results through the `.github/ISSUE_TEMPLATE/reproduction_report.yml` issue form. A reproduction report is not self-certification: it cannot set `verified`, validation-grade, formal GCI, "independently validated" or security/compliance status, and **no external independent reproduction has yet been completed**. The current public local record (v1.7.7: 188 collected / 187 passed / 1 explicit skip / 86.6 s) is a maintainer offline/fake record, not external validation. There is no LTS, speed, response-time or SLA promise. See [current capabilities and limits](current_capabilities_and_limits.md) for the full boundary statement.
