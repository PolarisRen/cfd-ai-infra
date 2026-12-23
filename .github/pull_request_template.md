## 这个 PR 做了什么

- 关联 Issue（如有）：
- 变更类型：问题卡 / 配方卡 / 模板 / schema / 校验或测试 / 贡献文档 / 其他
- 新增或修改的卡片 id（问题/配方）：
- 已阅读并对照 [knowledge/REVIEW_CHECKLIST.md](../knowledge/REVIEW_CHECKLIST.md) 自查（问题卡 P1–P10 / 配方卡 R1–R9 / 不适用）：

## 公开内容与证据自查

- [ ] 我只提交了可公开的描述/摘要/模板/测试；**不含**私有、受控、未公开或未授权材料，也不含本机路径、密钥、个人敏感信息或大二进制（PDF、CAD、网格、case、图片/归档等）。
- [ ] 我没有修改 `knowledge/evidence/` 已核验内容，没有把未核验线索/私有算例/二手转引冒充 verified 证据或验收阈值。
- [ ] 若新增/修改卡片：已同步 `knowledge/problems/catalog.yaml` / `knowledge/recipes/catalog.yaml`（`id`/标题/状态/`status_label`/摘要/关联/`updated` 一致），问题 `related_recipes` 与配方 `problem_ids` 双向关联，状态与 `status_reason`/证据一致；引用的 EV-ID/case/recipe 均真实存在。
- [ ] 问题卡写清：物理定义与 regime、几何/边界/物性/无量纲、目标量定义/单位/统计口径、验收口径与参考、已知坑与可复现信息（未知项明确写“待确认”）。
- [ ] 配方卡写清：solver/版本与实现状态、方法/模型、数值设置、后处理、验证证据、局限/已知坑、复现步骤或缺口（未知项明确写“待确认”）。
- [ ] 我理解**未通过预设验收的贡献不得标 `verified`**；仅诊断/未收敛写 `diagnostic_only` 或 `draft`/`proposed`，最终由领域审查确认。`reviewed_by`/`reviewed_at` 只由真实独立评审人填写，作者未自评/代签；`verified` 有冻结证据并按评审清单完成双人复核。
- [ ] 引用/署名/许可证说明已填写（内容卡默认 `CC-BY-4.0`；代码/脚本 `GPL-3.0-or-later`；含不宜 CC-BY 的第三方材料保留 `pending` 并在 `license_note` 说明；不擅自替第三方授权）；贡献者 credit 信息已写明（如愿意）。

## 本地校验

- [ ] `.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci` 通过
- [ ] `.\.venv\Scripts\python.exe tests\test_problem_library.py` 通过（仅离线、无求解器/网络）
- [ ] 如涉及 `cases/catalog.yaml` 或算例索引，另跑 `tests\test_case_library.py`（按需）

## DCO / 署名

- [ ] 我已在 commit 或本 PR 描述中加入 `Signed-off-by: Your Name <you@example.com>`（Developer Certificate of Origin；邮箱请用愿意公开的地址）。
- 贡献者希望显示的 credit/署名（姓名或 GitHub handle，可选；将记录在卡片 `authors`/合并说明）：

## 需要领域审查者重点看什么（可选）

- 物理定义/适用范围/已知坑/验收口径：
- 证据与局限（如 `diagnostic_only` 的原因、核对的 EV-ID / case id / 冻结文件）：
- 是否有同一问题的其它配方（不要覆盖，改为新建配方并关联）：

## 审查记录（评审人填写，作者不要代填）

- 评审人（姓名或 GitHub handle）/ 角色（领域评审 / 证据与许可复核 / 维护者）：
- 评审日期与对应 commit：
- 利益冲突声明：本人不是作者、共同作者或同一项目直接合作者；无未披露利益冲突。
- 核对结果：通过 / 需修改 / 退回（问题卡 P1–P10 或配方卡 R1–R9 逐项结论、核对的 EV-ID/case/冻结文件）：
- 建议状态（不自动升级）：`proposed` / `draft` / `diagnostic_only` / `reviewed` / `verified` / `deprecated`
- `verified` 双人复核（领域 + 证据/许可或第二领域）第二评审人 / 角色 / 日期：
