# GitHub Actions：离线校验已启用

- 正式工作流：[validate-problem-library.yml](validate-problem-library.yml)。旧的 `.yml.draft` 占位草案已删除；GitHub 只识别 `.github/workflows/` 下以 `.yml`/`.yaml` 结尾的文件。
- 触发：`pull_request`（涉及下列路径）、`push` 到 `main`（涉及下列路径）、`workflow_dispatch` 手动触发。
  - `knowledge/problems/**`、`knowledge/recipes/**`、`knowledge/evidence/**`、`knowledge/REVIEW_CHECKLIST.md`
  - `cases/catalog.yaml`、`templates/**`
  - `docs/快速开始_贡献问题与配方.md`、`docs/贡献指南_问题与解法.md`、`CONTRIBUTING.md`
  - `.github/ISSUE_TEMPLATE/**`、`.github/pull_request_template.md`、本工作流文件与本文档、`.github/requirements-problem-library.lock.txt`
  - `cfdautopipe/problem_library.py`、`scripts/validate_problem_library.py`、`tests/test_problem_library.py`
- 运行内容（`ubuntu-latest`，Python 3.11，仅离线）：
  1. `python scripts/validate_problem_library.py --ci --json`
  2. `python tests/test_problem_library.py`
  - 不安装项目包（不执行 `pip install -e .` / `pip install .`），不安装 numpy/nicegui/ANSYS 等重依赖，不启动 Fluent/求解器，不访问外部链接，不跑全量测试。
  - 依赖只来自 `.github/requirements-problem-library.lock.txt`（当前仅 `PyYAML==6.0.3`，带 sha256 哈希）；`jsonschema` 是可选交叉校验，未安装时测试会跳过该可选检查，离线 CLI 不依赖它。
- 权限与 runner：顶层 `permissions: contents: read`；checkout 设置 `persist-credentials: false`；不授予写权限。当前使用 GitHub 托管 `ubuntu-latest`。**维护者仍需确认组织/仓库 Actions 策略、托管 runner 是否允许以及是否要求自托管/指定标签**；若策略要求其他 runner，只改 `runs-on` 并在评审中记录。

## 当前固定版本（2026-12-23 核实）

| Action | 稳定 tag | commit SHA | 核验 |
| --- | --- | --- | --- |
| `actions/checkout` | `v7.0.1` | `3d3c42e5aac5ba805825da76410c181273ba90b1` | `gh api repos/actions/checkout/git/ref/tags/v7.0.1`（`object.type=commit`）；release 非 prerelease/draft |
| `actions/setup-python` | `v7.1.0` | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` | `gh api repos/actions/setup-python/git/ref/tags/v7.1.0`（`object.type=commit`）；release 非 prerelease/draft |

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
- **真实 GitHub Actions 运行需 push 后在 Actions 页面确认**（本轮未 commit/push）；确认 runner 可用、工作流出现在 Actions 列表、两步命令均通过。
