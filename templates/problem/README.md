# 问题卡模板（`templates/problem/`）

> 第一次贡献先看 [5 分钟贡献走查](../../docs/快速开始_贡献问题与配方.md)（含虚构已填写示例）；必查项、状态升级/降级、评审资格与撤回见 [知识库评审清单](../../knowledge/REVIEW_CHECKLIST.md)。

1. 复制 [problem.yaml](problem.yaml) 为 `knowledge/problems/cards/<id>.yaml`（`id` 用小写字母/数字/连字符，3–64 字符；文件名、卡片 `id` 与 catalog 一致）。
2. 在 [knowledge/problems/catalog.yaml](../../knowledge/problems/catalog.yaml) 的 `problems:` 登记同一 `id`、标题、状态、`status_label`、类型、domain、摘要、`file`、关联列表与 `updated`；catalog 与卡片的 `id`/`title`/`status`/`problem_type`/`domain`/`summary`/`related_evidence`/`related_cases`/`related_recipes`/`updated` 必须一致。
3. 填写要点（模板保留 schema 全部必填键；**不要改字段名/删字段**；如确需新增字段，先同步 `schema/problem.schema.json`、`cfdautopipe/problem_library.py`、`tests/test_problem_library.py` 与评审，再改模板）：
   - **物理定义与 regime**：`title`、`summary`、`regime`、`governing_equations`；说明哪些情况不属于该问题。
   - **几何、边界、物性、无量纲**：`geometry`、`boundary_conditions`、`fluid_properties`、`nondimensional_groups`；未知写“待确认”。
   - **目标量、验收与已知坑**：`target_quantities`（至少一项，含 `name` + `definition`，`unit`/`note` 写清单位与统计口径）、`acceptance`（文献范围只作对照，不自动当阈值）、`known_pitfalls`。
   - **引用与关联**：`related_evidence` 只填 `knowledge/evidence/` 中真实存在的 EV-ID；`related_cases` 只填 `cases/catalog.yaml` 中存在的 id；`related_recipes` 只填 `knowledge/recipes/catalog.yaml` 中存在的配方 id。不得编造 DOI/页码/表值。
   - **作者、来源、许可、评审**：`authors`（真实贡献者且同意署名）、`source`、`license`/`license_note`、`reviewed_by`/`reviewed_at`（`reviewed`/`verified` 时必填，且须为真实独立评审人/日期，作者不得自评）。
4. 如有关联解法，在 `related_recipes` 写 recipe id，并确保该 recipe 的 `problem_ids` 反向列出本问题（[recipe 模板](../recipe/recipe.yaml)）；同一问题的新方法用新配方 id，不覆盖已有配方。
5. 本地校验（离线、只读）：

   ```powershell
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
   .\.venv\Scripts\python.exe tests\test_problem_library.py
   ```

6. 提交 Issue/PR 前阅读 [贡献指南](../../docs/贡献指南_问题与解法.md) 与 [5 分钟贡献走查](../../docs/快速开始_贡献问题与配方.md)。问题卡只描述“问题是什么”，不要写私有数据、本机路径、未授权文献全文/图/表、密钥或大二进制；参考文献只引用已核验 EV-ID 或明确标注未核验来源。

状态与 `cases/` 的映射、升级条件和维护者动作见 [knowledge/problems/README.md](../../knowledge/problems/README.md) 与 [知识库评审清单](../../knowledge/REVIEW_CHECKLIST.md)。当前种子问题均为 `draft`（0 `reviewed`/0 `verified`）；**未验证贡献不得标 `verified`**。

内容许可：问题卡/文档采用 `CC-BY-4.0`，代码/脚本采用 `GPL-3.0-or-later`；含不宜 CC-BY 的第三方材料请保留 `license: pending` 并在 `license_note` 说明，不得擅自替第三方许可。
