# 参与贡献（Contributing）

[English](CONTRIBUTING.en.md) | [简体中文](CONTRIBUTING.md)

感谢愿意一起把 CFD 问题库和解法库做得更好！**不会写代码也能贡献**：可以只填 Issue 表单，维护者会协助整理成卡片；熟悉 Git 的贡献者可直接复制模板提 PR。

## 你可以在哪一层贡献

CFDAutoPipe 是本地 CFD **证据记录与工作流平台**（Fluent/STAR 的本地执行、逐次审批、证据与只读工作台层），不是单一宿主插件；它不生成通用算例、不内置 LLM/AI 模型、不是求解器替代品。**当前无验证级结果；2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。** 贡献者可以按自己擅长的层选择：

| 层 | 目录/入口 | 典型贡献 |
|---|---|---|
| 核心库 | `cfdautopipe/` | 校验、规划、求解适配、证据/审批、报告、文档规范化 |
| CLI / 批处理 | `cfdautopipe/cli.py`、`batch_run.py`、`scripts/` | 命令行工作流、离线校验、批量安全执行 |
| MCP | `cfdautopipe/mcp_server.py` | 只读/受限工具、资源、提示词 |
| 工作台 | 当前主工作台：`cfdautopipe/workbench_api.py` + `integrations/dsh/...`（含公开只读 UI 适配器）；`webui/` 是旧 NiceGUI 原型（`legacy`） | 只读进度/结果/知识/产物/方案 B 研究资产视图；旧原型仅作备用/功能对照 |
| 知识库 | `knowledge/problems/`、`knowledge/recipes/`、`docs/` | 物理问题、解法/配方、证据综述、文档 |
| 宿主适配器（可选） | `integrations/` | DSH 等工作台/UI 集成；不是项目核心，也不要求所有贡献者写插件 |

如果你来自 Web、CFD、HPC 或 AI 助手背景，欢迎按上表选一层，不必先学 DSH 插件。

## 先看这几份

- [5 分钟贡献走查](docs/快速开始_贡献问题与配方.md)（第一次来：Issue 表单 → 模板 → 校验 → PR/DCO → 审查 → credit；含已填写示例）
- [贡献指南：问题与解法](docs/贡献指南_问题与解法.md)（流程、内容边界、许可证/DCO、审查标准）
- [知识库评审清单](knowledge/REVIEW_CHECKLIST.md)（问题卡/配方卡必查项、状态升级/降级条件、谁可审、双人复核、利益冲突、撤回）
- [社区问题库](knowledge/problems/README.md)（问题是什么：`knowledge/problems/cards/*.yaml`）
- [社区配方/解法库](knowledge/recipes/README.md)（怎么求解：`knowledge/recipes/cards/*.yaml`，同一问题可有多张配方）
- [报告语言规范](docs/REPORT_STYLE_GUIDE.md)（面向用户的报告、README 与界面文字应使用的平实语言、状态用词和禁用项；[English](docs/REPORT_STYLE_GUIDE.en.md)）
- [外部复现指南](docs/external_replication_guide.md)（离线可复现流程、环境要求、如何提交复现结果；真实求解需本机商业许可与审批，离线/fake 可无许可）与[复现报告 Issue 表单](.github/ISSUE_TEMPLATE/reproduction_report.yml)

## 最短路径

```text
Issue 表单（问题/配方/基准/缺陷/功能）
   → 维护者分类与标注
   → PR 或维护者按模板代录（保留贡献者署名）
   → 自动校验（离线脚本 / CI）
   → 领域志愿者审查
   → 合并、打状态标签、记录 credit
```

1. **提交 Issue**：在仓库 Issues 页（`https://github.com/PolarisRen/cfd-ai-infra/issues`）选择对应表单（[.github/ISSUE_TEMPLATE/](.github/ISSUE_TEMPLATE/)）。只贴可公开的摘要、物理设置、目标量/验收口径、DOI/链接与已核验 EV-ID；**不要上传或粘贴私有/受控/未授权材料、文献全文/图表、本机路径、密钥或大二进制**。
2. **或直接提 PR**：
   - 复制 [templates/problem/problem.yaml](templates/problem/problem.yaml) 到 `knowledge/problems/cards/<id>.yaml` 并在 [knowledge/problems/catalog.yaml](knowledge/problems/catalog.yaml) 登记（字段与卡片一致）；
   - 复制 [templates/recipe/recipe.yaml](templates/recipe/recipe.yaml) 到 `knowledge/recipes/cards/<id>.yaml` 并在 [knowledge/recipes/catalog.yaml](knowledge/recipes/catalog.yaml) 登记；
   - 问题与配方双向关联（问题 `related_recipes` ↔ 配方 `problem_ids`）；提交前本地运行：

     ```powershell
     .\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
     .\.venv\Scripts\python.exe tests\test_problem_library.py
     ```

   - 按 [PR 模板](.github/pull_request_template.md) 填写；Git 提交建议 `git commit -s` 加 DCO `Signed-off-by`（见贡献指南）。
3. **如实标注状态**：`proposed` / `draft` / `diagnostic_only` / `reviewed` / `verified` / `deprecated` 的定义见两份 README 与 [评审清单](knowledge/REVIEW_CHECKLIST.md)。**未验证贡献不得标 `verified`**；仅跑过但未收敛/未过验收只能 `diagnostic_only` 或 `draft`；`reviewed` 需非作者独立评审，`verified` 需双人复核与冻结证据，作者不能自评。
4. **审查与合并**：维护者会检查内容是否可公开、引用/证据是否真实、状态是否过吹、与 `cases/` 和 EV-ID 的链接是否一致；由领域志愿者按 [评审清单](knowledge/REVIEW_CHECKLIST.md) 复核技术内容与利益冲突。作者可申请撤回/降级；维护者可依规降级/标 `deprecated`。合并后按贡献记录 credit/署名。

## 外部复现与报告

- 按 [外部复现指南](docs/external_replication_guide.md) 运行离线/fake 流程（无需许可），或在本机有商业许可并完成逐次审批时做真实求解复现；使用 [复现报告 Issue 表单](.github/ISSUE_TEMPLATE/reproduction_report.yml) 提交公开可复现摘要。
- **复现报告不是自评验证**：不会自动改变 `verified` 状态，也不能声称验证级、正式/签收级 GCI、收敛/网格无关、“已被独立验证”或“AI 已验证”。外部独立复现目前尚无人完成；真实求解需 Fluent/STAR-CCM+ 本机许可与审批，离线/fake 只验证编排/数据契约。

## 内容边界（务必阅读）

- **可以**：自己的问题描述/总结、物理模型与无量纲参数、自己的（可公开）网格/方法步骤、DOI/arXiv/出版社/机构公开链接、引用 `knowledge/evidence/` 的已核验 EV-ID、公开基准的少量必要数值和 caveat。
- **不可以**：受控/敏感/私有/未公开数据、未授权第三方 PDF 全文/图表/大段原文、个人敏感信息、API key/密码/私有地址、大二进制（CAD/网格/case/PDF/图片/归档）、把未核验线索当 verified、把私有项目或运行产物搬进公开仓库。
- 如需公开数据/代码，请放到获得许可的独立公开数据仓库/DOI 并在问题/配方卡中链接；数据与代码许可另行声明，不自动套用文档许可。

## 许可证、DCO 与信用

- **许可证（已确定）**：社区问题卡/配方卡、文档与报告模板采用 **CC-BY-4.0**；代码/脚本采用 **GPL-3.0-or-later**。当前种子/模板卡 `license: CC-BY-4.0`。若某张卡含不宜按 CC-BY 再分发的第三方内容，保留 `license: pending` 并在 `license_note` 说明；不得替第三方材料授权。
- **贡献者保留自己原创内容的版权**，同意按上述仓库许可证发布自己拥有的部分；第三方材料不得带入，除非许可兼容且已在卡内注明（默认禁止上传全文/图表）。
- **DCO**：建议每个 commit 用 `git commit -s` 加 `Signed-off-by: Your Name <you@example.com>`（或把它写在 PR 描述里由维护者整理）；证明你有权提交该内容。Issue 代录的贡献者由维护者在 commit/卡内记录来源与署名。
- **Credit / Citation**：`authors` 填贡献者姓名或 GitHub handle（无需公开邮箱/单位）；引用格式见两份 README。对实质性方法、可复现证据或重要审查的贡献会在作者列表/致谢/发布说明中记录；是否构成学术作者身份按实际贡献判断，DCO 不等于学术作者身份。
- 引用政策遵循 [knowledge/CITATION_POLICY.md](knowledge/CITATION_POLICY.md)：外部事实只用已核验 EV-ID 或明确标“未核验”，不编造 DOI/页码/数值。

## 需要维护者/社区决定的事项

- 维护者与领域审查志愿者名单/资格确认、种子卡署名（当前 `authors: PolarisRen`）与评审人确认（`reviewed_by` 仍为空）；
- GitHub 仓库正式发布/迁移后的 URL 同步（当前已知 `https://github.com/PolarisRen/cfd-ai-infra`，Issue 表单 `config.yml` 的 `contact_links` 指向该仓库主页与 Issues）、标签创建与 `config.yml` 复核；
- 是否强制 DCO（本仓库先建议）、是否要求独立复现才能 `verified`；离线校验 CI 已启用（固定 action commit SHA 与 PyYAML 哈希锁，见 [.github/workflows/README.md](.github/workflows/README.md)），组织/仓库 Actions 策略与 runner 可用性仍需在 push 后确认；
- 外部独立复现的受理与复核流程、是否/如何据此调整卡片或项目声明尚待明确；**当前尚无人完成外部独立复现，不得自行标为“已验证”**；
- 后续公开数据仓库/第三方材料的单独许可方案（如出现不宜 CC-BY 的卡则保留 `pending` 并说明）。

详细说明、模板字段、状态对照和审查清单见 [docs/贡献指南_问题与解法.md](docs/贡献指南_问题与解法.md)。
