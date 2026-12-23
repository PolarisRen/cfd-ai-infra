# GitHub Actions 草案（默认未启用）

- 当前没有启用任何 GitHub Actions workflow。[validate-problem-library.yml.draft](validate-problem-library.yml.draft) 只是草案，文件名以 `.draft` 结尾，GitHub 不会识别/运行它。
- 维护者启用前请确认：
  1. 组织/仓库是否允许 Actions 与自选 runner；
  2. 将 `actions/checkout`、`actions/setup-python` 换成经核实的 **commit SHA** 固定版本并审查其权限；
  3. 提供经过审查、带哈希锁定的 `.github/requirements-problem-library.lock.txt`（或调整安装步骤）；
  4. 运行 `scripts/validate_problem_library.py --ci` 与 `tests/test_problem_library.py` 确认离线通过；
  5. 再把文件重命名为 `validate-problem-library.yml` 并提交审查。
- 离线校验/扫描不依赖网络或外部链接检查：`--ci` 只检查本仓库公开文件（本机绝对路径/明显凭据/大二进制/本地 Markdown 链接）。secret scan 目前只是本地启发式模式，不能替代 GitHub 密钥扫描/人工审查；不要依赖它在公开 Issue/PR 中贴敏感内容。
- 若暂不启用 Actions，维护者可在本地或合并前手动运行同样的离线命令（见贡献指南）。
- 启用或修改草案时必须保持 `.draft` 后缀直到维护者确认；action 版本请由维护者核实真实 commit SHA 后固定，**不要猜测或填伪造的 SHA**；`reviewed_by`/`reviewed_at`/双人复核等人工评审仍按 [知识库评审清单](../../knowledge/REVIEW_CHECKLIST.md) 执行，CI 只做离线程序检查与公开卫生扫描，不替代领域审查。
