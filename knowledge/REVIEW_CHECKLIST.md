# 知识库评审清单：问题卡 / 配方卡（Review Checklist）

[English](REVIEW_CHECKLIST.en.md) | [简体中文](REVIEW_CHECKLIST.md)

> 适用对象：领域评审志愿者、证据/许可复核者、仓库维护者，以及准备提 PR 的贡献者（可先自查）。
> 配套阅读：[5 分钟贡献走查](../docs/快速开始_贡献问题与配方.md)、[贡献指南](../docs/贡献指南_问题与解法.md)、[问题库](problems/README.md)、[配方库](recipes/README.md)、[引用政策](CITATION_POLICY.md)、[报告语言规范](../docs/REPORT_STYLE_GUIDE.md)（英文版 [Report style guide](../docs/REPORT_STYLE_GUIDE.en.md)）。
>
> **边界**：`scripts/validate_problem_library.py --ci` 与 `tests/test_problem_library.py` 只做离线程序一致性/公开卫生检查（schema、状态/日期/证据门槛、目录一致、双向关联、失效链接、本机路径/明显凭据/大二进制等）。**自动通过不等于领域审查通过**；物理正确性、引用是否真的支持该表述、验收口径与利益冲突必须由人核对。
>
> **当前种子口径（2026-12-23）**：6 张问题卡、8 张配方卡、14 个来源、104 条已核验证据（EV）；问题卡均为 `draft`，配方卡为 `draft` / `proposed` / `diagnostic_only`，**0 张 `reviewed`、0 张 `verified`**。数量与状态以两个 `catalog.yaml`、校验输出和实际卡片为准；卡片内容可能由内容审计修正，不在本文件写死具体数值。

## 0. 角色与底线

| 角色 | 职责 | 不能做什么 |
|---|---|---|
| 贡献者（author） | 填 Issue/模板、提供公开摘要与真实证据、按意见修改、声明许可与署名意愿 | 不能自评、代签评审人、把未验收写成 `verified`、上传私有/未授权材料或大文件 |
| 分类/维护者（triage maintainer） | 分类去重、公开安全初检、确认标签、组织评审、同步卡片与目录、记录 credit、执行降级/撤回 | 不能跳过领域评审直接给 `reviewed`/`verified`；不能独自替代双人复核 |
| 领域评审者（domain reviewer） | 核对物理定义、regime、几何/边界/物性/无量纲、目标量与验收口径、方法/设置/局限 | 不能评审自己参与撰写的卡；不能把文献背景或诊断试算认定为验收通过 |
| 证据/许可复核者（evidence/license reviewer） | 逐条核对 EV-ID 是否存在且支持卡内表述、来源/许可/隐私/大文件边界、冻结证据是否可复核 | 不能替第三方授权；不能以“程序校验通过”代替原文/许可核对 |

**底线**：不能自评；状态只能按证据升级；证据不足就保持较低状态；隐私/许可/安全优先于发布。

## 1. 问题卡必查项（Problem：物理问题是什么）

| # | 必查项 | 通过标准 / 常见退回原因 |
|---|---|---|
| P1 | **物理定义与 regime** | `summary`/`regime` 明确几何维度、定常/非定常、层流/湍流、可压/不可压、Re/Ma 等范围；说明哪些情况**不属于**该问题。只写“圆柱绕流”而无 regime 或把适用条件写错，退回。 |
| P2 | **几何、边界条件与物性** | 关键尺度/坐标系/无量纲几何、来流/出口/壁面/对称/远场边界、流体物性（密度、黏度、状态方程等）可核对；未知写“待确认”，不编造数值。缺边界类型或把侧边界/风洞条件混写，退回。 |
| P3 | **控制方程与无量纲数** | `governing_equations` 与 `nondimensional_groups` 定义清楚（特征长度、参考速度、归一化方式）；无量纲数（如 Re/Ma）的定义与卡片/参考文献一致。 |
| P4 | **目标量与统计口径** | `target_quantities` 至少一项；每项有 `name`、严格 `definition`、单位/无量纲说明；区分时均、rms、峰值振幅、峰峰值、统计窗口与提取方法。把 rms 当振幅或未写统计口径，退回。 |
| P5 | **验收口径与参考边界** | `acceptance` 说明参考、容差/验收条件与局限；按 [验收标准](../docs/验收标准_工程可行与学术验证.md) 区分**工程可行性（≤5% 筛选，非验证级）**与**学术验证**；文献离散范围/二手转引不得写成自动阈值或实验误差条；“待确认”是允许的，但不得把未核验数值写成确定值。 |
| P6 | **引用与 EV 真实性** | `related_evidence` 中每个 EV-ID 必须真实存在于 `knowledge/evidence/`，且其 `claim`/`scope` 支持卡内对应表述；推断/估算明确标成推断；不编造 DOI、页码、表值，不把 `leads.md`、二手转引或未核验线索写进 `related_evidence`。 |
| P7 | **状态与文案不吹** | `draft` 不得写成已评审；`reviewed` 只表示问题定义已评审，不代表已有验证解法；`verified` 必须已有至少一个关联配方 `verified` 且完成双人复核。`status_reason` 与 `status` 一致。 |
| P8 | **许可、作者、隐私与大文件** | `authors` 为真实贡献者（已同意署名）；`source` 为公开来源或自有描述；默认内容 `CC-BY-4.0`、代码/脚本 `GPL-3.0-or-later`；含不宜 CC-BY 的第三方内容须 `license: pending` 并在 `license_note` 说明，不得擅自再许可。无私有/受控/未公开数据、本机路径、密钥、个人敏感信息、大二进制（PDF/CAD/网格/case/图片/归档等）；参考文献只留短摘要/链接/EV-ID。 |
| P9 | **可复现信息** | 提供评审/复现需要的公开信息或在卡内写明缺口：域尺寸与边界类型、网格/时间步思路、初始/统计窗口、目标量提取方式、相关公开配方的位置或 `related_cases`（若有）；私有资产不入库，但应说明“未公开/待确认”。 |
| P10 | **关联完整性** | `related_cases` 只填 `cases/catalog.yaml` 中存在的 id 且状态语义未被夸大；`related_recipes` 与配方 `problem_ids` 双向一致；`related_evidence` 存在且可追溯；catalog 与卡片字段一致（id、title、status、problem_type、domain、summary、关联列表、updated）。 |

> 问题卡评审还要问一句：**“这张卡有没有把某一种解法写死成问题本身？”** 问题卡只写 what；不同 solver/解析/文献方法应各自作为配方卡关联。

## 2. 配方卡必查项（Recipe：怎么求解）

| # | 必查项 | 通过标准 / 常见退回原因 |
|---|---|---|
| R1 | **solver / 方法 / 实现状态** | `solver` 与 `approach_type` 一致：solver 名称与版本（或“解析/文献方法/后处理”）、是否本库实现、是否只整理外部方法；仅想法写 `proposed`，未运行不得暗示有结果。 |
| R2 | **方法与模型** | `method_summary`/`model_and_turbulence`/`mesh_and_geometry` 写清控制方程/模型、湍流/转捩/壁面处理、可压缩性、网格/几何处理与域要求；只贴自己的摘要或公开链接，不粘贴私有设置或未授权原文。 |
| R3 | **数值设置与后处理** | `numerical_settings` 写清时间步、内迭代、离散格式、求解器/收敛检查、预算（或明确未运行/待确认）；`postprocessing` 写清目标量提取、统计窗口、拟合/FFT/平均方式与不确定度；不得把未经验证的数值称为“推荐值/阈值”。 |
| R4 | **验证证据真实性** | `validation_evidence` 每项 `kind/ref/note` 真实：`case_record` 指向 `cases/catalog.yaml` 存在的 case（并写出该 case 实际状态）；`literature_evidence` 指向真实 EV-ID；`snapshot`/`result_json`/`report` 指向仓库允许公开目录中实际存在且冻结的文件；`reasoning` 只是推理、不能单独支撑验收。禁止私有运行目录、已忽略路径、本机路径或编造证据。 |
| R5 | **状态与验收不吹** | `proposed`=只有想法；`draft`=方法已记但未复现/未验收；`diagnostic_only`=跑过但未收敛/未周期饱和/未过预设验收（至少一条非 `none` 证据并写清原因）；`reviewed`=方法/设置已评审（不代表验收）；`verified`=预设 acceptance/tolerance 通过、证据冻结、审查完成。**未满足不得写 `verified`**；文献方法/诊断试算不得冒充验收。 |
| R6 | **局限与已知坑** | `limitations`/`known_pitfalls` 说明适用范围、不适用场景、网格/域/时间步/预算限制、符号或监测器口径、失败尝试；诊断/未收敛原因不能省略。 |
| R7 | **复现步骤/缺口** | 给出复现所需的关键设置、统计窗口、后处理步骤，以及公开输入/配置/命令/链接（若不能公开则写明缺口）；只引用仓库内公开证据或外部公开链接，不把私有算例产物写进卡。 |
| R8 | **许可、作者、隐私与大文件** | 同 P8；配方卡默认 `CC-BY-4.0`、代码/脚本 `GPL-3.0-or-later`；第三方材料不得擅自再许可；无私有数据、本机路径、密钥、个人敏感信息、大二进制。 |
| R9 | **关联与“不覆盖”** | `problem_ids` 至少一个且对应问题卡已在目录登记、问题卡 `related_recipes` 反向列出本配方；同一问题的新方法用**新 id** 并说明与已有配方的差异/对比，不覆盖他人配方；`related_evidence`/`related_cases` 真实存在；catalog 与卡片一致。 |

## 3. 状态升级 / 降级条件与维护者动作

> 状态枚举与校验器一致：问题卡 `proposed → draft → reviewed → verified → deprecated`；配方卡 `proposed → draft → reviewed → verified → deprecated`，另有诊断分支 `diagnostic_only`（跑过但未验收）。任何升级都要同步卡片与 `catalog.yaml`（状态、`status_label`、摘要、关联、`updated`）并跑离线校验。

### 3.1 问题卡

| 迁移 | 升级条件（机器可查 + 人工确认） | 维护者动作 |
|---|---|---|
| 新建/线索 → `proposed` | schema 必需字段齐全（未知写“待确认”）；`related_evidence` 只能填真实 EV-ID；来源公开安全 | 分类、去重、标签 `problem`/`needs-triage`；可先保留为 Issue 摘要，字段不全时不要伪造内容 |
| `proposed` → `draft` | P1–P10 必查项已按当前已知信息填完整；引用/许可/公开安全初检通过；catalog 与卡片一致 | 确认字段完整，更新 `status`/`status_reason`/`updated` 并同步 catalog；打 `needs-review`（标签创建后）或记录待评审 |
| `draft` → `reviewed` | 至少 **1 名非作者独立领域评审人**确认 P1–P10（尤其问题定义、验收口径、EV 引用真实且被正确使用）；`reviewed_by` 非空、`reviewed_at` 为真实评审日期 `YYYY-MM-DD`；**不代表已有验证解法** | 核实评审人独立性/无利益冲突与日期；卡片与 catalog 同步改为 `reviewed` 及对应 `status_label`；在 PR/Issue 记录评审结论 |
| `reviewed` → `verified` | 已满足 `reviewed` 条件；`related_recipes` 中至少 **1 张配方状态为 `verified`**；问题卡完成**双人复核**（至少 2 名独立复核人，原评审 + 配方验收复核/第二领域，若原仅 1 人须补签；`reviewed_by` 列出，`reviewed_at` 更新为最后签署日）；不能因 case `verified` 或作者自评自动升级 | 核对至少一个关联配方确为 `verified`、双向关联一致、EV 与验收口径无误；卡片与 catalog 同步改为 `verified` 与 `status_label`；写清“至少一个配方已验收”的范围 |
| 任意 → `deprecated` | 被新问题替代/合并、作者撤回、或发现定义/引用/许可/隐私问题；`status_reason` 写清原因与替代 id（如有） | 卡片与 catalog 同步 `deprecated` 与对应 `status_label`；保留 id 与历史；通知贡献者；隐私/安全紧急情况先限制或移除敏感内容，再在不泄露细节的前提下记录 |
| `reviewed`/`verified` → `draft`/`deprecated`（降级） | 发现引用不实、过吹、验收失效、不可复现、许可/隐私问题或作者申请撤回 | **维护者可直接降级/废弃并写明原因，无需作者同意**；不得静默保留 `reviewed`/`verified`；同步 card/catalog 与相关配方状态说明 |

### 3.2 配方卡

| 迁移 | 升级条件（机器可查 + 人工确认） | 维护者动作 |
|---|---|---|
| 新建/线索 → `proposed` | schema 必需字段齐全；`problem_ids` 至少一个已登记且双向关联的问题；只描述方法思路/路线，无结果宣称 | 分类/去重；标签 `recipe`/`needs-triage`；可先留 Issue，由维护者代录时保留署名 |
| `proposed` → `draft` | R1–R9 按当前已知信息写清（solver/方法/设置/后处理/局限/复现缺口，未运行处写“未运行/待确认”）；证据/许可/公开安全初检通过；catalog 与卡片一致 | 更新 `status`/`status_reason`/`updated` 并同步 catalog；进入待评审队列 |
| `draft` → `diagnostic_only` | 实际运行过/有数据，但未收敛、未周期饱和、未通过预设验收或证据不足以验收；`validation_evidence` 至少一条非 `none` 的真实条目（如指向 `diagnostic_only`/`in_progress` 的 `case_record`、公开报告或推理）；`status_reason` 写清未验收原因 | 核对证据条目真实存在、对应 case 状态未被夸大；改为 `diagnostic_only` 并同步 catalog；在卡内明确“不可作为验证结论” |
| `proposed`/`draft`/`diagnostic_only` → `reviewed` | 至少 1 名非作者独立领域评审人审过方法/模型/设置/后处理表述；`reviewed_by` 非空、`reviewed_at` 为真实日期；如原为 `diagnostic_only`，`status_reason` 保留未验收说明；**reviewed 不等于结果已验证** | 核实独立性/无利益冲突，更新卡片与 catalog 为 `reviewed` 与 `status_label`，记录评审结论 |
| `reviewed` → `verified` | 必须同时满足：① `reviewed_by` 非空、`reviewed_at` 有效，且完成**双人独立复核**（至少 2 名非作者：至少 1 名领域评审 + 1 名证据/许可复核或第二领域；写入 `reviewed_by`，PR 记录角色/日期/对应 commit）；② 预设 `acceptance`/容差通过，统计窗口、网格/时间步、不确定度写清；③ 有**冻结证据**：`case_record` 指向 `cases/catalog.yaml` 中 `verified` 的 case，**或** `snapshot`/`result_json`/`report` 指向仓库允许公开目录（`cases/`、`knowledge/`、`benchmarks/`、`docs/`）内实际存在且已冻结的文件（记录 commit/哈希/冻结日期）；④ `literature_evidence`/`reasoning` 不能单独充当合格验收证据；⑤ 与问题双向关联有效 | 逐项核对评审记录、证据与冻结文件（必要时抽查哈希）、是否满足双人独立；卡片与 catalog 同步改为 `verified` 与 `status_label`；更新 `status_reason` 与 `updated`；记录 credit。任一项不满足：保持 `reviewed`/`diagnostic_only`/`draft`，不得给 `verified` |
| 任意 → `deprecated` | 被新配方替代、方法过时/不安全、作者撤回、或发现证据/许可/隐私问题；`status_reason` 写清原因与替代 id | 卡片与 catalog 同步 `deprecated` 与 `status_label`；保留历史与原因，停止推荐；通知贡献者 |
| `verified`/`reviewed` → `diagnostic_only`/`draft`/`deprecated`（降级） | 发现未收敛/统计错误、证据不实或不可复现、验收条件失效、许可/隐私问题或作者申请撤回 | 维护者立即降级/废弃并更新 `status_reason` 与 catalog；不得继续以 `verified` 引用；记录通知与后续复验要求 |

> 机器校验的硬门槛（与 `cfdautopipe/problem_library.py` 一致）：`reviewed`/`verified` 必须有非空 `reviewed_by` 和 `reviewed_at`；`diagnostic_only` 必须至少有一条非 `none` 的 `validation_evidence`；`verified` 还必须有合格证据（`verified` case 的 `case_record`，或允许公开目录中真实存在的冻结文件）；问题卡 `verified` 必须至少关联一张 `verified` 配方。**机器无法判断评审人是否独立、证据是否真的支持结论，这部分靠下面的规则人工把关。**

## 4. 谁可以审 / 双人复核 / 利益冲突 / 撤回

### 4.1 谁可以审
- **领域评审人**：由维护者确认的相关方向志愿者/从业者（外流、水动力、湍流、网格、数值方法等），能独立核对物理定义、边界/无量纲、文献证据与方法设置；至少 1 名独立领域评审人才能把卡片从 `draft` 升为 `reviewed`。
- **证据/许可复核人**：能逐条核对 EV-ID 与原文/范围、来源与许可、隐私/大文件边界；可由具备相关能力的维护者或第二领域评审人担任。
- **维护者**：负责流程、标签、catalog 同步、校验、credit 记录与降级/撤回执行；不能以维护者身份替代领域评审或双人复核。
- 贡献者可以推荐评审人，但需维护者确认其独立性与无利益冲突；首次参与评审的志愿者宜由维护者确认背景。

### 4.2 利益冲突与回避（谁不能审）
- **作者、共同作者、同一项目/团队的直接合作者、导师/学生、存在雇佣/资助/商业利益或亲友关系者**不得作为该卡或该 PR 的独立评审人签字；他们可以发表评论，但不得计入 `reviewed_by` 独立评审。
- 参与者应主动声明利益冲突；无法回避时须在 PR/审查记录中披露，并由维护者指定另一名无冲突评审人补足人数。隐瞒冲突的评审签字无效。

### 4.3 双人复核
- `reviewed`：至少 **1 名**非作者独立领域评审人签字 + `reviewed_at`。
- `verified`：至少 **2 名**独立复核人（领域评审 + 证据/许可复核，或领域 + 第二领域），**均非作者/共同作者/直接合作者**，同一人不能兼任两个角色；两人的 handle 写入 `reviewed_by`，PR/审查记录分别写明角色、日期与对应 commit，`reviewed_at` 取最后签署日期。
- 只有 1 名评审人、作者自评、或无合格冻结证据时：最高保持 `reviewed`/`diagnostic_only`/`draft`，**不得标 `verified`**。维护者/领域志愿者没有时间时，宁可保持低状态，也不要代签。

### 4.4 撤回、降级与异议
- **作者主动撤回**：可随时在 Issue/PR 或联系维护者申请撤回/降级；维护者停止合并，已在库卡片改为 `deprecated`（写原因）或降回 `draft`/`diagnostic_only`，保留历史记录与 credit。
- **第三方异议**：可向维护者提出具体问题（引用哪条 EV/数值/验收口径有误）；公开 Issue 中不要粘贴敏感/私有材料，隐私或安全事项请先通过仓库维护者公开资料中的私下渠道联系；未配置私下渠道时，先只说明“需联系维护者”而不公开细节。
- **维护者依职权降级**：发现虚假/错误引用、过吹、不可复现、许可/隐私问题或验收失效时，维护者可立即降级 `verified`/`reviewed` 至 `draft`/`diagnostic_only`/`deprecated` 并同步 catalog；在 `status_reason`/PR 记录原因，不泄露敏感细节；必要时先限制或移除敏感内容，再补记录。
- **追溯**：降级/废弃不删除既有 id、历史与 `status_reason`；重新满足条件时按正常评审流程重新升级，不能只改状态字段。

## 5. 评审记录模板（可复制到 PR / Issue 评论）

```text
卡片 id / 对应 commit：
评审人（GitHub handle 或姓名）/ 角色：领域评审 / 证据与许可复核 / 维护者
评审日期（YYYY-MM-DD）：
利益冲突声明：本人不是作者、共同作者或同一项目直接合作者；无未披露利益冲突。
核对结果：通过 / 需修改 / 退回
- 问题卡 P1–P10 或配方卡 R1–R9：逐项结论（列出核对的 EV-ID、case id、冻结文件/哈希）
- 建议状态（不自动升级）：
- verified 双人复核第二人（如适用）/ 角色 / 日期：
- 待补项与复验条件：
```

## 6. 提交前自检命令（离线、只读）

```powershell
.\.venv\Scripts\python.exe scripts\validate_problem_library.py
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
.\.venv\Scripts\python.exe tests\test_problem_library.py
```

- 涉及 `cases/catalog.yaml` 或算例索引时，再跑 `.\.venv\Scripts\python.exe tests\test_case_library.py`。
- 上述命令通过仅代表程序校验与公开卫生通过；**领域评审、独立性、引用原文核对与双人复核仍按本清单人工执行**。
- 公开文件只收 UTF-8 文本；`--ci` 会检查私有路径、明显凭据、大二进制/禁用后缀与本地 Markdown 链接。GitHub Actions 离线校验已启用（PR/push main，见 [.github/workflows/README.md](../.github/workflows/README.md)）；真实运行需 push 后在 Actions 页面确认，且 CI 不替代人工评审。
