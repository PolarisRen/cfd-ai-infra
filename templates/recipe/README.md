# 配方/解法卡模板（`templates/recipe/`）

1. 复制 [recipe.yaml](recipe.yaml) 为 `knowledge/recipes/cards/<id>.yaml`，填写 `problem_ids`（必须关联至少一个已登记问题卡，且问题卡的 `related_recipes` 反向列出本卡）。
2. 在 [knowledge/recipes/catalog.yaml](../../knowledge/recipes/catalog.yaml) 的 `recipes:` 登记同一 `id`、标题、状态、问题 id、方法类型、solver、摘要、文件路径与关联引用（与 card 一致）。
3. 如实填 `status` 与 `status_reason`：仅想法用 `proposed`；整理过方法用 `draft`；跑过但未通过验收只能 `diagnostic_only`；**只有验收通过、证据冻结且经审查才可 `verified`**。`reviewed` 只代表方法表述已评审，不代表结果已验证。
4. 在 `validation_evidence` 写真实证据（`case_record` 填 case id；`literature_evidence` 填已核验 EV-ID；`snapshot/result_json/report` 填仓库内公开相对路径）。不要编造证据或把私有运行目录写进公开卡。
5. 本地校验与贡献流程见 [贡献指南](../../docs/贡献指南_问题与解法.md) 和 [knowledge/recipes/README.md](../../knowledge/recipes/README.md)。

内容许可：配方卡/文档采用 `CC-BY-4.0`，代码/脚本采用 `GPL-3.0-or-later`；含不宜 CC-BY 的第三方材料请保留 `license: pending` 并在 `license_note` 说明。
