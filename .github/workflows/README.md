# GitHub Actions 分层流水线

- `ci.yml`：日常门禁（PR / push 到 `main`）。只安装核心依赖与 `dev` extra，**不安装 ANSYS**；执行静态检查、社区问题/配方库离线校验、`unit` 层（Windows/Linux × Python 3.10/3.12）、`unit + fake-integration` 层（Windows/Linux）与打包安装冒烟（`cfdautopipe --version`、`demo --offline`、`scripts/dev_env.py --print`）。测试中的真实求解器/可选依赖用例以退出码 77 显式跳过并记入 `output/test_run.json`。
- `real-solver-contract.yml`：独立、非阻塞的真实求解器契约任务（`workflow_dispatch` 或每周定时），运行在带授权 ANSYS 的自托管 runner 上（标签 `ansys`，按组织实际 runner 调整）。发版前必须执行并留档；可选通过 `smoke_yaml` 输入传入真实 case YAML 跑完整冒烟。
- 外部 action 已固定到 commit SHA（`actions/checkout` v4.2.2、`actions/setup-python` v5.6.0）；升级 action 时必须人工核实新 SHA。若组织尚未批准 Actions/自托管 runner，可先在本地执行同样的离线命令：

  ```powershell
  python -m pip install -e ".[dev]"
  python -u scripts/run_all_tests.py --layers unit,fake-integration --jobs 4
  python scripts/validate_problem_library.py --ci --json
  ```
- 无 ANSYS 开发、fake 后端场景矩阵、数据隔离与真实 Fluent 冒烟清单见 [docs/开发环境_无ANSYS.md](../../docs/开发环境_无ANSYS.md)。
- 旧的 [validate-problem-library.yml.draft](validate-problem-library.yml.draft) 保留为历史草案；其离线校验命令已纳入 `ci.yml` 的 `static-checks` 任务（并复用已安装的仓库依赖，无需单独的 hash lock）。
- 离线校验/扫描不依赖网络或外部链接检查；不要依赖它替代 GitHub 密钥扫描/人工审查。
