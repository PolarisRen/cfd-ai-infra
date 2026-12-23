# 安装 CFDAutoPipe

[简体中文](INSTALL.md) | [English](INSTALL.en.md)

返回 [README.md](README.md)。

安装脚本只是对“项目内 Python 虚拟环境（`.venv`）+ `pip`”的便捷封装。脚本结束时会执行离线校验并打印下一步命令，不会启动任何求解器。

## 前置条件

- **Python 3.10 或更高版本**，且 `PATH` 可找到。Windows 上优先使用 Python 启动器 `py -3`，其次 `python`；macOS/Linux 上优先 `python3`，其次 `python`。
- 首次安装需要**能访问 PyPI（或已配置的包镜像）的网络**，因为依赖由 `pip` 下载。
- **ANSYS 是可选的，且需要单独安装。** `-WithAnsys` / `--with-ansys` 只安装 Python 客户端包；不会安装 ANSYS、不会配置许可服务器，也不会签出许可。真实网格划分/求解还需要本机已授权安装的 ANSYS，并在 CFDAutoPipe 中获得用户明确批准。
- **DSH 是可选的，本脚本不会安装它。** 公开仓库只在 `integrations/` 下提供可选宿主适配器；使用 CFDAutoPipe 不依赖 DSH，安装脚本也不会注册或配置 DSH 插件。

## Windows：一键安装

双击仓库根目录下的 **`install.cmd`**，或在仓库根目录打开终端运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

`install.cmd` 是一个小包装脚本，会把相同参数透传给 `install.ps1`。双击运行（无参数）时，它会在结束时暂停，方便查看结果。

常用选项（`install.ps1` 与 `install.sh` 对应）：

| Windows（`install.ps1`） | macOS/Linux（`install.sh`） | 作用 |
|---|---|---|
| *(默认)* | *(默认)* | 核心依赖 + 推荐 extras：`pip install -e ".[mcp,report,viz]"` |
| `-CoreOnly` | `--core-only` | 仅核心依赖：`pip install -e .` |
| `-WithAnsys` | `--with-ansys` | 追加 `ansys,prime` extras（Fluent 与 Prime Mesh 的 Python API）；需要本机已授权安装的 ANSYS |
| `-All` | `--all` | 安装全部 extras：`ansys,prime,mechanical,mcp,report,viz` |
| `-DryRun` | `--dry-run`（或 `-n`） | 只打印将执行的命令，不创建/修改任何东西，退出码 0 |
| `-NoUpgradePip` | `--no-upgrade-pip` | 跳过 `python -m pip install --upgrade pip` |

有重叠的模式互斥（`-CoreOnly` 与 `-WithAnsys`/`-All`；`-WithAnsys` 与 `-All`）。示例：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -CoreOnly
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -WithAnsys
```

## macOS 和 Linux

```bash
bash install.sh
```

其他模式使用 `bash install.sh --dry-run`、`--core-only`、`--with-ansys`、`--all` 或 `--no-upgrade-pip`；`bash install.sh --help` 可查看选项列表。脚本要求 UTF-8 locale 和常见的 `bash` 3.2 及以上版本（macOS 默认版本即可）。

## 安装脚本做了什么

1. 检查仓库根目录的 `pyproject.toml`，并以只读方式探测 Python 3.10+ 解释器。
2. 在仓库根目录创建 `.venv`；若已有可用的 `.venv`，则**复用**。已有目录绝不会被删除或重建：如果它已损坏或 Python 版本低于 3.10，脚本会给出可读错误并停止，由你手动改名/删除后重试。
3. 在 `.venv` 内升级 `pip`（可用 `-NoUpgradePip` / `--no-upgrade-pip` 跳过）。
4. 以可编辑模式安装当前检出，并附带所选 extras。
5. 运行 `.venv\Scripts\python.exe -m cfdautopipe --version`（macOS/Linux 为 `.venv/bin/python -m cfdautopipe --version`），以及离线知识库校验 `scripts/validate_problem_library.py --ci`。
6. 打印版本、校验结果和下一步命令。任何必需步骤失败都会以非零退出码结束，并给出可读提示。

默认模式安装核心依赖（`PyYAML`、`numpy`、`nicegui`）以及 `mcp`、`report`、`viz`，因此无需任何 ANSYS 包即可使用 CLI、本地 WebUI 和 MCP 入口。运行时不额外下载任何依赖；下载只发生在本次 `pip install` 阶段。

## 安装后验证

安装脚本已经自动执行下面前两项检查；你也可以随时重跑，并尝试离线命令：

```powershell
.\.venv\Scripts\python.exe -m cfdautopipe --version
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci

# 只读/离线命令（不会启动求解器）
.\.venv\Scripts\python.exe -m cfdautopipe detect
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples\pipe_flow.yaml
.\.venv\Scripts\python.exe -m cfdautopipe --help
.\.venv\Scripts\python.exe -m webui.app            # 本地 WebUI / 工作台
# mcp extra 安装的 MCP server 入口：
.\.venv\Scripts\cfdautopipe-mcp.exe
```

macOS/Linux 将 `.venv\Scripts\python.exe` 换成 `.venv/bin/python`，MCP 入口换成 `.venv/bin/cfdautopipe-mcp`。

可选的离线测试：

```powershell
.\.venv\Scripts\python.exe -u scripts\run_all_tests.py
```

## 常见问题

### PowerShell 提示禁止运行脚本（ExecutionPolicy）

按上面的示例，用单次进程的 Bypass 策略运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

`install.cmd` 已经带上 `-ExecutionPolicy Bypass`。如果 Windows 把下载的副本标记为“已阻止”，先运行 `Unblock-File .\install.ps1`。如果希望设置持久策略，可以执行 `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`，但这会修改本机策略，本脚本并不要求这样做。

### 找不到 Python、版本过低或未探测到

```powershell
py -0p              # 列出已安装的 Python 启动器（Windows）
py -3 --version
python --version
```

请从 <https://www.python.org/downloads/>（勾选“Add python.exe to PATH”）或 Microsoft Store 安装 Python 3.10+，然后打开新终端重试。如果旧 `.venv` 是用旧 Python 创建的，脚本不会覆盖它：请手动改名或删除 `.venv` 后重试。

### 网络或包镜像问题

`pip` 默认从 PyPI 下载包。运行安装脚本前，可通过标准环境变量配置镜像或代理，例如：

```powershell
$env:PIP_INDEX_URL = "https://pypi.org/simple"   # 或你信任的镜像地址
$env:HTTPS_PROXY = "http://proxy.example:8080"   # 仅当你的网络需要时
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

`PIP_TRUSTED_HOST` / `HTTP_PROXY` 同样会被 `pip` 识别。离线机器无法下载缺失的包；请复用已预装依赖的环境或内部镜像。如果只是可选的 pip 升级失败，可使用 `-NoUpgradePip`。不要把凭据写入仓库文件。

### `-WithAnsys` / `--with-ansys` 或 `-All` 失败，或 ANSYS 功能不可用

这些模式只安装 Python 客户端包，不会安装 ANSYS，不会配置 `ANSYSLMD_LICENSE_FILE`（或其他许可设置），也不会签出许可；这些属于本机、另行授权的步骤。项目锁定 `ansys-fluent-core==0.42.1`、`ansys-meshing-prime==0.10.4`（`-All` 还包含 `ansys-mechanical-core==0.12.12`）；若依赖解析失败，请检查 Python 版本兼容性与网络。如果 ANSYS extras 装不上，可使用默认模式或 `-CoreOnly`；所有离线功能仍然可用。

### 没有 ANSYS 能用什么？

不安装任何 ANSYS 包也可以使用：CLI、离线 YAML 校验与 `dry-run` 规划、审批记录生成、基于已有运行记录的离线耗时估算、社区问题/配方库及其校验器、只读本地工作台/WebUI、离线边界层第一层网格高度估算、报告导出（`report` extra）、可视化（`viz` extra）、MCP server（`mcp` extra）和离线测试。只有真实网格划分/求解才需要已授权的 ANSYS 安装，并且仍必须在 CFDAutoPipe 内获得用户明确批准。

### DSH

DSH 只是 `integrations/dsh/` 下只读工作台适配器的一个可选宿主。这些安装脚本不会安装、注册或配置 DSH 或其插件。核心库、CLI、WebUI 和 MCP server 均不依赖 DSH。

## 安全边界

- 安装脚本只创建/使用项目内的 `.venv`（或复用它）、在 `.venv` 内升级 `pip` 并安装本地项目和所选 PyPI 依赖；不会修改系统 Python 或全局 `PATH`。
- 它**不会**启动 Fluent、ANSYS、Prime、Mechanical、MPI 或任何求解器；不会创建审批或运行记录，也不会写入用户运行数据。
- 它**不会**携带、索取或配置许可文件、API key、token 或凭据。不要提交真实密钥或许可材料。
- 网络访问仅限于 `pip` 为下载/解析依赖所做的请求（且只在你未使用 `-DryRun` 时发生）。
- `-DryRun` 只打印计划命令并退出，不修改文件或环境；仅执行只读的 Python 探测。

安全问题请按 [SECURITY.md](SECURITY.md) 中的方式报告。
