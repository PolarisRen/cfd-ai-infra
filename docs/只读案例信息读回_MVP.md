# 只读案例/项目信息读回 MVP（`cfdautopipe.case_inspection.v1`）

> 目标：用户只给一个文件或项目 run 目录，助手/脚本即可读回统一的只读案例信息；
> 不启动求解迭代，不保存/修改源文件，不执行用户宏/UDF/journal。读不到的字段为 `null`，
> 并在 `missing_fields` 写明原因，不编造。

## 1. 入口

```powershell
# CLI 子命令（推荐；在仓库根目录先安装包或设置 PYTHONPATH）
python -m cfdautopipe inspect-case <文件或run目录>
python -m cfdautopipe inspect-case <文件或run目录> --json

# 独立模块入口
python -m cfdautopipe.case_inspect <文件或run目录> --json

# Python API
from cfdautopipe.case_inspect import inspect_case, inspect_case_json, format_summary
r = inspect_case("path/to/case.cas.h5")   # dict
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--json` | 只输出 `cfdautopipe.case_inspection.v1` 完整 JSON（机器可读） |
| `--timeout-s N` | worker 墙钟超时，默认 60 s（允许 0.05–3600）；超时终止 worker 进程树（含 `--app` 启动的子进程） |
| `--app` / `--no-app` | 默认静态（`--no-app`，不需要许可）；`--app` 显式启用真实应用只读重开（需要许可、耗时；永不保存/迭代/执行用户宏） |
| `--app-engine {auto,fluent,starccm}` | `--app` 使用的应用；默认按文件格式自动选择 |
| `--data FILE` | 可选 Fluent 配套 `.dat/.dat.h5`（默认自动发现同名 `foo.dat.h5`/`foo.dat`；`case.cas.h5` 还会尝试 `data.dat.h5`/`data.h5`） |
| `--companion FILE` | 可选的配套文件（可重复），仅做哈希记录 |
| `--out FILE` | 可选把 JSON 另存到新文件；拒绝指向源输入/被读取文件；不传则不写任何文件 |
| `--no-bounds` | 不计算网格节点/几何包围盒（大网格更快） |

退出码：`0` 为成功（`status=ok/partial`，partial 表示部分字段缺失且有原因）；
`2` 为输入/格式错误（不存在、不支持、参数无效）；`3` 为权限/应用不可用或应用读取失败；
`1` 为读取失败/超时等；`4` 为内部错误。失败时 `--json` 仍打印完整结构化结果（含 `error`）。

## 2. 支持格式与字段能力

| 输入 | `source_format` | 静态读回范围 |
|---|---|---|
| Fluent `.cas.h5` | `fluent_case_h5` | 网格计数、区域/边界、物理/模型候选、材料、参考值、原始离散/松弛数值；配套 data 时读残差历史；力/系数来自 run 记录或 `--app` |
| Fluent `.msh.h5` | `fluent_mesh_h5` | 网格计数、区域/边界；不含物理/材料/参考值 |
| Fluent `.dat.h5` | `fluent_data_h5` | 迭代数与最新原始残差/历史、场变量名 |
| STAR-CCM+ `.sim`（静态） | `starccm_sim` | 网格计数、区域/边界名（静态边界类型为 `null`）、模型类映射、迭代数、报告定义名；材料属性/数值需 `--app` |
| 项目 run 目录 | `project_run_dir` | 读取 `run.json/result.json/run_summary.json` 等记录并合并目录内主 case 的静态读回；记录值原样保留、不重新判定验证等级 |
| STL（ASCII/二进制） | `geometry_stl` | 三角形/顶点计数、包围盒、头信息（不检查水密/法向/自交；STL 无单位） |
| STEP AP（文本） | `geometry_step` | ISO-10303-21 头、实体计数、产品名、部分 CARTESIAN_POINT 包围盒与可识别单位 |
| SpaceClaim `.scdocx`（ZIP） | `geometry_scdocx` | XML 元数据：应用/版本、文档单位、实体/视图数、视图包围盒（不启动 SpaceClaim） |
| Gmsh ASCII v2 `.msh` | `mesh_generic` | 节点/单元计数、物理组；二进制/其他版本仅文件头提示 |

说明：

- 空值语义：`None`/`null` 表示未读到或该格式不包含；`[]`/`{}` 只在确实读到 0 条记录时出现。
- `populated_sections` 列出真正读到数据的区块，避免把 `null` 误当成 0。
- `status`：`ok` 表示读取成功且无缺失字段；`partial` 表示读取成功但有字段缺失（`missing_fields` 非空）；
  `error` 表示读取失败或哈希前后不一致，`error={code,kind,message,stage}`。
- 所有输出为严格 JSON（无 NaN/Infinity）；路径/字符串等字段按 schema 原样记录并在文档中说明用途。

## 3. 只读与安全边界

1. **只读打开**：文本/二进制只读打开；HDF5 用只读模式；ZIP/STL 仅读元数据/结构。
2. **哈希前后校验**：读取前、读取后各算一次 SHA-256；`hash_unchanged=false` 会令 `status=error`；
   配套文件也做前后哈希（`companions_unchanged`）。
3. **不保存、不初始化、不迭代**：静态模式不启动任何 ANSYS/Siemens 进程；`--app` 只做只读打开与读取报告，
   不调用 `initialize/iterate/save/saveState`，退出时关闭自己启动的会话；`provenance` 记录
   `no_solver_started/solver_session_started/solver_iterations_executed/saved_solver_state`。
4. **不执行用户宏/代码**：不执行用户提供的 `.jou`、`.scm`、UDF、`.java`、Python 脚本，也不把输入内容当代码执行。
5. **STAR-CCM+ live 宏是固定模板**：唯一可变内容是少量占位符（sim 路径、输出属性路径、报告名列表），
   按 Java 字符串字面量规则转义；宏只写入系统临时目录的私有子目录并在读完删除。
6. **超时可控**：`inspect_case()` 在独立 Python worker 子进程中运行；超时终止进程树并保留哈希证据。
7. **不覆盖源文件**：默认不写文件；`--out` 只允许另存新文件，且拒绝指向输入文件/读取集合内文件。
8. **只允许本地路径**：不接受 URL、shell 命令或通配符批量。

## 4. 已知限制

1. **STAR-CCM+ 静态**只解析 `StatePosition` 之后的文本对象元数据；静态边界类型/材料属性/参考值不解析，
   `--app` 可补全部分字段；不同 `.sim` 版本的尾部布局未逐一验证。
2. **Fluent `.cas.h5` 静态**不等价于 Fluent 重开校验：未做网格检查/质量计算；`energy` 方程开关静态为 `null`；
   离散格式仅给原始数值编码；`.cas.h5` 不含迭代数/残差/力（需 run JSON、配套 `.dat.h5` 或 `--app`）。
3. **Fluent 旧版 `.cas/.dat/.msh`** 只识别文件头与大小，不解析网格/边界/设置；完整读取需 `--app`。
   Gmsh 仅解析 ASCII v2。
4. **`--app` live 读回**依赖本机已授权安装的 PyFluent/STAR-CCM+ 与许可，耗时显著高于静态模式；
   默认关闭，仅在用户明确需要时手动启用。`--app` 失败或超时会保留静态结果并写 `error`。
5. **几何静态**仅做格式元数据/包围盒读取，不验证 CAD 拓扑或网格水密性。
6. **运行记录是记录值**：`run.json/result.json/run_summary.json` 中的收敛、验证等级、网格质量、力系数等
   只是原样读回并标注来源，不重新计算/验证。
7. **未接入 MCP/UI 工具面**：本轮只新增模块与 CLI；MCP 仍保持既有工具数，不自动开放 live 读回。

## 5. 测试

```powershell
python tests/test_case_inspect.py
```

公开测试覆盖：格式识别、合成 HDF5/STL/几何/run 目录读回、项目目录最新 run 解析、无效/缺失/不支持输入、
哈希不一致与权限错误、超时终止 worker、CLI JSON 与 `--out` 防覆盖、哈希不变性。需要私有机上真实
`.cas.h5`/`.sim` 或真实应用 live 重开的验证不在公开测试默认范围内；`--app` 必须由用户显式开启并自行准备许可与样本。
