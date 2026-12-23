# webui — CFDAutoPipe 的 Web 工作台

**状态：Workbench 形态**（项目资产 → 物理上下文 → 方案 → 可中断执行 → 报告）。

## 模块划分（`app.py` 只做布局与接线）

| 文件 | 职责 |
|---|---|
| `app.py` | 三栏布局、状态机、每页队列、按钮接线 |
| `projects.py` | `projects/<name>/{inputs,yaml,runs,reports}`：建项目、导入本地文件、run 目录、路径校验（**纯函数**） |
| `yaml_store.py` | 保存/新建的三道护栏（备份、外部修改、先验证后原子替换） |
| `runner.py` | 子进程执行器：启动、读 stdout 与 `events.jsonl`、状态机、精确终止 |
| `chat.py` | `advisor.suggest` → 配置补丁 → diff；**同意后**才写盘 |
| `report_ui.py` | 报告生成 + 「判断边界」声明校验 |

## 运行（用脚本，别记 python 路径）

```powershell
.\webui\run.cmd                  # 前台启动，Ctrl+C 停止
.\webui\run.cmd -Background      # 后台启动，返回后浏览器可用
.\webui\run.cmd -Status          # 端口 / PID / HTTP / 最近日志
.\webui\run.cmd -Stop            # 停止后台实例
.\webui\run.cmd -Restart -Open   # 重启用并打开浏览器
```

**为什么是 `.cmd` 而不是直接 `.ps1`**：Windows 默认执行策略是 `Restricted`，双击或直接运行
`run.ps1` 会被拒（实测：`无法加载文件 ... 未对文件进行数字签名`）。`run.cmd` 用
`-ExecutionPolicy Bypass` 调起同一个脚本，因此**不需要改系统策略**。

`run.ps1` 也可用，但要用：
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\webui\run.ps1 -Status
```

等价的手工启动（脚本只是个壳）：
```powershell
.\.venv\Scripts\python.exe -m webui.app
```

日志写在 `.tmp/webui-<时间戳>.log`（`.tmp/` 已被 gitignore）；后台实例的 PID 记在 `.tmp/webui.pid`。

## 能做什么

| 区 | 功能 |
|---|---|
| 左上 · **项目** | 新建 `projects/<name>/`（四子目录 + `project.json`）；**输入本地绝对路径**把 `.cas/.msh/.scdoc/.step` 拷进 `inputs/`（不经浏览器；`.part` → `os.replace`；同名不覆盖；余量不足拒绝） |
| 左下 · **产物** | `output/` 的分组树（目录计数、目录内 mtime 倒序、单目录 100 上限、2 秒自动刷新） |
| 中 · **上下文** | 显式点「提取边界」才启动 Fluent（实测约 50 秒/次，成功才缓存）；**提取为空按失败显示**；可用「采用手工边界」降级（来源标记 manual，AI 日志会说明） |
| 中 · **方案** | 编辑器（`rows=18`，不用 `autogrow`）+ **保存修改**（三道护栏）+ 未保存拦截 |
| 中 · **执行** | **子进程**跑 `cli run --auto-mesh`：**终端**显示子进程 stdout（**`.log` 里没有的 Fluent 迭代表**就在这里）；**步骤**来自 `events.jsonl`；**⏹ 强制终止** = `procguard.terminate_tree(本进程 pid)`，结果 `cancelled`（区别于 `failed`），**不留残留进程** |
| 中 · **报告** | 生成 docx 到项目 `reports/`；**校验「判断边界」声明**，缺失就报「缺边界声明」而不是成功 |
| 右 · **配置 / 对话** | 配置：`examples/` + 当前项目 `yaml/`；对话：`advisor.suggest` → **旧值→新值 diff** → **同意并更新 YAML**（同意前不动文件） |

## 无 ANSYS 模拟运行（开发/测试）

不安装 ANSYS 时，可用显式 fake 后端驱动完整前门（CLI / WebUI 子进程 / MCP）：

```powershell
# 用脚本启动：自动设置 .tmp/ 隔离目录与 fake 场景
python scripts/dev_env.py --scenario steady_converge --webui

# 或手工设置环境变量后启动
$env:CFDAUTOPIPE_SOLVER_BACKEND = "fake"
$env:CFDAUTOPIPE_FAKE_SCENARIO = "steady_converge"   # steady_converge/steady_slow/steady_diverge/...
.\.venv\Scripts\python.exe -m webui.app
```

- 页面运行区顶部会显示 `🧪 模拟运行模式（fake backend · scenario=...）` 横幅；结果摘要与 `run.json`/`result.json` 保留 `simulated` 标记，不冒充真实验证结果。
- 「运行此配置」仍通过子进程 `python -m cfdautopipe.cli run <yaml> --auto-mesh --backend <resolved>` 执行；后端选择由 `webui/app.py` 传给 `webui/runner.py`，子进程继承隔离环境变量（`CFDAUTOPIPE_*`）。
- “提取边界/读取反射快照/打开原生界面”的启动点统一走 `cfdautopipe.solver_backend`；fake 下返回最小 settings 树与夹具边界，不会打开真实 Fluent 窗口。
- 「⏹ 强制终止」仍按子进程 PID 树终止并记录 `cancelled`；场景 `cancelled` 可用于验证。
- 详细说明见 [docs/开发环境_无ANSYS.md](../docs/开发环境_无ANSYS.md)。

## 唯一前门（写进代码注释，也写在这里）

- **加载**：`cfdautopipe.config.load_and_validate`（canonical；`load_sim` 只是别名，本目录不用它）
- **执行**：**子进程** `python -u -m cfdautopipe.cli run <yaml> --auto-mesh`
  - CLI 的 `cmd_run` 里就是 `load_sim` → `service.execute`，所以**前门没有被绕过**；
  - 改成子进程是为了两件在进程内做不到的事：**真终端**（迭代表只在 stdout）与**精确终止**（`pause_event`
    只在步之间暂停，不能中断启动中的 Fluent）；
  - **`--auto-mesh` 是必需的**：只给几何（无 `case_file`）时，不传会得到 `status=need_mesh_route`、
    **零步骤**、`success=False`（实测）。
- webui **只负责把 YAML 交给前门**，不自己拼流程、不自己解析配置。
- 运行副本：每次运行把配置写进 `runs/<时间戳>/config.yaml`，**路径已绝对化**（否则相对几何路径会
  在副本目录里失效——实测报过 `geometry not found`）；有项目时 `output_dir` 指向该 run 目录。

## 保存的安全护栏（三道，顺序固定）

1. **外部修改检测**：载入时记下文件 mtime；保存时若 mtime 变了 ⇒ **拒绝保存**并提示，避免覆盖别人的改动。
2. **备份**：写入前把旧文本复制到 **`<同目录>/.bak/<name>.bak.<时间戳>`**（`.gitignore` 已拦 `.bak/`）。
   备份失败 ⇒ **一个字都不写**。
3. **先验证后替换**：新文本先写到同目录的 `*.tmp_validate`（同目录是为了让相对几何路径仍能解析），
   用 `load_and_validate` 解析通过后，才用 `os.replace` 原子替换原文件。**解析不过的配置永远不会写入文件。**

**未保存的修改会被拦住**：编辑器内容与磁盘不一致时，**"运行"和"切换文件"都会被拒绝**并提示先保存——
否则跑的是磁盘上的旧配置，而屏幕上显示的是新的，那种不一致是最难查的。

## 纪律：UI 没有自己的状态

文件树来自 `output/`，YAML 列表来自 `examples/`，编辑框内容来自文件、保存即写回文件。
**本目录不持有计划状态**——它不是第二个配置来源。

## 依赖

`nicegui`，已写入 `pyproject.toml` 主依赖：`nicegui>=3.18,<4`。

- 当前环境：`nicegui 3.18.0`。
- **为什么是主依赖而不是 optional extra**：裁定要求"`pip install -e .` 就能看到界面"；放 extra 会让原型开箱不可运行。
  这**有意偏离**本仓库对其他重依赖的惯例（ansys / prime / mcp / llm / docs / report 都是 extras）。
- **为什么 `<4` 而不是 pin**：原型对 3.x 验证通过；主版本跃迁才是破坏性变更的位置。
- **代价（如实记）**：会把 fastapi / aiohttp / uvicorn 等约 25 个包带进主干安装。
  若不接受，正确做法是移回 `[project.optional-dependencies]` 的 `webui` extra，并把判据改成
  `pip install -e .[webui]`。

## 与 Tkinter GUI 的关系

两者并存、互不影响：本目录不改 `cfdautopipe/`，也不替换现有 GUI。

## 测试

`tests/test_webui_helpers.py` 覆盖本目录的纯函数（列目录、指纹、预览、**保存的三道护栏**）。
页面本身需要浏览器点击，不在单测范围内。

## AI 生成配置（路径 A）

输入目标 → 点「AI 生成配置」→ `advisor.suggest(goal, cfg)` 返回**配置补丁** → `_deep_merge` 合入当前
编辑器内容 → `normalize_config` → `artifacts.yaml_with_header` → **填进编辑器**（不写入文件，不执行）。

**为什么是"补丁合并"而不是"整份替换"**：`suggest` 只返回它认为要改的部分，整份替换会把
`geometry` / `mesh` / `output_dir` 这些它没提到的键全部丢掉。

**⚠️ 无 LLM 时会静默降级（已堵）**：没有可用 API key 时，`suggest` **0.0 秒**返回、**`config` 为空**、
只带一个 `llm_error`。若不检查，按钮会把原文原样还给你并显示"生成成功"——**那是用户无法察觉的失败**。
现在的行为：日志里打出 `[警告] LLM 不可用…` 与 `[警告] 本次没有得到任何配置修改（补丁为空）`，
状态行显示「未产生修改（检查 LLM 配置）」。

## 产物目录怎么拿

**用 `cfg.output_dir`，不要从 `res["files"]` 反推**。
`service.execute` 的返回键只有 `success / status / message / name? / errors? / files`，**没有 `output_dir`**；
失败路径的 `files` 是空列表。`blocking_task` 在 `load_and_validate` 之后**立刻**记下 `cfg.output_dir`，
跑完在日志里打 `[产物目录] …`，并存进页面的 `last_output_dir`（供"生成报告"用）。

## 文献/参考值：未实现

全仓没有 `literature` / `bib` / `doi` 模块。`report.py` 里有三处**明确边界**：
"参考值未设置，CL/CD 未计算"、"⚠️ 参考值为默认值，CL/CD 量纲无效"、"本系统不提供与文献/实验参考值的自动比对"。
**将来加占位符时必须写"未实现"，不能写"即将支持"**，否则与那句边界声明自相矛盾。
