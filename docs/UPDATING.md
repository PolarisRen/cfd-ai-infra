# 更新 CFDAutoPipe

[简体中文](UPDATING.md) | [English](UPDATING.en.md)

本页说明用户如何检查和应用更新、如何回滚、离线或网络失败时会发生什么，以及维护者如何发布 tag 和 GitHub Release。它是**按需更新器**，不是后台自动更新：不会在后台下载或安装任何东西，包装脚本也不会在未经确认或未显式传入 `-Apply` / `--apply` 的情况下执行更新。

相关文档：[INSTALL.md](../INSTALL.md)（中文）与 [INSTALL.en.md](../INSTALL.en.md)（英文）介绍首次安装。

## 用户快速上手

仓库根目录提供以下入口：

| 平台 | 双击 / 默认交互方式 | 显式选项 |
|---|---|---|
| Windows | `update.cmd` 或 `.\update.ps1` | `.\update.ps1 -Check`、`-Apply`、`-DryRun`、`-CoreOnly`、`-WithAnsys`、`-All` |
| Linux / macOS | `bash update.sh` | `--check`、`--apply`、`--dry-run`、`--core-only`、`--with-ansys`、`--all` |

`update.cmd` 只是 `update.ps1` 的薄包装，`update.ps1` / `update.sh` 会调用 `scripts/update_cfdautopipe.py`。更新脚本只需要标准库 Python 3.10+；重新安装与校验阶段会复用项目现有的 `.venv`。

常见用法：

```powershell
# Windows：只检查（只读，不安装）
.\update.ps1 -Check

# Windows：查看更新计划（只读、不 fetch）
.\update.ps1 -DryRun

# Windows：不再提问，直接应用（显式同意）
.\update.ps1 -Apply

# Windows：保留原有 extras，或显式选择安装模式
.\update.ps1 -Apply -WithAnsys
.\update.ps1 -Apply -CoreOnly
```

```bash
# Linux / macOS（即使复制时丢失可执行位也可运行）
bash update.sh --check
bash update.sh --dry-run
bash update.sh --apply
bash update.sh --apply --with-ansys
```

默认方式（不带参数）的行为：

1. 对最新已发布的 GitHub Release/tag 做只读检查。
2. 若有可用更新且输入是交互式终端，询问 `Apply update now? [y/N]`；只有输入 `y` 或 `yes` 才会更新。
3. 若输入不是交互式的，只提示重新使用 `-Apply` / `--apply`，然后退出，不修改任何东西。

模式选项（`-CoreOnly` / `--core-only`、`-WithAnsys` / `--with-ansys`、`-All` / `--all`）决定重新安装哪些可选依赖 extras。三者互斥（`--core-only` 不能与其他两个组合）。

## 检查更新：`--check`

`update.ps1 -Check`（或 `python scripts/update_cfdautopipe.py --check`）会输出本地版本、最新已发布版本及其来源：

* 首先查询 GitHub Releases API，取该仓库最新已发布（非 draft、非 prerelease）的 Release。
* 如果 API 不可用（例如尚未发布 Release、触发限流或 API 被阻断），回退到 `git ls-remote --tags --refs`，选择最高的稳定 SemVer tag；自动检查忽略 prerelease tag，若没有稳定 tag，则检查失败并以退出码 `3` 退出。
* 仓库地址从 `origin` 远端 URL（或 `--remote` 指定远端）推导，也可用 `--repo OWNER/REPO` 明确指定（fork 或镜像请用此选项）。显式指定 `--repo` 时，API 查询和 tag 回退都使用该仓库。

检查完全只读：不 fetch、不 checkout、不安装、不修改任何东西，也不会应用更新。若 API 与 tag 查询都失败，命令会明确报错并以退出码 `3` 退出；**不会**在无法确认最新版本时声称“已是最新”。若本地版本比最新发布版本更新（开发检出），会如实提示“Local ahead”，而不会建议降级。

可选环境变量 `GITHUB_TOKEN` / `GH_TOKEN` 可缓解 GitHub API 限流。令牌只放在 HTTPS 请求头中，并且错误输出会脱敏；脚本和包装脚本都不会打印令牌。

## 应用更新：`--apply`

`update.ps1 -Apply` 或 `update.sh --apply`（等价于 `python scripts/update_cfdautopipe.py --apply`）按以下顺序执行：

1. **预检（尚未修改任何东西）**
   * 必须是 git 克隆，且更新脚本位于仓库根；zip 或手工复制的安装会被识别并拒绝（见下文）。
   * 工作树必须干净，包括未跟踪文件（`git status --porcelain`）。只要存在已修改或未跟踪文件，就拒绝更新并列出路径；请先提交、stash 或移走这些文件。更新器绝不会覆盖本地改动。
   * 必须存在 Python 版本不低于 3.10 的现有 `.venv`；更新器不会创建、替换或删除 `.venv`。
   * 此时确定 extras：显式模式选项优先；否则读取 `.venv` 中的已安装元数据，保留当前已安装的 extras（原本 core-only 的仍保持 core-only）；若无法判断，则回退到推荐默认值 `.[mcp,report,viz]`。
2. **拉取**
   * 执行 `git fetch --tags --prune <remote>`（默认 `origin`）。fetch 只更新远端跟踪引用和 tag，不修改工作树；fetch 超时至少为 60 秒。
3. **安全移动代码**
   * 默认策略（`--strategy ff`）：用 `git merge --ff-only <target>` 将当前分支快进到其上游（例如 `origin/main`）。分支已分叉时拒绝更新；若当前分支已经领先上游，则只报告且不改动。detached HEAD 状态不能用 `ff`，请改用 `tag`。
   * tag 策略（`--strategy tag`，可加 `--tag vX.Y.Z`）：用 `git checkout --detach <target>` 将最新已发布 release tag（或显式指定的 tag）检出为 detached HEAD，不移动任何本地分支。显式 `--tag` 选择较旧版本时会打印警告但按要求执行（相当于手动固定版本）。
   * 没有 `reset --hard`、没有强制 checkout、没有强制推送。目标无法解析或不能快进时，命令停止，HEAD 留在原处。
4. **重新安装到现有 `.venv`**
   * 按所选 extras 执行 `<.venv python> -m pip install -e "<spec>"`，spec 为 `.`、`.[mcp,report,viz]`、`.[ansys,prime,mcp,report,viz]` 或 `.[ansys,prime,mechanical,mcp,report,viz]`。
   * `-CoreOnly` / `--core-only` 对应 `.`；`-WithAnsys` / `--with-ansys` 对应推荐 extras 加 `ansys,prime`；`-All` / `--all` 对应 `pyproject.toml` 中的全部 extras。
   * 使用 `-WithAnsys` / `-All` 时请记住：ANSYS 相关包只是 Python 客户端，仍需另行安装并授权本机 ANSYS；更新器不会启动 Fluent 或任何求解器。
5. **校验**
   * 运行 `<.venv python> -m cfdautopipe --version`，并检查输出包含更新后代码预期的版本号。
   * 运行离线知识库校验 `<.venv python> scripts/validate_problem_library.py --ci`。
   * 只有两项都通过才会报告更新完成。

如果 git 已经移动后某一步失败（例如 PyPI 不可达导致 `pip install` 失败，或校验失败），更新器以退出码 `5` 退出，**不会**自动执行隐藏的破坏性 reset（git 停在新提交），并打印可直接复制的回滚步骤，其中带有实际的旧提交 SHA、旧分支（如有）和 extras spec。详见[回滚](#回滚)。

排除故障后，如果代码已经在目标提交上而再次运行 `--apply`，更新器会检查现有 `.venv` 中已安装的版本：若与当前代码版本一致，则报告无需重装；若不一致（例如之前的 `pip install` 失败后缺少包元数据），则在不再次移动 git 的情况下重试重新安装和校验。

### 试运行（dry-run）

`update.ps1 -DryRun` / `update.sh --dry-run` / `python scripts/update_cfdautopipe.py --apply --dry-run` 会打印计划中的 fetch、merge 或 detached checkout、重新安装和校验命令，但不修改任何东西：不 fetch、不新增引用或 tag、不调用 pip、不创建 `.venv`。由于不执行 fetch，目标 tag 或上游提交只在真正 apply 时才解析；dry-run 输出会明确说明这一点。

## 非 git 安装（zip / 复制安装）

如果 CFDAutoPipe 来自 zip 包、手工复制或其他非 git 克隆方式，`--apply` 会拒绝原地修改，并提示重新克隆后运行 `install.cmd` / `install.sh`，或下载新的 release 压缩包。这是有意为之：没有 git 历史就无法可靠地校验和回滚，静默覆盖文件可能破坏你的改动和数据。

建议的手动流程：

1. 备份用户数据、项目目录、自定义配置和报告。
2. 重新克隆仓库（或把新的 release 压缩包解压到新目录）。
3. 在新克隆中运行 `install.cmd`（Windows）或 `install.sh`（Linux/macOS），或把备份迁移到新位置。
4. 确认新安装可用之前保留旧目录。

## 回滚

回滚是手动且显式的。git 移动后更新失败时，更新器会打印包含准确旧提交 SHA、旧分支（如有）、extras spec 和 `.venv` Python 路径的步骤；这些步骤**不会自动执行**。示例：

```text
Rollback steps (NOT run automatically; review before copy/pasting):
  1. Your untracked data, projects, cases and existing reports were not
     touched by this updater. Keep any new work you want to preserve.
  2. Restore the previous code state:
     git -C "<repo>" checkout --detach <OLD_SHA>
     git -C "<repo>" switch <BRANCH>
     git -C "<repo>" reset --keep <OLD_SHA>
     (reset --keep refuses to overwrite local modifications; do NOT use
      git reset --hard unless you know exactly what it would discard.)
  3. Reinstall and verify the previous version:
     "<venv-python>" -m pip install -e ".[mcp,report,viz]"
     "<venv-python>" -m cfdautopipe --version
     "<venv-python>" "<repo>/scripts/validate_problem_library.py" --ci
```

说明：

* 若之前处于 detached HEAD（例如上次使用 `--strategy tag`），只需执行 `checkout --detach <OLD_SHA>`。
* `git reset --keep` 只有在不会覆盖本地修改时才会把分支指针移回；若被拒绝，请查看 `git status` 手动处理。避免使用 `git reset --hard`，它可能丢弃已跟踪文件里的本地改动。
* 若 git 从未移动（因工作树脏、分支分叉、目标缺失、fetch 失败或缺少 `.venv` 被拒绝），git 侧无需回滚；排除原因后重试即可。
* 回滚代码不会自动降级已安装的 Python 包：请按打印的 `pip install -e "<spec>"` 针对旧提交重新安装，使环境与恢复后的代码一致。
* 现有报告和项目属于用户数据；更新或回滚过程中更新器不会删除或重写它们。进行大版本升级前仍建议自行备份。

## 离线使用与网络失败

* `--check` 需要访问 GitHub API 或执行 `git ls-remote`。遇到 DNS 失败、超时、代理故障、限流或没有可用 tag 时，会明确打印错误（退出码 `3`）并说明无法确认最新版本，绝不会假装本地已是最新。
* `--apply` 需要网络执行 `git fetch`；除非依赖已满足或本地有 wheel 缓存，否则 `pip install` 也需要网络。fetch 失败时 HEAD 不变；git 移动成功后 `pip install` 失败时，会输出上述回滚步骤。
* 可用 `--timeout 秒数` 调整查询超时（默认 20 秒）。Python 与 git 支持的代理环境变量（如 `HTTPS_PROXY`）会被沿用。
* `--dry-run` 完全可离线使用：不 fetch，也不调用 API。
* `-CoreOnly` / `--core-only` 重新安装的内容最少；无法下载可选 extras 时可用它作为降级方案。`-WithAnsys` / `-All` 需要下载更大的依赖集合，并要求兼容的 Python 与 PyPI 访问。

`scripts/update_cfdautopipe.py` 的退出码（包装脚本会透传）：

| 退出码 | 含义 |
|---|---|
| `0` | 检查完成、更新完成，或无需操作 |
| `2` | 选项/配置错误（例如互斥模式组合） |
| `3` | 检查/网络失败（版本查询失败或 `git fetch` 失败）；检查失败时未应用更新 |
| `4` | 移动 HEAD 前即拒绝（非 git 克隆、工作树脏、分支分叉、缺少/损坏的 `.venv`、目标 tag 缺失） |
| `5` | git 已移动，但重新安装或校验失败；已打印手动回滚步骤 |

## 版本策略与仓库布局

* 发布 tag 遵循 SemVer 2.0：`vMAJOR.MINOR.PATCH`，可带 prerelease 后缀（如 `v1.5.0-rc.1`）。更新以 tag 为准，GitHub Release 承载发布说明。
* `MAJOR` 用于公共 API、配置格式或工作流契约的不兼容变更；`MINOR` 增加兼容的新功能；`PATCH` 修复缺陷或文档而不改变预期行为。项目早期允许小而频繁的 `MINOR`/`PATCH` 发布，便于用户快速获得更新；但每次发布仍应是有一致说明的检查点。
* prerelease tag/release 仅显式选择：更新器查询最新 Release 时忽略 prerelease，除非显式传入 `--tag`。
* `pyproject.toml` 的 `[project].version` 与 `cfdautopipe/__init__.py` 的 `__version__` 必须一致；发布工具同时要求它们与 tag 一致，且绝不自动修改版本号。
* 更新器复用 `.venv` 与现有入口；不会擅自修改 `pyproject.toml`、锁文件、配置、知识数据、算例、运行快照、报告或 `.venv` 布局。但常规 git 更新当然可能改动仓库已跟踪文件（代码、文档、内置知识/模板/示例），因此要求工作树干净，并建议阅读发布说明。

## 维护者发布流程

维护者机器前置条件：git、Python 3.10+、已为目标仓库完成认证的 GitHub CLI `gh`（`gh auth login` 或 `gh` 会读取的环境令牌；工具不会打印令牌）、干净的工作树，以及可访问 `api.github.com` 的网络（企业版由 `gh` 的配置处理）。即使 git HTTPS push 被阻断，tag 和 Release 的写入全部通过 `gh api` 完成。

1. **手动更新版本号**：同时修改 `pyproject.toml` 与 `cfdautopipe/__init__.py`，并把发布说明写成 UTF-8 Markdown 文件（例如放在你的 scratch/release 目录；不必放在仓库内）。不要依赖发布工具自动 bump 版本号。
2. **按正常评审流程提交并推送 `main`**，并确认所需的 CI（例如离线问题库校验流程）通过。发布工具不会提交、推送、改写历史或触发 CI。
3. **试运行发布**（默认即只读）：

   ```powershell
   .\.venv\Scripts\python.exe scripts\release_update.py `
      --tag v1.5.0 --notes-file path\to\RELEASE_NOTES.md
   ```

   发布工具会：
   * 检查工作树干净且当前在 `main` 分支；
   * 检查 `pyproject.toml` 与 `cfdautopipe/__init__.py` 的版本一致且与 tag 相符；
   * 运行快速离线校验：对存在的更新/发布/校验脚本和测试执行 `py_compile`，运行离线更新测试（`tests/test_update_mechanism.py`），以及在存在时运行 `scripts/validate_problem_library.py --ci`；
   * 通过 `gh api` 读取远端 `main`，要求远端 tree SHA 等于本地 `HEAD^{tree}` SHA（若本地提交与远端不同但 tree 相同，会提示 tag 将指向远端 `main` 的提交）；
   * 检查已有 tag 与 Release 状态并打印完整计划。
4. **应用发布**：加上 `--apply`：

   ```powershell
   .\.venv\Scripts\python.exe scripts\release_update.py `
      --tag v1.5.0 --notes-file path\to\RELEASE_NOTES.md --apply
   ```

   * 若 tag 尚不存在：用 `POST git/tags` 创建 annotated tag 对象，再用 `POST git/refs` 创建 tag 引用。
   * 若同名 annotated tag 已存在且指向同一个远端 `main` 提交：复用它。若已有 tag 是 lightweight tag，或指向其他提交：拒绝且不修改任何东西；工具绝不强制移动已有 tag，请改用新的版本 tag。
   * 创建 GitHub Release（`POST releases`）或更新该 tag 已有的 Release（`PATCH releases/<id>`，例如修正发布说明）。SemVer prerelease tag 会以 GitHub prerelease 标记发布。
   * 输出 Release URL，并确认没有推送任何分支。

常用选项：`--repo OWNER/REPO`（`origin` 不是发布仓库时）、`--branch main`、`--title "..."`、`--repo-root PATH`、`--gh PATH`、`--dry-run`（默认只读模式的显式写法）。`--tag` 默认 `v<包版本>`。

发布后请在一个一次性克隆中验证用户侧入口：`update.ps1 -Check` / `update.sh --check`，再 `--dry-run`，最后 `--apply`。发布说明应写明最低 Python 版本、依赖/extras 变化、配置或数据兼容性说明，以及必要的手动迁移/回滚方法。

## 兼容性与备份

* 支持 Python 3.10 及以上；应用更新前 `.venv` 必须已存在。更新器自身只使用 Python 标准库。
* 可选 extras 以 `pyproject.toml` 为准：默认推荐 `mcp,report,viz`；ANSYS Python 客户端为可选项（`ansys,prime`，`mechanical` 仅在 `--all` 中）。安装这些 extras 不会安装 ANSYS、配置许可证或运行求解器。
* 跨小版本/大版本更新前，请备份用户创建的数据：项目目录、运行输出/快照、自定义配置、尚未提交到 git 的知识贡献，以及需要保留的报告。更新器不会迁移或删除它们，但也不会替你备份。
* 如果你有意修改了已跟踪的仓库文件，请先提交到自己的分支/fork，或备份为 patch；否则脏工作树会阻止更新。
* 配置/数据兼容性以每次发布的说明为准。拿不准时，先在全新克隆或副本中测试新 tag，再更新正在使用的工作安装。

## 本机制不做什么

* 不做后台轮询、定时自动更新或静默推送更新。
* 不覆盖脏工作树、非 git 安装、历史已分叉的分支或指向别处的已有 tag。
* 不自动执行破坏性回滚，不使用 `git reset --hard`，不强制推送。
* 发布工具不自动 bump 版本、不提交、不推送、不触发 CI。
* 不下载或启动 ANSYS Fluent 等求解器，不批准任何真实计算。
