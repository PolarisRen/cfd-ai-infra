# 算例项目模板（`templates/case_project/`）

这是**公共可提交、可复制**的项目模板。真正的项目在 `projects/<id>/` 下（`projects/` 被 `.gitignore` 忽略，只留本机），不要直接改本模板来记录真实算例。

> 若想把重复出现的物理问题沉淀给社区：问题本身写到 [knowledge/problems/](../../knowledge/problems/README.md)，具体 solver/方法写到 [knowledge/recipes/](../../knowledge/recipes/README.md)；贡献与“未验证不得写 verified”规则见 [docs/贡献指南_问题与解法.md](../../docs/贡献指南_问题与解法.md)。不要把本地私有项目/运行产物搬进公开问题库。

## 模板结构

```text
templates/case_project/
  project.yaml      # 项目元数据（字段契约：cases/schemas/project.schema.json）
  README.md         # 本说明
  input/README.md   # input/ 约定
  work/README.md    # work/ 约定
```

## 两种用法

### A. 推荐：helper 创建/导入

```powershell
.\.venv\Scripts\python.exe scripts\import_case.py <CASE_INPUT_DIR> `
  --case-id my_case --title "我的算例" --category user_import `
  --tags "my-tag, user-import" --source "用户提供" --license "待确认" --dry-run
# 去掉 --dry-run 才真正复制到 projects\my_case\input\ 并登记 cases\catalog.yaml（status 默认 draft）
```

helper 会复制本模板的说明文件，生成 schema 合法的 `project.yaml`，计算每个输入文件的字节数与 SHA-256，并登记/更新 `cases/catalog.yaml`。它**不会**启动求解或写入 `data/`。

> 可选：加 `--normalize-documents` 会在 `projects/<id>/normalized/` 生成只读盘点清单（分类、安全规范名、bytes/SHA-256、magic 粗校验、元数据、accepted/quarantined/unsupported）；默认 dry-run 只预览。上传格式/大小限制/文档模板见 [docs/文档上传规范.md](../../docs/文档上传规范.md) 与 [templates/documents/](../documents/README.md)。

### B. 手工：复制模板目录

1. 复制 `templates/case_project/` 为 `projects/<id>/`（或直接运行 helper）。
2. 把原始输入放到 `projects/<id>/input/`（保持原文件名/格式；大文件只需留在本机）。
3. 修改 `project.yaml`：`id`（小写字母/数字/`-`/`_`）、`title`、`status`、`category`、`tags`、`source`、`license`、`physics/geometry/mesh`、`goal`、`intake`、`validation`、`next_step`、`created/updated`。
4. 在 `cases/catalog.yaml` 登记条目（或让 helper 登记），字段至少包含 `id,title,status,status_label,category,tags,physics,geometry,mesh,solver,result_summary,entry_yaml,knowledge_card,project_dir,importable,updated`。
5. 手工放入 `input/` 的文件请用原地登记补哈希（不改原始文件）：

   ```powershell
   .\.venv\Scripts\python.exe scripts\import_case.py projects\<id>\input --case-id <id>
   ```

6. 运行校验：`python -m cfdautopipe.case_library validate`。

## `project.yaml` 字段说明（新增 intake / validation）

| 字段 | 含义 |
|---|---|
| `schema` | 固定 `cfdautopipe.cases.project.v1` |
| `id` / `title` | 稳定 ID 与人读标题（一眼看出是什么） |
| `status` | 只能是 `draft / in_progress / diagnostic_only / verified / reference`，判定见 `cases/README.md` |
| `category` / `tags` | 分类与检索标签 |
| `summary` | 一句话现状（做到哪一步、有没有结果） |
| `owner` / `source` / `license` | 负责人、来源、许可；未知写“待确认”，不要猜或编造 |
| `physics` / `geometry` / `mesh` | 物理问题/工况、几何尺度与 CAD、网格来源/格式/状态 |
| `input_files` | **规范输入**清单：由 helper 复制/登记到 `input/` 的文件，`path` 以 `input/` 开头，含 `bytes`、`sha256`。运行结果、`work/` 草稿不要放这里 |
| `goal` | 本项目要回答的问题（不是任务流水账） |
| `intake.question` / `quantity_of_interest` / `reference_case` / `constraints` | 需求澄清：要解决什么、目标量、可对照的案例/模板、约束 |
| `intake.original_location` / `inventory` | 可选：原始文件已放在项目内其他子目录且**不搬动**时，登记只读盘点（`path/bytes/sha256/kind/role`）。与 `input_files` 分开，不重复复制 |
| `validation.target_quantity` | 目标量（写清定义/分量/单位，如附加质量矩阵系数） |
| `validation.reference` / `doi` / `expected` | 对照基准说明、DOI（未知留空）、期望值/区间/参考表行（未确认保持 `null`） |
| `validation.acceptance` / `tolerance` | 运行前写清验收方式与容差；不接受“跑完就算成功” |
| `validation.evidence_level` | `unassessed / diagnostic_only / internal_verified / external_reference`，必须与 `status` 对应（见下表） |
| `validation.budget` | `max_iterations` / `wall_time_min` / `compute_note`，未批预算保持 `null` |
| `validation.approval` | `required/granted/approved_by/approved_at/note`；真实 meshing/solve 前由用户明确批准 |
| `validation.capabilities` | `moving_body / dynamic_mesh / added_mass / six_dof / udf` 标记 + `gap_assessment`（`not_started/in_review/supported/blocked/unsupported`）+ `gap_notes` |
| `validation.next_step` / 顶层 `next_step` | 下一步验证动作（先只读 preflight / capability gap；不直接开算） |
| `created` / `updated` | `YYYY-MM-DD` |

### 状态与证据等级（必须一致）

| `status` | `validation.evidence_level` | 含义 |
|---|---|---|
| `draft` | `unassessed` | 草稿：未导入齐/未开始 |
| `in_progress` | `unassessed` | 进行中：已 intake，未验收 |
| `diagnostic_only` | `diagnostic_only` | 有结果但未过验收，仅诊断，不可称已验证 |
| `verified` | `internal_verified` | 有可复核证据并通过预设验收 |
| `reference` | `external_reference` | 外部基准（文献/实验/厂商/外部算例），不是本项目验收 |

`import_case` 默认新建 `draft`；已定稿状态（`diagnostic_only/verified/reference`）不能由导入 helper 修改。升级 `verified` 必须有人工审查、冻结快照/结果/报告与哈希、满足 `acceptance/tolerance` 的记录。

## 导入规则与边界

- 不把 `data/` 大文件、运行产物、模型缓存放进 `input/` 或提交进 Git；`projects/` 与 `data/` 都被 `.gitignore` 忽略。原始输入放 `projects/<id>/input/`，派生草稿放 `work/`，运行产物放 `data/runs/`（不要写进项目 `input/`）。
- 不要覆盖已有项目目录：helper 默认拒绝已存在的 `projects/<id>/`，只有显式 `--force` 才允许追加/替换同名输入文件；已有状态与未指定的元数据保留。
- 原始文件已在项目内其他目录且要求不动时，用 `intake.original_location/inventory` 只读登记，不要为了套模板而复制/搬动原文件。
- 第三方文档/几何/算例的来源与许可未确认前只作本机参考、不复制再分发；`source/license` 写“待确认”。
- 任何真实 meshing/solve 前必须用户明确批准并写清预算与验收口径（`validation.approval`）；不要写一次性求解脚本绕过通用流程，不要修改业务求解代码。
- 状态判定与完整流程：`cases/README.md`、`docs/算例导入与验证流程.md`。
