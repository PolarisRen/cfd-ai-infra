# GitHub Actions：离线校验与分层测试

> **当前状态（v1.7.7，2027-01-01）：** 公开 HEAD=`6b05416`；tag `v1.7.7=647aa7c` → `f19bee4`。公开本地离线记录：**2027-01-01 18:39:30 — 188 收集 / 187 通过 / 1 显式跳过 / 0 失败 / 0 超时 / 86.6 s**（旧版 report 默认 EV 附录；公开 workbench UI 场景 82 checks）。该记录是本地离线/fake 记录，不代表真实求解器或真实 DSH 复验，也不表示 GitHub Actions 已执行过这些测试。**本次文档/治理更新最小修改了 `ci.yml`：在既有离线 smoke 之外新增完整离线回归步骤（unit + fake-integration；不安装 ANSYS、不跑真实 solver）；实际 Actions 运行需 push 后在 Actions 页面确认，不预写通过。** 历史 v1.7.6/v1.7.5 测试数字与发布说明保留在原归档，当前状态见 [README](../../README.md)、[当前能力与边界](../../docs/current_capabilities_and_limits.md)、[项目状态](../../docs/project_status_20270101.md) 与 [外部复现指南](../../docs/external_replication_guide.md)。

- 正式工作流：
  - [validate-problem-library.yml](validate-problem-library.yml)：社区问题/配方库离线校验（`pull_request` 路径过滤、`push` 到 `main` 路径过滤、`workflow_dispatch`）。
    - 触发路径：`knowledge/problems/**`、`knowledge/recipes/**`、`knowledge/evidence/**`、`knowledge/REVIEW_CHECKLIST.md`、`cases/catalog.yaml`、`templates/**`、`docs/快速开始_贡献问题与配方.md`、`docs/贡献指南_问题与解法.md`、`CONTRIBUTING.md`、`.github/ISSUE_TEMPLATE/**`、`.github/pull_request_template.md`、本工作流文件与本文档、`.github/requirements-problem-library.lock.txt`、`cfdautopipe/problem_library.py`、`scripts/validate_problem_library.py`、`tests/test_problem_library.py`。
    - 运行内容（`ubuntu-latest`，Python 3.11，仅离线）：`python scripts/validate_problem_library.py --ci --json` 与 `python tests/test_problem_library.py`；不安装项目包、不跑求解器、不访问外链。
    - 依赖只来自 `.github/requirements-problem-library.lock.txt`（当前仅 `PyYAML==6.0.3`，带 sha256 哈希），不安装 numpy/nicegui/ANSYS 等重依赖。
  - [ci.yml](ci.yml)：**跨平台离线 CI**（`pull_request` / `push` 到 `main` / `workflow_dispatch`）。只安装核心依赖、`report` 与 `dev` extra，**不安装 ANSYS**；执行静态检查（`compileall` + 问题库离线校验）、Windows/Linux（Python 3.12）的入口/离线 demo/问题库/报告语言/STAR-CCM+ 2306 P1/P2 离线 smoke，以及**完整离线回归**（`python -u scripts/run_all_tests.py --layers unit,fake-integration --jobs 4`；不安装 ANSYS、不跑真实 solver；结果在 job 日志中，`output/test_run.json` 在 runner 本地写出且被 Git 忽略、未单独上传 artifact）。真实求解器契约测试独立放在 `real-solver-contract.yml`；本地 v1.7.7 记录为 187 passed / 1 skip（未选 real-solver 层）/ 0 failed，共 188 项，86.6 s（2027-01-01 18:39:30），仅为本地离线记录，Actions 实际结果需 push 后确认。
    - 注意：`ci.yml` 通过 `python -m pip install -e ".[dev,report]"` 安装核心依赖与 `dev`/`report` extras（`pytest>=8`、`ruff>=0.6`、`python-docx`、`matplotlib` 等），尚未像校验工作流那样使用哈希锁文件；如组织供应链策略要求，应后续为 CI 补充锁文件/哈希。新增的完整离线回归步骤复用现有安装，不新增依赖版本或 action；缺少可选浏览器/依赖时对应测试可能显式跳过，不预写通过。
  - [real-solver-contract.yml](real-solver-contract.yml)：独立、非阻塞的真实求解器契约任务（`workflow_dispatch` 或每周一 02:00 UTC 定时），运行在带授权 ANSYS 的自托管 runner 上（`runs-on: [self-hosted, ansys]`，按组织实际 runner 调整），超时 120 分钟；执行 `real-solver` 层，可选通过 `smoke_yaml` 输入（经环境变量 `CFDAUTOPIPE_REAL_SMOKE_YAML` 传入，不拼接进 shell）运行完整真实 Fluent 冒烟。发版前必须执行并留档。
    - 安全前提：该任务会检出默认分支代码并在自托管 runner 上运行 Python/pip；只应将 `ansys` 标签注册到专用、已授权、无人值守凭据且受组织管控的 ANSYS runner，并限制 `workflow_dispatch` 权限。未配置该 runner 时任务会排队/不运行，普通 PR 的 CI 不依赖它。
- 旧的 `validate-problem-library.yml.draft` 占位草案已删除；GitHub 只识别 `.github/workflows/` 下以 `.yml`/`.yaml` 结尾的文件。
- 权限与 runner：所有正式工作流顶层均为 `permissions: contents: read`；checkout 设置 `persist-credentials: false`；不授予写权限。`validate-problem-library.yml` 与 `ci.yml` 使用 GitHub 托管 runner（`ubuntu-latest` / `windows-latest`）。**维护者仍需确认组织/仓库 Actions 策略、托管 runner 是否允许以及是否要求自托管/指定标签**；若策略要求其他 runner，只改 `runs-on` 并在评审中记录。
- 无 ANSYS 开发、fake 后端场景矩阵、数据隔离与真实 Fluent 冒烟清单见 [docs/开发环境_无ANSYS.md](../../docs/开发环境_无ANSYS.md)。
- 若组织尚未批准 Actions/自托管 runner，可先在本地执行同样的离线命令：

  ```powershell
  python -m pip install -e ".[dev]"
  python -u scripts/run_all_tests.py --layers unit,fake-integration --jobs 4
  python scripts/validate_problem_library.py --ci --json
  ```

## 当前固定版本（2026-12-23 核实）

| Action | 稳定 tag | commit SHA | 核验 |
| --- | --- | --- | --- |
| `actions/checkout` | `v7.0.1` | `3d3c42e5aac5ba805825da76410c181273ba90b1` | `gh api repos/actions/checkout/git/ref/tags/v7.0.1`（`object.type=commit`）；release 非 prerelease/draft |
| `actions/setup-python` | `v7.1.0` | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` | `gh api repos/actions/setup-python/git/ref/tags/v7.1.0`（`object.type=commit`）；release 非 prerelease/draft |

- 三个工作流均使用上表同一组 commit SHA 固定版本（分支原稿的 `v4.2.2`/`v5.6.0` 已在合并时统一更新为 main 已核实版本）；升级 action 时必须人工按下面流程复核新 SHA。
- 两个 SHA 都是通过 GitHub API 从真实 tag 解析的 40 位 commit SHA，不是猜测或手写；使用前仍建议维护者按下面流程复核。
- 固定到 commit SHA 后，即使上游移动 major/minor tag，CI 仍运行已审查的提交；升级必须走 PR 评审。

## 维护与升级流程

### 升级 action commit SHA

1. 查看上游 release notes / breaking changes，选择非 prerelease、非 draft 的稳定 tag；同时确认其 `action.yml` 的 `runs.using`（当前两者为 `node24`）与仓库可用 runner 兼容。
2. 用 GitHub API 解析 tag 到 commit：

   ```powershell
   gh api repos/actions/checkout/git/ref/tags/vX.Y.Z
   gh api repos/actions/checkout/commits/vX.Y.Z --jq .sha
   ```

   若 `git/ref/tags` 返回 `object.type=tag`（annotated tag），继续查 `repos/<owner>/<repo>/git/tags/<object.sha>` 并确认最终 `object.type=commit`；以最终 40 位 commit SHA 为准。对 `actions/setup-python` 同理。
3. 修改工作流中 `uses: actions/<name>@<new-sha> # vX.Y.Z`，保留版本注释；不要使用 `@v7`、`@main` 等浮动引用，也不要填写未经 API 核实的 SHA。
4. 在 PR 中附上核验命令输出/链接，确认 diff 只改 SHA/版本注释及必要输入；PR 触发本工作流并确认离线校验通过。合并后确认 `main` 上的运行结果。
5. 若 action 新增/改名输入，按上游 `action.yml` 调整 `with`；保持最小权限与 `persist-credentials: false`，不要顺手扩大 `permissions`。

### 更新最小依赖锁

- 锁文件只放离线校验/单测必需的包；不要把含 55 个包/ANSYS 重依赖的根 `requirements-lock.txt` 搬进 CI。
- 更新版本时，先确认 `pyproject.toml` 的 PyYAML 固定版本（当前 `6.0.3`）与上游 PyPI release；再获取所有 Python 3.11 wheel 与 sdist 的 sha256：

  ```powershell
  $json = Invoke-RestMethod 'https://pypi.org/pypi/PyYAML/6.0.3/json'
  $json.urls | Select-Object filename, @{n='sha256';e={$_.digests.sha256}}
  python -m pip download --only-binary=:all: --platform manylinux2014_x86_64 --python-version 3.11 --implementation cp --abi cp311 --no-deps -d <临时目录> PyYAML==6.0.3
  ```

- 用下载到的 Linux x86_64 cp311 wheel 的实际 sha256 与 PyPI JSON 交叉核对（当前为 `b8bb0864c5a28024fac8a632c443c87c5aa6f215c0b126c449ae1a150412f31d`），并把同一版本的所有 cp311 wheel + sdist 哈希写入锁文件。
- 在干净环境/临时 venv 中验证（不污染开发环境）：

  ```powershell
  python -m pip install --dry-run --require-hashes --only-binary=:all: -r .github/requirements-problem-library.lock.txt
  ```

- 变更锁文件后，PR 会重新运行校验；确认哈希校验通过再合并。不要用 `--no-deps` 掩盖未锁定的传递依赖（当前 PyYAML 无依赖；若未来新增包，必须连同其传递依赖一起锁定哈希）。

## 本地等价检查

```powershell
python scripts/validate_problem_library.py --ci --json
python tests/test_problem_library.py
```

- `--ci` 仅做离线公开卫生扫描（本机绝对路径、明显凭据、大二进制/禁用后缀、本地 Markdown 链接）；secret scan 只是本地启发式模式，不能替代 GitHub 密钥扫描/人工审查，也不要在公开 Issue/PR 中贴敏感内容。
- CI 只做离线程序检查与公开卫生扫描，**不替代** [知识库评审清单](../../knowledge/REVIEW_CHECKLIST.md) 的领域评审、独立性、引用核对与双人复核。
- **真实 GitHub Actions 运行需 push 后在 Actions 页面确认**；确认 runner 可用、工作流出现在 Actions 列表、各步命令均通过。
