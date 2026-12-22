# 问题卡模板（`templates/problem/`）

1. 复制 [problem.yaml](problem.yaml) 为 `knowledge/problems/cards/<id>.yaml`（`id` 用小写字母/数字/连字符）。
2. 在 [knowledge/problems/catalog.yaml](../../knowledge/problems/catalog.yaml) 的 `problems:` 登记同一 `id`、标题、状态、摘要、文件路径和关联引用；目录/card 的状态、摘要、关联列表必须一致。
3. 如有关联解法，在 `related_recipes` 写 recipe id，并确保该 recipe 的 `problem_ids` 反向列出本问题（[recipe 模板](../recipe/recipe.yaml)）。
4. 本地校验：

   ```powershell
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
   ```

5. 提交 Issue/PR 前阅读 [贡献指南](../../docs/贡献指南_问题与解法.md)。问题卡只描述“问题是什么”，不要写私有数据、本机路径、未授权文献全文/图/表、密钥或大二进制；参考文献只引用已核验 EV-ID 或明确标注未核验来源。

状态与 `cases/` 的映射见 [knowledge/problems/README.md](../../knowledge/problems/README.md)；未验证贡献不得标 `verified`。

内容许可：问题卡/文档采用 `CC-BY-4.0`，代码/脚本采用 `GPL-3.0-or-later`；含不宜 CC-BY 的第三方材料请保留 `license: pending` 并在 `license_note` 说明。
