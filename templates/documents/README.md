# 上传文档模板（`templates/documents/`）

> 模板许可：本目录模板本身 © 2026 PolarisRen，采用 CC-BY-4.0；模板内 `license: "待确认"` 等字段用于你创建的文档，不代表模板自身许可；代码/脚本采用 GPL-3.0-or-later。

> 模板许可：本目录模板本身 © 2026 PolarisRen，采用 CC-BY-4.0；模板内 `license: "待确认"` 等字段用于你创建的文档，不代表模板自身许可；代码/脚本采用 GPL-3.0-or-later。

面向“用户上传自己的案例、报告、论文/文献笔记”的**元数据与内容模板**。它是公共可提交模板，不直接填写真实数据；规范、限制与校验命令见 [docs/文档上传规范.md](../../docs/文档上传规范.md)。

> 边界：本目录不替代 [templates/case_project/](../case_project/README.md)（`projects/<id>/project.yaml` 的项目元数据契约），也不替代 [knowledge/problems/](../../knowledge/problems/README.md)（社区问题卡）。上传/规范化只读原件，不启动 Fluent/Prime/StarCCM+、不打开 Office/浏览器、不执行宏/脚本/外链，也不把任何材料自动标成“已验证”。

## 文件

| 文件 | 用途 | 关键字段 |
|---|---|---|
| [metadata.template.yaml](metadata.template.yaml) | 文档头/元数据模板（可贴在报告、论文或参考文档顶部） | `doc_type, title, authors, affiliations, abstract, keywords, version, date, license, citation, doi, attachments, figures, tables` |
| [case_card.template.yaml](case_card.template.yaml) | 案例卡（上传案例的说明卡，字段对齐 `project.yaml`） | `id, title, status, category, tags, authors, source, license, physics, geometry, mesh, solver, intake, inputs, validation, limitations` |
| [report.template.md](report.template.md) | 计算/分析报告 Markdown 模板（带 YAML front matter） | 标题/作者/单位/摘要/关键词/版本/日期/许可/引用/图表/附件；结果与证据边界 |
| [paper.template.md](paper.template.md) | 论文/文献笔记 Markdown 模板（带 YAML front matter） | 文献信息/DOI/许可/研究问题/方法/结果定位/局限/复现/引用；版权提醒 |

## 三种文档各自至少要写清什么

### 案例卡（`case_card.template.yaml`）

- **是什么**：`id/title/category/tags/summary`，物理问题、几何/尺度/坐标系、网格、原求解器。
- **谁提供、能不能再分发**：`authors/affiliations/source/license/citation/doi/date/version`；不明确写“待确认”。
- **输入与证据**：`inputs` 引用 `manifest.json` 的 `path/kind/bytes/sha256`；`validation` 写目标量、参考、验收口径/容差、证据等级；`limitations` 保留未收敛/未验证/缺口。
- 状态口径沿用 `cases/catalog.yaml` 的 `draft / in_progress / diagnostic_only / verified / reference`；上传不等于验收。

### 报告（`report.template.md`）

- **元数据**：`title/authors/affiliations/abstract/keywords/version/date/license/citation/doi`。
- **正文**：背景与目标、算例/工况、方法与数值设置、结果与证据边界、局限、复现信息与附件、结论、参考文献。
- **图表/附件**：每个图表有编号、图题/表题、数据来源、生成方式、许可；附件与 `manifest.json` 对应，不写本机绝对路径。
- 报告是“用户写的说明”，不能替代平台冻结的计算报告；不要把 `success=true` 或报告生成成功写成物理验收通过。

### 论文/文献笔记（`paper.template.md`）

- **元数据**：标题、作者/单位、期刊/会议/年份、DOI（核对后才填）、许可/版权状态、引用格式。
- **笔记字段**：研究问题、方法、主要结果（注明表/图/页）、局限、可复现信息、与本地案例/证据的关系。
- **版权**：只上传自己有权再分发的文稿/元数据/短摘录/自绘图；不要上传未授权 PDF 全文、大图或补充材料；公开仓库不放受限原件。

## 推荐上传流程

```powershell
# 1) 预览：分类、规范名、bytes/SHA-256、magic/元数据；不写文件
.\.venv\Scripts\python.exe scripts\normalize_documents.py <UPLOAD_DIR> --out projects\my_case\normalized

# 2) 确认后写入规范化副本与 manifest.json（原件不动）
.\.venv\Scripts\python.exe scripts\normalize_documents.py <UPLOAD_DIR> --out projects\my_case\normalized --write

# 3) 校验 manifest
.\.venv\Scripts\python.exe -m cfdautopipe.case_documents validate projects\my_case\normalized\manifest.json
```

也可以让现有导入入口在导入时附带规范化清单（仍默认 dry-run）：`scripts/import_case.py <source> --case-id <id> --normalize-documents`。

## 禁止上传（公开仓库/共享环境）

- 涉密、内部未授权、未脱敏数据；密钥/令牌/密码/证书（`.env`、`.pem`、`.key`、`.p12` 等会被直接标 `unsupported`，不读取内容）。
- 未获授权的版权 PDF 全文/大图/补充材料；许可不明时只写“待确认”，原件只留本机。
- 可执行文件、脚本、启用宏的 Office 文档、带活动内容/外链的 SVG、未知压缩包；`.sim` 暂列 `unsupported`（待确认）。
- 大二进制不提交 Git：默认单文件上限 100 MiB，超限标 `quarantined`（不复制）；`projects/` 已被 `.gitignore` 忽略。
