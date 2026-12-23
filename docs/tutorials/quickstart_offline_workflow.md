# 离线快速上手：安装、规划、审批、耗时估算，再读真实 Re=100 结果

[简体中文](quickstart_offline_workflow.md) | [English](quickstart_offline_workflow.en.md) · [全部教程](README.md) · [README](../../README.md)

> **范围。** 在干净检出上走一遍公开 CLI：一键安装 → 只读 `detect` → `dry-run` → 知识库校验 → 单次运行审批记录 → 离线耗时估算 → 离线批量规划 → 阅读真实 Re=100 圆柱结果与限制。
>
> **本教程没有任何一步会启动 Fluent/ANSYS、签出许可证、运行求解器或产生验证级结果。** 只有 `run` 与 `batch-run --execute` 才可能启动求解器，两者都刻意不在教程范围内（见[边界汇总](#10-边界汇总)）。

命令记录自公开 v1.3.0 检出的 Windows PowerShell 运行；本 v1.5.0 版本只更新下方显示的版本字符串。输出为节选；ID、时间戳和哈希每次都会变化。macOS/Linux 请把 `.\.venv\Scripts\python.exe` 换成 `.venv/bin/python`，路径改用正斜杠；两个平台的安装命令在第 1 步分别给出。

## 0. 开始之前

- Python 3.10 或更高版本；安装阶段需要网络访问以使用 `pip`。
- 本仓库的克隆或解压副本。以下命令都在仓库根目录执行。
- 第 1–7 步**不要求安装 ANSYS**。如果本机装了 ANSYS，`detect` 只负责列出它，不会启动任何进程。
- 演示产物写到 `output/tutorial/`，该目录被 git 忽略，可随时删除。
- 想先看安装器会做什么？加 `-DryRun`（Windows）或 `--dry-run`（macOS/Linux），它只打印命令，不改动任何文件。

## 1. 一键安装

Windows PowerShell（或双击 `install.cmd`）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

macOS/Linux：

```bash
bash install.sh
```

安装器会创建或复用项目内的 `.venv`、升级 pip、以可编辑模式安装 CFDAutoPipe（默认附带推荐 extras `mcp,report,viz`），随后运行 `cfdautopipe --version` 和离线知识库校验。选项：`-CoreOnly`（`-e .`）、`-WithAnsys`（追加 `ansys,prime` Python 包；仍需本机已授权安装的 ANSYS）、`-All`、`-DryRun`、`-NoUpgradePip`；macOS/Linux 对应 `--core-only`、`--with-ansys`、`--all`、`--dry-run`、`--no-upgrade-pip`。脚本不会启动 Fluent/ANSYS、配置许可证、批准运行，也不会安装可选宿主适配器。前置条件与排错见 [INSTALL.md](../../INSTALL.md)。

预期结尾：

```text
cfdautopipe 1.5.0
OK: 6 problem(s), 8 recipe(s), templates ok, ci=ok; verified problems=0, verified recipes=0
```

## 2. 只读环境探测

```powershell
.\.venv\Scripts\python.exe -m cfdautopipe detect
```

本机装有 ANSYS 时的预期输出（路径已省略）：

```text
Detected 1 ANSYS installation(s):

  version   : 2025R1  (source: ...)
  root      : <ANSYS installation root>
  workbench : <...>\runwb2.exe
  fluent    : <...>\fluent.exe
    [ok     ] Workbench: <...>\runwb2.exe
    [missing] Fluent GUI
```

- 退出码 `0` 表示至少找到一套安装。没有安装时，命令打印 `No ANSYS installation detected on this machine.` 并返回退出码 `3`（环境问题）；下面的离线步骤不受影响。
- `detect` 只探测安装根目录与启动器文件。`[ok]` / `[missing]` 是启动器文件检查，不是许可证检查，更不是求解器测试；不会启动 Fluent 进程。

## 3. dry-run：校验 YAML 并预览方案

```powershell
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples\pipe_flow.yaml
```

预期（退出码 `0`；日志与预检块为节选）：

```text
dry-run for simulation 'pipe_flow_steady'
  ansys version : environment-determined ...
  ...
  fluid model   : pressure-based / k-omega-sst / steady
  max iterations: 500
  boundaries    : ['inlet', 'outlet', 'walls']
  results fields: ['velocity', 'pressure']

planned stages:
  1. detect ANSYS install
  2. open/create workbench project
  3. insert components (DesignModel/Geometry/Mesh/Fluent)
  4. configure fluent data model
  5. run workflow -> solve
  6. extract results + write report

preview of generated fluent journal:
    // CFDAutoPipe generated Fluent journal
    ...
    solve/iterate 500;
    ...
```

干净检出上会看到警告，请认真读：

- `examples/geometry/pipe.step` 不存在。它是用户自行提供的 CAD 文件，**不随仓库分发**；这个示例只展示配置形态。
- 若干声明字段不会施加到求解器（保留 / 仅参考），而配置的边界层层数与 y+ 目标之间缺少依据。
- 预检汇总为 `errors=0`；命令还会对本示例的少量已废弃/未知键输出日志，它们在这里被忽略，仅作提示。

`dry-run` 做的是校验 YAML、打印方案、计划阶段与 journal 预览。**它不会启动 Fluent、不划网格、不求解、不写产物。** 因为它是规划入口，缺失输入文件只报警告，不阻止预览。真实运行必须提供真实的几何/网格/case 输入并解决所有预检错误；因此这个示例文件**按原样并非可运行状态**。

## 4. 离线校验社区问题/配方库

```powershell
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
```

预期（退出码 `0`）：

```text
OK: 6 problem(s), 8 recipe(s), templates ok, ci=ok; verified problems=0, verified recipes=0
```

`--ci` 会检查问题/配方 JSON Schema、目录与卡片一致性、评审状态与引用政策、模板，以及公开卫生规则（本机绝对路径、明显凭据、大二进制/禁用后缀、本地 Markdown 链接）。卡片数量与状态会随社区贡献变化，以命令输出为准。`verified problems=0, verified recipes=0` 表示**没有种子卡声称已验证**：它们只是 `draft`、`proposed` 或 `diagnostic_only` 的社区材料，不是已验证的答案。校验器不运行求解器，也不替代领域评审。详见[问题库](../../knowledge/problems/README.md)与[配方库](../../knowledge/recipes/README.md)。

## 5. 写入单次运行审批记录（仍然不运行任何东西）

```powershell
New-Item -ItemType Directory -Force -Path output\tutorial | Out-Null
.\.venv\Scripts\python.exe -m cfdautopipe approve-run examples\pipe_flow.yaml --approved-by demo-user --approval-ref TUTORIAL-DEMO --out output\tutorial\approval.json
```

请把 `demo-user` 换成你自己的署名。预期输出（ID、时间戳与哈希会变化）：

```text
=== CFDAutoPipe approve-run ===
approval_id : apr_...
approved_by : demo-user
approved_at : ...
source      : cli
yaml_sha256 : <64 位十六进制>
config_sha256: <64 位十六进制>
record_sha256: <64 位十六进制>
file        : <repository>\output\tutorial\approval.json
file_sha256 : <64 位十六进制>
no solver started; pass with: cfdautopipe run YAML --approval-file FILE
```

生成的 JSON（`schema_version: cfdautopipe.run_approval.v1`）把记录绑定到 YAML 字节、规范化后的有效配置（含 CLI 覆盖项）、案例名、输出目录与预算（`max_iterations`、卡滞与网格阶段超时）。改动任一被绑定的值，完整性校验就会失败。

**它不是什么：** 不是 SSO 登录、证书或密码学签名。`approved_by` 是调用方声明的身份字符串，记录本身不会替用户创造同意。该命令不会启动求解器；最后一行只是提示之后可以如何把记录传给 `run`。

## 6. 查看离线耗时估算

```powershell
.\.venv\Scripts\python.exe -m cfdautopipe estimate-runtime --yaml examples\pipe_flow.yaml --json
```

干净检出的 `data/` 下没有本地运行记录，因此预期退出码 `0`，JSON 大致如下（节选）：

```json
{
  "query": {
    "scope": "run", "dimension": "3d", "time_model": "steady",
    "solver_model": "pressure-based", "turbulence_model": "k-omega-sst",
    "iterations": 500, "iterations_tolerance": 0.25
  },
  "min_samples": 3,
  "samples_total": 0,
  "samples_matched": 0,
  "estimate": null,
  "label": "uncalibrated_historical_analogue_only_not_an_eta_commitment",
  "calibrated": false,
  "is_eta_commitment": false,
  "ok": false,
  "status": "insufficient_data",
  "insufficient_reason": {
    "code": "no_timing_samples_found", "matched_samples": 0, "min_samples": 3
  }
}
```

这是预期行为，不是故障。估算器只读取本地真实运行记录/快照中的显式计时段（默认扫描 `data/`；可用 `--root PATH` 指向自己的记录，用 `--min-samples N`、`--include-diagnostic` 调整筛选）。匹配样本不足时返回 `insufficient_data`，**不会编造 ETA**。当它确实返回数值时，也只是未标定的历史同类运行描述统计（中位数、四分位、范围），不是排期承诺、不是收敛预测，更不是验证结论。它不会启动求解器。

## 7. 离线批量规划

在 `output/tutorial/batch/` 里建一个自包含演示，再用 `batch-run` 做离线规划。演示使用一个很小的占位 case 文件和一个 5 次迭代的 YAML。**占位文件不是可求解的 Fluent case**，它只是让离线规划器有真实文件可计算哈希、可通过预检。在仓库根目录的 PowerShell 中执行（结束的 `'@` 必须顶格）：

```powershell
$demo = "output\tutorial\batch"
New-Item -ItemType Directory -Force -Path $demo | Out-Null
Set-Content -Path "$demo\placeholder.cas.h5" -Value "tutorial-placeholder-not-a-real-case" -Encoding ascii
@'
# Offline tutorial demo only. The placeholder .cas.h5 is NOT a real case.
name: tutorial_offline_demo
dimension: 2d
mesh_mode: manual
case_file: "./placeholder.cas.h5"
geometry:
  file: ""
  units: m
  reference_length: 1.0
boundary:
  boundaries:
    farfield:
      type: pressure-far-field
      mach: 0.1
    wall:
      type: wall
results:
  forces: [wall]
report:
  auto: false
  format: md
output_dir: "./runs/case_a"
solve:
  max_iterations: 5
'@ | Set-Content -Path "$demo\case.yaml" -Encoding ascii
@'
{
  "title": "tutorial offline batch example",
  "cases": [
    {"case_id": "case_a", "yaml": "case.yaml", "expected_outputs": ["CL", "CD"], "output_dir": "./runs/case_a"},
    {"case_id": "case_b", "yaml": "case.yaml", "expected_outputs": ["CL", "CD"], "output_dir": "./runs/case_b"}
  ]
}
'@ | Set-Content -Path "$demo\manifest.json" -Encoding ascii
.\.venv\Scripts\python.exe -m cfdautopipe batch-run "$demo\manifest.json" --out "$demo\batch.json" --json
```

预期：退出码 `0`，stdout 以类似下面的 JSON 开头：

```json
{
  "ok": true,
  "executed": false,
  "solver_started": false,
  "report_generated": false,
  "status": "validated",
  "case_total": 2,
  "approval": {
    "required": true,
    "approved": false,
    "note": "plan/validate only; execution requires --execute plus explicit approval"
  },
  "validation": { "ok": true, "errors": [], "warnings": ["..."] }
}
```

同时写出 `output/tutorial/batch/batch.json`：一个不可变批次记录（`kind: cfdautopipe.batch_record`），包含每个案例的 YAML/输入 SHA-256、`plan_sha256`、`record_sha256`、`approval.required: true` 与 `budget.max_concurrency: 1`。这里预期有两条警告：马赫数 0.1 较低且能量方程关闭；`case_b` 在记录层指定的 `output_dir` 覆盖了 YAML 中的目录。规划**不会**创建 `batch.state.json`、`runs/` 目录或任何求解产物，也拒绝覆盖已存在的记录文件。

规划真实工作时，请传入研究包（含 `plan.json` 与各案例 YAML 的目录，例如由 `cfdautopipe.study_plan.write_study_bundle` 写出），或传入你自己的、指向真实 YAML 与真实网格/case 输入的 manifest。`--max-cases`、`--per-case-timeout-s`、`--max-total-wall-s` 用于限制执行预算。执行（`--execute`）还必须提供显式批准（`--approve --approved-by NAME`，可选 `--approval-ref REF`，或绑定 `batch_id` / `record_sha256` / `plan_sha256` 的 `--approval-file FILE`）以及本机已授权的 ANSYS；它按单并发顺序执行，并在每个案例前重新校验哈希。

## 8. 阅读真实 Re=100 结果及其限制

下面的图与 README 顶部的动图来自一次真实记录的二维圆柱运行，**不是**上面占位批次批出的结果。来源运行标识、SHA-256、统计量与注意事项见 [图源、哈希与限制](../images/README.md)。

![真实 Re=100 圆柱运行动图：力历史、主双周期窗与限制说明卡](../images/cylinder_re100_evidence.gif)

**运行了什么。** 二维层流圆柱绕流，`Re = 100`（`D = 1 m`、`U = 1 m/s`、密度 `1 kg/m^3`、动力黏度 `0.01 Pa s`）。一套约 125,356 个单元的非结构三角形网格，**没有边界层棱柱层**；单时间步（`dt = 0.05 s`，每步 20 次内迭代）：先 600 步算到 `t = 30 s`，再重启 1,200 步算到 `t = 90 s`（`dt = 0.05 s`，共 1,800 个样本）。

**力历史**（[完整大图](../images/cylinder_re100_force_history.png)）。升力幅值在约 55–60 s 后趋于准周期平台，但 5 s 平均阻力仍在缓慢上漂：55–60 s 的 1.36046 → 85–90 s 的 1.37069（+0.75%）。阴影标出的主统计窗为 75.352–87.303 s。图上看到的平台只是这条记录的观测，不是渐近饱和或迭代收敛的证明。

**主双周期窗**（[完整大图](../images/cylinder_re100_primary_window.png)）。窗内 239 个样本（75.40–87.30 s），覆盖两个完整涡脱落周期：平均 `C_D = 1.36891`（压力贡献 1.01245、黏性贡献 0.35646）、平均 `C_L = 0.00259`、升力 RMS 0.23516、升力半峰峰值 0.33304、平均周期 5.97527 s、`St = 0.16736`。RMS 不是振幅；有限窗内小小的非零平均升力也不代表流动定常。来源敏感性检查中，改变统计窗使平均阻力与半峰峰值变化小于 0.1%，而升力 RMS 对窗口更敏感。

**为什么它仍不是验证级。** 残差历史显示连续性残差**始终没有低于 `1e-5` 判据**（范围 7.1588e-4–9.9997e-4，末值 7.8362e-4，约为阈值的 78 倍）。速度残差接近 1e-8，但抵消不了未收敛的连续性方程。求解记录为 `converged = false`、状态 `not_converged`、质量状态为警告；质量流量 / 质量守恒检查未运行。算到 `t = 90 s` 只表示执行完成，**不等于**迭代收敛。只有一套网格、一个时间步，也没有网格、时间步或计算域无关性研究，因此这些数值属于初步探索：**不是实验验证，不是验收证据，也不能作为设计输入。** 原始求解文件与导出的 CSV 数据不随仓库分发。

![重启段内迭代残差：连续性残差始终高于 1e-5 判据](../images/cylinder_re100_residual_history.png)

*重启段 30.05–90.0 s 的内迭代残差（对数坐标）。连续性残差始终在 1e-5 线之上，末值 7.8362e-4。*

## 9. 可选：公开只读工作台 UI 与 Route-A 计划

仓库还带一个可选的宿主适配器 [`integrations/dsh/cfd-workbench-public/`](../../integrations/dsh/cfd-workbench-public/README.md)：公开只读工作台 UI（运行进度、验证归档、知识与预检、知识地图、产物与环境），支持悬停/聚焦帮助、Alt（左右均可）锁定、公式排版与深色主题。它没有运行、写入、批准、取消或删除按钮，是面向宿主运行时的浏览器模块，无需构建步骤。其隔离无头 Edge QA 产出 5 张截图、0 失败。

![公开只读工作台 UI 动图：浅色主题下的公式帮助，以及深色主题下的限制说明](../images/workbench_public_ui_qa.gif)

两帧都是该 QA 运行的干净截图，画面里是 **QA 示例数据，不是求解器结果**。本地的 `webui/` 是另一个更完整的工作台，其运行按钮可能启动 CLI 子进程与 Fluent；本离线走查不需要它。

仅规划用途的 Route-A PyAnsys 预览（不启动服务、不签出许可）：

```powershell
.\.venv\Scripts\python.exe scripts\route_a_pyansys_poc.py --dry-run --pretty
```

预期：JSON 中含 `"dry_run": true`、`"executable": false`、`"service_launched": false` 与 `"license_checked": false`。它不会启动 SpaceClaim、Discovery、Prime、Fluent 或 MPI。

## 10. 边界汇总

| 命令 | 会启动 Fluent/ANSYS 吗 | 写什么 | 说明 |
|---|---|---|---|
| `install.ps1` / `install.sh` | 否 | `.venv/` 与安装的包 | pip 安装；可选 extras 只增加 Python 包 |
| `detect` | 否 | 仅探测结果 | 未找到安装时退出码 `3` |
| `dry-run YAML` | 否 | 无 | 校验、预检警告、计划阶段、journal 预览 |
| `validate_problem_library.py --ci` | 否 | 无 | Schema、目录、引用政策与公开卫生检查 |
| `approve-run YAML --approved-by NAME --out FILE` | 否 | 审批 JSON | 完整性绑定；不是 SSO 登录、证书或签名 |
| `estimate-runtime --yaml YAML --json` | 否 | 无 | 真实计时记录不足时返回 `insufficient_data` |
| `batch-run MANIFEST --out batch.json` | 否 | 不可变批次记录 JSON | 默认只规划/预检 |
| `batch-run ... --execute --approve --approved-by NAME` | 是（批准后） | 批次状态 + 运行产物 | 不在本教程范围；需要已授权的 ANSYS |
| `run YAML --approve --approved-by NAME` | 是（批准后） | 运行产物 | 不在本教程范围；需要已授权的 ANSYS |

只有最后两行可能启动求解器，且都不属于本次走查。延伸阅读：[图源、哈希与限制](../images/README.md)、[ARCHITECTURE.md](../../ARCHITECTURE.md)、[CONTRIBUTING.md](../../CONTRIBUTING.md)、[SECURITY.md](../../SECURITY.md)。
