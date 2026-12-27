# CFD 可复现验证工作台 · CFD Reproducible Verification Workbench — 实现说明

[English](DETAIL.en.md) | [简体中文](DETAIL.md)

这是宿主窗口内的原生 React 页面，不是独立聊天应用、不是 iframe。它从本地 JSON 服务获取运行进度、证据、预检、知识地图与产物环境信息。数据展示保持只读：不执行计算、不写结果文件、不启动或停止求解；唯一写入是用户在未确认关注指标区亲自确认后原子更新本机 `job_focus.json`。真正运行/求解由 CFDAutoPipe MCP 工具（执行接口）在用户同意方案后进行。

## 文件与加载

- `client.js`：单文件模块加载器格式的页面模块；仅依赖宿主提供的 React，无构建步骤、无新增运行时依赖。
- `index.js`：宿主侧入口，在插件加载时尝试拉起本地服务 `python -m cfdautopipe.workbench_api`（除关注指标确认外只读），绑定 `127.0.0.1:8765`；服务不可用或退出时 UI 显示离线提示与重试入口，不伪造数据。
- `locale/zh.json`、`locale/en.json`：面板标题与简介（`meta.detail` 指向本文件）。
- `package.json`、`cordis.patch.yml`：宿主插件清单与插入声明。

## 接口面（数据只读，唯一受控写入为关注指标确认）

客户端只使用以下本地 GET 接口，以及两个受控 POST（只读预检与用户确认关注指标）：

- `GET /api/health`（宿主服务健康检查）、`GET /api/overview`（环境、知识库计数概览、存储）
- `GET /api/examples`、`GET /api/knowledge?limit=5&q=...`、`GET /api/knowledge/maps`、`GET /api/knowledge/maps/<id>`
- `GET /api/jobs?...`、`GET /api/jobs/<id>`（运行进度与详情）
- `GET /api/artifacts?limit=...`（白名单产物目录）
- `POST /api/preflight`（仅 JSON `{ "yaml_path": "..." }`，只读检查配置结构）
- `GET /api/job_focus/options`（只读返回已注册可选项与 `max_metrics: 4`，不预选默认项）
- `POST /api/job_focus`（仅 JSON `{ "job_id" | "study_id", "metrics": [...], "note"?: "..." }`）：恰好一个已存在对象、1–4 个不重复已注册 id、仅白名单字段；拒绝非法/跨站来源，原子写入本机 `job_focus.json`，不启动计算、不写其他文件；`/api/job_focus/confirm` 等非白名单路径仍为 404

客户端不包含运行、批准、取消、重试、删除、任意文件读写或其他写入接口。关注指标面板初始不勾选任何项、未选时禁用确认、只有点击确认才 POST；失败或取消保持原占位并显示错误。公开版界面不展示特定历史项目或专用验收卡片，也不请求相关兼容接口；后端可能为其他部署保留的兼容路由不属于公开 UI 调用面，公开部署应以最小接口面暴露服务，并明确唯一写为本机关注指标确认。

### 公开前台的数据白名单（仅影响显示，不改后端）

- 知识地图：索引仅采用 `id` 匹配 `^public_[a-z0-9][a-z0-9_-]{0,63}$` 且 `available !== false` 的条目；详情请求只对白名单 id 发起。没有任何公开条目时显示空态，不显示/请求非公开地图。
- 地图文本：读取后做只读文本清洗，本地绝对路径替换为 `[hidden]`；`source_paths` 仅保留仓库相对且以 `knowledge/`、`examples/`、`cases/`、`templates/`、`webui/`、`scripts/` 开头的路径。未列入的路径不显示，不会被伪造成新路径。
- 总览与产物：不渲染接口返回的本机数据根目录、API 根目录、环境安装根目录或知识主题原始列表；不渲染历史运行记录摘要/记录总数。产物状态只映射 `done`/`failed`/`validated`/`invalid`，其他状态显示通用“已记录”；指标只展示 `CL`/`CD`/`CM`/`iterations`/`units`/网格节点面单元计数；绝对产物路径显示为“本地路径已隐藏”，文件只显示基名；未知/验收类指标字段不显示。
- 任务详情：不渲染 `log_tail` 原始日志、`technical_ops` 操作明细、`raw_message_sanitized` 原始错误摘录和原始阶段消息；标题、目标、计划限制、清理备注、报告错误等自由文本中的本地绝对路径会被隐藏。缺少这些区块时按原有空态/降级逻辑处理。
- 以上均为前端只读显示规则，不写文件、不修改接口数据；公开部署仍应只提供公开数据，前端规则不能替代数据隔离。

## 数据诚实性

- 状态与结果可用性分开：绿色只用于严格收敛、无警告且证据齐全的结果；未收敛、带警告、仅初步排查和重建的旧任务都有明确限制说明。
- 所有图表只绘制真实上报的采样点；无数据/单点/未上报显示空态或“未上报”，不补点、不用 0 代替、不编造心跳或 ETA。
- 公开版不展示历史记录库摘要、记录总数或原始日志尾部；任务状态与结果可用性只依据任务详情、证据与产物白名单，任何记录标记都不等同于真实求解成功或收敛。
- 知识地图是离线快照，待确认关系有显式标记，不冒充已验证结论或实时状态。

## 任务目标文案（AFTER-02）

- 仅展示层使用 `scrubGoalTestTerms()` 把 `smoke`/`smoke test` 等内部测试术语规范为“短跑检查/工程路径短跑检查”；不改写后端数据或原始 `goal_summary`，界面保留“查看原文”展开原始文本。英文模式使用 short-run check / engineering short-run check，并保持非验证级限制可见。

## 业务新鲜度排序、帮助抽屉守卫与近零法向标签（v1.7.3）

- 默认/`order=updated`：active/running 状态优先按实时 `updated_at` 降序；终态按真实 `finished_at` 降序（缺失才回退 `updated_at`），`started_at` 稳定二级，同值稳定保序。回填只改 `updated_at`/provenance 不提升旧任务；`workbench_api._job_order_key` 与公开客户端 `sortJobsForDisplay` 同规则，排序下拉“最近结束 / Recently finished”，option value 仍为 `updated`；API 保持原 `started` 等排序与筛选行为。
- 帮助抽屉：`toggleHelpDrawer` 解锁时无条件 `setHelpRef({id:'about'})`（不依赖空 id），打开过渡约 90 ms/首帧内用 `helpDrawerOpeningRef` 忽略 `focusin`/`pointerover`，防止首帧焦点/指针事件覆盖 about；过渡结束后正常悬停/焦点可更新具体词条，Alt 锁定、关闭/Escape 与焦点恢复保持。
- `fieldSlicePlaneLabel`：仅 `Math.abs(position) < 1e-9` 的展示文本为 `0`（保留单位，如 `法向 Z=0 m`）；不改写入/API 数值，`1e-4`/`1e-3` 等真实小坐标照常显示。

## 悬停帮助与公式渲染

- 页面用 `ResizeObserver` 读取真实工作台容器宽度（而非仅浏览器窗口）：容器 ≥1280px 时帮助区位于右侧并可折叠，<1280px 时收起为顶栏“帮助 / ?”按钮，点击打开固定定位、可滚动的帮助抽屉（带遮罩，Escape/关闭按钮退出），主内容不再被压窄；容器 <1500px 时详情采用单列。抽屉打开时初始焦点位于 `id=cfdwb-help-title` 的 H2（显示“about”导览内容）而非关闭按钮，`aria-labelledby=cfdwb-help-title`，Tab 可达真实关闭按钮，Escape 关闭并恢复触发按钮焦点。`pointerover`/`mouseover`/`focusin` 触发更新，优先 `[data-help]` 指定词条，其次按元素语义与可见文字推断，最后给出类型/文字/区域兜底说明。
- Alt（左右均可）/ AltGraph 按下锁定当前条目，松开或窗口失焦/页面隐藏自动解锁；锁定期间帮助区可滚动，悬停其他元素不替换内容。
- 公式由本地轻量 LaTeX 子集解析器渲染为 React 节点，不使用原始 HTML；无法解析时显示原文并标注。帮助区无网络请求、无外部资源。

## 实时流场探针

- 瞬态 YAML 的 `results.watch` 支持压力、速度分量/速度幅值、涡量标量等点探针；非法配置在载入时报错。
- 真实采样由求解侧写入字段历史，经任务进度投影到详情页 `metrics.fields`；页面仅按已上报点绘制多探针×多变量曲线与最新值，并显示采样失败次数。
- 当前仅点探针标量；线探针、切片/云图快照与实时图片导出未实现。离线测试使用注入的接口形状验证页面渲染与配置校验，真实求解采样仍需独立授权验证。

## 主题、语言与布局

- 样式只使用页面内语义 CSS 变量并内置浅/深色两套；外观偏好仅保存在浏览器 `localStorage`，不发送到后端。
- 支持中/英文词典与宿主语言变化事件；标签页与任务详情均提供键盘操作与 ARIA 语义；390 宽窄屏无横向溢出。关注指标确认面板全宽显示、不设内部小滚动区，选项显示友好名称/单位/说明，确认操作栏粘性可见；初选为空、最多 4 项，取消/Escape 不写。首屏新人速览默认折叠为摘要、启动条紧凑；进入详情滚到顶部，返回列表恢复滚动；顶栏刷新同步全局状态、列表与详情。STAR 残差 `k`/`epsilon` 独立显示（`resK`/`resEpsilon`）。
- 顶栏提供独立 `中文 / English` 切换（`aria-label` 随语言为“界面语言”/“Language”）。语言解析优先级：URL `?lang=en`/`?lang=zh` > 浏览器 `localStorage` 的 `cfdwb.lang` > 宿主 locale > 默认；无手动选择时监听宿主 locale 变化并继续跟随。点击切换会重新计算全部界面文案、悬停帮助与公式、状态/空态、标签、图表轴标和批量进度面板；仅持久化归一化的 `zh`/`en` 到本地，若 URL 已显式带 `lang` 则同步替换该参数，保证刷新一致。该偏好不发送到后端，不携带任务、路径或内部数据；未手动切换时不写入本地语言键。
