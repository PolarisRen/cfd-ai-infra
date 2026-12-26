# 社区问题库（Problems：问题是什么）

> 这里回答 **“物理问题是什么”**：几何/物性/边界、控制方程与无量纲数、目标量、参考与验收口径、已知坑。
> 这里**不写某一种求解步骤**——怎么求解放到 [knowledge/recipes/](../recipes/README.md)（同一问题可有多张配方卡：Fluent、解析、文献方法或其他）。
>
> - 机器可读索引：[catalog.yaml](catalog.yaml)；字段契约：[schema/problem.schema.json](schema/problem.schema.json)、[schema/catalog.schema.json](schema/catalog.schema.json)
> - 模板：[templates/problem/problem.yaml](../../templates/problem/problem.yaml)；贡献说明：[docs/贡献指南_问题与解法.md](../../docs/贡献指南_问题与解法.md)
> - 第一次贡献：[5 分钟贡献走查](../../docs/快速开始_贡献问题与配方.md)（Issue 表单 → 模板 → 校验 → PR/DCO → 审查 → credit）；提交前/评审时对照：[知识库评审清单](../REVIEW_CHECKLIST.md)
> - 文献证据仍在 [knowledge/evidence/](../evidence/)（只读、已核验 EV-ID）；本目录不改证据内容。

## 当前种子问题（均为待评审草稿，不是已验证结论）

当前 **8 张问题卡均为 `draft`（0 `reviewed`、0 `verified`）**；数量与状态以 [catalog.yaml](catalog.yaml) 和校验输出为准，卡片数值/引用细节以已核验 EV-ID 与审计结果为准。

| 问题 `id` | 标题 | 状态 | 关联证据 EV | 关联本地 case | 关联配方 |
|---|---|---|---|---|---|
| [`cylinder-re100-2d`](cards/cylinder-re100-2d.yaml) | 二维圆柱绕流 Re=100：时均阻力、升力脉动与涡脱落频率 | `draft` 草稿/待评审 | Qu 2013、Henderson 1995（`QU-2013-*`、`HENDERSON-1995-*`） | `cylinder2d_re100`（仅诊断） | Fluent 诊断试算 `diagnostic_only`；Qu 2013 文献方法 `draft` |
| [`suboff-added-mass-3d`](cards/suboff-added-mass-3d.yaml) | 三维全附体水下航行体（SUBOFF 类）附加质量：PMM 规定简谐运动 | `draft` 草稿/待评审 | 暂无已核验文献证据（公开来源待确认） | `added_mass_3d`（进行中，未验收） | STAR-CCM+ 方法草稿 `draft`；B-xxx overset 路线 `proposed` |
| [`finite-wing-naca0012-3d`](cards/finite-wing-naca0012-3d.yaml) | 三维有限展长 NACA 0012 矩形翼（Re_c=1000）：时均升阻力与有限翼效应 | `draft` 草稿/待评审 | Pandi & Mittal 2023（`PANDI-MITTAL-2023-*`） | 无 | 高保真 DNS 思路 `proposed`（本库未实现） |
| [`simple-test-geometry-generation`](cards/simple-test-geometry-generation.yaml) | 简单测试几何的程序化生成：封闭圆柱、开口圆柱与 T 形三通/开口壳 | `draft` 草稿/待评审 | 无（通用方法，无文献证据） | 无 | 通用参数化生成方法 `test-geometry-procedural-generation`（draft；未运行/未验收） |
| [`gci-three-grid-discretization-uncertainty`](cards/gci-three-grid-discretization-uncertainty.yaml) | 三套网格离散误差与 GCI 报告：观测阶、外推误差与迭代收敛（Celik et al. 2008 流程） | `draft` 草稿/待评审 | Celik et al. 2008（`CELIK-GCI-001`–`014`） | 无 | GCI 三网格后处理文献方法 `gci-three-grid-postprocessing-celik2008`（draft；未在本库实现/复跑） |
| [`m107-axisymmetric-zero-yaw-drag`](cards/m107-axisymmetric-zero-yaw-drag.yaml) | 155 mm M107 零攻角阻力（Mach 0.5–3.0）：二维轴对称定常 RANS 基准 | `draft` 草稿/待评审 | Ferfouri et al. 2025（`FERFOURI-2025-001`–`004`） | 无 | 二维轴对称定常 RANS 文献方法 `m107-axisym-zero-yaw-rans-ferfouri2025`（draft；未复跑） |
| [`naca0012-2d-re6m-rans-benchmark`](cards/naca0012-2d-re6m-rans-benchmark.yaml) | 二维 NACA 0012 翼型高 Re 定常 RANS（M=0.15, Re=6e6）：升阻力与表面量基准 | `draft` 草稿/待评审 | NASA TMR 2DN00（`NASA-TMR-NACA0012-2D-001`–`004`） | 无（内部单网格诊断记录未登记为 case） | Fluent SST k-ω 单网格诊断流程 `naca0012-2d-re6m-sst-workflow`（diagnostic_only；非验证结论） |
| [`cylinder3d-thin-span-mesh-quality`](cards/cylinder3d-thin-span-mesh-quality.yaml) | 三维薄展向圆柱（0.2D z-对称切片）网格质量与边界层完整性（内部试作） | `draft` 草稿/待评审 | 无（内部网格试作，非外部证据） | 无（未登记为 case） | Watertight 网格调优 `cylinder3d-polyhexcore-watertight-workflow`（diagnostic_only；网格质量试作，A 另有 30 步 bounded smoke，仅算法可运行性、非物理验证） |

> 所有种子卡 `license: CC-BY-4.0`、`authors: ["PolarisRen"]`、`reviewed_by: []`：内容/文档许可为 CC-BY-4.0（代码/脚本 GPL-3.0-or-later）；评审人待用户/领域志愿者确认。种子卡里的文献数值均来自已核验 `knowledge/evidence/` 的 EV-ID；未核验的来源/私有数据不写入。

## 问题卡状态（与 cases 状态不是同一套）

| `status` | 固定 `status_label` | 含义 | 进入条件 |
|---|---|---|---|
| `proposed` | 提议（线索/待整理） | 只是问题线索/想法，尚不能作为完整问题卡 | 公开来源/维护者可认领整理 |
| `draft` | 草稿/待评审 | 已按模板整理问题定义，但未完成领域评审 | 字段完整、引用/许可初检通过 |
| `reviewed` | 问题定义已评审（不代表已有验证解法） | 领域维护者评审过问题表述、边界、引用与验收范围的合理性 | `reviewed_by`、`reviewed_at` 非空；**不表示有任何可验收解法** |
| `verified` | 已验证（至少一个关联配方已验收） | 问题定义经评审，且至少一个关联配方达到 `verified`（有冻结证据与审查记录） | 同时满足 `reviewed` 条件 + 至少一个 `related_recipes` 为 `verified` |
| `deprecated` | 已废弃/合并 | 被新问题替代/合并或撤回，保留历史 | 写清替代 id 或原因 |

> 不存在“问题卡是 draft 却自动成为 verified”的路径；问题卡本身不替代算例验收。

### 与 `cases/`（本地算例索引）的映射

| `cases/catalog.yaml` 状态 | 对应的问题/配方状态 | 说明 |
|---|---|---|
| `draft` | 问题 `proposed` 或 `draft`；配方 `proposed` 或 `draft` | 只是草稿/输入；不得写 verified |
| `in_progress` | 问题通常 `draft`；配方 `draft`（仅 intake/离线诊断不算验收） | 可关联 `related_cases`，但不自动提升问题/配方 |
| `diagnostic_only` | 配方可标 `diagnostic_only`（必须带未验收原因/证据）；问题仍独立评审 | 仅诊断，不可当验证结论；`verified` 配方不能只引用 diagnostic_only 的 case |
| `verified` | 仅当配方自身验收通过且经审查才可 `verified`；问题需至少一个 verified 配方才可 `verified` | case 可用作 `case_record` 证据；仍不能跳过配方审查 |
| `reference` | 外部基准可支撑问题的文献/参考引用；配方需独立复现验收才可 `verified` | 外部参考不是本库已验证配方；文献事实只引用 EV-ID |

本目录不自动改写 `cases/` 或 `knowledge/evidence/`。已验证的配方以 `knowledge/recipes/` 为准；本地算例运行产物/私有项目不进入公开问题库。

## 新增/修改问题卡

1. 看 [模板](../../templates/problem/problem.yaml) 与 [5 分钟贡献走查](../../docs/快速开始_贡献问题与配方.md)；不会写代码/不会 YAML 也可在仓库 Issues 页选择 Problem 表单（[.github/ISSUE_TEMPLATE/problem.yml](../../.github/ISSUE_TEMPLATE/problem.yml)）提交摘要。已知仓库：`https://github.com/PolarisRen/cfd-ai-infra`（正式发布/迁移后以维护者更新为准）。
2. 复制模板到 `knowledge/problems/cards/<id>.yaml`，并在 [catalog.yaml](catalog.yaml) 登记同一 `id`、标题、状态、类型、domain、摘要、关联列表与 `updated`；如关联配方，确保 recipe 的 `problem_ids` 反向列出本问题，并把 recipe id 写入本卡 `related_recipes`。
3. 参考来源/数值只用已核验 EV-ID（`related_evidence`）或明确写“待核验/待确认”；禁止编造 DOI/页码/数值，禁止把二手转引当已核验。不要在公开卡上传未授权文献全文/图/表、私有数据、本机路径、密钥或大二进制。必填/必查项见 [评审清单](../REVIEW_CHECKLIST.md)。本地校验：

   ```powershell
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
   ```

4. 提交 PR 并按 [贡献指南](../../docs/贡献指南_问题与解法.md) 完成 DCO 签核与审查。内容/文档采用 `CC-BY-4.0`，代码/脚本采用 `GPL-3.0-or-later`；含不宜 CC-BY 的第三方材料请保留 `license: pending` 并在 `license_note` 说明，贡献者不得自行把第三方材料标为可再分发。
5. 评审与升级：领域评审人按 [评审清单](../REVIEW_CHECKLIST.md) 逐项核对；`reviewed` 需至少 1 名非作者独立领域评审人及真实 `reviewed_by`/`reviewed_at`；`verified` 还需至少一个关联配方为 `verified` 并完成双人复核。作者不得自评/代签；不满足时保持 `proposed`/`draft`（或降级/`deprecated`）。维护者同步卡片与 catalog 状态及 `status_label`、更新 `updated`，并记录 credit。

## 引用与信用

- 引用某问题卡时请写：`问题卡 <id>（CFDAutoPipe community problem library，贡献者/维护者署名以卡内 authors 为准）`；当前种子卡 authors 为 `PolarisRen`（`reviewed_by` 仍为空，评审人待确认）。
- 贡献者信用/引用字段与 DCO 规则见贡献指南；外部文献必须保留原文署名与 EV-ID，不把社区卡当作同行评议论文。
