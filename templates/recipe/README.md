# 配方/解法卡模板（`templates/recipe/`）

> 第一次贡献先看 [5 分钟贡献走查](../../docs/快速开始_贡献问题与配方.md)（“给已有问题加一个新配方”最短路径与虚构已填写示例）；必查项、状态升级/降级、双人复核、利益冲突与撤回见 [知识库评审清单](../../knowledge/REVIEW_CHECKLIST.md)。

1. 复制 [recipe.yaml](recipe.yaml) 为 `knowledge/recipes/cards/<id>.yaml`（`id` 用小写字母/数字/连字符，3–64 字符；文件名、卡片 `id` 与 catalog 一致）。
2. 填写 `problem_ids`（至少一个，必须关联已登记的 [`knowledge/problems/`](../../knowledge/problems/README.md) 问题卡，且问题卡 `related_recipes` 反向列出本配方）；新方法用新配方 id，不覆盖已有配方。
3. 在 [knowledge/recipes/catalog.yaml](../../knowledge/recipes/catalog.yaml) 的 `recipes:` 登记同一 `id`、标题、状态、`status_label`、`problem_ids`、`approach_type`、`solver`、摘要、`file`、关联引用与 `updated`；catalog 与卡片一致（校验器核对 `id`/`title`/`status`/`problem_ids`/`approach_type`/`solver`/`summary`/`related_evidence`/`related_cases`/`updated`）。
4. 字段必查（模板保留 schema 全部必填键；**不要改字段名/删字段**；如确需新增字段，先同步 `schema/recipe.schema.json`、`cfdautopipe/problem_library.py`、`tests/test_problem_library.py` 与评审）：
   - **solver / 方法 / 实现状态**：`approach_type`、`solver`、`title`、`summary`、`method_summary`；写清是否本库实现、仅想法/未运行写 `proposed` 或明确“未运行/待确认”。
   - **模型、网格与数值设置**：`mesh_and_geometry`、`model_and_turbulence`、`numerical_settings`（时间步/内迭代/离散格式/求解器/收敛检查/预算，不写未经验证的推荐值）。
   - **后处理与目标量**：`postprocessing`（时程/统计窗口/拟合/FFT/不确定度，区分 rms 与振幅）。
   - **验证证据与状态**：`status`、`status_reason`、`validation_evidence`（`kind`: `case_record|snapshot|result_json|report|literature_evidence|reasoning|none`；`ref` 必须真实存在，禁止私有运行路径）。**未通过预设验收不得写 `verified`**；跑过但未收敛/未饱和写 `diagnostic_only` 且至少一条非 `none` 的真实证据并写清原因。
   - **局限与复现信息**：`limitations`、`known_pitfalls` 写清适用范围、不适用场景、网格/时间步/预算限制、失败教训；在 `method_summary`/`mesh_and_geometry`/`numerical_settings`/`postprocessing` 中给出复现所需关键设置与公共链接；不能公开的写缺口，不贴私有文件/本机路径。
   - **作者、来源、许可、评审**：`authors`（真实贡献者且同意署名）、`source`、`license`/`license_note`、`reviewed_by`/`reviewed_at`（`reviewed`/`verified` 时必填，须真实独立评审；作者不得自评）。
5. 升级门槛：`reviewed` 至少 1 名非作者独立领域评审人；`verified` 还需预设 `acceptance`/容差通过、证据冻结、**双人独立复核**（领域 + 证据/许可或第二领域）以及合格证据：`case_record` 指向 `cases/catalog.yaml` 中 `verified` 的 case，或 `snapshot`/`result_json`/`report` 指向 `cases/`、`knowledge/`、`benchmarks/`、`docs/` 下真实存在的冻结文件。文献证据/推理不能单独充当验收证据；`diagnostic_only` 的 case 不能支撑 `verified`。
6. 禁止上传私有数据、未公开算例原文/结果、未授权文献全文/图表、本机路径、密钥、大二进制（CAD/网格/case/PDF 等）；只写方法摘要、DOI/公开链接与已核验 EV-ID。
7. 本地校验（离线、只读）：

   ```powershell
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
   .\.venv\Scripts\python.exe tests\test_problem_library.py
   ```

8. 提交/评审要求见 [贡献指南](../../docs/贡献指南_问题与解法.md)、[knowledge/recipes/README.md](../../knowledge/recipes/README.md) 与 [知识库评审清单](../../knowledge/REVIEW_CHECKLIST.md)；当前种子配方为 `draft`/`proposed`/`diagnostic_only`（0 `reviewed`/0 `verified`）。

内容许可：配方卡/文档采用 `CC-BY-4.0`，代码/脚本采用 `GPL-3.0-or-later`；含不宜 CC-BY 的第三方材料请保留 `license: pending` 并在 `license_note` 说明。
