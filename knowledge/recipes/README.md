# 社区配方/解法库（Recipes：怎么求解）

> 这里回答 **“用什么方法/设置去求解一个问题”**：solver、模型/湍流、网格/几何处理、数值设置、后处理、验证证据、局限与已知坑。
> 问题本身写到 [knowledge/problems/](../problems/README.md)；同一问题可以有多张配方卡（不同 solver、解析、文献方法或后处理思路），不要把“某一种做法”写死进问题卡。
>
> - 机器可读索引：[catalog.yaml](catalog.yaml)；字段契约：[schema/recipe.schema.json](schema/recipe.schema.json)、[schema/catalog.schema.json](schema/catalog.schema.json)
> - 模板：[templates/recipe/recipe.yaml](../../templates/recipe/recipe.yaml)；贡献说明：[docs/贡献指南_问题与解法.md](../../docs/贡献指南_问题与解法.md)
> - 第一次贡献：[5 分钟贡献走查](../../docs/快速开始_贡献问题与配方.md)（给已有问题加新配方的最短路径）；提交前/评审时对照：[知识库评审清单](../REVIEW_CHECKLIST.md)
> - 文献证据仍在 [knowledge/evidence/](../evidence/)（只读、已核验 EV-ID）；问题本身写到 [knowledge/problems/](../problems/README.md)。

## 当前种子配方（没有已验证配方）

当前 **10 张配方：3 张 `diagnostic_only`、5 张 `draft`、2 张 `proposed`；0 `reviewed`、0 `verified`**（数量/状态以 [catalog.yaml](catalog.yaml) 与校验输出为准）。

| 配方 `id` | 关联问题 | 方法类型 / solver | 状态 | 验证证据与边界 |
|---|---|---|---|---|
| [`cyl-re100-2d-fluent-diagnostic`](cards/cyl-re100-2d-fluent-diagnostic.yaml) | `cylinder-re100-2d` | Fluent 2025 R1，二维层流瞬态 | `diagnostic_only` 仅诊断（未验收，不可作验证结论） | 只引用 `cylinder2d_re100`（diagnostic_only）：600 步试算未收敛/未周期饱和，不可作验证结论 |
| [`cyl-re100-2d-lit-fvm-qu2013`](cards/cyl-re100-2d-lit-fvm-qu2013.yaml) | `cylinder-re100-2d` | 文献：有限体积/分步法（Qu et al. 2013） | `draft` 草稿（方法已记，未验收） | 引用已核验 `QU-2013-*`；仅方法与量级参考，非本库实现 |
| [`suboff-added-mass-3d-starccm-pmm`](cards/suboff-added-mass-3d-starccm-pmm.yaml) | `suboff-added-mass-3d` | STAR-CCM+ 重叠网格 + 规定 PMM 运动 | `draft` 草稿（方法已记，未验收） | 无公开可复核证据；仅抽象方法摘要，未发表数据/参数不公开 |
| [`suboff-added-mass-3d-fluent-bxxx-proposed`](cards/suboff-added-mass-3d-fluent-bxxx-proposed.yaml) | `suboff-added-mass-3d` | Fluent / B-xxx 通用路径：overset + 规定刚体运动（未实现） | `proposed` 提议（思路/未验证） | 无证据：通用能力缺口待评估/实现，不得写一次性求解脚本 |
| [`naca0012-finite-wing-3d-dns-proposed`](cards/naca0012-finite-wing-3d-dns-proposed.yaml) | `finite-wing-naca0012-3d` | 高保真三维非定常 DNS/解析尺度（文献思路） | `proposed` 提议（思路/未验证） | 引用已核验 `PANDI-MITTAL-2023-*`；本库未实现、未复跑 |
| [`test-geometry-procedural-generation`](cards/test-geometry-procedural-generation.yaml) | `simple-test-geometry-generation` | Gmsh/OpenCASCADE 参数化生成封闭圆柱、开口圆柱、T 形三通（通用方法） | `draft` 草稿（方法已记，未验收） | 无；不是示例 STL 的原始生成脚本，未在本轮实现/运行；不随库上传 STL |
| [`gci-three-grid-postprocessing-celik2008`](cards/gci-three-grid-postprocessing-celik2008.yaml) | `gci-three-grid-discretization-uncertainty` | 外部文献后处理：三套网格 GCI（Celik et al. 2008 流程） | `draft` 草稿（方法已记，未验收） | 引用已核验 `CELIK-GCI-001`–`014`；仅流程/公式/报告清单，非本库实现或运行结果，未验收 |
| [`m107-axisym-zero-yaw-rans-ferfouri2025`](cards/m107-axisym-zero-yaw-rans-ferfouri2025.yaml) | `m107-axisymmetric-zero-yaw-drag` | 外部文献：二维轴对称定常 RANS，O/C 网格 × Realizable k-ε / SST k-ω | `draft` 草稿（方法已记，未验收） | 引用已核验 `FERFOURI-2025-001`–`004`；仅 M107 二维零攻角零转速文献方法，非本库复跑，不是 ANSR/Magnus 验证 |
| [`naca0012-2d-re6m-sst-workflow`](cards/naca0012-2d-re6m-sst-workflow.yaml) | `naca0012-2d-re6m-rans-benchmark` | Fluent 2025 R1，二维可压缩定常 RANS，SST k-ω，单网格诊断流程（α=0°/10°） | `diagnostic_only` 仅诊断（未验收，不可作验证结论） | 引用已核验 `NASA-TMR-NACA0012-2D-001`–`004` 作工况/几何/对比量依据；内部自算记录（内部工作目录，不随公开仓库分发；非验证级）。单网格 53,094 cells、无 GCI/点涡修正/Prt=0.9；α=0° continuity 平台 ~1.8e-5；α=10° CL 落在 TMR SSTm 范围、CD 高约 2.3%，仅诊断对照。设置依据：[docs/计算设置_二维NACA0012.md](../../docs/计算设置_二维NACA0012.md) |
| [`cylinder3d-polyhexcore-watertight-workflow`](cards/cylinder3d-polyhexcore-watertight-workflow.yaml) | `cylinder3d-thin-span-mesh-quality` | Fluent 2025 R1 3D Watertight 网格调优：Poly-Hexcore vs tetra/Hexcore + BOI（内部试作） | `diagnostic_only` 仅诊断（未验收，不可作验证结论） | 无外部 EV；内部网格试作记录（内部工作目录，不随公开仓库分发；仅网格质量、不是验证级）。A 为 77,810 polyhedra、官方 OQ 0.563112/Squish 0.436888/AR 14.2221、0 负/零体积、BL6 完整；Fluent 对全 polyhedral zone 不报告 Equivolume Skewness（N/A，不是 0 或通过）。A 的 30 步 bounded smoke 已由另一工作流完成（仅算法可运行性，仍非物理验证），A 仍为候选、非生产/验证级。 |

> 当前 **0 个 `reviewed`、0 个 `verified` 配方**。所有种子卡 `license: CC-BY-4.0`、`authors: ["PolarisRen"]`、`reviewed_by: []`（内容许可 CC-BY-4.0；代码/脚本 GPL-3.0-or-later）。不要把 `draft`、`proposed` 或 `diagnostic_only` 当作“已验证”。

## 配方卡状态（未验收不得 verified）

| `status` | 固定 `status_label` | 含义 | 进入条件 / 不能做什么 |
|---|---|---|---|
| `proposed` | 提议（思路/未验证） | 只有方法想法/路线，未实现或未跑 | 写清思路与 gap；不能引用为结果 |
| `draft` | 草稿（方法已记，未验收） | 方法已整理，但未复现/未通过验收 | 可记录已核验的文献方法背景；不能写 verified |
| `diagnostic_only` | 仅诊断（未验收，不可作验证结论） | 跑过/有数据，但未收敛、未周期饱和或未过预设验收 | 至少一条非 `none` 的验证证据；必须写清未验收原因；不能引用为验证结论 |
| `reviewed` | 方法已评审（不代表已验收） | 领域维护者审过方法/设置表述（不等于结果通过验收） | `reviewed_by`、`reviewed_at` 必填；仍不能称 verified |
| `verified` | 已验收（有冻结证据与审查记录） | 预设 acceptance/tolerance 通过、证据冻结、领域审查完成 | `reviewed_by/at` 非空 + 至少一条合格证据：`case_record` 指向 `cases/catalog.yaml` 中 `verified` 的 case，或 `snapshot/result_json/report` 指向仓库允许公开目录中实际存在的文件；未验收贡献不得写 verified |
| `deprecated` | 已废弃/被取代 | 方法过时/不安全/被新配方替代 | 保留历史与原因；不得继续推荐 |

### 与 `cases/` 状态映射

| `cases` 状态 | 配方可处状态 | 说明 |
|---|---|---|
| `draft` | `proposed` / `draft` | 未开始，不能 verified |
| `in_progress` | `draft` / `proposed` | intake/离线诊断不足以验收 |
| `diagnostic_only` | `diagnostic_only`（推荐）或 `draft` | 仅诊断；不可当验证结论 |
| `verified` | 可在审查后标 `verified`（仍需 reviewed_by/at 与合格证据） | 不是自动升级；仍需配方自身验收口径 |
| `reference` | 可支持问题的外部参考，但配方需独立复现验收才可 `verified` | 外部参考不是本库已验证配方 |

> 问题卡状态与配方状态分别维护。一个问题的 `verified` 需要至少一个关联配方为 `verified`；反过来，配方 `verified` 要求问题已登记且双向关联（不要求问题必须先 verified，但问题定义必须有效并经评审后由维护者决定）。

## 新增/修改配方卡

1. 阅读 [模板](../../templates/recipe/recipe.yaml)、[5 分钟贡献走查](../../docs/快速开始_贡献问题与配方.md) 与 [贡献指南](../../docs/贡献指南_问题与解法.md)；不会写代码可以先提 Recipe Issue 表单（[.github/ISSUE_TEMPLATE/recipe.yml](../../.github/ISSUE_TEMPLATE/recipe.yml)；已知仓库 `https://github.com/PolarisRen/cfd-ai-infra`，正式发布/迁移后以维护者更新为准）。
2. 复制模板到 `knowledge/recipes/cards/<id>.yaml`；在 [catalog.yaml](catalog.yaml) 登记一致字段（`id`/标题/状态/`problem_ids`/方法类型/`solver`/摘要/关联/`updated`），并把该配方 id 加入对应问题卡的 `related_recipes`、同步 [problems catalog](../problems/catalog.yaml) 中该问题的 `related_recipes`/`updated`。
3. 如实填 `status`、`status_reason`、`validation_evidence`；只引用真实存在的 case id / EV-ID / 仓库公开证据路径（`verified` 的冻结证据文件须在 `cases/`、`knowledge/`、`benchmarks/`、`docs/` 下真实存在）。**没有通过预设验收就不要写 verified**；仅跑过但未收敛/未饱和写 `diagnostic_only` 并写清原因。
4. 同一问题可以继续提交不同 solver/解析/后处理配方：不要覆盖别人的配方；用新 id 并说明与已有配方的差异、适用边界与对比证据。失效/被替代的配方改 `deprecated` 并写原因。
5. 禁止上传私有数据、未公开算例原文/结果、未授权文献全文/图表、本机路径、密钥、大二进制（CAD/网格/case/PDF 等）；只写方法摘要、DOI/链接与已核验 EV-ID。
6. 评审与升级：领域评审人按 [评审清单](../REVIEW_CHECKLIST.md) 逐项核对（solver/方法/设置/证据/状态/局限/复现步骤）。`reviewed` 需至少 1 名非作者独立领域评审人及真实 `reviewed_by`/`reviewed_at`（不代表验收）；`verified` 还需预设验收通过、冻结证据与双人复核（领域 + 证据/许可或第二领域），作者不得自评/代签。维护者同步卡片与 catalog 状态/`status_label`/`updated`，并记录 credit；作者可申请撤回/降级，维护者可依评审清单降级或标 `deprecated`。
7. 本地校验：

   ```powershell
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
   ```

## 信用与引用

- 配方卡 `authors` 记录贡献者署名/ID（可填 GitHub handle；无需公开邮箱）；引用某配方时写 `配方卡 <id>（CFDAutoPipe community recipe library，contributors 以卡内为准）`，并注明状态（如 `diagnostic_only` 或 `verified`）与日期。未验证配方不得在论文中写成已验证方法或当作同行评议结论。
- 对配方有实质贡献（新 solver/解析解法、可复现证据、重要审查/复现）的贡献者按贡献指南获得作者列表/致谢/发布说明 credit；DCO `Signed-off-by` 只证明贡献权利与来源，不等同于学术作者身份。
- 内容/配方卡与文档采用 **CC-BY-4.0**，代码/脚本采用 **GPL-3.0-or-later**；贡献者保留版权并同意按仓库许可证发布自己拥有的部分。含不宜 CC-BY 的第三方材料请保留 `license: pending` 并在 `license_note` 说明；第三方材料不得由贡献者擅自再许可。
