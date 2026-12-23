# STAR-CCM+ 2306 适配基线与计划

**简体中文** | [English](STARCCM_2306_ADAPTER_PLAN.en.md)

> 状态：P1 离线骨架已实现（只读检测、dry-run 计划、确定性 fake backend）；P2 的离线部分也已实现（Java macro 仅预览生成器、离线输出/日志解析器和契约测试）。真实 STAR-CCM+ 2306 执行、Java 编译/2306 API 校验与真实许可契约仍未实现，也没有做过真实 STAR-CCM+ 运行或验证。现有 SUBOFF STAR-CCM+ 配方仍是 `draft` 方法草稿，没有已核验证据。

## 基线

- **目标求解器基线：Simcenter STAR-CCM+ 2306。**
- 2026-12-23 在本机（Windows 工作站）只读探测：PATH 中没有 `starccm+` 可执行文件，常见 Siemens/CD-adapco 安装目录不存在，也没有设置 STAR-CCM+/CD-adapco 环境变量。项目里有 4 个私有 `.sim` 文件，但未打开、未转换、未运行。
- 因此真实 STAR-CCM+ 2306 契约测试需要另备授权安装与明确批准；离线/mock 开发可以先做。

## 当前仓库状态

- `cfdautopipe/` 中没有 STAR-CCM+ 驱动/后端；真实求解链是 Fluent/PyFluent、PyPrimeMesh、SpaceClaim。
- `.sim` 目前只是只读登记输入（`case_documents.py` 标记为 `pending_confirmation`），没有二进制解析或转换。
- `knowledge/recipes/cards/suboff-added-mass-3d-starccm-pmm.yaml` 是 `draft` 文献方法草稿，不是已实现或已验证配方。
- `NGC13009` fake-backend 分支（正在单独审查/合并）提供 backend 抽象和 mock 求解场景，可作为 STAR-CCM+ mock 驱动的基础。

## 已实现的 P1 离线骨架（2026-12-23）

- `cfdautopipe/starccm_adapter.py`：2306 能力声明（`capabilities()` / `STARCCM_2306_CAPABILITIES`，`adapter_stage=P1_offline_skeleton`，`real_execution=false`、`macro_generation=false`、`sim_file_parsing=false`）。
- 只读检测 `detect_starccm()`：检查 `STARCCM_HOME`、PATH 与常见 Siemens/CD-adapco 安装目录，识别 `starccm+` / `starccm+.bat` / `starccm+.exe`，从目录名和版本侧文件（`version.txt` 等）推断版本字符串（如 `2306`）。返回 `not_installed` / `licence_unavailable` / `out_of_baseline` / `detected`。检测不启动求解器、不调用子进程、不读取许可文件；输出不包含安装路径或任何环境变量值（`key_reported=false`）。`licence.status=configured_unverified` 仅表示发现许可环境变量存在，不代表许可可用；`real_execution_ready` 恒为 `false`。
- `build_dry_run_plan()`：列出输入（case/mesh、可选 YAML/几何）、建议的 Java macro 输出路径与仅注释预览（`generated=false`、未针对 2306 API 验证）、输出目录、预算（迭代/墙钟/核数）和审批要求；不写磁盘、不运行求解。
- `FakeStarCCM2306Backend` / `run_starccm()`：确定性 fake 后端，支持 `steady_converge`（默认）与 `steady_diverge` 场景；结果带 `simulated=true`、`backend=fake`、`provenance.simulated=true`、`real_solver_invoked=false`、`solver_version=2306`。仅通过显式 backend 参数（`fake`/`mock`/`starccm-fake`/`simulated`）、`CFDAUTOPIPE_STARCCM_BACKEND=fake` 或 `CFDAUTOPIPE_STARCCM_FAKE=1` 启用；`auto` 永不选 fake；未安装/无许可/超基线时返回显式非模拟失败状态；显式 `real` 在 P1 返回 `real_backend_not_implemented`。通用 Fluent 假后端开关不会让 STAR-CCM+ `auto` 选 fake。
- 只读 CLI：`python -m cfdautopipe starccm-probe [--json] [--mode all|detect|dry-run|fake] [--yaml case.yaml] [--output-dir DIR] [--max-iterations N] [--wall-time-s S] [--max-cores N]`；等价包装脚本 `python scripts/starccm_probe.py ...`。仅输出 detect/dry-run/fake 状态，不自动运行求解、不创建输出目录。
- 离线测试：`tests/test_starccm_2306_adapter.py`（合成安装目录、空环境、无子进程求解调用）。
- 尚未完成：MCP/API/公开只读 UI 展示未在本次改动；`cfdautopipe/drivers/starccm.py`、真实 Java 编译/执行与真实日志捕获、`.sim` 解析均未实现。共享 `solver_backend.py`（如后续合并）尚未接入本模块。SUBOFF 配方保持 `draft`、`validation_evidence: []`，没有新增未核验证据。

## P2 离线部分已实现（2026-12-23，不需 STAR-CCM+ 许可）

- `cfdautopipe/starccm_macro.py`：从经 `load_sim` / `validate_config` 校验的 YAML/配置以及可选 P1 dry-run plan 生成 STAR-CCM+ 2306 Java macro **预览骨架**（`build_macro_preview` / `preview_starccm_macro` / `generate_java_macro`）。骨架分阶段包含 case/geometry 导入、边界、物性、参考量、求解控制、监测与输出占位函数，并显式标注 `UNCONFIRMED_API_*` 与 API 说明。纯字符串，不写盘、不调用 Java/求解器；字符串按 Java 规则转义，非法名称/类型/参考量/计划覆盖项 fail-closed。`execute()` 故意抛出 `UnsupportedOperationException`，**不是可直接运行的真实 macro**；仍需在授权 2306 环境录制/验证 API。
- `cfdautopipe/starccm_output.py`：纯标准库离线日志解析器（`parse_starccm_output` / `StarCCMOutputParser`）。解析版本（基线 `2306`）、残差表、监测点、总力/力矩、阻力/升力系数、收敛/未收敛、超时及许可/致命错误；可用 `patterns` 覆盖默认正则。空输入返回 `status=empty`，未知非空文本返回 `empty/unknown_format` 空态（`strict=True` 抛 `UnknownStarCCMFormatError`），坏数字/残差列数不符/单位冲突抛 `StarCCMParseError`；不编造数值、不做单位换算、不解析 `.sim`、不启动求解器。
- `tests/test_starccm_p2_offline.py`：离线契约测试覆盖参数校验/转义/注入拒绝/无真实外部调用、解析器成功/空/未知/坏数据/单位冲突/诊断与自定义格式、`auto` 不选 fake、P1 检测/dry-run 兼容、文档与配方仍为 `draft`。
- 仍未实现/阻塞：`cfdautopipe/drivers/starccm.py`、真实 2306 Java 编译与 API 契约、真实许可检测/启动/进程清理、真实 stdout 捕获、证据哈希、运行记录/审批/报告/UI 接线；均需授权安装与明确批准。预览生成器和解析器不构成真实执行或验证证据。

## 计划工作

### P1 — 离线适配器骨架（无需 STAR-CCM+ 许可）

1. [已完成核心] 增加 `starccm` backend/驱动契约与能力声明（版本基线 2306）；共享 `solver_backend.py` 接入留待合并时处理。
2. [已完成] 只读探测：`STARCCM_HOME` / 常见安装路径 / `starccm+` 可执行文件 / 版本字符串；明确返回 `not_installed` 或 `licence_unavailable`，不打印许可密钥。
3. [已完成] 增加 STAR-CCM+ 2306 dry-run 方案：输入、建议的 Java macro 输出（仅预览）、输出目录、预算、审批要求。
4. [已完成] 增加确定性的 fake STAR-CCM+ 2306 backend 用于开发/测试；必须显式开启，`auto` 永不选 fake；结果必须带 simulated 来源标记。
5. [部分完成] CLI/脚本与离线测试、双语文档已完成；MCP/API 与公开只读 UI 状态展示尚未接入。
6. [已完成] `.sim` 仍只做只读登记；不解析、不再分发专有二进制。

### P2 — 最小真实求解适配（需已授权的 STAR-CCM+ 2306）

1. [未实现，需真实环境] 实现 `cfdautopipe/drivers/starccm.py`，调用本机 2306 安装的 Java macro/headless 批处理。
2. [仅离线预览完成] `cfdautopipe/starccm_macro.py` 可从已校验 YAML/plan 生成最小 Java macro 骨架；真实 API 映射、2306 编译/运行仍需许可环境。
3. [仅离线解析器完成] `cfdautopipe/starccm_output.py` 可从调用者提供的文本解析残差、监测点、总力/力矩、阻力/升力系数与诊断；真实 stdout 捕获、结果写入、快照与证据哈希仍未实现。
4. [未实现] 接入审批记录、运行记录、超时/进程清理、报告、MCP/CLI/WebUI 状态。
5. 先用**一个小型稳态外流算例**验证，不要一上来做 SUBOFF PMM/重叠网格。

### P3 — SUBOFF PMM / 重叠网格（以后）

- 规定 PMM 运动、重叠/trimmed 网格、时间步/统计窗口、附加质量提取。
- 需要真实 2306 算例，以及参考系/中心/单位/符号约定确认和领域评审。
- 没有独立证据和冻结复现结果前，不得把知识卡升级为 `reviewed`/`verified`。

## 契约与安全要求

- `auto` 永不解析为 fake/mock；fake 必须显式选择（`CFDAUTOPIPE_SOLVER_BACKEND=fake` 或开发开关）。
- 模拟运行必须在 results、快照、报告、UI 中标记 simulated，不能冒充真实求解结果。
- 公开仓库不得包含许可密钥、凭据、本机绝对路径或专有 `.sim` 二进制。
- 真实求解器契约测试与常规离线 CI 分离，需要授权机器/runner 与明确批准。
- 明确记录 2306 基线；其他版本标为超出基线，需单独验证。

## 验证清单

- 离线：fake backend 测试、backend 解析测试、dry-run/CLI/MCP/API 测试、报告/UI simulated 来源检查。当前已完成 adapter/CLI/fake 与 P2 离线宏/解析器测试；MCP/API/UI 的 simulated 来源展示检查待相关接口接入后补齐。
- 真实 2306（具备条件时）：detect/版本、启动/清理、最小稳态算例、残差/监测/力提取、结果/证据/报告、失败/超时行为。
- 知识库：只引用已核验证据；独立评审前保持 draft/proposed。
