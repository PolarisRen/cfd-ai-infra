# input/（规范输入目录）

- 这里只放**用户原始输入**（CAD、网格、原始配置、原始结果表/文档等），保持原文件名、原格式，可建子目录；不要放求解输出、日志或 `work/` 草稿。
- `input/README.md` 本身是说明文件，不计入 `project.yaml` 的 `input_files`；其他放在这里的文件可由 helper 登记：

  ```powershell
  # 在仓库根目录：source 可以是单个文件，也可以是目录；目录内容会按相对路径复制到 input/
  .\.venv\Scripts\python.exe scripts\import_case.py <INPUT_DIR> --case-id <id>
  # 已手工放入 projects\<id>\input\ 后原地登记（只算哈希，不复制不移动）：
  .\.venv\Scripts\python.exe scripts\import_case.py projects\<id>\input --case-id <id>
  ```

- helper 会把每个文件的相对路径（`input/...`）、字节数与 SHA-256 写入 `projects/<id>/project.yaml` 的 `input_files`，并更新 `cases/catalog.yaml`；**不会**自动求解或启动 Fluent/Prime/StarCCM+，也不会写入 `data/`。
- 若原始文件已经位于 `projects/<id>/` 的其他子目录且要求保持原位，不要搬动；改在 `project.yaml` 的 `intake.original_location/inventory` 做只读登记。
- 第三方许可受限文件只留本机（`projects/` 本身被 `.gitignore` 忽略），不要强制加入 Git；不要放密钥。
- 需要上传报告/论文/数据/图形并统一安全命名、校验类型与生成清单时，用只读规范化（默认 dry-run，不改原件）：

  ```powershell
  .\.venv\Scripts\python.exe scripts\normalize_documents.py <INPUT_DIR> --out projects\<id>\normalized
  .\.venv\Scripts\python.exe scripts\normalize_documents.py <INPUT_DIR> --out projects\<id>\normalized --write
  ```

  支持/不支持格式、大小限制、元数据抽取与文档模板见 [docs/文档上传规范.md](../../../docs/文档上传规范.md)、[templates/documents/](../../documents/README.md)。也可在 `import_case.py` 加 `--normalize-documents` 随导入生成 `projects/<id>/normalized/manifest.json`。
