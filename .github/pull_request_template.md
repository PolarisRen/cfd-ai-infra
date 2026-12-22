## 这个 PR 做了什么

- 关联 Issue（如有）：
- 变更类型：问题卡 / 配方卡 / 模板 / schema / 校验/测试 / 贡献文档 / 其他
- 新增或修改的卡片 id：

## 公开内容与证据自查

- [ ] 我只提交了可公开的描述/摘要/模板/测试；**不含**私有、受控、未公开或未授权材料，也不含本机路径、密钥、个人敏感信息或大二进制（PDF、CAD、网格、case、图片/归档等）。
- [ ] 我没有修改 `knowledge/evidence/` 已核验内容，没有把未核验线索/私有算例/二手转引冒充 verified 证据或验收阈值。
- [ ] 若新增/修改卡片：已同步 `knowledge/problems/catalog.yaml` / `knowledge/recipes/catalog.yaml`，问题与配方双向关联，状态与 `status_reason`/证据一致。
- [ ] 我理解**未通过预设验收的贡献不得标 `verified`**；仅诊断/未收敛写 `diagnostic_only` 或 `draft`/`proposed`，最终由领域审查确认。
- [ ] 引用/署名/许可证说明已填写（内容卡默认 `CC-BY-4.0`；代码/脚本 `GPL-3.0-or-later`；含不宜 CC-BY 的第三方材料保留 `pending` 并在 `license_note` 说明；不擅自替第三方授权）；贡献者 credit 信息已写明（如愿意）。

## 本地校验

- [ ] `.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci` 通过
- [ ] `.\.venv\Scripts\python.exe tests\test_problem_library.py` 通过（仅离线、无求解器/网络）

## DCO / 署名

- [ ] 我已在 commit 或本 PR 描述中加入 `Signed-off-by: Your Name <you@example.com>`（Developer Certificate of Origin；邮箱请用愿意公开的地址）。
- 贡献者希望显示的 credit/署名（姓名或 GitHub handle，可选；将记录在卡片 `authors`/合并说明）：

## 需要领域审查者重点看什么（可选）

- 物理定义/适用范围/已知坑/验收口径：
- 证据与局限（如 `diagnostic_only` 的原因）：
- 是否有同一问题的其它配方（不要覆盖，改为新建配方并关联）：
