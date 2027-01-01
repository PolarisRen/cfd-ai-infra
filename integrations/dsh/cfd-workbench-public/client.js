window.__ModuleLoader__.load({
  id: '@local/cfd-workbench',
  factory(require) {
    const React = require('react');
    const h = React.createElement;
    const API = 'http://127.0.0.1:8765';
    const PANEL_ID = 'cfd-workbench';
    // Optional host Client bridge for starting a guided conversation. Looked up
    // lazily on click/render; absent on hosts without uiWorkspace.
    let cfdWorkspaceBridge = null;

    const ZH = {
      "title": "CFD 可复现验证工作台",
      "eyebrow": "CFDAutoPipe · 从网格到报告",
      "subtitle": "从网格到报告，让每一次仿真都可复现、可追溯、看得懂：看运行进度、验证证据、知识依据与最终产物，判断结果能不能用。",
      "online": "服务在线",
      "offline": "服务未连接",
      "refresh": "刷新",
      "loading": "加载中…",
      "error": "请求失败",
      "helpButton": "帮助 / ?",
      "helpDrawerLabel": "帮助说明（抽屉）",
      "helpClose": "关闭帮助",
      "refreshAllTitle": "刷新全部：全局状态、任务列表和当前详情",
      "tasksRefresh": "刷新任务",
      "tasksRefreshTitle": "刷新任务列表和当前详情",
      "onbCompactHint": "先看下面任务卡的状态、结论和结束时间；展开看完整说明。",
      "goalOriginal": "查看原文",
      "verificationCustomLifecycle": "自定义运行流程（非标准验证级别）",
      "verificationInternal": "内部记录级别（非标准验证级别）",
      "reasonNotExtracted": "尚未提取到这一步",
      "reasonNoSlice": "尚未收到场切片记录",
      "reasonUnknown": "尚未提供更多说明",
      "detailMomentsMissing": "力矩数值尚未提取到这一步；仅显示已上报的力系数或合力。",
      "focusCatForce": "力",
      "focusCatMoment": "力矩",
      "focusCatCoefficient": "系数",
      "focusCatResidual": "残差",
      "focusUnitDimensionless": "无量纲",
      "copyActionTitle": "复制与文本操作",
      "copyActionBody": "只复制当前按钮对应的文字到剪贴板，不会发送消息、启动计算或修改任务。",
      "offlineHint": "只读服务未启动。可在仓库执行 python -m cfdautopipe.workbench_api；宿主启动后插件会自动尝试拉起。",
      "envTitle": "ANSYS 环境",
      "version": "版本",
      "envNone": "未检测到 ANSYS 安装",
      "kbTitle": "证据知识库",
      "sources": "已核验来源",
      "evidence": "已核验证据",
      "topics": "主题",
      "policyTitle": "计算授权（必须遵守）",
      "policy": "本面板数据只读，不直接启动 Fluent；唯一例外是在未确认关注指标区由你亲自确认并保存本机关注指标（不启动计算、不改方案）。助手必须先给出配置/工况/依据/风险/耗时估算，经用户同意后才能调用 run_case 或 CLI run。耗时未实测时标“未标定”，不编造。",
      "askTitle": "智能检索已核验证据",
      "askPlaceholder": "例如：far field 50 cal / 远场 / 攻角 / 网格无关性",
      "ask": "检索",
      "askEmpty": "输入关键词检索 knowledge/ 已核验证据。",
      "askNone": "没有命中已核验证据；未核验 leads 不会在这里返回。",
      "score": "相关度",
      "caveat": "注意",
      "aliases": "已自动补充英文检索词",
      "pfTitle": "YAML 预检（只读，不求解）",
      "pfChoose": "示例配置",
      "pfPick": "自定义路径…",
      "pfPathLabel": "仓库内 YAML 路径",
      "pfPathPlaceholder": "examples/workbench_preflight_demo.yaml",
      "pfRun": "运行预检",
      "pfOk": "预检通过",
      "pfFail": "预检未通过",
      "errors": "错误",
      "warnings": "警告",
      "pfNone": "没有示例配置",
      "pfReady": "预检通过",
      "pfBlockedNote": "仅演示配置结构；实际求解前仍需确认真实 zone/边界名。",
      "storageTitle": "本地存储水位",
      "storageFree": "可用",
      "examplesError": "示例列表读取失败",
      "artsTitle": "已有 CFD 运行与产物",
      "artsTotals": "项目运行",
      "artsOutput": "输出目录",
      "artsGroups": "已有资料",
      "artsNone": "尚无可用产物目录。",
      "artsError": "产物目录读取失败",
      "artsDone": "完成",
      "artsFailed": "失败",
      "artsValidated": "文件校验通过（非求解收敛）",
      "artsInvalid": "校验未通过",
      "artsFiles": "文件",
      "artsNote": "只读列出生成的运行/产物目录与关键摘要；env_snapshot、设置文件、私有日志与含敏感词的文件不会展示。",
      "artsRecorded": "已记录",
      "artsPathHidden": "本地路径已隐藏",
      "tabTasks": "运行进度",
      "tabArchive": "验证归档",
      "tabKnowledge": "知识与预检",
      "tabAssets": "产物与环境",
      "tabsLabel": "工作台一级标签",
      "tasksEyebrow": "运行进度",
      "tasksTitle": "运行进度",
      "tasksSubtitle": "这里展示已由对话助手发起、并经你确认的计算：正在跑什么、跑到哪一步、结果能不能用。本页只观察，不启动、暂停、取消或重试任何计算。",
      "tasksNextTitle": "我有模型或网格，下一步做什么？",
      "tasksNextIntro": "用三句话说清目标，助手会先给方案",
      "tasksNextStep1": "告诉对话助手你手头有什么：几何/CAD，或“已有网格文件 + 边界区域命名 + 一句话想知道的重点”。",
      "tasksNextStep2": "先看方案再决定：助手会给出工况、依据、风险与耗时；经你明确同意后才启动计算。",
      "tasksNextStep3": "回到这里看运行：任务出现后点“查看进度”，结果与产物在任务详情、“验证归档”和“产物与环境”。",
      "tasksExampleLabel": "可以这样对助手说",
      "tasksExampleText": "“我有一份已有网格和边界命名，想先算 Ma 0.6、α 0° 的升阻和力矩趋势；请先给方案与耗时，不要直接运行。”",
      "tasksCopyExample": "复制示例说法",
      "tasksRouteLegendTitle": "两种开始方式",
      "tasksRouteLegendSub": "同一个“运行进度”页，按你给的材料分流",
      "tasksRouteBTitle": "已有网格 · 直接配置计算",
      "tasksRouteBDesc": "工况方案 → Fluent 计算 → 结果 / 派生 → 可选报告",
      "tasksRouteBFor": "适合：有网格文件和边界命名，想批量算不同工况。",
      "tasksRouteATitle": "从几何到网格 · 分阶段准备",
      "tasksRouteADesc": "几何解析 → 配方确认 → 建外域/网格 → 质量检查 → 交给已有网格路径计算。",
      "tasksRouteAFuture": "规划中 · 尚未开放。当前不会为它伪造任务或进度。",
      "tasksRouteBadgeB": "已有网格 · 直接计算",
      "tasksRouteBadgeA": "从几何到网格（规划中）",
      "tasksEmptyEnabledTitle": "还没有可显示的计算任务",
      "tasksEmptyEnabledDesc": "想计算已有网格，去对话里告诉助手你的网格和工况；助手会先给方案，经你同意后才开始。",
      "tasksEmptyOffTitle": "进度尚未上报",
      "tasksEmptyOffDesc": "当前任务只保留最终结果与产物，没有逐步进度。这里不会显示 0% 或假进度。",
      "tasksEmptyOffExtra": "把已有网格、边界命名和目标告诉对话助手，经你同意后才开始计算；旧的最终结果仍可在“验证归档”中查看。",
      "tasksEmptyModeRecon": "当前没有实时任务事件；下方旧任务仅由最终结果重建，没有实时过程、心跳或假曲线。",
      "tasksNoMatch": "没有符合筛选的任务。",
      "tasksClearFilters": "清除筛选",
      "tasksSearchPlaceholder": "搜索研究、工况、网格或 job id",
      "tasksFilterAll": "全部",
      "tasksFilterActive": "进行中",
      "tasksFilterWaiting": "等待确认",
      "tasksFilterEnded": "已结束",
      "tasksSolverFilterLabel": "按求解器筛选",
      "tasksSolverAll": "全部",
      "tasksSolverFluent": "Fluent",
      "tasksSolverStarccm": "STAR-CCM+",
      "tasksRouteAll": "开始方式：全部",
      "tasksRouteB": "已有网格",
      "tasksRouteA": "从几何到网格（规划中）",
      "tasksSortLabel": "排序",
      "tasksSortRecent": "最近结束",
      "tasksSortStarted": "开始时间",
      "tasksSortStatus": "状态",
      "tasksViewAllHistory": "查看全部历史 →",
      "tasksLoadMore": "加载更多历史",
      "tasksLoading": "正在读取任务状态…",
      "tasksLoadErrorTitle": "无法连接运行进度服务",
      "tasksLoadErrorDesc": "当前没有可显示的任务状态。请检查本地只读服务是否在线后重试；不会把网络错误当成“没有任务”。",
      "tasksCachedNotice": "连接中断 · 显示的是上次成功读取的数据，可能已过时。重新连接后会自动更新。",
      "tasksRetry": "重新连接",
      "tasksRefresh": "刷新",
      "tasksReconstructedBanner": "进度尚未实时上报：旧任务仅根据最终结果重建，不含实时过程记录、心跳或曲线。",
      "tasksActiveCount": "{n} 个进行中",
      "tasksSectionActive": "进行中",
      "tasksSectionWaiting": "等待你确认",
      "tasksSectionEnded": "最近结束",
      "batchPanelTitle": "批量运行进度",
      "batchPanelSub": "只读查看已有批次的计划与执行状态；本页不能启动、恢复或批准运行。",
      "batchReadOnlyTag": "只读",
      "batchEmpty": "还没有批量运行记录",
      "batchEmptyDesc": "批量计划或运行状态出现后会在这里只读显示；这里不会启动或批准任何运行。",
      "batchLoading": "正在读取批量状态…",
      "batchError": "批量状态暂时不可读；不影响任务列表。",
      "batchRetry": "重试读取",
      "batchStatusPlanned": "待批准（未执行）",
      "batchStatusRunning": "运行中",
      "batchStatusCompleted": "已完成",
      "batchStatusCompletedWithFailures": "完成 · 有失败",
      "batchStatusFailed": "失败",
      "batchStatusCancelled": "已取消",
      "batchStatusBudgetExhausted": "预算用尽",
      "batchStatusAbortedEnvError": "环境错误中止",
      "batchStatusIncomplete": "未完成",
      "batchStatusUnavailable": "状态文件不可读",
      "batchStatusUnknown": "状态未知",
      "batchProgressLabel": "批次进度",
      "batchDone": "完成",
      "batchFailed": "失败",
      "batchSkipped": "跳过",
      "batchPendingApproval": "待批准",
      "batchCurrent": "当前项",
      "batchUpdated": "最后更新",
      "batchDegraded": "状态文件不可读或已损坏：仅显示计划记录，执行进度暂不可用。",
      "jobGoal": "目标",
      "jobCase": "工况",
      "jobUpdated": "更新于",
      "jobFinished": "结束于",
      "jobStarted": "开始",
      "jobDuration": "耗时",
      "jobStage": "当前阶段",
      "jobIterations": "迭代",
      "jobViewProgress": "查看进度 →",
      "jobViewResults": "查看结果 →",
      "jobViewFailure": "查看原因与下一步 →",
      "jobFinalOnly": "仅最终结果重建 · 无实时过程",
      "jobFinalOnlyShort": "最终结果重建",
      "jobCleanupOk": "清理完成",
      "jobCleanupNeedConfirm": "清理需确认",
      "jobCleanupPending": "清理待完成",
      "jobHeartbeatFresh": "仍在运行",
      "jobHeartbeatStale": "状态未知（心跳超时）",
      "jobHeartbeatMissing": "心跳未上报",
      "jobHeartbeatAt": "{age} 前心跳",
      "jobProgressUnreported": "进度未上报",
      "stPendingApproval": "等待你确认方案",
      "stPendingDesc": "尚未启动，不占用计算资源；请在对话中确认或修改，本页没有批准或运行按钮。",
      "stQueued": "排队等待资源",
      "stQueuedDesc": "排队等待资源 · 尚未启动。前面有任务在使用求解器；轮到你时这里会自动更新。",
      "stRunning": "正在计算",
      "stRunningDesc": "仍在运行",
      "stCompleted": "计算完成 · 已收敛（仍需人工复核）",
      "stCompletedDesc": "只有严格收敛且无警告的完成态使用绿色；结论仍需人工复核适用范围。",
      "stCompletedWithWarnings": "流程完成 · 有警告（结果请先看限制）",
      "stCompletedWithWarningsDesc": "流程已结束，但存在警告或未严格收敛；可用于理解趋势，不要直接用于定量结论或设计定型。",
      "stFailed": "计算失败",
      "stFailedDesc": "在失败阶段中断；保留已生成证据，不显示为成功。",
      "stCancelled": "已取消 / 中断",
      "stCancelledDesc": "保留已生成的部分内容，不计为成功。",
      "stUnknown": "状态未知（心跳超时）",
      "stUnknownDesc": "状态未知 · 最近心跳超时。最后有效状态仍保留；可能是网络或日志延迟，不代表失败。本页不会自动重试。",
      "stDiagnostic": "流程跑通 · 仅用于初步排查（尚不能作定量结论）",
      "stDiagnosticDesc": "流程已完成，但只适合检查流程或观察趋势；尚未收敛，也没有达到验证条件，不能当作定量结论。",
      "stConverged": "计算完成 · 已收敛（仍需人工复核）",
      "stUnconverged": "流程完成 · 未收敛（仅供趋势参考）",
      "stWarningOutcome": "完成 · 有警告，请看限制",
      "stNotAssessed": "结论待评估",
      "stNoOutcome": "无可用结果",
      "stNotRun": "未运行",
      "stSkipped": "已跳过",
      "stDone": "完成",
      "stWarning": "有警告",
      "stPending": "等待中",
      "stRunningStage": "进行中",
      "stage_plan": "准备方案",
      "stage_approval": "等待你确认",
      "stage_launch": "排队 / 启动计算引擎",
      "stage_mesh_preflight": "读网格、核对边界",
      "stage_setup": "设置模型与边界",
      "stage_initialize": "初始化",
      "stage_iterate": "迭代计算",
      "stage_extract": "提取力 / 力矩",
      "stage_save": "保存结果",
      "stage_cleanup": "清理并完成",
      "stageDesc_plan": "整理网格、边界命名、目标工况与预算",
      "stageDesc_approval": "在对话中确认方案；未确认不会启动",
      "stageDesc_launch": "获取资源并打开受控求解会话",
      "stageDesc_mesh_preflight": "读入网格/边界，确认区域和名称",
      "stageDesc_setup": "材料、边界、参考量与求解设置",
      "stageDesc_initialize": "建立初场，准备开始迭代",
      "stageDesc_iterate": "按已授权预算迭代；完成的步数比例不代表收敛度",
      "stageDesc_extract": "迭代完成后读取气动力和力矩",
      "stageDesc_save": "写出新的 case/data 与结果快照（不覆盖已有文件）",
      "stageDesc_cleanup": "检查残留进程/文件并生成最终结果",
      "stageDesc_unknown": "最终结果未记录该阶段细节",
      "detailBack": "← 返回任务列表",
      "detailBreadcrumb": "运行进度",
      "detailGoalPrefix": "你的目标：",
      "detailPageUpdated": "页面更新于",
      "detailLoadError": "任务详情读取失败",
      "detailNotFound": "找不到这个任务（可能已归档或 job id 无效）。",
      "detailLoading": "正在读取任务详情…",
      "detailRefresh": "刷新",
      "detailRetry": "重试",
      "detailKpiCase": "研究工况进度",
      "detailKpiStage": "当前阶段",
      "detailKpiElapsed": "已用时间",
      "detailKpiHeartbeat": "运行心跳",
      "detailCasesUnit": "个工况",
      "detailCasesDone": "已完成",
      "detailCasesRunning": "运行中",
      "detailCasesPending": "待运行",
      "detailCasesFailed": "失败",
      "detailCasesCancelled": "已取消",
      "detailCurrentCase": "当前工况",
      "detailStudyProgress": "研究进度：{total} 个工况",
      "detailStageProgressIters": "{cur} / {target} 次迭代（已授权预算）",
      "detailStageProgressBudget": "预算上限不是收敛目标",
      "detailStageElapsed": "本阶段已用",
      "detailRemainingUnknown": "剩余时间：未标定（不编造 ETA）",
      "detailHeartbeatFresh": "仍在运行 · 心跳 {age}前",
      "detailHeartbeatStale": "状态未知 · 最近心跳 {age}前",
      "detailHeartbeatStaleNote": "超过 {stale} 秒无心跳；可能是网络或日志延迟，不代表计算失败。本页不会自动重试。",
      "detailHeartbeatMissing": "心跳未上报",
      "detailHeartbeatMissingNote": "该阶段没有心跳/实时事件；不编造 0 秒或 ETA。",
      "detailHeartbeatInterval": "心跳阈值 {n} 秒",
      "detailHeartbeatNoAt": "最后有效更新",
      "detailFinalOnlyBanner": "这是较早/仅最终结果重建的任务",
      "detailFinalOnlyNote": "仅根据最终结果与快照重建：没有实时过程记录、心跳、假进度或中间曲线。",
      "detailDiagnosticBanner": "流程跑通 · 仅用于初步排查（尚不能作定量结论）",
      "detailDiagnosticNote": "只适合检查流程或观察趋势：未收敛、未做网格无关性验证，也不能当作定量结论；请保留限制说明。",
      "detailFailureTitle": "计算失败",
      "detailFailureAt": "在『{stage}』阶段中断",
      "detailWhatHappened": "发生了什么",
      "detailWhatDidNotHappen": "尚未发生 / 未完成",
      "detailErrorCode": "错误码 / 原始阶段",
      "detailNextSteps": "建议的下一步",
      "detailCopyError": "复制错误摘要",
      "detailCopySummary": "复制结果摘要",
      "detailNoRetryButtons": "本页是只读观察：没有重试、批准、取消或运行按钮。重试需修复后由你重新授权，以新 job 运行。",
      "detailPollDisconnected": "连接中断 · 显示的是 {at} 的数据，可能已过时；恢复后会自动更新。",
      "detailLastSuccess": "最后成功更新",
      "detailUpdating": "正在刷新…",
      "detailCopy": "复制",
      "detailCopied": "已复制",
      "detailTimelineTitle": "阶段时间线",
      "detailTimelineCurrent": "当前阶段",
      "detailNoStages": "尚无可显示的阶段记录（等进度上报或查看最终结果）。",
      "detailNotRunStage": "未运行",
      "detailStageFailed": "失败",
      "detailStageWarning": "有警告",
      "detailStageRunning": "进行中",
      "detailStageDone": "完成",
      "detailStagePending": "等待中",
      "detailStageSkipped": "已跳过",
      "detailStageUnknown": "未记录 / 状态未知",
      "detailStageRecordedInfo": "最终结果只记录阶段结果与耗时，无实时过程。",
      "detailMetricsTitle": "曲线与采样（仅由真实记录绘制）",
      "detailResidualsTitle": "残差曲线",
      "detailResidualsUnavailable": "尚无可绘制数据",
      "detailResidualsWaiting": "等待更多采样点（已有 {n} 点）",
      "detailResidualsFinalOnly": "仅最终结果重建：不绘制实时残差曲线；最终残差见下方摘要。",
      "detailResidualsNote": "y 轴为 log10；采样可能滞后；低于门限不等于已收敛。",
      "detailResidualsLatest": "最新残差",
      "detailResidualsSource": "来源",
      "detailResidualsSamples": "采样点",
      "detailForcesTitle": "力 / 力矩采样",
      "detailForcesUnavailable": "没有力/力矩数值（未提取或未到提取阶段）",
      "detailForcesNotExtracted": "未提取：不显示 0，不画假曲线。",
      "detailForcesFinalOnly": "最终结果记录（仅保存态，无历史曲线）",
      "detailForcesCL": "CL",
      "detailForcesCD": "CD",
      "detailForcesNet": "合力/力矩向量",
      "detailForcesComplete": "提取完整",
      "detailForcesIncomplete": "提取不完整",
      "detailForcesNoMoments": "无力矩记录",
      "detailForceHistoryTitle": "CD / CL 瞬态曲线（仅真实采样）",
      "detailForceHistoryUnavailable": "尚无可绘制的力/系数历史采样",
      "detailForceHistoryWaiting": "等待每步力/系数采样；不画占位曲线。",
      "detailForceHistoryWaitingMore": "等待更多力/系数采样点（已有 {n} 点）",
      "detailForceHistoryNote": "仅画 job_progress 已上报的真实力/系数采样（CD、CL 为瞬时值，不代表已收敛；采样过密时保留最近点）。",
      "detailForceHistoryXTime": "物理时间 t (s)",
      "detailForceHistoryXIter": "迭代步",
      "detailForceHistoryLatest": "最新",
      "detailForceHistoryFallbackNote": "未提供系数 CD/CL 时退而显示 Fx/Fy（N）。",
      "detailFieldsTitle": "实时流场探针（关注量，仅真实采样）",
      "detailFieldsUnavailable": "未配置流场探针，或还没有探针采样数据",
      "detailFieldsWaiting": "等待按步采样的探针数据；不画占位曲线、不用 0 代替缺失值。",
      "detailFieldsWaitingMore": "等待更多探针采样点（已有 {n} 点；单点不画曲线）",
      "detailFieldsNote": "仅画 job_progress 上报的真实点探针采样（pressure / velocity / vorticity 等标量）；最新值为该探针最近一次真实读数，不代表已收敛；采样过密时保留最近点。",
      "detailFieldsXTime": "物理时间 t (s)",
      "detailFieldsXIter": "迭代步",
      "detailFieldsLatest": "最新",
      "detailFieldsSource": "来源",
      "detailFieldsSamples": "采样点",
      "detailFieldsErrors": "采样失败 {n} 次：失败或缺失值只记录错误，不用 0 补齐。",
      "detailFieldsProbe": "探针",
      "detailFieldsVariable": "变量",
      "detailFieldsAll": "全部",
      "detailFieldsProbePos": "位置 (x, y, z)",
      "detailFieldsSamplingSource": "采样方式",
      "detailPlanTitle": "计划摘要",
      "detailPlanGoal": "研究目标",
      "detailPlanRoute": "路线",
      "detailPlanMesh": "网格",
      "detailPlanMeshSha": "网格 SHA256",
      "detailPlanCases": "工况",
      "detailPlanBudget": "预算",
      "detailPlanApproval": "方案确认",
      "detailPlanApprovalUnknown": "最终结果未记录确认时间",
      "detailPlanApprovedAt": "已同意于 {at}",
      "detailPlanLimitations": "主要限制",
      "detailPlanViewDetails": "查看详情",
      "detailPlanCollapse": "收起",
      "detailOutcomeTitle": "结果可用性（与运行状态分开）",
      "detailOutcomeCurrent": "当前：未评估",
      "detailOutcomeCurrentDesc": "尚未到结果阶段，没有声明收敛，也没有力/力矩结论；不显示绿色成功徽标。",
      "detailOutcomeCanUse": "可用于",
      "detailOutcomeCannotUse": "不可用于",
      "detailOutcomeNotValidation": "未严格收敛、仅用于初步排查或带警告的结果，不能当作验证通过的结论；不要直接用于定量结论或设计定型。",
      "detailOutcomeDiagnosticCannot": "不能当作验证通过的结论、收敛证明或网格无关性证明，也不能直接作为设计依据。",
      "detailArtifactsTitle": "已生成的产物",
      "detailArtifactsReady": "已就绪",
      "detailArtifactsPending": "待生成",
      "detailArtifactsFailed": "失败 / 缺失",
      "detailArtifactsNone": "暂无可列出的产物（尚未写出或未登记）。",
      "detailArtifactsNote": "只列出白名单产物元数据；不提供任意文件读取/下载。pending 不编造大小或哈希。",
      "detailBytes": "大小",
      "detailSha": "SHA256",
      "detailCleanupTitle": "清理状态",
      "detailCleanupDone": "清理完成",
      "detailCleanupNeed": "需确认清理残留",
      "detailCleanupPending": "尚未清理/等待中",
      "detailCleanupResidue": "检测到 {n} 个残留条目",
      "detailCleanupOk": "cleanup_ok=true",
      "detailCleanupNotOk": "cleanup_ok=false",
      "detailReportTitle": "报告（可选、独立）",
      "detailReportNotRequested": "未请求",
      "detailReportQueued": "排队中",
      "detailReportRunning": "生成中",
      "detailReportCompleted": "已生成",
      "detailReportFailed": "报告生成失败 · 不影响计算结果和原始数据",
      "detailReportIndependent": "报告失败不会改变求解任务状态。",
      "detailPostprocessTitle": "后处理 / 派生（独立）",
      "detailPostprocessNotRun": "未运行",
      "detailPostprocessOther": "状态：{s}",
      "detailHelpTitle": "等待时，你可以做什么？",
      "detailHelp1": "这个页面可以保持打开；关掉再回来，会从持久化/最终结果恢复。",
      "detailHelp2": "心跳超时只表示“状态未知”，不是失败或 100%。",
      "detailHelp3": "需要暂停/取消/重试时在对话中向助手明确提出；本页不提供操作按钮。",
      "detailHelp4": "需要查看历史证据时切到“验证归档”或“产物与环境”。",
      "detailReconstructedStageNote": "最终结果重建：此阶段只有最终操作记录与耗时，无实时开始/结束时间。",
      "detailApprovalNotRecorded": "尚未记录",
      "detailUnknownValue": "未记录 / NOT_RUN",
      "detailNoData": "无数据",
      "nextAction_copy_error": "复制错误摘要与阶段信息给对话助手；不要只凭截图改参数。",
      "nextAction_ask_assistant": "把当前阶段、错误码和日志尾部交给助手，先确认原因再决定修改。",
      "nextAction_reauthorize_new_job": "修复后重新向助手确认方案与预算，以新的 job 重新授权运行；旧失败证据保留。",
      "nextAction_check_evidence": "保留本次失败快照、结果 JSON 与日志尾部作为证据；不要手工改写历史记录。",
      "errSummary_mesh_preflight_unsupported": "读网格、核对边界时中断；还没进入模型设置和迭代，没有可报的气动结果。",
      "errSummary_mesh_preflight": "读网格、核对边界时中断；尚未进入模型设置、初始化和迭代。",
      "errSummary_resources_busy": "还没轮到启动：另一个计算占用或资源不足，本次未消耗求解；稍后重新授权再排。",
      "errSummary_launch_failed": "计算引擎没有启动成功（可能是许可/启动失败）；未读网格、未迭代、无结果。",
      "errSummary_mesh_load": "网格没有读入或文件指纹与方案不一致；没有开始计算。",
      "errSummary_initialize_failed": "初始化没有完成；尚未开始迭代。",
      "errSummary_iterate_interrupted": "迭代中断；保留已完成次数与残差，但不能当成功结果。",
      "errSummary_wall_clock_timeout": "达到批准的时间上限，系统已停止并清理；保留部分证据，不自动续算。",
      "errSummary_cleanup_failed": "计算后清理未通过（仍有残留进程/文件）；不能标成功，需要先确认清理。",
      "errSummary_save_failed": "结果保存失败；计算可能已跑，但交付不完整，不能当可用结果。",
      "errSummary_generic": "计算在未完成时中断；请查看阶段、错误码与日志尾部。",
      "archiveNextStep": "当前下一步",
      "archiveCanUseText": "初步排查与趋势参考（须保留“未收敛、仅初步排查”的全部限制）",
      "archiveCannotUseText": "验证通过的结论、直接用于定量结论或设计定型、质量守恒通过、网格无关/GCI 或动态稳定性证明。",
      "archiveNextStepText": "本页只读：不追加迭代、不启动求解；若需新计算请回对话向助手确认方案与授权。",
      "archiveMassTitle": "质量流量不满足守恒验收（仅 API 提取成功）",
      "unavailableTitle": "暂时读取不到",
      "envUnavailable": "暂时读取不到环境信息",
      "kbUnavailable": "暂时读取不到知识库摘要",
      "artifactsUnavailable": "暂时读取不到产物目录",
      "partialHealth": "部分服务不可用",
      "checkingHealth": "正在连接只读服务…",
      "serviceOnline": "只读服务在线",
      "lastRefresh": "最后成功更新",
      "kbHits": "命中 {n} 条已核验证据",
      "kbScrollNote": "结果区限高滚动，保留上方结论与下一步",
      "kbCopyCitation": "复制引用",
      "kbCopied": "已复制",
      "artsLoadMore": "加载更多产物（{shown}/{total}）",
      "artsFilterPlaceholder": "筛选产物名称/路径/指标",
      "artsNoMatch": "没有符合筛选的产物。",
      "artsShowing": "显示 {shown} / {total}",
      "artsAllLoaded": "已显示全部匹配项",
      "fieldNotRecorded": "未记录",
      "copySha": "复制 SHA",
      "copyPath": "复制路径",
      "copyCitation": "复制引用",
      "copied": "已复制",
      "copyFailed": "复制失败",
      "appearanceLabel": "外观",
      "appearanceAuto": "跟随系统",
      "appearanceLight": "浅色",
      "appearanceDark": "深色",
      "skipToContent": "跳到主要内容",
      "copyId": "复制 ID",
      "copyJobId": "复制任务 ID",
      "archiveSubtitle": "这里保留只读的验证归档入口与限制说明：先看任务详情与产物证据，再按需核对限制。本页只读，不追加迭代或启动求解。",
      "knowledgeSubtitle": "先查已经核验过的证据，再决定下一步。检索只读、不修改知识库；YAML 预检只检查配置结构，不启动求解。",
      "assetsSubtitle": "查看生成的产物目录、ANSYS 环境与知识库概览。仅展示公开白名单内的只读元数据，不提供文件下载或计算操作。",
      "footerTitle": "可复现验证工作台",
      "footerReadOnly": "本页只展示运行进度、证据与结果，不能启动、暂停、重试、删除任务或修改方案；唯一例外是你在“选择关注指标”面板亲自确认并保存本机关注指标（不启动计算）。这些操作与方案批准都在对话里由你确认后完成。",
      "footerAboutTitle": "数据与边界",
      "footerAboutText": "页面上的状态、证据与数值都来自真实记录：没有实时上报的任务只按最终结果重建，不显示假心跳或补点曲线；绿色只留给严格收敛、无警告且证据齐全的结果。",
      "tasksGuideTitle": "如何开始与两种路径（点击展开）",
      "tasksOverviewPrefix": "运行概览",
      "jobNotConverged": "未收敛",
      "jobDiagOnly": "仅用于初步排查",
      "jobResultUnavailable": "结果暂不可用",
      "jobNoResult": "未生成结果",
      "jobNotPassedCleanup": "未通过 · 收尾清理",
      "jobNotPassedInterrupted": "未通过 · 计算中断",
      "jobDiagVerdict": "流程跑通了，但还没有收敛；只适合检查流程或观察趋势，不能当作定量结论。",
      "jobStrictVerdict": "严格收敛且无警告；仍请人工复核证据等级与适用范围。",
      "jobFailedCleanupVerdict": "任务按失败记录，结果暂不可用；已生成的文件仅作证据保留。",
      "jobRouteShortB": "已有网格 · 直接计算",
      "jobRouteShortA": "从几何到网格（规划中）",
      "gradePanelKicker": "结果可用性",
      "livePanelKicker": "实时状态",
      "gradePanelClaim": "收敛声明",
      "gradePanelLevel": "验证与复核",
      "gradePanelScope": "适用用途",
      "gradePanelFoot": "运行状态与结果可用性分开呈现：跑完不等于验证通过。",
      "livePanelFoot": "运行中只给瞬时值，供趋势参考；不能提前判定成功或失败，也不补点或预测完成时间。",
      "liveResultsTitle": "实时结果 · 每完成一步更新",
      "liveBadgeUnconverged": "尚未收敛",
      "liveBadgeInstant": "瞬时值 · 仅供趋势参考",
      "liveBadgeLive": "实时上报",
      "liveFrozenNote": "冻结值 · 来自最终日志与结果文件",
      "liveFrozenTitle": "冻结的残差过程",
      "liveResidualTitle": "残差随迭代",
      "livePendingStep": "待计算 · 没有数据",
      "liveNoStepData": "本任务已上报阶段或心跳，但尚未上报每步残差结果；不用 0 或占位曲线代替。",
      "liveFrameIntro": "最新一帧来自已上报记录（已完成 {done} / {total} 步）。曲线只画已经上报的步数；没完成的步骤保持空白，不填 0、不画假数据、不外推。",
      "liveFrameIntroNoTotal": "最新一帧来自已上报记录（已完成 {done} 步，迭代预算未上报）。曲线只画已经上报的步数，不补点也不外推。",
      "liveNotice": "尚未收敛 · 当前是瞬时值，仅供趋势参考。还没有作收敛判定；这些数字会随迭代继续变化，不能当作最终结果或定量结论。",
      "liveNoticeSteps": "尚未收敛 · 当前是瞬时值，仅供趋势参考。只完成 {done} / {total} 步，还没有作收敛判定；这些数字会继续变化，不能当作最终结果或定量结论。",
      "liveTrendTitle": "受力、力矩与系数 · 最新瞬时值",
      "liveTrendEmpty": "本任务尚未上报每步受力/力矩结果；不用 0 或占位曲线代替。",
      "liveTrendNote": "小图只画已上报的步数；某项未上报时显示“未上报”。变化率只是相对上一步瞬时值的比较，不代表更好或已收敛。",
      "liveUnreported": "未上报",
      "liveVsPrev": "较上步",
      "trendForce": "净总力 X",
      "trendMoment": "滚转力矩 Mx",
      "trendCoef": "轴向力系数 Cx",
      "liveCanConfirm": "现在能确认",
      "liveCannotJudge": "现在还不能判断",
      "liveCanConfirmText": "已上报的阶段、心跳与每步采样只反映当前进行到的位置；不补点、不外推。",
      "liveCannotJudgeText": "是否收敛、最终力/力矩以及结果可用性；要等流程结束并冻结结果。",
      "nextChatTitle": "下一步在对话里",
      "nextChatDesc": "想继续、重跑或调整方案，请把下面的摘要发给对话助手；本页没有任何运行或审批按钮。",
      "nextChatCopy": "复制这段话",
      "nextChatHint": "只复制文字，不会发起计算",
      "hbTitle": "运行心跳",
      "hbFreshHint": "心跳在阈值内：页面会自动刷新进度。",
      "hbStaleHint": "超过阈值没有新心跳：只表示状态未知，不代表失败；本页不会自动重试。",
      "hbMissingHint": "尚未收到心跳：不编造 0 秒或预计剩余时间。",
      "resContinuity": "连续性",
      "resEnergy": "能量",
      "resXvel": "X 向速度",
      "resYvel": "Y 向速度",
      "resZvel": "Z 向速度",
      "resNut": "湍流黏性",
      "resTke": "湍动能 Tke",
      "resK": "k（湍流动能）",
      "resEpsilon": "epsilon（湍流耗散率）",
      "resSdr": "比耗散率 Sdr",
      "kbTrustExternal": "外部一手文献",
      "kbTrustVendor": "厂商一手文档",
      "kbTrustInternal": "项目规则/说明",
      "kbTrustSecondary": "二手资料",
      "kbConfidence": "置信度",
      "kbScope": "适用范围",
      "kbCaveatTitle": "限制 · 别这样用",
      "kbExcerpt": "查看出处与定位",
      "kbCopyId": "复制 ID",
      "kbClear": "清空检索词",
      "kbScopeNote": "检索范围：knowledge/ 已核验证据（外部一手文献、厂商文档、项目规则）；未核验线索不会返回。",
      "kbSortNote": "按相关度排序",
      "kbNoCitation": "无引用信息",
      "kbClaimFallback": "（该条目未提供结论摘要，请展开出处核对原文。）",
      "pfIntro": "选择示例配置或输入仓库内 YAML 路径；只检查配置结构，不启动求解、不写文件。",
      "searchClear": "清空搜索",
      "filterLabel": "筛选与排序",
      "archiveCheckNote": "通过检查项用青色对勾（不是绿色，也不代表结果验证通过）。",
      "detailLiveStatus": "实时状态",
      "detailRunStateOk": "严格收敛",
      "focusSummaryTitle": "当前关注",
      "focusSummaryEmpty": "尚未配置用户关注指标：下方任务卡中标注的仅是系统默认占位，不代表项目目标或用户选择；可在未确认任务处点击“选择关注指标”亲自确认，或让助手协助。",
      "focusSummaryNote": "按任务展示各自关注的关键参数；运行中的任务优先。数值只来自真实上报记录，不代表已收敛或验证通过。",
      "focusSummaryMore": "另有 {n} 个任务未在此摘要展开，可直接看下方卡片。",
      "focusTitleConfigured": "关注指标（按设定顺序）",
      "focusTitleDefault": "系统占位指标（尚未由用户确认）",
      "focusDefaultNote": "尚未配置用户关注指标：以下仅是系统默认占位（连续性残差、净总力 X、横滚力矩 Mx），不代表项目目标或用户选择；可在下方点击“选择关注指标”亲自确认，或让助手协助，不会自动提交默认项。",
      "focusSummaryDefaultNote": "含尚未由用户确认的系统占位指标：这些不是项目目标或用户选择，可在任务卡处亲自确认关注指标，或让助手协助；数值仍只来自真实上报记录。",
      "focusNotePrefix": "备注：",
      "focusUnreported": "未上报",
      "focusAwaitFinal": "等待最终结果",
      "focusNotApplicable": "不适用（缺失）",
      "focusReadOnlyHint": "本页除“选择关注指标”由你亲自确认保存外只读；不会启动计算或改写其他数据。",
      "focusChoose": "选择关注指标",
      "focusChooseHint": "仅在你点击“确认”后保存到此任务；不会启动计算或设置项目默认目标。",
      "focusPanelTitle": "选择此任务的关注指标",
      "focusPanelDesc": "最多选 4 项，按勾选顺序显示。尚未勾选任何指标，系统占位默认值不会自动提交。",
      "focusOptionsLabel": "可用关注指标",
      "focusOptionsLoading": "正在读取可用指标…",
      "focusOptionsError": "可用指标读取失败",
      "focusMaxHint": "最多选择 {n} 项；不选不会提交。",
      "focusSelected": "已选择 {n} / {max} 项",
      "focusPickAtLeastOne": "请至少勾选 1 个指标后再确认。",
      "focusNoteLabel": "备注（可选，最多 500 字符）",
      "focusNotePlaceholder": "例如：本次只关注再附着长度与升阻比。",
      "focusCancel": "取消",
      "focusConfirm": "确认关注指标",
      "focusConfirmSaving": "正在保存…",
      "focusSaveFailed": "保存失败，关注指标未更改。",
      "focusSaved": "已保存关注指标；正在刷新当前任务。",
      "focusPanelFoot": "确认只原子更新本机关注指标记录；不会启动/停止计算，也不会修改其他任务或方案。",
      "fieldSlicesTitle": "默认速度 / 压力场",
      "fieldSlicesNotSampledShort": "未采样",
      "fieldSlicesDisabledShort": "已关闭",
      "fieldSlicesUnavailableShort": "不可用",
      "fieldSlicesPartialShort": "部分可用",
      "fieldSlicesPlanesUnit": "个面",
      "fieldSlicesVarsUnit": "个变量",
      "fieldSlicesVarsSep": "：",
      "fieldSlicesVarVelocity": "速度幅值",
      "fieldSlicesVarPressure": "压力",
      "fieldSlicesPlane": "切片面",
      "fieldSlicesPlaneXY": "XY 面",
      "fieldSlicesPlaneYZ": "YZ 面",
      "fieldSlicesPlaneZX": "ZX 面",
      "fieldSlicesNormal": "法向",
      "fieldSlicesShow": "展开查看",
      "fieldSlicesHide": "收起",
      "fieldSlicesNotSampled": "该运行未采样默认速度/压力场（旧任务或该运行未采样）；不显示占位图。",
      "fieldSlicesStarNotWired": "该 STAR-CCM+ 运行没有默认终态场切片记录（旧任务需显式回填；新运行在终态后只读导出，不是求解期实时）；不显示占位图。",
      "fieldSlicesDisabled": "默认场切片已在配置中关闭（results.field_slices.enabled=false）。",
      "fieldSlicesUnavailable": "默认场切片采样不可用",
      "fieldSlicesMin": "最小",
      "fieldSlicesMax": "最大",
      "fieldSlicesMean": "均值",
      "fieldSlicesVarUnavailable": "该变量在此切片不可用",
      "fieldSlicesPngFailed": "切片图加载失败；请确认本地工作台 API 在线后重试。",
      "fieldSlicesPngRejected": "该变量图片未通过受控后端 URL 校验，已拒绝加载。",
      "fieldSlicesNoPng": "后端未提供该变量的 PNG 图。",
      "fieldSlicesNote": "仅展示本地工作台 API 返回的真实终态采样 PNG（运行结束时采样一次），不补点、不伪造；缺失项标明原因。",
      "tabMaps": "知识地图",
      "mapsSubtitle": "在只读工作台里浏览已保存的知识地图快照：分层网络、节点依据、阅读路线、时间线与复盘教训。离线快照，不是实时系统，也不提供编辑。",
      "kmMapGeneric": "公开知识地图快照",
      "kmNoMaps": "此部署暂未发布公开知识地图快照。公开版只展示公开白名单（public_ 前缀）内的只读快照；没有数据时保持空态，不读取或展示非公开地图。",
      "kmSwitchLabel": "知识地图切换",
      "kmOpenFromKnowledge": "打开知识地图 →",
      "kmOpenHint": "查看已保存的知识地图快照（只读网络、路线、时间线与教训）",
      "kmLoadIndexing": "正在读取知识地图索引…",
      "kmLoading": "正在读取知识地图…",
      "kmLoadIndexError": "知识地图索引读取失败",
      "kmLoadError": "知识地图暂时无法读取",
      "kmRetry": "重新读取",
      "kmOfflineBadge": "离线底座快照",
      "kmNoAutoUpdate": "未接实时自动更新",
      "kmReadOnlyBadge": "只读",
      "kmDataCut": "数据截止",
      "kmVersion": "版本",
      "kmNodes": "节点",
      "kmEdges": "关系",
      "kmEvidenced": "有依据/确定",
      "kmSuggested": "待确认",
      "kmPaths": "阅读路线",
      "kmCountsLine": "节点 {n} · 关系 {e}（有依据/确定 {ev} · 待确认 {su}）· 阅读路线 {p}",
      "kmAuthority": "权威性与边界",
      "kmSourceNote": "数据来自受控离线 JSON 快照的只读投影；页面不写入、不修改源 JSON，也不会打开本地文件或外部链接。",
      "kmNavNetwork": "知识网络",
      "kmNavTimeline": "时间线",
      "kmNavLessons": "复盘教训",
      "kmNavQuestions": "开放问题",
      "kmNavLabel": "地图内容视图",
      "kmSearchPlaceholder": "搜索节点、编号、摘要、类型或状态…",
      "kmSearchLabel": "搜索知识地图节点",
      "kmFilterKind": "按类型筛选",
      "kmFilterTheme": "按主题筛选",
      "kmFilterStatus": "按状态筛选",
      "kmFilterAllKind": "全部类型",
      "kmFilterAllTheme": "全部主题",
      "kmFilterAllStatus": "全部状态",
      "kmReset": "重置筛选",
      "kmMatch": "显示 {n} / {total} 个节点 · {e} / {edges} 条关系",
      "kmNoMatch": "当前筛选与搜索没有匹配节点。",
      "kmFiltersLabel": "地图筛选与搜索",
      "kmLegendEdges": "关系线型",
      "kmLegendSolid": "实线：有依据 / 确定（有依据关系或结构关系）",
      "kmLegendDashed": "琥珀虚线：待确认建议（suggested_unverified，不是已验证）",
      "kmLegendStatuses": "节点类型 / 状态图例（形状 + 文字 + 颜色）",
      "kmLegendNote": "绿色只保留给“严格收敛 + 无阻断警告 + 验证级”；本知识地图没有节点使用绿色验证状态。",
      "kmBoardTitle": "分层分组网络图 · 按 {groups} 分列",
      "kmBoardScroll": "知识地图画布：可横向滚动；用 Tab 聚焦节点，Enter 查看详情。",
      "kmBoardHint": "画布可局部横向滚动；点击节点看详情，点击连线或“关联关系”看依据。",
      "kmPending": "待确认",
      "kmNodeAria": "节点：{label}；{kind}；{status}；{pending}",
      "kmDetailPrompt": "点击地图中的节点查看摘要、依据与限制；点击连线或“关联关系”查看关系详情。",
      "kmDetailNode": "节点详情",
      "kmDetailEdge": "关系详情",
      "kmClearEdge": "关闭关系详情",
      "kmClearNode": "清除选择",
      "kmKind": "类型",
      "kmTheme": "主题",
      "kmStatus": "状态",
      "kmSummary": "摘要",
      "kmCaveat": "限制 / caveat",
      "kmNotes": "备注",
      "kmEvidenceQuote": "证据原文摘录",
      "kmPeriod": "周期",
      "kmLocator": "定位",
      "kmPdfPages": "PDF 页码",
      "kmProjectLink": "项目链接",
      "kmAnchorIds": "项目锚点",
      "kmBasisIds": "依据节点",
      "kmRelatedDecisions": "关联决策",
      "kmLessonsRefs": "相关教训",
      "kmSourcePaths": "来源路径（仓库内相对文本）",
      "kmNoSourcePaths": "未记录来源路径",
      "kmCopySources": "复制来源路径",
      "kmRelations": "关联关系",
      "kmNoRelations": "该节点没有可列出的关联关系。",
      "kmRelationDirection": "方向：source → target",
      "kmRationale": "关系依据 / 说明",
      "kmRelationSemantics": "关系语义",
      "kmNoRationale": "源数据未记录该关系的文字说明。",
      "kmSuggestedNodeCallout": "待确认映射：不是已验证结论，也不是平台已验证证据，也不代表能力升级或验收。",
      "kmEdgeAria": "关系：{s} → {t}；{rel}；{status}",
      "kmRoutes": "阅读路线",
      "kmRouteAudience": "适合",
      "kmRouteMinutes": "约 {n} 分钟",
      "kmRouteStep": "第 {cur} / {total} 步",
      "kmPrevStep": "上一步",
      "kmNextStep": "下一步",
      "kmRouteListLabel": "阅读路线列表",
      "kmRouteStepLocate": "定位到地图节点",
      "kmTimelineTitle": "时间线（保留失败与拒收历史）",
      "kmTimelineEmpty": "没有时间线记录。",
      "kmTimelineNode": "关联节点",
      "kmTimelineCount": "{n} 条记录",
      "kmLessonsTitle": "复盘教训",
      "kmLessonsEmpty": "没有复盘教训记录。",
      "kmLessonWhat": "发生了什么",
      "kmLessonLesson": "教训",
      "kmLessonGuard": "现在的防线",
      "kmLessonCount": "{n} 条教训",
      "kmQuestionsTitle": "开放问题",
      "kmQuestionsEmpty": "没有开放问题记录。",
      "kmQuestionsCount": "{n} 个问题",
      "kmChangeLog": "版本记录",
      "kmTimelineLoaded": "离线快照，不代表实时状态；历史失败与拒收记录保持可见。",
      "kmMapWarning": "该地图快照有安全回退提示",
      "kmWarningsNote": "部分来源条目未通过安全校验并已安全跳过或标为待确认：{list}",
      "startRole": "CFD 分析助手",
      "startTitle": "先说清问题，再让平台计算并留下可追溯的证据。",
      "startLead": "我不是替你签字的专家；结论由你或工程师确认。",
      "startButton": "开始一次 CFD 分析",
      "startBusy": "正在打开新对话…",
      "startHint": "只打开新对话并带入开头提示；不会自动发送，更不会自动开始计算。",
      "startFallbackTitle": "怎么开始（两步）",
      "startFallbackUnavailable": "这个页面没有可用的新对话入口，请按下面两步开始。",
      "startFallbackFailed": "新对话没有打开，请按下面两步开始。",
      "startFallbackStarted": "已请求打开新对话。若没有跳转，请按下面两步开始。",
      "startStep1": "① 打开侧栏的「新对话」",
      "startStep2": "② 把下面这句和你的问题一起发送",
      "startPrompt": "请用 CFDAutoPipe 帮我分析：",
      "startCopy": "复制这句",
      "archiveEntryKicker": "验证归档 · 只读入口",
      "archiveEntryTitle": "通用验证归档入口",
      "archiveEntryDesc": "本公开版只保留通用只读归档入口，不展示特定历史项目的专用验收卡片。每条任务的结果可用性、限制与证据请在任务详情与产物环境中核对。",
      "archiveEntryScope": "可以用于",
      "archiveEntryScopeText": "核对证据归档、产物清单与任务限制说明；所有数值都必须连同限制一起阅读。",
      "archiveEntryLimits": "不能用于",
      "archiveEntryLimitsText": "把未收敛、带警告或仅初步排查的结果当作验证通过的定量结论或设计依据。",
      "archiveEntryNext": "下一步",
      "archiveEntryNextText": "本页只读，不追加迭代、不启动求解；如需新计算，请回对话向助手确认方案与授权。",
      "langLabel": "界面语言",
      "langZh": "中文",
      "langEn": "English"
    };

    const EN = {
      "title": "CFD Reproducible Verification Workbench",
      "eyebrow": "CFDAutoPipe · From mesh to report",
      "subtitle": "From mesh to report — make every simulation reproducible, traceable and understandable. Follow run progress, verification evidence, knowledge sources and final artifacts, and judge whether results are usable.",
      "online": "Service online",
      "offline": "Service offline",
      "refresh": "Refresh",
      "loading": "Loading…",
      "error": "Request failed",
      "helpButton": "Help / ?",
      "helpDrawerLabel": "Help drawer",
      "helpClose": "Close help",
      "refreshAllTitle": "Refresh everything: global status, task list and current detail",
      "tasksRefresh": "Refresh tasks",
      "tasksRefreshTitle": "Refresh the task list and current detail",
      "onbCompactHint": "See task status, verdict and finish time below first; expand for the full guide.",
      "goalOriginal": "Show original",
      "verificationCustomLifecycle": "Custom run lifecycle (not a validation level)",
      "verificationInternal": "Internal record level (not a validation level)",
      "reasonNotExtracted": "Not extracted yet at this stage",
      "reasonNoSlice": "No field-slice record received yet",
      "reasonUnknown": "No further detail provided yet",
      "detailMomentsMissing": "Moment values have not been extracted yet; only reported force coefficients or net force are shown.",
      "focusCatForce": "Force",
      "focusCatMoment": "Moment",
      "focusCatCoefficient": "Coefficient",
      "focusCatResidual": "Residual",
      "focusUnitDimensionless": "dimensionless",
      "copyActionTitle": "Copy and text actions",
      "copyActionBody": "Copies only the text for this button to the clipboard; it never sends a message, starts compute or edits tasks.",
      "offlineHint": "Read-only service is not reachable. Run python -m cfdautopipe.workbench_api in the repository; the host plugin will try to start it automatically.",
      "envTitle": "ANSYS environment",
      "version": "Version",
      "envNone": "No ANSYS install detected",
      "kbTitle": "Evidence knowledge base",
      "sources": "Verified sources",
      "evidence": "Verified evidence",
      "topics": "Topics",
      "policyTitle": "Compute consent (required)",
      "policy": "Data on this panel is read-only and it never launches Fluent. The only write is the local focus ledger you explicitly confirm in the unconfirmed-focus area (no compute, no plan changes). The assistant must present config, cases, evidence, risks and a runtime estimate before the user approves run_case/CLI run. Uncalibrated estimates are labelled, never invented.",
      "askTitle": "Search verified evidence",
      "askPlaceholder": "e.g. far field 50 cal / angle of attack / grid independence",
      "ask": "Search",
      "askEmpty": "Enter keywords to search verified evidence in knowledge/.",
      "askNone": "No verified evidence matched; unverified leads are not returned here.",
      "score": "Score",
      "caveat": "Caveat",
      "aliases": "English search hints applied",
      "pfTitle": "YAML preflight (read-only, no solve)",
      "pfChoose": "Example config",
      "pfPick": "Custom path…",
      "pfPathLabel": "Repository YAML path",
      "pfPathPlaceholder": "examples/workbench_preflight_demo.yaml",
      "pfRun": "Run preflight",
      "pfOk": "Preflight passed",
      "pfFail": "Preflight blocked",
      "errors": "Errors",
      "warnings": "Warnings",
      "pfNone": "No example configs",
      "pfReady": "preflight OK",
      "pfBlockedNote": "Config-shape demo only; confirm real zone/boundary names before any solve.",
      "storageTitle": "Local disk headroom",
      "storageFree": "free",
      "examplesError": "Could not load examples",
      "artsTitle": "Existing CFD runs & artifacts",
      "artsTotals": "Project runs",
      "artsOutput": "Output dirs",
      "artsGroups": "Artifact groups",
      "artsNone": "No artifact directories yet.",
      "artsError": "Could not read artifact catalog",
      "artsDone": "done",
      "artsFailed": "failed",
      "artsValidated": "file recheck passed (not solve convergence)",
      "artsInvalid": "validation failed",
      "artsFiles": "Files",
      "artsNote": "Read-only catalog of generated run/output directories and key summaries; env_snapshot, settings, private logs and sensitive-named files are never shown.",
      "artsRecorded": "recorded",
      "artsPathHidden": "Local path hidden",
      "tabTasks": "Run progress",
      "tabArchive": "Verification archive",
      "tabKnowledge": "Knowledge & preflight",
      "tabAssets": "Artifacts & environment",
      "tabsLabel": "Workbench tabs",
      "tasksEyebrow": "Run progress",
      "tasksTitle": "Run progress",
      "tasksSubtitle": "Tasks started by the assistant after your confirmation appear here: what is running, how far it has got and whether results are usable. This page only observes; it never starts, pauses, cancels or retries computation.",
      "tasksNextTitle": "I have a model or mesh — what next?",
      "tasksNextIntro": "State your goal in three plain sentences; the assistant prepares a plan first",
      "tasksNextStep1": "Tell the assistant what you have: geometry/CAD, or “existing mesh + boundary zone names + one goal”.",
      "tasksNextStep2": "Review the plan first: the assistant gives cases, evidence, risks and timing; compute starts only after your explicit consent.",
      "tasksNextStep3": "Come back here for the run: once a task appears click “View progress”; results and artifacts are in task detail, Verification archive and Artifacts & environment.",
      "tasksExampleLabel": "You can say",
      "tasksExampleText": "“I have an existing mesh with named boundaries. I want CL/CD and moment trends at Ma 0.6, alpha 0 deg. Give me a plan and timing first; do not run yet.”",
      "tasksCopyExample": "Copy example wording",
      "tasksRouteLegendTitle": "Two ways to start",
      "tasksRouteLegendSub": "Same Run progress page, routed by the material you provide",
      "tasksRouteBTitle": "Existing mesh · direct case setup",
      "tasksRouteBDesc": "Case plan → Fluent compute → results / derivation → optional report",
      "tasksRouteBFor": "For existing mesh files with boundary names and a target set of cases.",
      "tasksRouteATitle": "Geometry to mesh · staged preparation",
      "tasksRouteADesc": "Geometry parse → recipe confirm → enclosure/mesh → quality check → hand off to the existing-mesh path.",
      "tasksRouteAFuture": "Planned · not available yet. No fake tasks or progress are shown for it.",
      "tasksRouteBadgeB": "Existing mesh · direct solve",
      "tasksRouteBadgeA": "Geometry to mesh (planned)",
      "tasksEmptyEnabledTitle": "No compute tasks to show yet",
      "tasksEmptyEnabledDesc": "To compute an existing mesh, tell the assistant in chat which mesh and cases you want; it shows a plan first and starts only after your consent.",
      "tasksEmptyOffTitle": "Progress has not been reported",
      "tasksEmptyOffDesc": "This task keeps only final results and artifacts; there is no step-by-step progress. No 0% or fake progress is shown here.",
      "tasksEmptyOffExtra": "Send the mesh, boundary names and goal to the assistant in chat; compute starts after your consent. Final results remain available in Verification archive.",
      "tasksEmptyModeRecon": "No live task events are available; legacy tasks below are reconstructed from final artifacts only — no live trace, heartbeat or fake curves.",
      "tasksNoMatch": "No tasks match the current filters.",
      "tasksClearFilters": "Clear filters",
      "tasksSearchPlaceholder": "Search study, case, mesh or job id",
      "tasksFilterAll": "All",
      "tasksFilterActive": "Active",
      "tasksFilterWaiting": "Waiting",
      "tasksFilterEnded": "Ended",
      "tasksSolverFilterLabel": "Filter by solver",
      "tasksSolverAll": "All",
      "tasksSolverFluent": "Fluent",
      "tasksSolverStarccm": "STAR-CCM+",
      "tasksRouteAll": "Start mode: all",
      "tasksRouteB": "Existing mesh",
      "tasksRouteA": "Geometry to mesh (planned)",
      "tasksSortLabel": "Sort",
      "tasksSortRecent": "Recently finished",
      "tasksSortStarted": "Start time",
      "tasksSortStatus": "Status",
      "tasksViewAllHistory": "View full history →",
      "tasksLoadMore": "Load more history",
      "tasksLoading": "Loading task status…",
      "tasksLoadErrorTitle": "Cannot reach run-progress service",
      "tasksLoadErrorDesc": "No task status is available. Check that the local read-only service is running and retry; a network error is never shown as “no tasks”.",
      "tasksCachedNotice": "Connection interrupted · showing last successful data, which may be stale. It will update automatically after reconnect.",
      "tasksRetry": "Reconnect",
      "tasksRefresh": "Refresh",
      "tasksReconstructedBanner": "Live progress is not being reported: legacy tasks are reconstructed from final artifacts only, with no live trace, heartbeat or curves.",
      "tasksActiveCount": "{n} active",
      "tasksSectionActive": "Active",
      "tasksSectionWaiting": "Waiting for your confirmation",
      "tasksSectionEnded": "Recently ended",
      "batchPanelTitle": "Batch run progress",
      "batchPanelSub": "Read-only view of existing batch plans and run states; this page cannot start, resume or approve a run.",
      "batchReadOnlyTag": "read-only",
      "batchEmpty": "No batch runs recorded yet",
      "batchEmptyDesc": "Batch plans or run progress will appear here read-only once present; nothing is started or approved here.",
      "batchLoading": "Loading batch status…",
      "batchError": "Batch status is temporarily unavailable; the task list is unaffected.",
      "batchRetry": "Retry read",
      "batchStatusPlanned": "Awaiting approval (not run)",
      "batchStatusRunning": "Running",
      "batchStatusCompleted": "Completed",
      "batchStatusCompletedWithFailures": "Completed · with failures",
      "batchStatusFailed": "Failed",
      "batchStatusCancelled": "Cancelled",
      "batchStatusBudgetExhausted": "Budget exhausted",
      "batchStatusAbortedEnvError": "Aborted: environment error",
      "batchStatusIncomplete": "Incomplete",
      "batchStatusUnavailable": "State file unreadable",
      "batchStatusUnknown": "Unknown status",
      "batchProgressLabel": "Batch progress",
      "batchDone": "Completed",
      "batchFailed": "Failed",
      "batchSkipped": "Skipped",
      "batchPendingApproval": "Awaiting approval",
      "batchCurrent": "Current item",
      "batchUpdated": "Last update",
      "batchDegraded": "State file unreadable or corrupt: showing the plan record only; run progress is unavailable.",
      "jobGoal": "Goal",
      "jobCase": "Case",
      "jobUpdated": "Updated",
      "jobFinished": "Finished",
      "jobStarted": "Started",
      "jobDuration": "Elapsed",
      "jobStage": "Stage",
      "jobIterations": "Iterations",
      "jobViewProgress": "View progress →",
      "jobViewResults": "View results →",
      "jobViewFailure": "View cause & next steps →",
      "jobFinalOnly": "Reconstructed from final artifacts · no live process",
      "jobFinalOnlyShort": "final-only reconstruction",
      "jobCleanupOk": "Cleanup complete",
      "jobCleanupNeedConfirm": "Cleanup needs confirmation",
      "jobCleanupPending": "Cleanup pending",
      "jobHeartbeatFresh": "Still running",
      "jobHeartbeatStale": "Status unknown (heartbeat stale)",
      "jobHeartbeatMissing": "Heartbeat not reported",
      "jobHeartbeatAt": "heartbeat {age} ago",
      "jobProgressUnreported": "Progress not reported",
      "stPendingApproval": "Waiting for your confirmation",
      "stPendingDesc": "Not started; no compute resources are used. Confirm or edit in chat — this page has no approve or run button.",
      "stQueued": "Queued for resources",
      "stQueuedDesc": "Queued · not started. An earlier task is using the solver; this view will update automatically when it starts.",
      "stRunning": "Running",
      "stRunningDesc": "Still running",
      "stCompleted": "Completed · converged (manual review still required)",
      "stCompletedDesc": "Only this strictly converged, warning-free state uses green; manual review of scope is still required.",
      "stCompletedWithWarnings": "Flow finished · warnings (review limits first)",
      "stCompletedWithWarningsDesc": "Flow ended with warnings or without strict convergence; useful for trend insight, not for direct quantitative conclusions or design freeze.",
      "stFailed": "Compute failed",
      "stFailedDesc": "Interrupted at the failed stage; generated evidence is retained and never shown as success.",
      "stCancelled": "Cancelled / interrupted",
      "stCancelledDesc": "Partial outputs are retained and are not counted as success.",
      "stUnknown": "Status unknown (heartbeat stale)",
      "stUnknownDesc": "Status unknown · heartbeat timed out. The last valid state is retained; this may be network/log delay, not failure. This page never auto-retries.",
      "stDiagnostic": "Flow path completed · preliminary check only (not a quantitative conclusion)",
      "stDiagnosticDesc": "Flow finished for path checks or trend insight only; not converged and not yet meeting verification conditions, so it cannot be treated as a quantitative conclusion.",
      "stConverged": "Completed · converged (manual review still required)",
      "stUnconverged": "Flow finished · not converged (trend reference only)",
      "stWarningOutcome": "Finished · warnings, see limitations",
      "stNotAssessed": "Outcome not assessed",
      "stNoOutcome": "No usable outcome",
      "stNotRun": "Not run",
      "stSkipped": "Skipped",
      "stDone": "Done",
      "stWarning": "Warning",
      "stPending": "Pending",
      "stRunningStage": "Running",
      "stage_plan": "Plan preparation",
      "stage_approval": "Waiting for your confirmation",
      "stage_launch": "Queue / launch solver engine",
      "stage_mesh_preflight": "Read mesh & check boundaries",
      "stage_setup": "Set up model & boundaries",
      "stage_initialize": "Initialize",
      "stage_iterate": "Iterate",
      "stage_extract": "Extract forces / moments",
      "stage_save": "Save results",
      "stage_cleanup": "Cleanup & finish",
      "stageDesc_plan": "Collect mesh, boundary names, target cases and budget",
      "stageDesc_approval": "Confirm the plan in chat; nothing starts before confirmation",
      "stageDesc_launch": "Acquire resources and open the controlled solver session",
      "stageDesc_mesh_preflight": "Read the mesh/boundaries and verify zones/names",
      "stageDesc_setup": "Material, boundaries, reference values and solver settings",
      "stageDesc_initialize": "Build initial field and prepare iteration",
      "stageDesc_iterate": "Iterate within the authorized budget; the completed-step fraction is not convergence",
      "stageDesc_extract": "Read aerodynamic forces and moments after iteration",
      "stageDesc_save": "Write new case/data and result snapshot (never overwrite existing files)",
      "stageDesc_cleanup": "Check residual processes/files and emit final result",
      "stageDesc_unknown": "Final artifacts do not record this stage detail",
      "detailBack": "← Back to task list",
      "detailBreadcrumb": "Run progress",
      "detailGoalPrefix": "Your goal: ",
      "detailPageUpdated": "Page updated",
      "detailLoadError": "Could not load task detail",
      "detailNotFound": "Task not found (archived or invalid job id).",
      "detailLoading": "Loading task detail…",
      "detailRefresh": "Refresh",
      "detailRetry": "Retry",
      "detailKpiCase": "Study case progress",
      "detailKpiStage": "Current stage",
      "detailKpiElapsed": "Elapsed",
      "detailKpiHeartbeat": "Run heartbeat",
      "detailCasesUnit": "cases",
      "detailCasesDone": "Done",
      "detailCasesRunning": "Running",
      "detailCasesPending": "Pending",
      "detailCasesFailed": "Failed",
      "detailCasesCancelled": "Cancelled",
      "detailCurrentCase": "Current case",
      "detailStudyProgress": "Study progress: {total} cases",
      "detailStageProgressIters": "{cur} / {target} iterations (authorized budget)",
      "detailStageProgressBudget": "Budget cap is not a convergence target",
      "detailStageElapsed": "Stage elapsed",
      "detailRemainingUnknown": "Remaining: uncalibrated (no invented ETA)",
      "detailHeartbeatFresh": "Still running · heartbeat {age} ago",
      "detailHeartbeatStale": "Status unknown · last heartbeat {age} ago",
      "detailHeartbeatStaleNote": "No heartbeat for more than {stale}s; could be network/log delay, not failure. This page never auto-retries.",
      "detailHeartbeatMissing": "Heartbeat not reported",
      "detailHeartbeatMissingNote": "No heartbeat/live event has been reported for this stage; no 0s or ETA is invented.",
      "detailHeartbeatInterval": "Heartbeat timeout {n}s",
      "detailHeartbeatNoAt": "Last valid update",
      "detailFinalOnlyBanner": "Older / final-only reconstructed task",
      "detailFinalOnlyNote": "Reconstructed from final results/artifacts only: no live event stream, heartbeat, fake progress or intermediate curve exists.",
      "detailDiagnosticBanner": "Flow path completed · preliminary check only (not a quantitative conclusion)",
      "detailDiagnosticNote": "For path checks or trend insight only: not converged, not checked for grid independence and not a quantitative conclusion; keep the limitations visible.",
      "detailFailureTitle": "Compute failed",
      "detailFailureAt": "Interrupted at “{stage}”",
      "detailWhatHappened": "What happened",
      "detailWhatDidNotHappen": "Did not happen / not completed",
      "detailErrorCode": "Error code / raw stage",
      "detailNextSteps": "Recommended next steps",
      "detailCopyError": "Copy error summary",
      "detailCopySummary": "Copy result summary",
      "detailNoRetryButtons": "Read-only view: no retry, approve, cancel or run buttons. Retry requires a repaired plan and new authorization as a new job.",
      "detailPollDisconnected": "Connection interrupted · showing data as of {at}, which may be stale; updates resume after reconnect.",
      "detailLastSuccess": "Last successful update",
      "detailUpdating": "Refreshing…",
      "detailCopy": "Copy",
      "detailCopied": "Copied",
      "detailTimelineTitle": "Stage timeline",
      "detailTimelineCurrent": "Current stage",
      "detailNoStages": "No stage records yet (waiting for progress reporting or final artifacts).",
      "detailNotRunStage": "Not run",
      "detailStageFailed": "Failed",
      "detailStageWarning": "Warning",
      "detailStageRunning": "Running",
      "detailStageDone": "Done",
      "detailStagePending": "Pending",
      "detailStageSkipped": "Skipped",
      "detailStageUnknown": "Not recorded / unknown",
      "detailStageRecordedInfo": "Final artifacts record stage outcomes and durations only; no live process data.",
      "detailMetricsTitle": "Curves & samples (plotted only from real records)",
      "detailResidualsTitle": "Residual curve",
      "detailResidualsUnavailable": "No plottable data yet",
      "detailResidualsWaiting": "Waiting for more samples ({n} point(s) so far)",
      "detailResidualsFinalOnly": "Final-only reconstruction: no live residual curve is plotted; see final residual summary below.",
      "detailResidualsNote": "y axis is log10; samples may lag; below a threshold does not imply convergence.",
      "detailResidualsLatest": "Latest residual",
      "detailResidualsSource": "Source",
      "detailResidualsSamples": "Samples",
      "detailForcesTitle": "Force / moment samples",
      "detailForcesUnavailable": "No force/moment values (not extracted or not reached)",
      "detailForcesNotExtracted": "Not extracted: no fake zero or fabricated curve.",
      "detailForcesFinalOnly": "Final-record values (saved state only; no history curve)",
      "detailForcesCL": "CL",
      "detailForcesCD": "CD",
      "detailForcesNet": "Net force/moment vector",
      "detailForcesComplete": "Extraction complete",
      "detailForcesIncomplete": "Incomplete extraction",
      "detailForcesNoMoments": "No moment record",
      "detailForceHistoryTitle": "CD / CL transient curves (real samples only)",
      "detailForceHistoryUnavailable": "No plottable force/coefficient history samples yet",
      "detailForceHistoryWaiting": "Waiting for per-step force/coefficient samples; no placeholder curves.",
      "detailForceHistoryWaitingMore": "Waiting for more force/coefficient samples ({n} point(s) so far)",
      "detailForceHistoryNote": "Plots only real force/coefficient samples reported in job_progress (CD/CL are instantaneous, not a convergence claim; the latest points are kept when dense).",
      "detailForceHistoryXTime": "Physical time t (s)",
      "detailForceHistoryXIter": "Iteration step",
      "detailForceHistoryLatest": "Latest",
      "detailForceHistoryFallbackNote": "Shows Fx/Fy (N) when coefficients CD/CL are not provided.",
      "detailFieldsTitle": "Live flow-field probes (quantities of interest, real samples only)",
      "detailFieldsUnavailable": "No flow-field probes configured, or no probe samples yet",
      "detailFieldsWaiting": "Waiting for per-step probe samples; no placeholder curves and never 0 for missing values.",
      "detailFieldsWaitingMore": "Waiting for more probe samples ({n} point(s) so far; a single point is not a curve)",
      "detailFieldsNote": "Plots only real point-probe samples reported in job_progress (pressure / velocity / vorticity scalars); latest is each probe’s most recent real reading and not a convergence claim; the latest points are kept when dense.",
      "detailFieldsXTime": "Physical time t (s)",
      "detailFieldsXIter": "Iteration step",
      "detailFieldsLatest": "Latest",
      "detailFieldsSource": "Source",
      "detailFieldsSamples": "Samples",
      "detailFieldsErrors": "{n} sampling failure(s): failed or missing values are recorded as errors, never padded with 0.",
      "detailFieldsProbe": "Probe",
      "detailFieldsVariable": "Variable",
      "detailFieldsAll": "All",
      "detailFieldsProbePos": "Position (x, y, z)",
      "detailFieldsSamplingSource": "Sampling method",
      "detailPlanTitle": "Plan summary",
      "detailPlanGoal": "Goal",
      "detailPlanRoute": "Route",
      "detailPlanMesh": "Mesh",
      "detailPlanMeshSha": "Mesh SHA256",
      "detailPlanCases": "Cases",
      "detailPlanBudget": "Budget",
      "detailPlanApproval": "Approval",
      "detailPlanApprovalUnknown": "Final artifacts do not record approval time",
      "detailPlanApprovedAt": "Approved at {at}",
      "detailPlanLimitations": "Key limitations",
      "detailPlanViewDetails": "View details",
      "detailPlanCollapse": "Collapse",
      "detailOutcomeTitle": "Result usability (separate from run status)",
      "detailOutcomeCurrent": "Currently: not assessed",
      "detailOutcomeCurrentDesc": "Result stage not reached; no convergence or force/moment conclusion is claimed and no green success badge is shown.",
      "detailOutcomeCanUse": "Can be used for",
      "detailOutcomeCannotUse": "Must not be used for",
      "detailOutcomeNotValidation": "Not-strictly-converged, preliminary-check or warned results are not verified conclusions; do not use them directly for quantitative conclusions or design freeze.",
      "detailOutcomeDiagnosticCannot": "Not a verified conclusion, proof of convergence or grid independence, and not a directly usable design basis.",
      "detailArtifactsTitle": "Generated artifacts",
      "detailArtifactsReady": "Ready",
      "detailArtifactsPending": "Pending",
      "detailArtifactsFailed": "Failed / missing",
      "detailArtifactsNone": "No artifacts listed yet (not written or not registered).",
      "detailArtifactsNote": "Whitelisted artifact metadata only; no arbitrary file read/download. Pending entries never invent size or hash.",
      "detailBytes": "Bytes",
      "detailSha": "SHA256",
      "detailCleanupTitle": "Cleanup status",
      "detailCleanupDone": "Cleanup complete",
      "detailCleanupNeed": "Cleanup residue needs confirmation",
      "detailCleanupPending": "Cleanup pending",
      "detailCleanupResidue": "{n} residue item(s) detected",
      "detailCleanupOk": "cleanup_ok=true",
      "detailCleanupNotOk": "cleanup_ok=false",
      "detailReportTitle": "Report (optional, independent)",
      "detailReportNotRequested": "Not requested",
      "detailReportQueued": "Queued",
      "detailReportRunning": "Running",
      "detailReportCompleted": "Generated",
      "detailReportFailed": "Report generation failed · compute result and raw data unaffected",
      "detailReportIndependent": "A report failure never changes solver task status.",
      "detailPostprocessTitle": "Postprocess / derivation (independent)",
      "detailPostprocessNotRun": "Not run",
      "detailPostprocessOther": "Status: {s}",
      "detailHelpTitle": "What can I do while waiting?",
      "detailHelp1": "You can leave this page open; after closing/reloading it restores from persisted events/final artifacts.",
      "detailHelp2": "Stale heartbeat means “status unknown”, not failure or 100%.",
      "detailHelp3": "Ask the assistant in chat to pause/cancel/retry; this page has no control buttons.",
      "detailHelp4": "Use Verification archive or Artifacts & environment to inspect older evidence.",
      "detailReconstructedStageNote": "Reconstruction: this stage has only final operation records and durations, no live start/end timestamps.",
      "detailApprovalNotRecorded": "Not recorded",
      "detailUnknownValue": "Not recorded / NOT_RUN",
      "detailNoData": "No data",
      "nextAction_copy_error": "Copy the error summary and stage info to the assistant; do not change parameters from a screenshot alone.",
      "nextAction_ask_assistant": "Give the stage, error code and log tail to the assistant and confirm the cause before changing anything.",
      "nextAction_reauthorize_new_job": "After fixing, review the plan/budget with the assistant and authorize a NEW job; keep the failed evidence.",
      "nextAction_check_evidence": "Keep the failure snapshot, result JSON and log tail as evidence; never hand-edit history.",
      "errSummary_mesh_preflight_unsupported": "Interrupted while reading the mesh/checking boundaries; model setup and iteration were not reached, so no aerodynamic result is reportable.",
      "errSummary_mesh_preflight": "Interrupted while reading the mesh/checking boundaries; setup, initialization and iteration did not run.",
      "errSummary_resources_busy": "Not launched yet: another job or limited resources occupy the solver; no solver budget was consumed. Re-authorize later.",
      "errSummary_launch_failed": "Solver engine did not start (possibly license/launch failure); mesh was not read, no iteration, no result.",
      "errSummary_mesh_load": "Mesh was not loaded or its fingerprint mismatched the plan; computation did not start.",
      "errSummary_initialize_failed": "Initialization did not complete; iteration did not start.",
      "errSummary_iterate_interrupted": "Iteration was interrupted; completed count and residuals are retained but cannot be treated as success.",
      "errSummary_wall_clock_timeout": "Approved wall-clock limit reached; solver stopped and cleanup was attempted. Partial evidence is retained; no auto-continuation.",
      "errSummary_cleanup_failed": "Post-compute cleanup failed (residual processes/files remain); cannot be marked success until cleanup is confirmed.",
      "errSummary_save_failed": "Saving results failed; computation may have run but delivery is incomplete and cannot be used as a result.",
      "errSummary_generic": "Computation stopped before completion; inspect stage, error code and log tail.",
      "archiveNextStep": "Current next step",
      "archiveCanUseText": "Preliminary checks and trend reference (retain all \"not converged, preliminary only\" limitations)",
      "archiveCannotUseText": "Verified conclusions, direct quantitative reporting/design freeze, mass-conservation pass, grid-independence/GCI or dynamic-stability proof.",
      "archiveNextStepText": "Read-only: no extra local iterations and no solver launch; for new compute, confirm a plan and authorization with the assistant in chat.",
      "archiveMassTitle": "Mass flow does NOT pass conservation acceptance (API extraction only)",
      "unavailableTitle": "Temporarily unavailable",
      "envUnavailable": "Environment info is temporarily unavailable",
      "kbUnavailable": "Knowledge summary is temporarily unavailable",
      "artifactsUnavailable": "Artifact catalog is temporarily unavailable",
      "partialHealth": "Partial service unavailable",
      "checkingHealth": "Connecting to read-only service…",
      "serviceOnline": "Read-only service online",
      "lastRefresh": "Last success",
      "kbHits": "{n} verified evidence hit(s)",
      "kbScrollNote": "Results scroll in a capped area so the conclusion/next step above stays visible",
      "kbCopyCitation": "Copy citation",
      "kbCopied": "Copied",
      "artsLoadMore": "Load more artifacts ({shown}/{total})",
      "artsFilterPlaceholder": "Filter artifacts by name/path/metric",
      "artsNoMatch": "No artifacts match the filter.",
      "artsShowing": "Showing {shown} / {total}",
      "artsAllLoaded": "All matching items shown",
      "fieldNotRecorded": "Not recorded",
      "copySha": "Copy SHA",
      "copyPath": "Copy path",
      "copyCitation": "Copy citation",
      "copied": "Copied",
      "copyFailed": "Copy failed",
      "appearanceLabel": "Appearance",
      "appearanceAuto": "System",
      "appearanceLight": "Light",
      "appearanceDark": "Dark",
      "skipToContent": "Skip to main content",
      "copyId": "Copy ID",
      "copyJobId": "Copy job ID",
      "archiveSubtitle": "A read-only verification archive entry with limitations: inspect task details and artifact evidence first, then review limits as needed. Read-only; no extra iterations or solver launch.",
      "knowledgeSubtitle": "Check verified evidence before deciding the next step. Search is read-only and never edits the knowledge base; YAML preflight only checks config shape and never solves.",
      "assetsSubtitle": "Generated artifact folders, ANSYS environment and knowledge-base overview. Only allowlisted read-only metadata is shown; no downloads or compute controls.",
      "footerTitle": "Reproducible verification workbench",
      "footerReadOnly": "This page only shows run progress, evidence and results. It cannot start, pause, retry, delete tasks or edit the plan; the only write is the local focus ledger you explicitly confirm (no compute). Those actions and plan approval happen in chat after your confirmation.",
      "footerAboutTitle": "Data & boundaries",
      "footerAboutText": "Status, evidence and values come from real records: jobs without live reporting are reconstructed from final artifacts and never get fake heartbeats or interpolated curves. Green is reserved for strictly converged, warning-free results with complete evidence.",
      "tasksGuideTitle": "How to start & the two paths (expand)",
      "tasksOverviewPrefix": "Run overview",
      "jobNotConverged": "Not converged",
      "jobDiagOnly": "Preliminary check only",
      "jobResultUnavailable": "Result not usable yet",
      "jobNoResult": "No result generated",
      "jobNotPassedCleanup": "Not passed · cleanup",
      "jobNotPassedInterrupted": "Not passed · interrupted",
      "jobDiagVerdict": "The flow path completed without converging; use it only to check the process or observe trends, not as a quantitative conclusion.",
      "jobStrictVerdict": "Strictly converged without warnings; manual review of evidence grade and scope is still required.",
      "jobFailedCleanupVerdict": "Recorded as failed; the result is not usable yet and generated files are retained as evidence only.",
      "jobRouteShortB": "Existing mesh · direct solve",
      "jobRouteShortA": "Geometry to mesh (planned)",
      "gradePanelKicker": "Result usability",
      "livePanelKicker": "Live status",
      "gradePanelClaim": "Convergence claim",
      "gradePanelLevel": "Verification & recheck",
      "gradePanelScope": "Scope of use",
      "gradePanelFoot": "Run status and result usability are shown separately: finishing a run is not verification.",
      "livePanelFoot": "While running only instantaneous values for trend insight exist; success or failure cannot be decided early, and no points or ETAs are invented.",
      "liveResultsTitle": "Live results · updated after each step",
      "liveBadgeUnconverged": "Not converged",
      "liveBadgeInstant": "Instantaneous values · trend reference only",
      "liveBadgeLive": "Live reporting",
      "liveFrozenNote": "Frozen values · from final log and result files",
      "liveFrozenTitle": "Frozen residual history",
      "liveResidualTitle": "Residuals by iteration",
      "livePendingStep": "Pending · no data",
      "liveNoStepData": "This task reported stages or heartbeats, but no per-step residuals yet; zeros or placeholder curves are never drawn.",
      "liveFrameIntro": "Latest frame from reported records ({done} / {total} steps completed). Curves plot reported steps only; unreached steps stay blank — no zeros, no invented data, no extrapolation.",
      "liveFrameIntroNoTotal": "Latest frame from reported records ({done} step(s) completed; iteration budget not reported). Curves plot reported steps only; no points are added or extrapolated.",
      "liveNotice": "Not converged · instantaneous values for trend insight only. No convergence judgment has been made yet; these numbers keep changing and must not be treated as final results or a quantitative conclusion.",
      "liveNoticeSteps": "Not converged · instantaneous values for trend insight only. Only {done} / {total} steps are complete and no convergence judgment has been made; these numbers keep changing and must not be treated as final results or a quantitative conclusion.",
      "liveTrendTitle": "Forces, moments and coefficients · latest instantaneous values",
      "liveTrendEmpty": "No per-step force/moment results have been reported yet; zeros or placeholder curves are never shown.",
      "liveTrendNote": "Sparklines plot reported steps only. A missing item shows “Not reported”; change vs previous compares instantaneous values only and never means better or converged.",
      "liveUnreported": "Not reported",
      "liveVsPrev": "vs prev",
      "trendForce": "Net force X",
      "trendMoment": "Rolling moment Mx",
      "trendCoef": "Axial force coefficient Cx",
      "liveCanConfirm": "What can be confirmed now",
      "liveCannotJudge": "What cannot be decided yet",
      "liveCanConfirmText": "Reported stages, heartbeats and per-step samples describe only where the run has reached; no points are added or extrapolated.",
      "liveCannotJudgeText": "Convergence, final forces/moments and result usability; these wait for the flow to end and freeze results.",
      "nextChatTitle": "Next step is in chat",
      "nextChatDesc": "To continue, rerun or change the plan, send the summary below to the assistant in chat; this page has no run or approval controls.",
      "nextChatCopy": "Copy this text",
      "nextChatHint": "Copies text only — never starts compute",
      "hbTitle": "Run heartbeat",
      "hbFreshHint": "Heartbeat is within the threshold: progress refreshes automatically.",
      "hbStaleHint": "No new heartbeat beyond the threshold: this means status unknown, not failure; the page never auto-retries.",
      "hbMissingHint": "No heartbeat received yet: no 0s or ETA is invented.",
      "resContinuity": "Continuity",
      "resEnergy": "Energy",
      "resXvel": "X-velocity",
      "resYvel": "Y-velocity",
      "resZvel": "Z-velocity",
      "resNut": "Turb. viscosity",
      "resTke": "Turbulent kinetic energy (Tke)",
      "resK": "k (turbulent kinetic energy)",
      "resEpsilon": "epsilon (turbulent dissipation rate)",
      "resSdr": "Specific dissipation (Sdr)",
      "kbTrustExternal": "External primary",
      "kbTrustVendor": "Vendor primary",
      "kbTrustInternal": "Project rule/note",
      "kbTrustSecondary": "Secondary",
      "kbConfidence": "Confidence",
      "kbScope": "Applicable scope",
      "kbCaveatTitle": "Limits · do not use like this",
      "kbExcerpt": "Show locator and source excerpt",
      "kbCopyId": "Copy ID",
      "kbClear": "Clear query",
      "kbScopeNote": "Scope: verified evidence in knowledge/ (external primary literature, vendor docs, project rules); unverified leads are never returned.",
      "kbSortNote": "Sorted by relevance",
      "kbNoCitation": "No citation available",
      "kbClaimFallback": "(No claim summary was provided; expand the source details to check the original.)",
      "pfIntro": "Pick an example config or enter a repository YAML path; only checks config shape and never starts a solve or writes files.",
      "searchClear": "Clear search",
      "filterLabel": "Filter and sort",
      "archiveCheckNote": "Passed checks use a cyan checkmark (not green and not proof of result verification).",
      "detailLiveStatus": "Live status",
      "detailRunStateOk": "Strictly converged",
      "focusSummaryTitle": "Current focus",
      "focusSummaryEmpty": "No user-selected focus metrics configured: cards below only show system placeholders where labelled, not the project goal or your choice; click “Choose focus metrics” on an unconfirmed task to confirm them yourself, or ask the assistant.",
      "focusSummaryNote": "Each task shows its own key parameters; running tasks come first. Values come only from real reported records and never imply convergence or verification.",
      "focusSummaryMore": "{n} more task(s) are not expanded in this summary; see the cards below.",
      "focusTitleConfigured": "Focus metrics (configured order)",
      "focusTitleDefault": "System placeholder metrics (not confirmed by user)",
      "focusDefaultNote": "No user-selected focus metrics configured. The following are system placeholders only (continuity residual, net force X, rolling moment Mx), not the project goal or your choice; click “Choose focus metrics” below to confirm them yourself, or ask the assistant. Defaults are never submitted automatically.",
      "focusSummaryDefaultNote": "Includes system placeholder metrics not confirmed by a user: these are not the project goal or your choice; confirm focus metrics on a task card yourself or ask the assistant. Values still come only from real reported records.",
      "focusNotePrefix": "Note: ",
      "focusUnreported": "Not reported",
      "focusAwaitFinal": "Awaiting final result",
      "focusNotApplicable": "Not applicable (missing)",
      "focusReadOnlyHint": "This page is read-only except for confirming focus metrics yourself via “Choose focus metrics”; it never starts compute or rewrites other data.",
      "focusChoose": "Choose focus metrics",
      "focusChooseHint": "Saved to this task only after you click Confirm; never starts compute or sets a project default.",
      "focusPanelTitle": "Choose focus metrics for this task",
      "focusPanelDesc": "Choose up to 4; they display in checked order. Nothing is preselected and placeholder defaults are never submitted.",
      "focusOptionsLabel": "Available focus metrics",
      "focusOptionsLoading": "Loading available metrics…",
      "focusOptionsError": "Could not load available metrics",
      "focusMaxHint": "Choose up to {n}; nothing is submitted when none are selected.",
      "focusSelected": "{n} / {max} selected",
      "focusPickAtLeastOne": "Select at least one metric before confirming.",
      "focusNoteLabel": "Note (optional, up to 500 characters)",
      "focusNotePlaceholder": "For example: this run focuses on reattachment length and L/D.",
      "focusCancel": "Cancel",
      "focusConfirm": "Confirm focus metrics",
      "focusConfirmSaving": "Saving…",
      "focusSaveFailed": "Save failed; focus metrics were not changed.",
      "focusSaved": "Focus metrics saved; refreshing this task.",
      "focusPanelFoot": "Confirmation atomically updates only the local focus ledger; it never starts/stops compute or changes other tasks or plans.",
      "fieldSlicesTitle": "Default velocity / pressure fields",
      "fieldSlicesNotSampledShort": "not sampled",
      "fieldSlicesDisabledShort": "disabled",
      "fieldSlicesUnavailableShort": "unavailable",
      "fieldSlicesPartialShort": "partial",
      "fieldSlicesPlanesUnit": "plane(s)",
      "fieldSlicesVarsUnit": "variable(s)",
      "fieldSlicesVarsSep": ": ",
      "fieldSlicesVarVelocity": "Velocity magnitude",
      "fieldSlicesVarPressure": "Pressure",
      "fieldSlicesPlane": "Plane",
      "fieldSlicesPlaneXY": "XY plane",
      "fieldSlicesPlaneYZ": "YZ plane",
      "fieldSlicesPlaneZX": "ZX plane",
      "fieldSlicesNormal": "normal",
      "fieldSlicesShow": "Show",
      "fieldSlicesHide": "Hide",
      "fieldSlicesNotSampled": "This run did not sample default velocity/pressure fields (older run or not sampled); no placeholder image is shown.",
      "fieldSlicesStarNotWired": "This STAR-CCM+ run has no default final-export field-slice record (older runs may need an explicit backfill; new runs export read-only at run end, not during the solve); no placeholder image is shown.",
      "fieldSlicesDisabled": "Default field slices are disabled in the config (results.field_slices.enabled=false).",
      "fieldSlicesUnavailable": "Default field-slice sampling is unavailable",
      "fieldSlicesMin": "min",
      "fieldSlicesMax": "max",
      "fieldSlicesMean": "mean",
      "fieldSlicesVarUnavailable": "This variable is unavailable on this slice",
      "fieldSlicesPngFailed": "Slice image failed to load; check that the local workbench API is online and retry.",
      "fieldSlicesPngRejected": "This image URL failed the controlled backend URL check and was not loaded.",
      "fieldSlicesNoPng": "The backend did not provide a PNG for this variable.",
      "fieldSlicesNote": "Shows only real final sampling PNGs returned by the local workbench API (sampled once at run end); missing items state their reason, never fabricated.",
      "tabMaps": "Knowledge map",
      "mapsSubtitle": "Browse saved knowledge-map snapshots in the read-only workbench: layered graph, node evidence, reading paths, timeline and lessons. Offline snapshots, not a live system, with no editing.",
      "kmMapGeneric": "Public knowledge-map snapshot",
      "kmNoMaps": "No public knowledge-map snapshot is published in this deployment. This public build only shows allowlisted public_ snapshots; it stays empty rather than loading or showing private maps.",
      "kmSwitchLabel": "Switch knowledge map",
      "kmOpenFromKnowledge": "Open knowledge map →",
      "kmOpenHint": "View saved knowledge-map snapshots (read-only graph, paths, timeline, lessons)",
      "kmLoadIndexing": "Loading knowledge-map index…",
      "kmLoading": "Loading knowledge map…",
      "kmLoadIndexError": "Could not load the knowledge-map index",
      "kmLoadError": "Knowledge map is temporarily unavailable",
      "kmRetry": "Reload",
      "kmOfflineBadge": "Offline snapshot",
      "kmNoAutoUpdate": "No live auto-update",
      "kmReadOnlyBadge": "Read-only",
      "kmDataCut": "Data as of",
      "kmVersion": "Version",
      "kmNodes": "Nodes",
      "kmEdges": "Relations",
      "kmEvidenced": "Evidenced / determined",
      "kmSuggested": "Pending confirmation",
      "kmPaths": "Reading paths",
      "kmCountsLine": "{n} nodes · {e} relations (evidenced/determined {ev} · pending {su}) · {p} reading paths",
      "kmAuthority": "Authority & boundaries",
      "kmSourceNote": "Read-only projection of a controlled offline JSON snapshot. The page never writes or edits the source JSON and never opens local files or external links.",
      "kmNavNetwork": "Knowledge graph",
      "kmNavTimeline": "Timeline",
      "kmNavLessons": "Lessons",
      "kmNavQuestions": "Open questions",
      "kmNavLabel": "Map content views",
      "kmSearchPlaceholder": "Search node, id, summary, kind or status…",
      "kmSearchLabel": "Search knowledge-map nodes",
      "kmFilterKind": "Filter by kind",
      "kmFilterTheme": "Filter by theme",
      "kmFilterStatus": "Filter by status",
      "kmFilterAllKind": "All kinds",
      "kmFilterAllTheme": "All themes",
      "kmFilterAllStatus": "All statuses",
      "kmReset": "Reset filters",
      "kmMatch": "Showing {n} / {total} nodes · {e} / {edges} relations",
      "kmNoMatch": "No nodes match the current search and filters.",
      "kmFiltersLabel": "Map search and filters",
      "kmLegendEdges": "Relation lines",
      "kmLegendSolid": "Solid: evidenced / determined (evidenced relation or structural relation)",
      "kmLegendDashed": "Amber dashed: pending suggestion (suggested_unverified, not verified)",
      "kmLegendStatuses": "Node kind / status legend (shape + text + colour)",
      "kmLegendNote": "Green is reserved for strictly converged, warning-free, validation-grade outcomes; no node in these knowledge maps uses a green verification status.",
      "kmBoardTitle": "Layered grouped network · columns by {groups}",
      "kmBoardScroll": "Knowledge-map canvas: scroll horizontally; use Tab to focus nodes and Enter for details.",
      "kmBoardHint": "The canvas scrolls horizontally inside its frame; click a node for details and a line or relation for its basis.",
      "kmPending": "Pending confirmation",
      "kmNodeAria": "Node: {label}; {kind}; {status}; {pending}",
      "kmDetailPrompt": "Click a node to inspect its summary, basis and limits; click a line or a related relation to inspect the relation.",
      "kmDetailNode": "Node details",
      "kmDetailEdge": "Relation details",
      "kmClearEdge": "Close relation details",
      "kmClearNode": "Clear selection",
      "kmKind": "Kind",
      "kmTheme": "Theme",
      "kmStatus": "Status",
      "kmSummary": "Summary",
      "kmCaveat": "Limits / caveat",
      "kmNotes": "Notes",
      "kmEvidenceQuote": "Evidence quote",
      "kmPeriod": "Period",
      "kmLocator": "Locator",
      "kmPdfPages": "PDF pages",
      "kmProjectLink": "Project link",
      "kmAnchorIds": "Project anchors",
      "kmBasisIds": "Basis nodes",
      "kmRelatedDecisions": "Related decisions",
      "kmLessonsRefs": "Related lessons",
      "kmSourcePaths": "Source paths (repo-relative text)",
      "kmNoSourcePaths": "No source paths recorded",
      "kmCopySources": "Copy source paths",
      "kmRelations": "Related relations",
      "kmNoRelations": "No relations are listed for this node.",
      "kmRelationDirection": "Direction: source → target",
      "kmRationale": "Relation basis / note",
      "kmRelationSemantics": "Relation semantics",
      "kmNoRationale": "The source data records no rationale for this relation.",
      "kmSuggestedNodeCallout": "Suggested mapping · pending confirmation: not a verified conclusion, not platform-verified evidence, and not an acceptance or capability upgrade.",
      "kmEdgeAria": "Relation: {s} → {t}; {rel}; {status}",
      "kmRoutes": "Reading paths",
      "kmRouteAudience": "Audience",
      "kmRouteMinutes": "About {n} minutes",
      "kmRouteStep": "Step {cur} / {total}",
      "kmPrevStep": "Previous",
      "kmNextStep": "Next",
      "kmRouteListLabel": "Reading-path list",
      "kmRouteStepLocate": "Locate on map",
      "kmTimelineTitle": "Timeline (failure and rejection history retained)",
      "kmTimelineEmpty": "No timeline records.",
      "kmTimelineNode": "Linked nodes",
      "kmTimelineCount": "{n} records",
      "kmLessonsTitle": "Lessons learned",
      "kmLessonsEmpty": "No lessons recorded.",
      "kmLessonWhat": "What happened",
      "kmLessonLesson": "Lesson",
      "kmLessonGuard": "Guard now",
      "kmLessonCount": "{n} lessons",
      "kmQuestionsTitle": "Open questions",
      "kmQuestionsEmpty": "No open questions recorded.",
      "kmQuestionsCount": "{n} questions",
      "kmChangeLog": "Version notes",
      "kmTimelineLoaded": "Offline snapshot, not a live status; failure and rejection history stays visible.",
      "kmMapWarning": "This map snapshot carries safety fallback notices",
      "kmWarningsNote": "Some source entries failed safety checks and were safely skipped or marked pending: {list}",
      "startRole": "CFD analysis assistant",
      "startTitle": "Clarify the question first, then let the platform compute and keep traceable evidence.",
      "startLead": "I am not the expert who signs off; you or an engineer confirm the conclusion.",
      "startButton": "Start a CFD analysis",
      "startBusy": "Opening a new conversation…",
      "startHint": "Opens a new conversation with an opening line. Nothing is sent or computed automatically.",
      "startFallbackTitle": "How to start (two steps)",
      "startFallbackUnavailable": "This page has no working new-conversation action; use these two steps.",
      "startFallbackFailed": "The new conversation did not open; use these two steps.",
      "startFallbackStarted": "Requested a new conversation. If nothing opened, use these two steps.",
      "startStep1": "① Open New chat in the sidebar",
      "startStep2": "② Send the line below together with your question",
      "startPrompt": "Please use CFDAutoPipe to help me analyze:",
      "startCopy": "Copy this line",
      "archiveEntryKicker": "Verification archive · read-only entry",
      "archiveEntryTitle": "General verification archive entry",
      "archiveEntryDesc": "This public workbench keeps a general read-only archive entry and does not show project-specific legacy acceptance cards. Check result usability, limitations and evidence in task detail and Artifacts & environment.",
      "archiveEntryScope": "Can be used for",
      "archiveEntryScopeText": "Reviewing evidence archives, artifact lists and task limitation notes; every value must be read together with its limitations.",
      "archiveEntryLimits": "Must not be used for",
      "archiveEntryLimitsText": "Treating unconverged, warned or preliminary-check results as verified quantitative conclusions or a design basis.",
      "archiveEntryNext": "Next step",
      "archiveEntryNextText": "This page is read-only: no extra iterations and no solver launch; for new compute, confirm a plan and authorization with the assistant in chat.",
      "langLabel": "Language",
      "langZh": "中文",
      "langEn": "English"
    };
    Object.assign(ZH, {
      "onbGuideTitle": "先看这里",
      "onbGuideHint": "给第一次打开的人：先看这四句，再决定要不要展开细节。",
      "onbQWhat": "这页是做什么的？",
      "onbQNow": "我现在能做什么、不能做什么？",
      "onbQFirst": "先看哪几处？",
      "onbQDetail": "什么时候再展开细节？",
      "onbFaqQ": "哪些结果还不能直接用？",
      "onbTasksTitle": "运行进度 · 新人速览",
      "onbTasksWhat": "看每个任务算到哪了、有没有结果、能不能直接用。",
      "onbTasksNow": "只读：不能启动、停止或重试；要新算请复制摘要回对话。",
      "onbTasksFirst": "先看任务卡第一句结论，再看状态与进度，最后看结果能用程度。",
      "onbTasksDetail": "需要阶段、曲线、日志或专业细节时进详情再展开；警告始终在最上面。",
      "onbTasksFaq": "还在计算的数值只能看趋势，不能当最终结果；失败或取消的任务没有可用结果；标着“有警告 / 未收敛 / 仅初步排查”的任务只能看流程或趋势，不能直接用于定量结论；只有严格收敛且无警告的任务才可用于定量参考，而且仍要人工确认适用范围。",
      "onbArchiveTitle": "验证归档 · 新人速览",
      "onbArchiveWhat": "这里只保留验证归档的只读入口与限制提醒。",
      "onbArchiveNow": "公开版不展示特定项目的验收卡片，也不能补算；请到任务详情和产物页核对。",
      "onbArchiveFirst": "先看下方“可以用 / 不能用 / 下一步”三栏；需要证据时打开任务详情。",
      "onbArchiveDetail": "需要核对证据时，到“运行进度”打开任务详情，或到“产物与环境”展开指标与文件。",
      "onbArchiveFaq": "未收敛、带警告或仅初步排查的结果不能当作验证通过的定量结论或设计依据；单一数值不能脱离适用范围单独使用。",
      "onbKnowledgeTitle": "知识与预检 · 新人速览",
      "onbKnowledgeWhat": "查已核验的知识条目，并在计算前检查 YAML 配置格式。",
      "onbKnowledgeNow": "可以搜索、预检、打开知识地图；都只读，不会改知识库或启动计算。",
      "onbKnowledgeFirst": "先在顶部输入问题搜索；配置用下方预检；概念关系点知识地图。",
      "onbKnowledgeDetail": "预检后先看错误和警告；每条知识先读结论和注意事项，核对原文再展开出处。",
      "onbKnowledgeFaq": "知识条目只是已核验的证据摘录，不能替代本次计算的结果；预检只检查配置格式，通过不等于网格或计算结果合格；“待确认”的来源不能当作定论。",
      "onbMapsTitle": "知识地图 · 新人速览",
      "onbMapsWhat": "看知识节点和连线之间的关系，以及每条关系有多少依据。",
      "onbMapsNow": "可以滚动、搜索、筛选，查看时间线、教训和开放问题；不能编辑地图。",
      "onbMapsFirst": "先看标题和“有依据 / 待确认”标记；再点节点或连线看解释；图例在下方。",
      "onbMapsDetail": "需要出处时展开“来源路径”“语义说明”或图例；“待确认”的内容不能当定论。",
      "onbMapsFaq": "标着“待确认”的节点或连线只是线索，不能当作定论；地图是某个时间点的只读快照，可能比最新计算旧；它不能替代运行结果和验证归档。",
      "onbAssetsTitle": "产物与环境 · 新人速览",
      "onbAssetsWhat": "看本机有哪些结果文件夹，以及这套环境装了什么。",
      "onbAssetsNow": "可以筛选和复制；不能下载、删除或重跑。环境与授权说明只用于核对，不代表已验证。",
      "onbAssetsFirst": "先看产物卡状态和白话结论；需要时展开指标与文件；环境等信息按需展开。",
      "onbAssetsDetail": "需要路径、大小、哈希或环境版本时再展开；可用性以任务详情和产物页的证据为准。",
      "onbAssetsFaq": "这里只列本机文件和元数据：状态显示“已记录 / 已完成”只说明文件存在或被记录，不等于结果通过验证；“有边界 / 仅参考 / 未通过复核”的产物不能直接用于定量结论。",
      "onbUnknownWhat": "未命名任务",
      "onbUseQuant": "可用于定量参考，但仍需人工确认适用范围。",
      "onbUseTrend": "仅流程或趋势参考，不能直接用于定量结论。",
      "onbUseNone": "还不能作为结果使用。",
      "onbUsePending": "还没有结果。",
      "onbUseUnknown": "请不要把现有数字当最终结果。",
      "onbStateRunning": "还在计算，目前只有过程数据，数值只能看趋势。",
      "onbStateFailed": "这次计算没有跑通，没有可用结果。",
      "onbStateCancelled": "这次计算已取消，没有可用结果。",
      "onbStateWaiting": "还没有开始计算，暂时没有结果。",
      "onbStateUnknown": "暂时读不到进度，无法判断是否完成。",
      "onbStateDoneQuant": "计算已完成并通过严格收敛检查。",
      "onbStateDoneTrend": "计算已结束，但有警告或未严格收敛。",
      "onbStateDiag": "流程已经走通，但结果没有收敛。",
      "onbStateNotAssessed": "计算已结束，但还没有结果判定。",
      "onbStateRecon": "只按最终结果重建，没有实时过程数据。",
      "onbArchivePlainOk": "归档是一次有边界的工程参考：未严格收敛，而且质量流量未通过守恒验收，不能当作验证通过的定量结论。",
      "onbArchivePlainFail": "归档里的验证记录没有通过复查，不能作为结论使用。",
      "onbArchivePlainNone": "还没有可查看的归档记录；当前任务请到“运行进度”页查看。",
      "onbArchivePlainWarn": "归档的工程参考记录已通过只读复查，但仍有未严格收敛等限制，请先读过限制再用。",
      "onbArtifactDone": "流程记录为已完成；这里只列文件，不代表结果已通过验证。",
      "onbArtifactAccepted": "这是一份有边界的本地工程参考，未严格收敛，不能直接当作验证通过的定量结论。",
      "onbArtifactUnverified": "这份产物还没有通过复核，暂时不能使用。",
      "onbArtifactFailed": "这份产物生成失败或记录无效，不能使用。",
      "onbArtifactCaveat": "记录带有注意事项，只能参考，不能直接用于定量结论。",
      "onbArtifactGeneric": "这里只列文件和元数据；是否可用请回“运行进度”或“验证归档”页确认。",
      "onbDetailsOpen": "展开",
      "onbEnvSummary": "已检测到 {n} 项环境信息；版本、安装路径和求解器信息默认收起。",
      "onbEnvNone": "还没有检测到环境信息。",
      "onbEnvFold": "查看环境版本与安装路径",
      "onbKbSummary": "已核验证据 {v} / {t} 条；主题 {n} 个。",
      "onbKbFold": "查看知识库覆盖与主题",
      "onbPolicySummary": "只读查看：这里不能启动、停止、修改任务，也不能改方案。",
      "onbPolicyFold": "查看计算授权说明与存储空间",
      "onbRunsSummary": "共 {n} 条历史运行记录；这里只显示元数据。",
      "onbRunsFold": "展开历史运行记录",
      "onbArtFold": "查看指标与文件（{n} 项）",
      "onbArtShowMore": "再显示 {n} 个产物",
      "onbProbeFold": "更早的流程探测记录（只读，通常不用展开）",
      "onbKbFaqQ": "查到的结论能直接用吗？",
      "onbKbFaqA": "先看每条结论下面的“适用范围”和“注意事项”；它们会限制能用的场景。知识条目是证据摘录，不等于这次计算的结果；要核对原文，再展开“摘录与出处”。",
      "onbDetailFaqQ": "这些数字能直接下结论吗？",
      "onbDetailFaqAQuant": "通过了严格收敛检查，可以作为定量参考；仍要人工确认适用范围，不能替代设计评审或验证结论。",
      "onbDetailFaqATrend": "只能看流程或趋势，不能直接用于定量结论或设计定型。",
      "onbDetailFaqANone": "现在还不能用：等计算完成或修复失败原因后，再看最终结果。",
      "onbDetailFaqRun": "还在计算，现在只有过程数据；等结束后再看最终结果。",
      "onbLegendFold": "图例与读图说明（展开）",
      "onbFaqFoldQ": "怎么读这张图？",
      "onbFaqFoldA": "先点一个节点或连线，看右侧的解释和“有依据 / 待确认”标记；右侧的阅读路线适合按步骤了解。地图是只读快照，标着“待确认”的内容不能当作定论。",
      "onbDetailsClose": "收起",
      "onbMapsPilotNote": "公开知识地图只读展示节点、关系与阅读路线，不含内部时间线与教训。"
    });
    Object.assign(EN, {
      "onbGuideTitle": "Start here",
      "onbGuideHint": "New here? Read these four answers first, then open the details only if you need them.",
      "onbQWhat": "What is this page for?",
      "onbQNow": "What can I do now — and what can't I do?",
      "onbQFirst": "What should I look at first?",
      "onbQDetail": "When should I open the details?",
      "onbFaqQ": "Which results can't I use directly?",
      "onbTasksTitle": "Run progress · quick start",
      "onbTasksWhat": "See how far each task has got, whether there is a result, and how far you can trust it.",
      "onbTasksNow": "Read-only: no start, stop or retry. To start new work, copy the summary into chat.",
      "onbTasksFirst": "Read the one-line verdict first, then status and progress, then how far the result can be used.",
      "onbTasksDetail": "Open a task and expand details only for stages, charts, logs or technical notes; warnings always stay on top.",
      "onbTasksFaq": "Numbers from a running task are for trends only and are not final. Failed or cancelled tasks have no usable result. Tasks marked with warnings, not converged, or preliminary check only are for process or trend insight, not for direct quantitative conclusions. Only a strictly converged task with no warnings can be used as a quantitative reference, and a person still needs to confirm the scope.",
      "onbArchiveTitle": "Verification archive · quick start",
      "onbArchiveWhat": "This page keeps a read-only archive entry and a reminder of which results are not verified conclusions.",
      "onbArchiveNow": "The public build shows no project-specific acceptance cards and cannot recompute here. Check task detail and artifacts instead.",
      "onbArchiveFirst": "Read the three columns below first: can use / cannot use / next step; open a task detail when you need evidence.",
      "onbArchiveDetail": "To check evidence, open the task detail on Run progress or expand metrics and files on Artifacts & environment.",
      "onbArchiveFaq": "Unconverged, warned or preliminary-check results must not be treated as verified quantitative conclusions or a design basis. A single number should not be used without its scope and limitations.",
      "onbKnowledgeTitle": "Knowledge & preflight · quick start",
      "onbKnowledgeWhat": "Search verified knowledge entries and check a YAML config before a run.",
      "onbKnowledgeNow": "You can search, run preflight and open the knowledge map. All are read-only and start no compute.",
      "onbKnowledgeFirst": "Search a question at the top; use preflight below for a config; open Knowledge map for concepts.",
      "onbKnowledgeDetail": "Read errors and warnings after preflight. Read each claim and its caveats first; expand the source to verify.",
      "onbKnowledgeFaq": "Knowledge entries are excerpts of verified evidence, not results of your own run. A passed preflight only means the config is well-formed, not that the mesh or results are good. Sources marked pending are not settled conclusions.",
      "onbMapsTitle": "Knowledge map · quick start",
      "onbMapsWhat": "Explore how knowledge nodes and links relate, and how much evidence backs each link.",
      "onbMapsNow": "Scroll, search and filter; view timeline, lessons and open questions. Editing is not available.",
      "onbMapsFirst": "Read the title and the evidenced / pending marks first; click a node or link for details; the legend is below.",
      "onbMapsDetail": "Expand source paths, semantic notes or the legend when needed; pending items are not settled conclusions.",
      "onbMapsFaq": "A node or link marked pending is only a lead, not a settled conclusion. The map is a read-only snapshot from one point in time and may be older than the latest run. It does not replace run results or the verification archive.",
      "onbAssetsTitle": "Artifacts & environment · quick start",
      "onbAssetsWhat": "See which result folders exist here, and what the environment provides.",
      "onbAssetsNow": "Filter and copy; no downloads, deletes or reruns. Environment and authorization notes are for checking only, not proof.",
      "onbAssetsFirst": "Read each artifact’s status and plain verdict first; expand metrics and files, then environment details, as needed.",
      "onbAssetsDetail": "Expand for paths, sizes, hashes or environment versions. Usability is decided by task detail and artifact evidence.",
      "onbAssetsFaq": "This page only lists local files and metadata. A status such as recorded or completed only means the file exists or was recorded — it does not mean the result passed verification. Artifacts marked bounded, reference only or failed recheck cannot be used directly for quantitative conclusions.",
      "onbUnknownWhat": "Untitled task",
      "onbUseQuant": "Usable as a quantitative reference, but a person still needs to confirm the scope.",
      "onbUseTrend": "Process or trend reference only; not for direct quantitative conclusions.",
      "onbUseNone": "Not usable as a result yet.",
      "onbUsePending": "No result yet.",
      "onbUseUnknown": "Please do not treat the current numbers as final results.",
      "onbStateRunning": "Still computing; only in-progress data is available, so use the numbers for trends only.",
      "onbStateFailed": "The run did not complete, so there is no usable result from this attempt.",
      "onbStateCancelled": "The run was cancelled, so there is no usable result from this attempt.",
      "onbStateWaiting": "The run has not started, so there is no result yet.",
      "onbStateUnknown": "Progress is unavailable, so it is unclear whether the run finished.",
      "onbStateDoneQuant": "The run finished and passed the strict convergence check.",
      "onbStateDoneTrend": "The run ended, but with warnings or without strict convergence.",
      "onbStateDiag": "The flow path completed, but the result is not converged.",
      "onbStateNotAssessed": "The run ended, but no outcome has been assessed yet.",
      "onbStateRecon": "Rebuilt from final results only, with no live process data.",
      "onbArchivePlainOk": "This archive entry is a bounded engineering reference: it is not strictly converged and mass flow did not pass conservation acceptance, so it must not be presented as a verified quantitative conclusion.",
      "onbArchivePlainFail": "The verification record in the archive did not pass the recheck and cannot be used as a conclusion.",
      "onbArchivePlainNone": "There is no archive record to inspect yet. For current tasks, use the Run progress page.",
      "onbArchivePlainWarn": "The engineering reference record passed the read-only recheck, but limits such as not strictly converged still apply. Read those limits before using it.",
      "onbArtifactDone": "The flow was recorded as completed; this page only lists files and does not mean the result passed verification.",
      "onbArtifactAccepted": "This is a bounded local engineering reference, not strictly converged. It is not a verified quantitative conclusion.",
      "onbArtifactUnverified": "This artifact has not passed the recheck and cannot be used for now.",
      "onbArtifactFailed": "This artifact failed to generate or its record is invalid, so it cannot be used.",
      "onbArtifactCaveat": "The record carries caveats. It is a reference only, not for direct quantitative conclusions.",
      "onbArtifactGeneric": "This page only lists files and metadata. Check Run progress or Verification archive to decide whether it is usable.",
      "onbDetailsOpen": "Open",
      "onbEnvSummary": "{n} environment item(s) detected. Versions, install paths and solver details are folded by default.",
      "onbEnvNone": "No environment information has been detected yet.",
      "onbEnvFold": "Show environment versions and install paths",
      "onbKbSummary": "Verified evidence: {v} / {t}; topics: {n}.",
      "onbKbFold": "Show knowledge-base coverage and topics",
      "onbPolicySummary": "Read-only view: you cannot start, stop or change tasks or plans here.",
      "onbPolicyFold": "Show computing authorization and storage details",
      "onbRunsSummary": "{n} past run record(s). Only metadata is shown here.",
      "onbRunsFold": "Show past run records",
      "onbArtFold": "Show metrics and files ({n})",
      "onbArtShowMore": "Show {n} more artifacts",
      "onbProbeFold": "Earlier process probe records (read-only, usually not needed)",
      "onbKbFaqQ": "Can I use these findings directly?",
      "onbKbFaqA": "Read the scope and caveats under each finding first; they limit where it applies. A knowledge entry is an evidence excerpt, not a result of your own run. To verify the original, expand the excerpt and source.",
      "onbDetailFaqQ": "Can I draw conclusions from these numbers directly?",
      "onbDetailFaqAQuant": "The run passed the strict convergence check and can be used as a quantitative reference. A person still needs to confirm the scope; it does not replace design review or a verification conclusion.",
      "onbDetailFaqATrend": "Use it only for process or trend insight, not for direct quantitative conclusions or design freeze.",
      "onbDetailFaqANone": "Not usable yet: wait for the run to finish or fix the failure, then check the final result.",
      "onbDetailFaqRun": "Still computing, so only in-progress data exists. Check the final result after the run ends.",
      "onbLegendFold": "Legend and reading guide (expand)",
      "onbFaqFoldQ": "How do I read this map?",
      "onbFaqFoldA": "Click a node or link to see its explanation and the evidenced / pending mark on the right. Reading routes on the right walk through the topic step by step. This is a read-only snapshot; pending items are not settled conclusions.",
      "onbDetailsClose": "Collapse",
      "onbMapsPilotNote": "The public knowledge map shows nodes, links and reading routes only; it does not include an internal timeline or lessons."
    });
    Object.assign(ZH, {
      archiveSubtitle: '研究资产与历史验证档案：上方为只读研究/验证资产目录（证据等级不使用绿色“验证通过”），下方保留历史验证归档说明。本页只读，不追加迭代或启动求解。',
      knowledgeSubtitle: '先查当前知识库中已经核验过的证据，再决定下一步。检索只读，不会修改知识库；知识地图是离线历史快照，不代表当前知识库计数。',
      assetsSubtitle: '研究资产/产物索引、生成的运行/产物目录、ANSYS 环境、知识库水位与运行记录汇总。仅只读列出白名单元数据，不提供文件下载或计算操作。',
      mapsSubtitle: '浏览知识地图离线快照（含 v0.1.3 历史快照）：分层网络、节点依据、阅读路线、时间线与复盘教训。地图不代表当前知识库计数，不是实时系统，也不提供编辑。',
      researchTitle: '研究/验证资产（只读研究目录）',
      researchSubtitle: '证据等级、状态、限制、关联运行与报告索引；等级徽章不使用绿色“验证通过”。',
      researchEmpty: '研究目录为空或暂不可用：没有可展示的研究资产。不会用历史归档或示例数据填充。',
      researchUnavailable: '研究目录暂不可用：不显示历史归档数据。',
      researchGradeLabel: '证据等级',
      researchStatusLabel: '状态',
      researchLimitsLabel: '限制与不适用范围',
      researchEvidenceDates: '证据日期',
      researchFieldSlices: '场切片覆盖',
      researchLinkedJobs: '关联运行记录',
      researchNoLinkedJobs: '当前目录没有关联运行记录（公开目录不伪造私有运行 ID）。',
      researchLinkedJobMissing: '此数据目录中未找到该运行记录（只读，不伪造）',
      researchOpenJob: '打开运行详情：{job} →',
      researchReportsTitle: '报告/产物索引（只读）',
      researchNoReports: '此研究目录未提供公开安全的报告/产物链接。',
      researchReportIndexOnly: '只读索引，不提供下载',
      researchLegacyTitle: '历史验证档案（保留只读）',
      researchLegacyNote: '原有工程归档/示例仅作历史参考；不属于上方研究资产目录，也不代表当前研究。',
      researchAssetsTitle: '研究资产/产物（只读索引）',
      researchAssetsNote: '来自只读研究目录的白名单相对路径元数据；不扫描任意目录、不读取文件内容、不提供下载。',
      researchAssetsEmpty: '研究目录暂无报告/图/脚本索引；公开或未配置的目录保持空态，不伪造。',
      researchAssetsUnavailable: '研究资产索引暂不可用。',
      researchAssetKindReport: '报告',
      researchAssetKindFigure: '图',
      researchAssetKindData: '数据',
      researchAssetKindScript: '脚本',
      researchAssetKindSummary: '摘要',
      researchAssetKindCase: '算例',
      researchAssetKindOther: '其他',
      researchFileMissing: '索引存在但当前工作树未找到该文件',
      researchStudyLabel: '研究',
      kbCurrentVsHistoryTitle: '当前知识库 vs 历史知识地图快照',
      kbCurrentCounts: '当前知识库（来自 API 实时计数）：已核验来源 {vs} / 总来源 {s}；已核验证据 {ve} / 总证据 {e}；主题 {t}。',
      kbHistoricalNotice: '历史知识地图 v0.1.3（数据截止 2026-12-23，旧图）：当时口径为 14 来源 / 104 EV / 6 问题 / 8 配方，不代表当前知识库计数；整图未重生成。',
      kbOpenHistoricalMap: '打开历史快照 v0.1.3 →',
      kmHistoricalBadge: '历史快照 v0.1.3（旧图）',
      kmHistoricalNote: '本知识地图是 v0.1.3 历史快照（数据截止 2026-12-23）：图中 14 来源 / 104 EV / 6 问题 / 8 配方为当时口径，不代表当前知识库计数；当前计数以知识检索/产物页的 API 值为准，整图未重生成。',
      kmSnapshotVsCurrent: '离线快照不替代当前知识库检索计数；旧图可能早于当前证据库。',
      publicArchiveGeneralTitle: '通用验证归档说明（历史/其他）',
    });
    Object.assign(EN, {
      archiveSubtitle: 'Research assets and historical verification archive: the upper section is a read-only research/validation asset catalog (evidence badges never use green "validation passed"); the historical verification-archive note stays below. Read-only: no extra iterations or solver launch.',
      knowledgeSubtitle: 'Search currently verified evidence first, then decide the next step. Search is read-only and never edits the knowledge base; knowledge maps are offline historical snapshots, not current KB counts.',
      assetsSubtitle: 'Research asset/artifact index, generated run/artifact directories, ANSYS environment, knowledge-base counters and run-record digest. Only whitelisted read-only metadata is listed; no downloads or compute controls.',
      mapsSubtitle: 'Browse offline knowledge-map snapshots (including the v0.1.3 historical snapshot): layered graph, node evidence, reading paths, timeline and lessons. Maps are not current KB counts, not a live system and not editable.',
      researchTitle: 'Research / validation assets (read-only research catalog)',
      researchSubtitle: 'Evidence grade, status, limitations, linked runs and report index; grade badges never use green "validation passed".',
      researchEmpty: 'The research catalog is empty or unavailable: no research assets to show. Historical archives or sample data are never used to fill it.',
      researchUnavailable: 'The research catalog is temporarily unavailable: historical archive data is not shown here.',
      researchGradeLabel: 'Evidence grade',
      researchStatusLabel: 'Status',
      researchLimitsLabel: 'Limitations and out-of-scope use',
      researchEvidenceDates: 'Evidence dates',
      researchFieldSlices: 'Field-slice coverage',
      researchLinkedJobs: 'Linked run records',
      researchNoLinkedJobs: 'No linked run records in this catalog (private run IDs are never fabricated in the public catalog).',
      researchLinkedJobMissing: 'This data root does not contain that run record (read-only; nothing is fabricated)',
      researchOpenJob: 'Open run detail: {job} ->',
      researchReportsTitle: 'Report / artifact index (read-only)',
      researchNoReports: 'This research catalog provides no public-safe report/artifact links.',
      researchReportIndexOnly: 'Read-only index, no downloads',
      researchLegacyTitle: 'Historical verification archive (retained read-only)',
      researchLegacyNote: 'The earlier engineering archive/sample is historical reference only; it is not part of the research asset catalog above and does not represent current research.',
      researchAssetsTitle: 'Research assets / artifacts (read-only index)',
      researchAssetsNote: 'Whitelisted relative-path metadata from the read-only research catalog; no arbitrary directory scan, no file contents and no downloads.',
      researchAssetsEmpty: 'The research catalog has no report/figure/script index; public or unconfigured catalogs stay explicitly empty and are never fabricated.',
      researchAssetsUnavailable: 'The research asset index is temporarily unavailable.',
      researchAssetKindReport: 'Report',
      researchAssetKindFigure: 'Figure',
      researchAssetKindData: 'Data',
      researchAssetKindScript: 'Script',
      researchAssetKindSummary: 'Summary',
      researchAssetKindCase: 'Case',
      researchAssetKindOther: 'Other',
      researchFileMissing: 'Indexed but not found in the current working tree',
      researchStudyLabel: 'Study',
      kbCurrentVsHistoryTitle: 'Current knowledge base vs historical map snapshot',
      kbCurrentCounts: 'Current knowledge base (live API counts): verified sources {vs} / all sources {s}; verified evidence {ve} / all evidence {e}; topics {t}.',
      kbHistoricalNotice: 'Historical knowledge map v0.1.3 (data cut 2026-12-23, old map): its counts at that time were 14 sources / 104 EV / 6 questions / 8 recipes and do not represent current KB counts; the map was not regenerated.',
      kbOpenHistoricalMap: 'Open historical snapshot v0.1.3 ->',
      kmHistoricalBadge: 'Historical snapshot v0.1.3 (old map)',
      kmHistoricalNote: 'This knowledge map is a v0.1.3 historical snapshot (data cut 2026-12-23): its 14 sources / 104 EV / 6 questions / 8 recipes are counts at that time and do not represent current KB counts. Use the API counts in Knowledge search / Artifacts for current numbers; the map was not regenerated.',
      kmSnapshotVsCurrent: 'An offline snapshot does not replace current knowledge-base search counts; an old map may predate current evidence.',
      publicArchiveGeneralTitle: 'General verification-archive note (historical/other)',
    });

    const dictFor = (lang) => /^zh/i.test(String(lang || '')) ? ZH : EN;
    const activeLocaleId = (locale) => {
      try {
        const snap = locale && typeof locale.getLocale === 'function' ? locale.getLocale() : null;
        if (snap && snap.active) return snap.active;
      } catch (e) { /* optional service */ }
      if (typeof document !== 'undefined' && document.documentElement.lang) return document.documentElement.lang;
      if (typeof navigator !== 'undefined' && navigator.language) return navigator.language;
      return 'en';
    };
    // Explicit UI language preference: URL ?lang= > localStorage > host locale.
    const LANG_KEY = 'cfdwb.lang';
    const LANG_VALUES = ['zh', 'en'];
    function normalizeLang(value) {
      const s = String(value == null ? '' : value).trim().toLowerCase();
      if (/^zh(?:$|[-_])/.test(s)) return 'zh';
      if (/^en(?:$|[-_])/.test(s)) return 'en';
      return '';
    }
    function readLangQuery() {
      try {
        if (typeof window === 'undefined' || !window.location) return '';
        const raw = String(window.location.search || '');
        if (!raw) return '';
        if (typeof URLSearchParams !== 'undefined') return normalizeLang(new URLSearchParams(raw).get('lang'));
        const m = raw.match(/[?&]lang=([^&#]*)/);
        if (!m) return '';
        try { return normalizeLang(decodeURIComponent(m[1].replace(/\+/g, ' '))); } catch (e) { return ''; }
      } catch (e) { return ''; }
    }
    function readStoredLang() {
      try {
        const v = (typeof localStorage !== 'undefined') ? localStorage.getItem(LANG_KEY) : null;
        return normalizeLang(v);
      } catch (e) { return ''; }
    }
    function storeLang(lang) {
      const v = normalizeLang(lang);
      if (LANG_VALUES.indexOf(v) < 0) return;
      try { if (typeof localStorage !== 'undefined') localStorage.setItem(LANG_KEY, v); } catch (e) { /* storage may be blocked */ }
    }
    function syncLangQuery(lang) {
      const v = normalizeLang(lang);
      if (LANG_VALUES.indexOf(v) < 0) return;
      try {
        if (typeof window === 'undefined' || !window.location || !window.history || typeof window.history.replaceState !== 'function') return;
        if (typeof URLSearchParams === 'undefined') return;
        const loc = window.location;
        const params = new URLSearchParams(loc.search || '');
        if (!params.has('lang')) return;
        if (normalizeLang(params.get('lang')) === v) return;
        params.set('lang', v);
        const qs = params.toString();
        window.history.replaceState(window.history.state, '', (loc.pathname || '') + (qs ? '?' + qs : '') + (loc.hash || ''));
      } catch (e) { /* history may be restricted */ }
    }
    function resolveUiLang(locale, hostLang, manualLang) {
      return normalizeLang(manualLang) || normalizeLang(readLangQuery()) || normalizeLang(readStoredLang()) ||
        normalizeLang(hostLang) || normalizeLang(activeLocaleId(locale)) || 'en';
    }

    async function getJson(path, options) {
      const res = await fetch(API + path, options);
      let data = null;
      try { data = await res.json(); } catch (e) { /* ignore */ }
      if (!res.ok) throw new Error((data && (data.message || (Array.isArray(data.errors) && data.errors[0]))) || ('HTTP ' + res.status));
      return data;
    }
    async function postJson(path, payload) {
      return getJson(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload || {}),
      });
    }

    // Public build display guards: hide local absolute paths, keep only
    // allowlisted public knowledge maps, and never render raw record/log text.
    const PUBLIC_HIDDEN = '[hidden]';
    const PUBLIC_MAP_ID_RE = /^public_[a-z0-9][a-z0-9_-]{0,63}$/;
    function publicScrubText(value) {
      if (value == null) return '';
      let s = String(value);
      s = s.replace(/(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s"'<>|]*/g, PUBLIC_HIDDEN);
      s = s.replace(/\\\\[^\s"'<>|]+/g, PUBLIC_HIDDEN);
      s = s.replace(/\bfile:\/\/[^\s"'<>]+/gi, PUBLIC_HIDDEN);
      s = s.replace(/(^|[\s"'(=:,;])\/(?:[A-Za-z0-9_.-]+\/)+[^\s"'<>)]*/g, (m, pre) => pre + PUBLIC_HIDDEN);
      return s;
    }
    function publicText(value, fallback) {
      const s = publicScrubText(value);
      return s || (fallback != null ? fallback : '—');
    }
    function publicRelativePath(value) {
      if (typeof value !== 'string') return '';
      const s = value.trim();
      if (!s || s.length > 320) return '';
      if (/^[A-Za-z]:[\\/]/.test(s) || /^\\\\/.test(s) || /^file:/i.test(s) || s.charAt(0) === '/' || s.charAt(0) === '~') return '';
      if (s.indexOf('..') >= 0 || /[\r\n\t]/.test(s)) return '';
      return publicScrubText(s).replace(/\\/g, '/');
    }
    function publicSourcePath(value) {
      const s = publicRelativePath(value);
      if (!s || !/^(?:knowledge|examples|cases|templates|webui|scripts)\//.test(s)) return '';
      return s;
    }
    function publicSourcePaths(paths) {
      return (Array.isArray(paths) ? paths : []).map(publicSourcePath).filter(Boolean);
    }
    function publicMapSummaries(payload) {
      if (!payload || payload.ok !== true || !Array.isArray(payload.maps)) return [];
      const seen = {};
      const out = [];
      payload.maps.forEach(m => {
        if (!m || typeof m.id !== 'string' || !PUBLIC_MAP_ID_RE.test(m.id) || m.available === false || seen[m.id]) return;
        seen[m.id] = true;
        out.push({
          id: m.id,
          short_title: publicScrubText(m.short_title || m.title || ''),
          node_count: Number(m.node_count) || 0,
          edge_count: Number(m.edge_count) || 0,
          version: publicScrubText(m.version || ''),
          available: true,
        });
      });
      return out;
    }
    function publicMapData(raw) {
      let copy;
      try { copy = JSON.parse(JSON.stringify(raw && typeof raw === 'object' ? raw : {})); } catch (e) { copy = {}; }
      const walk = (o) => {
        if (Array.isArray(o)) {
          for (let i = 0; i < o.length; i++) {
            if (typeof o[i] === 'string') o[i] = publicScrubText(o[i]);
            else walk(o[i]);
          }
        } else if (o && typeof o === 'object') {
          Object.keys(o).forEach(k => {
            if (k === 'source_paths') o[k] = publicSourcePaths(o[k]);
            else if (typeof o[k] === 'string') o[k] = publicScrubText(o[k]);
            else walk(o[k]);
          });
        }
      };
      walk(copy);
      return copy;
    }
    function publicFileLabel(name) {
      const s = String(name == null ? '' : name).replace(/\\/g, '/');
      return publicScrubText(s.split('/').pop() || '');
    }

    function CfdPanelIcon({ size }) {
      const s = size || 16;
      return h('svg', {
        'data-cfd-panel-entry': PANEL_ID, viewBox: '0 0 16 16', width: s, height: s,
        fill: 'none', stroke: 'currentColor', strokeWidth: 1.3,
        strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true,
      },
        h('path', { d: 'M2.2 5.2h8.6a2 2 0 0 1 2 2v1.6a2 2 0 0 1-2 2H2.2' }),
        h('path', { d: 'M2.2 8h6.6M9.2 6.1 11.1 8l-1.9 1.9' }),
        h('circle', { cx: 2.2, cy: 8, r: 0.9, fill: 'currentColor', stroke: 'none' })
      );
    }

    const APPEARANCE_KEY = 'cfdwb.appearance';
    const APPEARANCE_VALUES = ['auto', 'light', 'dark'];
    function readAppearance() {
      try {
        const v = (typeof localStorage !== 'undefined') ? localStorage.getItem(APPEARANCE_KEY) : null;
        return APPEARANCE_VALUES.indexOf(String(v || '')) >= 0 ? String(v) : 'auto';
      } catch (e) { return 'auto'; }
    }
    function storageStoreAppearance(v) {
      try { if (typeof localStorage !== 'undefined') localStorage.setItem(APPEARANCE_KEY, v); } catch (e) { /* storage may be blocked */ }
    }
    function systemPrefersDark() {
      try { return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia('(prefers-color-scheme: dark)').matches === true; } catch (e) { return false; }
    }
    function resolveTheme(appearance, systemDark) {
      return appearance === 'dark' || (appearance === 'auto' && systemDark) ? 'dark' : 'light';
    }

    const card = {
      background: 'var(--cfd-surface)', border: '1px solid var(--cfd-line)',
      borderRadius: '20px', padding: '20px', boxSizing: 'border-box', minWidth: 0,
      boxShadow: 'var(--cfd-shadow-card)',
    };
    const muted = { color: 'var(--cfd-ink-3)', fontSize: '12.5px', lineHeight: 1.6 };
    const h3 = { margin: '0 0 10px', fontSize: '15.5px', fontWeight: 650, color: 'var(--cfd-ink)', lineHeight: 1.4 };
    const errText = { color: 'var(--cfd-red-ink)', fontSize: '13px', lineHeight: 1.55, wordBreak: 'break-word' };
    const warnText = { color: 'var(--cfd-amber-ink)', fontSize: '12.5px', lineHeight: 1.6, wordBreak: 'break-word' };
    const btn = {
      background: 'var(--cfd-surface)', border: '1px solid var(--cfd-line-2)',
      borderRadius: '12px', color: 'var(--cfd-ink)', padding: '8px 14px',
      fontSize: '13px', fontFamily: 'inherit', lineHeight: 1.2, fontWeight: 600,
    };
    const primary = { ...btn, background: 'var(--cfd-brand-solid)', borderColor: 'var(--cfd-brand-solid)', color: '#FFFFFF', fontWeight: 650 };
    const input = {
      background: 'var(--cfd-input-bg)', border: '1px solid var(--cfd-line-2)',
      borderRadius: '12px', color: 'var(--cfd-ink)', padding: '9px 12px',
      fontSize: '13.5px', fontFamily: 'inherit', boxSizing: 'border-box',
    };
    const CSS = `
.cfdwb-btn{cursor:pointer}
.cfdwb-btn:hover:not(:disabled){border-color:var(--cfd-brand)}
.cfdwb-btn:focus-visible,.cfdwb-input:focus-visible,.cfdwb-select:focus-visible{outline:2px solid var(--cfd-focus);outline-offset:2px}
.cfdwb-btn:disabled{opacity:.5;cursor:not-allowed}
.cfdwb-input::placeholder{color:var(--cfd-ink-3);opacity:1}
`;

    function CardTitle({ children }) { return h('h3', { style: h3 }, children); }
    function KV({ label, value }) {
      return h('div', { className: 'cfdwb-kvrow' },
        h('span', { className: 'cfdwb-kv-label' }, label),
        h('span', { className: 'cfdwb-kv-value' }, String(value)));
    }

    /* ===== v2 visual system (self-contained tokens, light + dark) ===== */
    const V2_CSS_A = `
.cfdwb-root{
  color-scheme:light;
  --cfd-bg:#F3F5FB; --cfd-bg-2:#EEF1FA; --cfd-surface:#FFFFFF; --cfd-surface-2:#F7F8FD; --cfd-surface-3:#EEF1FA;
  --cfd-line:#E2E7F3; --cfd-line-2:#CAD3E8; --cfd-ink:#10152E; --cfd-ink-2:#3A4665; --cfd-ink-3:#5B6888; --cfd-ink-muted:#8A95B1;
  --cfd-brand:#4338CA; --cfd-brand-bright:#4F46E5; --cfd-brand-solid:#4F46E5; --cfd-brand-hover:#4338CA; --cfd-brand-soft:#EEF0FF; --cfd-brand-line:#C7CCFA; --cfd-brand-ink:#3730A3;
  --cfd-blue:#2563EB; --cfd-blue-ink:#1D4ED8; --cfd-blue-soft:#E8F0FF; --cfd-blue-line:#BBD1FD;
  --cfd-cyan:#0891B2; --cfd-cyan-ink:#0E6B82; --cfd-cyan-soft:#E0F5FA; --cfd-cyan-line:#A5E1EE;
  --cfd-violet:#7C3AED; --cfd-violet-ink:#5B21B6; --cfd-violet-soft:#F1EAFF; --cfd-violet-line:#D8C7FB;
  --cfd-amber:#D97706; --cfd-amber-ink:#92400E; --cfd-amber-soft:#FFF4DB; --cfd-amber-line:#F6D08A;
  --cfd-red:#E11D48; --cfd-red-ink:#BE123C; --cfd-red-soft:#FFE9ED; --cfd-red-line:#FBC2CC;
  --cfd-green:#16A34A; --cfd-green-ink:#166534; --cfd-green-soft:#E8F8EE; --cfd-green-line:#B4E6C6;
  --cfd-pass:#0E7490; --cfd-pass-ink:#0E6478; --cfd-pass-soft:#E2F6FA; --cfd-pass-line:#A9E2ED;
  --cfd-input-bg:#FFFFFF; --cfd-code-bg:#10152E; --cfd-code-fg:#DDE5FF;
  --cfd-c-continuity:#D97706; --cfd-c-energy:#DB2777; --cfd-c-xvel:#2563EB; --cfd-c-yvel:#0891B2; --cfd-c-zvel:#7C3AED; --cfd-c-nut:#64748B; --cfd-c-other:#8C99B4;
  --cfd-c-force:#2563EB; --cfd-c-moment:#7C3AED; --cfd-c-coef:#D97706;
  --cfd-chart-grid:#E5E9F4; --cfd-chart-axis:#4A5675; --cfd-chart-pending:#EEF2FA;
  --cfd-shadow-card:0 1px 2px rgba(16,24,64,.04), 0 16px 36px -26px rgba(67,56,202,.30);
  --cfd-shadow-pop:0 24px 48px -24px rgba(67,56,202,.40);
  --cfd-nav-bg:#E9EDF9; --cfd-tab-active:#FFFFFF;
  --cfd-hero-bg:#FFFCF5; --cfd-hero-live-bg:#F4F7FF; --cfd-hero-ok-bg:#F1FBF5; --cfd-hero-danger-bg:#FFF5F7; --cfd-hero-neutral-bg:#FFFFFF;
  --cfd-grade-bg:#191A3D; --cfd-grade-kicker:#FBBF24; --cfd-grade-live-bg:#172554; --cfd-grade-live-kicker:#67E8F9; --cfd-grade-fail-bg:#3B1124; --cfd-grade-fail-kicker:#FDA4AF; --cfd-grade-ok-bg:#0F2F20; --cfd-grade-ok-kicker:#86EFAC;
  --cfd-next-bg:#1E1B4B;
  --cfd-focus:#4F46E5;
  --cfd-run-a-solid:#4F46E5; --cfd-run-a-ink:#3730A3; --cfd-run-a-soft:#EEF0FF; --cfd-run-a-line:#C7CCFA; --cfd-run-a-tint:#F4F5FF;
  --cfd-run-b-solid:#0891B2; --cfd-run-b-ink:#0E6B82; --cfd-run-b-soft:#E0F5FA; --cfd-run-b-line:#A5E1EE; --cfd-run-b-tint:#F0FAFD;
  --cfd-run-c-solid:#7C3AED; --cfd-run-c-ink:#5B21B6; --cfd-run-c-soft:#F1EAFF; --cfd-run-c-line:#D8C7FB; --cfd-run-c-tint:#F8F5FF;
  --cfd-track:#E4E9F5;
  --dsw-alias-bg-base:var(--cfd-bg); --dsw-alias-bg-layer-1:var(--cfd-surface); --dsw-alias-bg-layer-2:var(--cfd-surface-2);
  --dsw-alias-border-l1:var(--cfd-line); --dsw-alias-border-l2:var(--cfd-line-2); --dsw-alias-brand-primary:var(--cfd-brand);
  --dsw-alias-label-primary:var(--cfd-ink); --dsw-alias-label-secondary:var(--cfd-ink-3); --dsw-alias-state-error-primary:var(--cfd-red-ink);
  --dsw-alias-state-warn-primary:var(--cfd-amber-ink); --dsw-alias-state-success-primary:var(--cfd-pass-ink); --dsw-alias-state-idle-primary:var(--cfd-ink-muted);
  height:100%; overflow-y:auto; overflow-x:hidden; background:var(--cfd-bg); color:var(--cfd-ink);
  font-family:"Segoe UI","Noto Sans SC","Microsoft YaHei UI","PingFang SC",system-ui,-apple-system,sans-serif;
  font-size:15px; line-height:1.65; overflow-wrap:anywhere; -webkit-font-smoothing:antialiased;
}
.cfdwb-root[data-cfd-theme="dark"]{
  color-scheme:dark;
  --cfd-bg:#080D1B; --cfd-bg-2:#0D1428; --cfd-surface:#11182D; --cfd-surface-2:#162037; --cfd-surface-3:#1C2844;
  --cfd-line:#243252; --cfd-line-2:#34466B; --cfd-ink:#F3F6FF; --cfd-ink-2:#C5D0E8; --cfd-ink-3:#9AAACA; --cfd-ink-muted:#6F7FA3;
  --cfd-brand:#A5B4FC; --cfd-brand-bright:#818CF8; --cfd-brand-solid:#4F46E5; --cfd-brand-hover:#4338CA; --cfd-brand-soft:#1B2452; --cfd-brand-line:#3A4588; --cfd-brand-ink:#C7D2FE;
  --cfd-blue:#60A5FA; --cfd-blue-ink:#BFDBFE; --cfd-blue-soft:#14294A; --cfd-blue-line:#2A4C82;
  --cfd-cyan:#22D3EE; --cfd-cyan-ink:#A5F3FC; --cfd-cyan-soft:#0E2C3A; --cfd-cyan-line:#1D4F61;
  --cfd-violet:#A78BFA; --cfd-violet-ink:#DDD6FE; --cfd-violet-soft:#241A47; --cfd-violet-line:#47358A;
  --cfd-amber:#FBBF24; --cfd-amber-ink:#FDE68A; --cfd-amber-soft:#36270D; --cfd-amber-line:#654813;
  --cfd-red:#FB7185; --cfd-red-ink:#FFC9D1; --cfd-red-soft:#361523; --cfd-red-line:#6A2A3D;
  --cfd-green:#4ADE80; --cfd-green-ink:#BBF7D0; --cfd-green-soft:#0F2F20; --cfd-green-line:#1E5A3C;
  --cfd-pass:#22D3EE; --cfd-pass-ink:#A5F3FC; --cfd-pass-soft:#0E2C3A; --cfd-pass-line:#1D4F61;
  --cfd-input-bg:#0E1529; --cfd-code-bg:#060A17; --cfd-code-fg:#DDE5FF;
  --cfd-c-continuity:#FBBF24; --cfd-c-energy:#F472B6; --cfd-c-xvel:#60A5FA; --cfd-c-yvel:#22D3EE; --cfd-c-zvel:#A78BFA; --cfd-c-nut:#94A3B8; --cfd-c-other:#7B8BAE;
  --cfd-c-force:#60A5FA; --cfd-c-moment:#A78BFA; --cfd-c-coef:#FBBF24;
  --cfd-chart-grid:#22304D; --cfd-chart-axis:#9AAACA; --cfd-chart-pending:#162037;
  --cfd-shadow-card:0 1px 2px rgba(0,0,0,.45), 0 20px 44px -28px rgba(0,0,0,.85);
  --cfd-shadow-pop:0 8px 22px rgba(0,0,0,.5), 0 26px 52px -28px rgba(99,102,241,.45);
  --cfd-nav-bg:#121B32; --cfd-tab-active:#1F2D4F;
  --cfd-hero-bg:#151A31; --cfd-hero-live-bg:#141C38; --cfd-hero-ok-bg:#0E2019; --cfd-hero-danger-bg:#21101A; --cfd-hero-neutral-bg:#11182D;
  --cfd-grade-bg:#191A3D; --cfd-grade-live-bg:#172554; --cfd-grade-fail-bg:#3B1124; --cfd-grade-ok-bg:#0F2F20;
  --cfd-next-bg:#1B1D4D;
  --cfd-focus:#A5B4FC;
  --cfd-run-a-solid:#818CF8; --cfd-run-a-ink:#C7D2FE; --cfd-run-a-soft:#1D2756; --cfd-run-a-line:#3A478C; --cfd-run-a-tint:#182049;
  --cfd-run-b-solid:#22D3EE; --cfd-run-b-ink:#A5F3FC; --cfd-run-b-soft:#0E2C3A; --cfd-run-b-line:#1D4F61; --cfd-run-b-tint:#10263A;
  --cfd-run-c-solid:#A78BFA; --cfd-run-c-ink:#DDD6FE; --cfd-run-c-soft:#241A47; --cfd-run-c-line:#47358A; --cfd-run-c-tint:#1E1947;
  --cfd-track:#22304E;
}
.cfdwb-root *,.cfdwb-root *::before,.cfdwb-root *::after{box-sizing:border-box}
.cfdwb-root button,.cfdwb-root input,.cfdwb-root select{font:inherit}
.cfdwb-root a{color:var(--cfd-brand)}
.cfdwb-root :focus-visible{outline:2px solid var(--cfd-focus);outline-offset:2px}
.cfdwb-sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
.cfdwb-skip{position:absolute;left:12px;top:-60px;z-index:20;background:var(--cfd-brand-solid);color:#fff;padding:8px 14px;border-radius:10px;font-size:13px;text-decoration:none;transition:top .15s}
.cfdwb-skip:focus{top:10px;color:#fff}
.cfdwb-topbar{position:sticky;top:0;z-index:10;background:var(--cfd-surface);border-bottom:1px solid var(--cfd-line);background:color-mix(in srgb, var(--cfd-surface) 92%, transparent);backdrop-filter:blur(10px)}
.cfdwb-topbar-in{max-width:1180px;margin:0 auto;padding:10px 24px;display:flex;align-items:center;justify-content:space-between;gap:12px 18px;flex-wrap:wrap}
.cfdwb-brand{display:inline-flex;align-items:center;gap:10px;min-width:0;flex-wrap:wrap}
.cfdwb-brand-mark{width:34px;height:34px;border-radius:11px;background:var(--cfd-brand-solid);display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;box-shadow:0 8px 18px -10px rgba(79,70,229,.8)}
.cfdwb-brand-name{font-size:17px;font-weight:750;letter-spacing:-.01em;color:var(--cfd-ink)}
.cfdwb-brand-sep{width:1px;height:16px;background:var(--cfd-line-2);display:inline-block}
.cfdwb-brand-sub{font-size:12.5px;color:var(--cfd-ink-3);font-weight:550}
.cfdwb-top-right{display:flex;align-items:center;gap:10px 12px;flex-wrap:wrap;min-width:0}
.cfdwb-status{display:inline-flex;align-items:center;gap:7px;font-size:12.5px;font-weight:600;color:var(--cfd-ink-2);line-height:1.4;flex-wrap:wrap}
.cfdwb-status-dot{width:8px;height:8px;border-radius:50%;display:inline-block;flex:0 0 auto;background:var(--cfd-ink-muted)}
.cfdwb-status.tone-ok .cfdwb-status-dot{background:var(--cfd-cyan)}
.cfdwb-status.tone-warn .cfdwb-status-dot{background:var(--cfd-amber)}
.cfdwb-status.tone-danger .cfdwb-status-dot{background:var(--cfd-red)}
.cfdwb-status.tone-idle .cfdwb-status-dot{background:var(--cfd-ink-muted)}
.cfdwb-status.tone-warn{color:var(--cfd-amber-ink)}
.cfdwb-status.tone-danger{color:var(--cfd-red-ink)}
.cfdwb-status-time{color:var(--cfd-ink-3);font-weight:500}
.cfdwb-appearance{display:inline-flex;align-items:center;gap:4px;padding:3px;border-radius:999px;background:var(--cfd-nav-bg);border:1px solid var(--cfd-line);min-width:0}
.cfdwb-appearance-label{font-size:11.5px;font-weight:650;color:var(--cfd-ink-3);padding:0 6px 0 8px;white-space:nowrap}
.cfdwb-appearance-btn{appearance:none;border:1px solid transparent;background:transparent;color:var(--cfd-ink-2);font-size:12.5px;font-weight:600;padding:5px 9px;min-height:32px;border-radius:999px;display:inline-flex;align-items:center;gap:5px;cursor:pointer;white-space:nowrap;line-height:1.2}
.cfdwb-appearance-btn:hover{color:var(--cfd-ink)}
.cfdwb-appearance-btn[aria-checked="true"]{background:var(--cfd-tab-active);color:var(--cfd-brand);font-weight:700;border-color:var(--cfd-brand-line);box-shadow:0 2px 6px rgba(16,24,64,.08)}
.cfdwb-appearance-btn svg{flex:0 0 auto}
.cfdwb-lang{display:inline-flex;align-items:center;gap:3px;padding:3px;border-radius:999px;background:var(--cfd-nav-bg);border:1px solid var(--cfd-line-2);min-width:0}
.cfdwb-lang-btn{appearance:none;border:1px solid transparent;background:transparent;color:var(--cfd-ink-2);font-size:12.5px;font-weight:650;padding:5px 10px;min-height:32px;border-radius:999px;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;white-space:nowrap;line-height:1.2}
.cfdwb-lang-btn:hover{color:var(--cfd-ink)}
.cfdwb-lang-btn[aria-pressed="true"]{background:var(--cfd-brand-solid);color:#fff;border-color:var(--cfd-brand-solid);font-weight:750;box-shadow:0 2px 8px rgba(79,70,229,.28)}
.cfdwb-lang-btn:focus-visible{outline:2px solid var(--cfd-focus);outline-offset:2px}
.cfdwb-top-refresh{min-height:38px;padding:7px 13px;border-radius:12px;display:inline-flex;align-items:center;gap:6px}
.cfdwb-shell{max-width:1180px;margin:0 auto;padding:26px 24px 40px;display:flex;flex-direction:column;gap:16px;min-width:0;color:var(--cfd-ink)}
.cfdwb-pagehead{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;min-width:0}
.cfdwb-pagehead-text{min-width:0;max-width:820px}
.cfdwb-eyebrow{font-size:12px;font-weight:650;letter-spacing:.07em;text-transform:uppercase;color:var(--cfd-brand);margin-bottom:6px}
.cfdwb-h1{margin:0 0 8px;font-size:36px;line-height:1.18;font-weight:780;letter-spacing:-.02em;color:var(--cfd-ink)}
.cfdwb-lead{margin:0;color:var(--cfd-ink-2);font-size:14.5px;line-height:1.7}
.cfdwb-panels{display:flex;flex-direction:column;gap:16px;min-width:0}
.cfdwb-tabs{display:flex;align-items:center;gap:4px;background:var(--cfd-nav-bg);border:1px solid var(--cfd-line);border-radius:16px;padding:5px;overflow-x:auto;scrollbar-width:thin;max-width:100%;white-space:nowrap}
.cfdwb-tab{appearance:none;border:1px solid transparent;background:transparent;color:var(--cfd-ink-2);padding:9px 16px;font-size:13.5px;font-weight:600;cursor:pointer;white-space:nowrap;min-height:42px;display:inline-flex;align-items:center;gap:6px;border-radius:12px;line-height:1.25;flex:0 0 auto}
.cfdwb-tab:hover{color:var(--cfd-ink)}
.cfdwb-tab[aria-selected="true"]{background:var(--cfd-tab-active);color:var(--cfd-brand);border-color:var(--cfd-line);font-weight:750;box-shadow:0 2px 8px rgba(16,24,64,.08)}
.cfdwb-panel-wrap{min-width:0;outline-offset:3px}
.cfdwb-footer{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:16px 28px;margin-top:10px;padding-top:18px;border-top:1px solid var(--cfd-line)}
.cfdwb-footer-title{font-size:12px;font-weight:700;color:var(--cfd-brand);letter-spacing:.04em;margin-bottom:5px}
.cfdwb-footer-text{font-size:12.5px;line-height:1.7;color:var(--cfd-ink-3);margin:0}
.cfdwb-btn,.cfdwb-jobs-btn{min-height:40px;padding:8px 13px;border-radius:12px;border:1px solid var(--cfd-line-2);background:var(--cfd-surface);color:var(--cfd-ink);font-size:13px;font-weight:600;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:6px;line-height:1.25;text-align:center}
.cfdwb-btn:hover:not(:disabled),.cfdwb-jobs-btn:hover:not(:disabled){border-color:var(--cfd-brand);color:var(--cfd-brand)}
.cfdwb-btn:disabled,.cfdwb-jobs-btn:disabled{opacity:.55;cursor:not-allowed}
.cfdwb-jobs-btn-primary{border-color:var(--cfd-brand-solid);background:var(--cfd-brand-solid);color:#fff;font-weight:650}
.cfdwb-jobs-btn-primary:hover:not(:disabled){border-color:var(--cfd-brand-hover);background:var(--cfd-brand-hover);color:#fff}
.cfdwb-jobs-btn-small{min-height:36px;padding:6px 10px;font-size:12.5px;border-radius:10px}
.cfdwb-jobs-btn-link{background:transparent;border-color:transparent;color:var(--cfd-brand);font-weight:700;padding:6px 4px;min-height:36px}
.cfdwb-jobs-btn-link:hover:not(:disabled){border-color:transparent;text-decoration:underline;color:var(--cfd-brand)}
.cfdwb-input,.cfdwb-select,.cfdwb-jobs-input,.cfdwb-jobs-select{min-height:42px;font-size:13.5px;background:var(--cfd-input-bg);border:1px solid var(--cfd-line-2);border-radius:12px;color:var(--cfd-ink);padding:8px 12px;font-family:inherit;min-width:0;box-sizing:border-box}
.cfdwb-input:focus,.cfdwb-select:focus,.cfdwb-jobs-input:focus,.cfdwb-jobs-select:focus{border-color:var(--cfd-brand)}
.cfdwb-root select option{background:var(--cfd-surface);color:var(--cfd-ink)}
.cfdwb-card{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:20px;padding:20px;box-sizing:border-box;min-width:0;box-shadow:var(--cfd-shadow-card)}
.cfdwb-card-title{margin:0;font-size:15.5px;font-weight:700;line-height:1.4;color:var(--cfd-ink);display:flex;align-items:center;gap:8px}
.cfdwb-card-head{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.cfdwb-card-sub{color:var(--cfd-ink-3);font-size:12.5px;line-height:1.6}
.cfdwb-muted{color:var(--cfd-ink-3);font-size:12.5px;line-height:1.6}
.cfdwb-mono{font-family:"Cascadia Mono","Cascadia Code",Consolas,"Liberation Mono",monospace;font-variant-numeric:tabular-nums}
.cfdwb-grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:14px;align-items:start;min-width:0}
.cfdwb-grid3{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:14px;align-items:start;min-width:0}
.cfdwb-panel-stack{display:flex;flex-direction:column;gap:14px;min-width:0}
.cfdwb-kvrow{display:flex;justify-content:space-between;align-items:baseline;gap:14px;padding:7px 0;border-bottom:1px solid var(--cfd-line);min-width:0;font-size:13px;line-height:1.55}
.cfdwb-kvrow:last-child{border-bottom:0}
.cfdwb-kv-label{color:var(--cfd-ink-3);flex:0 1 42%;min-width:0}
.cfdwb-kv-value{color:var(--cfd-ink);text-align:right;overflow-wrap:anywhere;word-break:break-word;font-size:12.5px;font-weight:550;min-width:0}
.cfdwb-callout{border-radius:14px;border:1px solid var(--cfd-line);padding:12px 14px;font-size:13px;line-height:1.65;color:var(--cfd-ink);background:var(--cfd-surface-2);display:flex;gap:10px;align-items:flex-start;min-width:0}
.cfdwb-callout.warn{border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft);color:var(--cfd-ink)}
.cfdwb-callout.danger{border-color:var(--cfd-red-line);background:var(--cfd-red-soft);color:var(--cfd-ink)}
.cfdwb-callout.info{border-color:var(--cfd-brand-line);background:var(--cfd-brand-soft);color:var(--cfd-ink)}
.cfdwb-callout.pass{border-color:var(--cfd-pass-line);background:var(--cfd-pass-soft);color:var(--cfd-ink)}
.cfdwb-callout .callout-ico{flex:0 0 auto;font-weight:800;line-height:1.5}
.cfdwb-callout.warn .callout-ico{color:var(--cfd-amber-ink)}
.cfdwb-callout.danger .callout-ico{color:var(--cfd-red-ink)}
.cfdwb-callout.info .callout-ico{color:var(--cfd-brand)}
.cfdwb-callout.pass .callout-ico{color:var(--cfd-pass-ink)}
.cfdwb-jobs-pill{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;border:1px solid var(--cfd-line-2);font-size:12px;font-weight:700;line-height:1.35;max-width:100%;white-space:normal;color:var(--cfd-ink-2);background:var(--cfd-surface-2)}
.cfdwb-jobs-pill .ico{font-size:11.5px;line-height:1;display:inline-flex;width:15px;height:15px;align-items:center;justify-content:center;border-radius:50%;flex:0 0 auto}
.cfdwb-jobs-pill.run{color:var(--cfd-brand);border-color:var(--cfd-brand-line);background:var(--cfd-brand-soft)}
.cfdwb-jobs-pill.run .ico{color:#fff;background:var(--cfd-brand-solid)}
.cfdwb-jobs-pill.ok{color:var(--cfd-green-ink);border-color:var(--cfd-green-line);background:var(--cfd-green-soft)}
.cfdwb-jobs-pill.diag{color:var(--cfd-amber-ink);border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft)}
.cfdwb-jobs-pill.warn{color:var(--cfd-amber-ink);border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft)}
.cfdwb-jobs-pill.danger{color:var(--cfd-red-ink);border-color:var(--cfd-red-line);background:var(--cfd-red-soft)}
.cfdwb-jobs-pill.neutral{color:var(--cfd-ink-2);border-color:var(--cfd-line-2);background:var(--cfd-surface-2)}
.cfdwb-jobs-pill.pass{color:var(--cfd-pass-ink);border-color:var(--cfd-pass-line);background:var(--cfd-pass-soft)}
.cfdwb-jobs-pill.violet{color:var(--cfd-violet-ink);border-color:var(--cfd-violet-line);background:var(--cfd-violet-soft)}
.cfdwb-jobs-badge{display:inline-flex;align-items:center;gap:5px;padding:3px 9px;border:1px solid var(--cfd-line-2);border-radius:8px;font-size:12px;font-weight:600;color:var(--cfd-ink-2);background:var(--cfd-surface-2);max-width:100%;line-height:1.4}
.cfdwb-jobs-badge.route-b{color:var(--cfd-brand);border-color:var(--cfd-brand-line);background:var(--cfd-brand-soft)}
.cfdwb-jobs-badge.final{color:var(--cfd-amber-ink);border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft)}
.cfdwb-jobs-badge.danger{color:var(--cfd-red-ink);border-color:var(--cfd-red-line);background:var(--cfd-red-soft)}
.cfdwb-badge-solid{display:inline-flex;align-items:center;padding:4px 10px;border-radius:999px;font-size:12px;font-weight:700;line-height:1.35;border:1px solid transparent}
.cfdwb-badge-solid.diag{color:#78350F;background:#FDE68A;border-color:#F6D08A}
.cfdwb-badge-solid.fail{color:#9F1239;background:#FECDD3;border-color:#FBC2CC}
.cfdwb-badge-solid.neutral{color:var(--cfd-ink-2);background:var(--cfd-surface-2);border-color:var(--cfd-line-2)}
.cfdwb-jobs-banner{border-radius:14px;border:1px solid var(--cfd-line-2);padding:12px 14px;display:flex;gap:10px;align-items:flex-start;font-size:13px;line-height:1.65;background:var(--cfd-surface);min-width:0;color:var(--cfd-ink)}
.cfdwb-jobs-banner .bar-icon{flex:0 0 auto;width:22px;height:22px;border-radius:999px;border:1.5px solid currentColor;display:inline-flex;align-items:center;justify-content:center;font-size:12px;font-weight:800;margin-top:1px}
.cfdwb-jobs-banner .bar-body{min-width:0;flex:1}
.cfdwb-jobs-banner .bar-title{font-weight:700;font-size:13.5px;line-height:1.5}
.cfdwb-jobs-banner .bar-desc{color:var(--cfd-ink-2);margin-top:3px;font-size:12.5px;line-height:1.65}
.cfdwb-jobs-banner.info{color:var(--cfd-brand);border-color:var(--cfd-brand-line);background:var(--cfd-brand-soft)}
.cfdwb-jobs-banner.info .bar-desc{color:var(--cfd-ink-2)}
.cfdwb-jobs-banner.warn,.cfdwb-jobs-banner.diag{color:var(--cfd-amber-ink);border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft)}
.cfdwb-jobs-banner.warn .bar-desc,.cfdwb-jobs-banner.diag .bar-desc{color:var(--cfd-ink)}
.cfdwb-jobs-banner.danger{color:var(--cfd-red-ink);border-color:var(--cfd-red-line);background:var(--cfd-red-soft)}
.cfdwb-jobs-banner.danger .bar-desc{color:var(--cfd-ink)}
.cfdwb-jobs-banner.ok{color:var(--cfd-green-ink);border-color:var(--cfd-green-line);background:var(--cfd-green-soft)}
.cfdwb-jobs-banner.ok .bar-desc{color:var(--cfd-ink)}
.cfdwb-jobs-banner.neutral{color:var(--cfd-ink-2);border-style:dashed}
.cfdwb-jobs-banner.stale{border-style:dashed;color:var(--cfd-amber-ink);border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft)}
.cfdwb-jobs-banner.stale .bar-desc{color:var(--cfd-ink)}
.cfdwb-jobs-banner strong{font-weight:700}
.cfdwb-jobs-errorbox{border:1px solid var(--cfd-red-line);border-radius:16px;padding:16px 18px;background:var(--cfd-red-soft);font-size:13px;line-height:1.65;color:var(--cfd-ink)}
.cfdwb-jobs-warnbox{border:1px solid var(--cfd-amber-line);border-radius:14px;padding:11px 13px;background:var(--cfd-amber-soft);font-size:12.5px;line-height:1.65;color:var(--cfd-ink)}
.cfdwb-jobs-copied{font-size:12px;color:var(--cfd-pass-ink);font-weight:650}
.cfdwb-jobs-opchip{display:inline-block;border:1px solid var(--cfd-line);border-radius:10px;padding:4px 9px;font-size:12px;font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;color:var(--cfd-ink-2);background:var(--cfd-surface-2);overflow-wrap:anywhere;line-height:1.5;max-width:100%}
.cfdwb-jobs-chiplist{display:flex;flex-wrap:wrap;gap:6px;margin-top:7px}
.cfdwb-jobs-caveatlist{margin:6px 0 0;padding-left:18px;display:flex;flex-direction:column;gap:5px;font-size:12.5px;line-height:1.65;color:var(--cfd-ink-2)}
.cfdwb-jobs-nextsteps{margin:6px 0 0;padding-left:20px;font-size:13px;line-height:1.7;color:var(--cfd-ink-2)}
.cfdwb-jobs-kv{display:grid;grid-template-columns:minmax(90px,38%) minmax(0,1fr);gap:2px 12px;font-size:12.5px;line-height:1.6;margin:0}
.cfdwb-jobs-kv dt{color:var(--cfd-ink-3);margin:0;padding:7px 0;border-bottom:1px solid var(--cfd-line)}
.cfdwb-jobs-kv dd{margin:0;color:var(--cfd-ink);overflow-wrap:anywhere;padding:7px 0;border-bottom:1px solid var(--cfd-line);font-weight:550}
.cfdwb-jobs-details{border-top:1px solid var(--cfd-line);padding-top:9px;margin-top:10px}
.cfdwb-jobs-details summary{cursor:pointer;font-size:12.5px;font-weight:600;color:var(--cfd-ink-2);min-height:34px;display:flex;align-items:center;gap:6px;border-radius:8px}
.cfdwb-jobs-details summary:hover{color:var(--cfd-brand)}
.cfdwb-jobs-details[open]>summary{color:var(--cfd-brand);margin-bottom:6px}
.cfdwb-jobs-log{background:var(--cfd-code-bg);border:1px solid var(--cfd-line);border-radius:12px;padding:12px 14px;margin:6px 0 0;max-height:320px;overflow:auto;font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;font-size:12px;line-height:1.65;white-space:pre-wrap;overflow-wrap:anywhere;color:var(--cfd-code-fg);scrollbar-width:thin}
`;

    const V2_CSS_B = `
.cfdwb-jobs-shell{display:flex;flex-direction:column;gap:14px;min-width:0}
.cfdwb-jobs-shell.is-busy{opacity:.78}
.cfdwb-jobs-split{display:flex;justify-content:space-between;gap:10px;align-items:flex-start;flex-wrap:wrap;min-width:0}
.cfdwb-jobs-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;min-width:0}
.cfdwb-jobs-muted{color:var(--cfd-ink-3);font-size:12.5px;line-height:1.6}
.cfdwb-jobs-h3{margin:0 0 8px;font-size:15.5px;font-weight:700;color:var(--cfd-ink);line-height:1.4}
.cfdwb-jobs-h4{margin:12px 0 6px;font-size:12.5px;font-weight:700;color:var(--cfd-ink);letter-spacing:.02em}
.cfdwb-jobs-small{font-size:12px;line-height:1.55}
.cfdwb-jobs-mono{font-family:"Cascadia Mono","Cascadia Code",Consolas,"Liberation Mono",monospace;font-variant-numeric:tabular-nums;overflow-wrap:anywhere;word-break:break-word;font-size:12px}
.cfdwb-listbar{display:flex;justify-content:space-between;align-items:center;gap:10px 14px;flex-wrap:wrap;min-width:0}
.cfdwb-brief{display:flex;align-items:flex-start;gap:9px;background:var(--cfd-brand-soft);border:1px solid var(--cfd-brand-line);color:var(--cfd-ink);border-radius:14px;padding:11px 14px;font-size:13px;line-height:1.65;flex:1 1 420px;min-width:0}
.cfdwb-brief .brief-ico{flex:0 0 auto;width:20px;height:20px;border-radius:50%;border:1.5px solid var(--cfd-brand);color:var(--cfd-brand);font-size:12px;font-weight:800;display:inline-flex;align-items:center;justify-content:center;margin-top:1px;font-family:Georgia,serif}
.cfdwb-brief strong{font-weight:700}
.cfdwb-listbar-right{display:flex;align-items:center;gap:8px;flex-wrap:wrap;flex:0 0 auto}
.cfdwb-filterbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:16px;padding:10px 12px;min-width:0;box-shadow:var(--cfd-shadow-card)}
.cfdwb-jobs-filterbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.cfdwb-jobs-chip{appearance:none;background:var(--cfd-surface);border:1px solid var(--cfd-line-2);border-radius:999px;padding:7px 13px;min-height:38px;color:var(--cfd-ink-2);font-size:12.5px;font-weight:600;cursor:pointer;display:inline-flex;align-items:center;gap:5px;line-height:1.25;white-space:nowrap}
.cfdwb-jobs-chip:hover{color:var(--cfd-ink);border-color:var(--cfd-brand)}
.cfdwb-jobs-chip[aria-pressed="true"]{border-color:var(--cfd-brand);color:var(--cfd-brand);background:var(--cfd-brand-soft);font-weight:750}
.cfdwb-jobs-chip:disabled{opacity:.55;cursor:not-allowed}
.cfdwb-solver-filter{display:inline-flex;gap:6px;flex-wrap:wrap;align-items:center;min-width:0}
.cfdwb-solver-badge{display:inline-flex;align-items:center;padding:3px 8px;border:1px solid var(--cfd-line-2);border-radius:8px;font-size:11.5px;font-weight:650;line-height:1.4;color:var(--cfd-ink-2);background:var(--cfd-surface-2);white-space:nowrap}
.cfdwb-solver-badge.is-starccm{color:var(--cfd-brand);border-color:var(--cfd-brand-line);background:var(--cfd-brand-soft)}
.cfdwb-jobs-input,.cfdwb-jobs-select{background:var(--cfd-input-bg);border:1px solid var(--cfd-line-2);border-radius:12px;color:var(--cfd-ink);padding:8px 12px;min-height:42px}
.cfdwb-section{display:flex;flex-direction:column;gap:10px;min-width:0}
.cfdwb-section-head{display:flex;justify-content:space-between;align-items:center;gap:8px 12px;flex-wrap:wrap;min-width:0;padding:0 2px}
.cfdwb-section-title-wrap{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0}
.cfdwb-section-dot{width:9px;height:9px;border-radius:50%;display:inline-block;flex:0 0 auto;background:var(--cfd-ink-3)}
.cfdwb-section-dot.run{background:var(--cfd-brand-solid)}
.cfdwb-section-dot.diag{background:var(--cfd-amber)}
.cfdwb-section-dot.danger{background:var(--cfd-red)}
.cfdwb-section-dot.neutral{background:var(--cfd-ink-3)}
.cfdwb-section-title{margin:0;font-size:15px;font-weight:750;color:var(--cfd-ink);line-height:1.35}
.cfdwb-section-count{display:inline-flex;align-items:center;justify-content:center;min-width:24px;height:22px;padding:0 8px;border-radius:999px;background:var(--cfd-surface-2);border:1px solid var(--cfd-line);font-size:11.5px;font-weight:750;color:var(--cfd-ink-2);font-variant-numeric:tabular-nums}
.cfdwb-section-note{font-size:12px;color:var(--cfd-ink-3);line-height:1.5}
.cfdwb-run-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr));gap:14px;align-items:start;min-width:0}
.cfdwb-job-stack{display:flex;flex-direction:column;gap:12px;min-width:0}
.cfdwb-run-card{position:relative;--run-solid:var(--cfd-run-a-solid);--run-ink:var(--cfd-run-a-ink);--run-soft:var(--cfd-run-a-soft);--run-line:var(--cfd-run-a-line);--run-tint:var(--cfd-run-a-tint);
  background:linear-gradient(180deg,var(--run-tint) 0%,var(--cfd-surface) 38%);border:1px solid var(--run-line);border-top:4px solid var(--run-solid);border-radius:20px;padding:18px 18px 14px;box-shadow:var(--cfd-shadow-card);display:flex;flex-direction:column;gap:11px;min-width:0;overflow:hidden}
.cfdwb-run-card.run-a{--run-solid:var(--cfd-run-a-solid);--run-ink:var(--cfd-run-a-ink);--run-soft:var(--cfd-run-a-soft);--run-line:var(--cfd-run-a-line);--run-tint:var(--cfd-run-a-tint)}
.cfdwb-run-card.run-b{--run-solid:var(--cfd-run-b-solid);--run-ink:var(--cfd-run-b-ink);--run-soft:var(--cfd-run-b-soft);--run-line:var(--cfd-run-b-line);--run-tint:var(--cfd-run-b-tint)}
.cfdwb-run-card.run-c{--run-solid:var(--cfd-run-c-solid);--run-ink:var(--cfd-run-c-ink);--run-soft:var(--cfd-run-c-soft);--run-line:var(--cfd-run-c-line);--run-tint:var(--cfd-run-c-tint)}
.cfdwb-run-card.tone-neutral{--run-solid:var(--cfd-line-2);--run-ink:var(--cfd-ink-2);--run-soft:var(--cfd-surface-2);--run-line:var(--cfd-line);--run-tint:var(--cfd-surface-2)}
.cfdwb-run-top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap;min-width:0}
.cfdwb-run-ident{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:750;color:var(--run-ink);letter-spacing:.01em}
.cfdwb-run-ident .ident-dot{width:8px;height:8px;border-radius:50%;background:var(--run-solid);display:inline-block}
.cfdwb-run-title{margin:0;font-size:19px;font-weight:750;line-height:1.35;color:var(--cfd-ink);letter-spacing:-.01em}
.cfdwb-run-sub{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:12px;color:var(--cfd-ink-3);line-height:1.55;min-width:0}
.cfdwb-run-sub .mono{font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;font-size:11.5px}
.cfdwb-run-progrow{display:flex;justify-content:space-between;align-items:flex-end;gap:12px 16px;flex-wrap:wrap;min-width:0}
.cfdwb-run-prog{display:flex;flex-direction:column;gap:2px;min-width:0}
.cfdwb-run-kick{font-size:12px;font-weight:650;color:var(--cfd-ink-3);line-height:1.45}
.cfdwb-run-big{display:flex;align-items:baseline;gap:4px;line-height:1.1;color:var(--cfd-ink)}
.cfdwb-run-num{font-size:32px;font-weight:780;letter-spacing:-.02em;color:var(--run-solid);font-variant-numeric:tabular-nums}
.cfdwb-run-target{font-size:14px;font-weight:650;color:var(--cfd-ink-3);font-variant-numeric:tabular-nums}
.cfdwb-run-meta{display:flex;flex-direction:column;gap:3px;align-items:flex-end;text-align:right;min-width:0;flex:1 1 150px}
.cfdwb-run-meta .meta-line{font-size:12px;color:var(--cfd-ink-2);line-height:1.5;font-weight:550}
.cfdwb-run-meta .meta-line strong{font-weight:750;color:var(--cfd-ink)}
.cfdwb-run-hb{display:inline-flex;align-items:center;gap:5px;font-size:12px;font-weight:600;line-height:1.5}
.cfdwb-run-hb .hb-dot{width:7px;height:7px;border-radius:50%;background:var(--cfd-ink-muted);display:inline-block}
.cfdwb-run-hb.fresh{color:var(--run-ink)}
.cfdwb-run-hb.fresh .hb-dot{background:var(--run-solid)}
.cfdwb-run-hb.stale{color:var(--cfd-amber-ink)}
.cfdwb-run-hb.stale .hb-dot{background:var(--cfd-amber)}
.cfdwb-jobs-progressline{height:8px;border-radius:999px;background:var(--cfd-track);overflow:hidden;border:0;width:100%}
.cfdwb-jobs-progressline>span{display:block;height:100%;border-radius:999px;background:var(--run-solid,var(--cfd-brand-solid))}
.cfdwb-jobs-progressline.is-indeterminate{background:repeating-linear-gradient(90deg,var(--cfd-track) 0 8px,transparent 8px 14px);border:1px dashed var(--cfd-line-2)}
.cfdwb-run-panel{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);gap:12px;border-top:1px solid var(--cfd-line);padding-top:12px;min-width:0}
.cfdwb-run-panel.is-single{grid-template-columns:minmax(0,1fr)}
.cfdwb-run-sparkbox{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:12px;padding:8px 10px 6px;min-width:0;display:flex;flex-direction:column;gap:2px}
.cfdwb-run-sparkbox .spark-cap{font-size:11px;color:var(--cfd-ink-3);font-weight:600;line-height:1.4}
.cfdwb-run-sparkbox .spark-empty{font-size:11.5px;color:var(--cfd-ink-3);line-height:1.55;padding:10px 0;text-align:center}
.cfdwb-run-metrics{display:flex;flex-direction:column;gap:5px;min-width:0}
.cfdwb-mini-metric{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:1px 8px;align-items:baseline;padding:4px 0;border-bottom:1px dashed var(--cfd-line);min-width:0}
.cfdwb-mini-metric:last-child{border-bottom:0}
.cfdwb-mini-metric .mm-name{font-size:11.5px;font-weight:600;color:var(--cfd-ink-2);display:inline-flex;align-items:center;gap:5px;min-width:0}
.cfdwb-mini-metric .mm-dot{width:7px;height:7px;border-radius:50%;display:inline-block;flex:0 0 auto;background:var(--cfd-ink-muted)}
.cfdwb-mini-metric .mm-val{font-size:12px;font-weight:750;color:var(--cfd-ink);font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;white-space:nowrap}
.cfdwb-mini-metric .mm-chg{grid-column:1/-1;font-size:11px;color:var(--cfd-ink-3);line-height:1.4}
.cfdwb-run-foot{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;border-top:1px solid var(--cfd-line);padding-top:9px;margin-top:1px;min-width:0}
.cfdwb-run-foot .run-time{font-size:11.5px;color:var(--cfd-ink-3);line-height:1.5}
.cfdwb-jobcard,.cfdwb-jobs-jobcard{position:relative;--accent:var(--cfd-line-2);background:var(--cfd-surface);border:1px solid var(--cfd-line);border-left:4px solid var(--accent);border-radius:18px;padding:18px 20px 14px 20px;box-shadow:var(--cfd-shadow-card);display:flex;flex-direction:column;gap:7px;min-width:0}
.cfdwb-jobcard.tone-diag,.cfdwb-jobcard.tone-warn,.cfdwb-jobs-jobcard.tone-diag,.cfdwb-jobs-jobcard.tone-warn{--accent:var(--cfd-amber)}
.cfdwb-jobcard.tone-danger,.cfdwb-jobs-jobcard.tone-danger{--accent:var(--cfd-red)}
.cfdwb-jobcard.tone-ok,.cfdwb-jobs-jobcard.tone-ok{--accent:var(--cfd-green)}
.cfdwb-jobcard.tone-neutral,.cfdwb-jobs-jobcard.tone-neutral{--accent:var(--cfd-line-2)}
.cfdwb-job-top{display:flex;justify-content:space-between;align-items:center;gap:8px 12px;flex-wrap:wrap;min-width:0}
.cfdwb-job-title{margin:2px 0 0;font-size:19px;font-weight:750;line-height:1.4;color:var(--cfd-ink);letter-spacing:-.01em}
.cfdwb-job-verdict{margin:0;font-size:14.5px;font-weight:550;line-height:1.65;color:var(--cfd-ink-2)}
.cfdwb-job-bottom{display:flex;justify-content:space-between;align-items:flex-end;gap:8px 16px;flex-wrap:wrap;margin-top:3px;min-width:0}
.cfdwb-job-facts{display:flex;flex-wrap:wrap;gap:3px 0;align-items:center;font-size:12px;color:var(--cfd-ink-3);line-height:1.6;min-width:0;flex:1 1 320px}
.cfdwb-job-fact{white-space:normal}
.cfdwb-job-fact+.cfdwb-job-fact::before{content:"·";margin:0 7px;color:var(--cfd-ink-muted)}
.cfdwb-job-side{display:flex;flex-direction:column;align-items:flex-end;gap:2px;min-width:0;margin-left:auto}
.cfdwb-job-time{font-size:11.5px;color:var(--cfd-ink-3);line-height:1.5}
.cfdwb-job-id{font-size:11.5px;color:var(--cfd-ink-3);font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;line-height:1.5;overflow-wrap:anywhere;text-align:right}
.cfdwb-state-card{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:20px;padding:18px;box-shadow:var(--cfd-shadow-card)}
.cfdwb-jobs-empty{padding:26px 16px;text-align:center;display:flex;flex-direction:column;align-items:center;gap:9px;color:var(--cfd-ink-3);font-size:13.5px;line-height:1.65}
.cfdwb-jobs-empty .empty-ico{width:44px;height:44px;border-radius:50%;border:1.5px dashed var(--cfd-line-2);display:flex;align-items:center;justify-content:center;font-size:18px;color:var(--cfd-ink-3);background:var(--cfd-surface-2)}
.cfdwb-jobs-empty strong{color:var(--cfd-ink);font-size:16px;font-weight:700}
.cfdwb-batch-panel{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:18px;padding:14px 16px;box-shadow:var(--cfd-shadow-card);display:flex;flex-direction:column;gap:9px;min-width:0}
.cfdwb-batch-head{display:flex;align-items:center;gap:6px 10px;flex-wrap:wrap;min-width:0}
.cfdwb-batch-title{margin:0;font-size:14.5px;font-weight:750;color:var(--cfd-ink);line-height:1.4}
.cfdwb-batch-sub{font-size:12px;color:var(--cfd-ink-3);line-height:1.55;min-width:0}
.cfdwb-batch-list{display:flex;flex-direction:column;gap:8px;min-width:0}
.cfdwb-batch-row{border:1px solid var(--cfd-line);border-radius:12px;padding:10px 12px;display:flex;flex-direction:column;gap:6px;min-width:0;background:var(--cfd-surface-2)}
.cfdwb-batch-row-top{display:flex;align-items:center;justify-content:space-between;gap:6px 10px;flex-wrap:wrap;min-width:0}
.cfdwb-batch-id{font-size:12px;color:var(--cfd-ink-2);overflow-wrap:anywhere;min-width:0}
.cfdwb-batch-pill{display:inline-flex;align-items:center;border:1px solid var(--cfd-line-2);border-radius:999px;padding:2px 9px;font-size:11.5px;font-weight:650;color:var(--cfd-ink-2);background:var(--cfd-surface);max-width:100%;overflow-wrap:anywhere}
.cfdwb-batch-pill.is-running{color:var(--cfd-brand);border-color:var(--cfd-brand-line);background:var(--cfd-brand-soft)}
.cfdwb-batch-pill.is-ok{color:var(--cfd-green);border-color:var(--cfd-green)}
.cfdwb-batch-pill.is-bad{color:var(--cfd-red);border-color:var(--cfd-red)}
.cfdwb-batch-pill.is-warn{color:var(--cfd-amber-ink);border-color:var(--cfd-amber)}
.cfdwb-batch-bar{height:8px;border-radius:999px;background:var(--cfd-track);overflow:hidden;border:0;width:100%}
.cfdwb-batch-bar>span{display:block;height:100%;border-radius:999px;background:var(--cfd-brand-solid)}
.cfdwb-batch-meta{display:flex;flex-wrap:wrap;gap:2px 10px;font-size:12px;color:var(--cfd-ink-3);line-height:1.55;min-width:0;overflow-wrap:anywhere}
.cfdwb-batch-meta b{color:var(--cfd-ink-2);font-weight:700}
.cfdwb-jobs-skel{height:60px;border-radius:14px;background:var(--cfd-surface-2);border:1px solid var(--cfd-line);position:relative;overflow:hidden}
.cfdwb-jobs-skel::after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,color-mix(in srgb,var(--cfd-surface) 65%,transparent),transparent);opacity:.6}
.cfdwb-skel-stack{display:flex;flex-direction:column;gap:10px}
.cfdwb-guide{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:16px;padding:6px 16px;box-shadow:var(--cfd-shadow-card);min-width:0}
.cfdwb-guide>summary{cursor:pointer;list-style:none;min-height:44px;display:flex;align-items:center;gap:8px;font-size:13px;font-weight:650;color:var(--cfd-ink-2);border-radius:10px}
.cfdwb-guide>summary::-webkit-details-marker{display:none}
.cfdwb-guide>summary::before{content:"▸";display:inline-block;font-size:12px;color:var(--cfd-brand);transition:transform .15s}
.cfdwb-guide[open]>summary::before{transform:rotate(90deg)}
.cfdwb-guide-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:14px;padding:4px 0 14px;min-width:0}
.cfdwb-guide-card{background:var(--cfd-surface-2);border:1px solid var(--cfd-line);border-radius:14px;padding:14px 16px;min-width:0}
.cfdwb-guide-card h3{margin:0 0 8px;font-size:14px;font-weight:700;color:var(--cfd-ink)}
.cfdwb-guide-card .cfdwb-jobs-muted{font-size:12.5px}
.cfdwb-run-route{border:1px solid var(--cfd-line);border-radius:12px;padding:10px 12px;margin-bottom:8px;background:var(--cfd-surface);min-width:0}
.cfdwb-run-route.future{border-style:dashed;opacity:.9}

/* Detail */
.cfdwb-crumbs{display:flex;justify-content:space-between;align-items:center;gap:8px 12px;flex-wrap:wrap;min-width:0}
.cfdwb-crumb-left{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0;font-size:12.5px;color:var(--cfd-ink-3)}
.cfdwb-crumb-left .crumb-sep{color:var(--cfd-ink-3)}
.cfdwb-crumb-left .crumb-now{color:var(--cfd-ink-2);font-weight:600;overflow-wrap:anywhere}
.cfdwb-crumb-right{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0}
.cfdwb-detail-head{display:flex;flex-direction:column;gap:7px;min-width:0;padding:2px 2px 0}
.cfdwb-detail-badges{display:flex;align-items:center;gap:7px;flex-wrap:wrap;min-width:0}
.cfdwb-detail-title{margin:0;font-size:32px;font-weight:780;line-height:1.22;letter-spacing:-.02em;color:var(--cfd-ink)}
.cfdwb-detail-goal{margin:0;font-size:13.5px;line-height:1.65;color:var(--cfd-ink-2)}
.cfdwb-jobs-head{display:flex;flex-direction:column;gap:7px;min-width:0}
.cfdwb-verdict{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(250px,.85fr);gap:18px;align-items:stretch;border:1px solid var(--cfd-amber-line);background:var(--cfd-hero-bg);border-radius:22px;padding:18px;box-shadow:var(--cfd-shadow-card);min-width:0}
.cfdwb-verdict.tone-warn,.cfdwb-verdict.tone-diag{border-color:var(--cfd-amber-line);background:var(--cfd-hero-bg)}
.cfdwb-verdict.tone-danger{border-color:var(--cfd-red-line);background:var(--cfd-hero-danger-bg)}
.cfdwb-verdict.tone-run{border-color:var(--cfd-brand-line);background:var(--cfd-hero-live-bg)}
.cfdwb-verdict.tone-ok{border-color:var(--cfd-green-line);background:var(--cfd-hero-ok-bg)}
.cfdwb-verdict.tone-neutral{border-color:var(--cfd-line);background:var(--cfd-hero-neutral-bg)}
.cfdwb-verdict-main{display:flex;flex-direction:column;gap:10px;min-width:0;padding:4px 2px}
.cfdwb-verdict-kicker{display:inline-flex;align-items:center;gap:7px;font-size:12px;font-weight:750;letter-spacing:.03em;color:var(--cfd-amber-ink);line-height:1.5}
.cfdwb-verdict.tone-danger .cfdwb-verdict-kicker{color:var(--cfd-red-ink)}
.cfdwb-verdict.tone-run .cfdwb-verdict-kicker{color:var(--cfd-brand)}
.cfdwb-verdict.tone-ok .cfdwb-verdict-kicker{color:var(--cfd-green-ink)}
.cfdwb-verdict.tone-neutral .cfdwb-verdict-kicker{color:var(--cfd-ink-3)}
.cfdwb-verdict-kicker .k-ico{width:20px;height:20px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;border:1.5px solid currentColor;font-size:11px;font-weight:800;flex:0 0 auto}
.cfdwb-verdict-title{margin:0;font-size:27px;font-weight:780;line-height:1.3;letter-spacing:-.015em;color:var(--cfd-ink)}
.cfdwb-verdict-desc{margin:0;font-size:14px;line-height:1.7;color:var(--cfd-ink-2)}
.cfdwb-use-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:9px;margin-top:3px;min-width:0}
.cfdwb-use{border:1px solid var(--cfd-pass-line);background:var(--cfd-pass-soft);border-radius:12px;padding:10px 12px;min-width:0}
.cfdwb-use.bad{border-color:var(--cfd-red-line);background:var(--cfd-red-soft)}
.cfdwb-use.neutral{border-color:var(--cfd-line);background:var(--cfd-surface-2)}
.cfdwb-use-label{display:flex;align-items:center;gap:6px;font-size:12px;font-weight:750;color:var(--cfd-pass-ink);margin-bottom:3px}
.cfdwb-use.bad .cfdwb-use-label{color:var(--cfd-red-ink)}
.cfdwb-use.neutral .cfdwb-use-label{color:var(--cfd-ink-2)}
.cfdwb-use-text{font-size:12.5px;line-height:1.65;color:var(--cfd-ink)}
.cfdwb-gradepanel{background:var(--cfd-grade-bg);color:#F8FAFF;border-radius:16px;padding:16px 17px;display:flex;flex-direction:column;gap:9px;min-width:0;box-shadow:inset 0 0 0 1px rgba(199,210,254,.14)}
.cfdwb-gradepanel.live{background:var(--cfd-grade-live-bg)}
.cfdwb-gradepanel.fail{background:var(--cfd-grade-fail-bg)}
.cfdwb-gradepanel.ok{background:var(--cfd-grade-ok-bg)}
.cfdwb-grade-kicker{font-size:11.5px;font-weight:750;letter-spacing:.07em;color:var(--cfd-grade-kicker);text-transform:uppercase;line-height:1.5}
.cfdwb-gradepanel.live .cfdwb-grade-kicker{color:var(--cfd-grade-live-kicker)}
.cfdwb-gradepanel.fail .cfdwb-grade-kicker{color:var(--cfd-grade-fail-kicker)}
.cfdwb-gradepanel.ok .cfdwb-grade-kicker{color:var(--cfd-grade-ok-kicker)}
.cfdwb-grade-title{margin:0;font-size:18px;font-weight:750;line-height:1.4;color:#F8FAFF}
.cfdwb-grade-stats{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:2px}
.cfdwb-grade-stat{background:rgba(255,255,255,.07);border:1px solid rgba(199,210,254,.16);border-radius:10px;padding:8px 10px;min-width:0}
.cfdwb-grade-stat.wide{grid-column:1/-1}
.cfdwb-grade-stat-label{font-size:11px;color:#B4BEDC;line-height:1.45;margin-bottom:2px}
.cfdwb-grade-stat-value{font-size:12.5px;font-weight:650;color:#F8FAFF;line-height:1.5;overflow-wrap:anywhere}
.cfdwb-grade-foot{font-size:11.5px;line-height:1.6;color:#D3DAF2;margin-top:auto}
.cfdwb-kpi-strip{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;min-width:0}
.cfdwb-kpi{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:16px;padding:12px 14px;min-width:0;display:flex;flex-direction:column;gap:3px;box-shadow:var(--cfd-shadow-card)}
.cfdwb-kpi .kpi-label{font-size:11.5px;font-weight:650;color:var(--cfd-ink-3);line-height:1.5}
.cfdwb-kpi .kpi-value{font-size:15px;font-weight:750;color:var(--cfd-ink);line-height:1.4;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.cfdwb-kpi .kpi-value.kpi-big{font-size:22px;letter-spacing:-.01em}
.cfdwb-kpi .kpi-sub{font-size:11.5px;color:var(--cfd-ink-3);line-height:1.55}
.cfdwb-detail-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(280px,340px);gap:16px;align-items:start;min-width:0}
.cfdwb-detail-main,.cfdwb-detail-side{display:flex;flex-direction:column;gap:14px;min-width:0}
.cfdwb-detail-side>.cfdwb-card,.cfdwb-detail-main>.cfdwb-card{padding:18px}
.cfdwb-detail-side .cfdwb-card-title,.cfdwb-detail-side .cfdwb-jobs-h3{font-size:14.5px}
.cfdwb-next{background:var(--cfd-next-bg);color:#F5F6FF;border-radius:20px;padding:18px 20px;display:grid;grid-template-columns:minmax(0,1fr) minmax(240px,.9fr);gap:14px 22px;align-items:center;min-width:0;box-shadow:var(--cfd-shadow-card)}
.cfdwb-next-main{min-width:0}
.cfdwb-next-kicker{display:inline-flex;align-items:center;gap:7px;font-size:12px;font-weight:750;letter-spacing:.04em;color:#FCD34D;margin-bottom:5px;line-height:1.5}
.cfdwb-next-title{margin:0 0 4px;font-size:18px;font-weight:750;color:#F5F6FF;line-height:1.4}
.cfdwb-next-desc{margin:0;font-size:12.5px;line-height:1.7;color:#C7CDF5}
.cfdwb-next-side{display:flex;flex-direction:column;gap:8px;min-width:0}
.cfdwb-next-quote{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.14);border-radius:12px;padding:10px 12px;font-size:12px;line-height:1.65;color:#E6E9FF;white-space:pre-wrap;overflow-wrap:anywhere;max-height:130px;overflow:auto;scrollbar-width:thin}
.cfdwb-next-actions{display:flex;align-items:center;gap:9px;flex-wrap:wrap;min-width:0}
.cfdwb-next .cfdwb-jobs-btn{background:#F8FAFF;border-color:#F8FAFF;color:#312E81;font-weight:700}
.cfdwb-next .cfdwb-jobs-btn:hover:not(:disabled){background:#FFFFFF;color:#312E81;border-color:#FFFFFF}
.cfdwb-next .cfdwb-jobs-copied{color:#A5F3FC}
.cfdwb-next-hint{font-size:11.5px;color:#B9C0EE;line-height:1.5}

/* Charts, live panel and timeline */
.cfdwb-live-panel{border-color:var(--cfd-brand-line);background:linear-gradient(180deg,var(--cfd-hero-live-bg) 0%,var(--cfd-surface) 22%)}
.cfdwb-live-head{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap;margin-bottom:8px}
.cfdwb-live-title{display:flex;align-items:center;gap:8px;margin:0;font-size:16px;font-weight:750;color:var(--cfd-ink);line-height:1.4}
.cfdwb-live-title .lt-ico{width:28px;height:28px;border-radius:9px;display:inline-flex;align-items:center;justify-content:center;background:var(--cfd-brand-soft);color:var(--cfd-brand);flex:0 0 auto}
.cfdwb-live-badges{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.cfdwb-live-intro{margin:0 0 12px;font-size:12.5px;line-height:1.65;color:var(--cfd-ink-2)}
.cfdwb-live-grid{display:grid;grid-template-columns:minmax(0,1.08fr) minmax(0,1fr);gap:16px;align-items:start;min-width:0}
.cfdwb-live-grid.single{grid-template-columns:minmax(0,1fr)}
.cfdwb-live-col{min-width:0;display:flex;flex-direction:column;gap:8px}
.cfdwb-live-col-title{margin:0;font-size:12.5px;font-weight:700;color:var(--cfd-ink-2);line-height:1.5;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.cfdwb-live-col-title .frozen-tag{font-size:11px;font-weight:600;color:var(--cfd-ink-3);border:1px solid var(--cfd-line);background:var(--cfd-surface-2);padding:1px 7px;border-radius:999px}
.cfdwb-res-chart-box{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:14px;padding:8px 10px 6px;min-width:0;overflow:hidden}
.cfdwb-force-history-block{margin-top:2px;display:flex;flex-direction:column;gap:6px;min-width:0}
.cfdwb-force-chart{width:100%;height:auto;display:block;overflow:visible}
.cfdwb-force-chart text{fill:var(--cfd-chart-axis);font-size:11px;font-family:"Segoe UI","Noto Sans SC",sans-serif}
.cfdwb-field-watch-block{margin-top:14px;padding-top:12px;border-top:1px dashed var(--cfd-line);display:flex;flex-direction:column;gap:8px;min-width:0}
.cfdwb-field-selects{display:flex;gap:10px;flex-wrap:wrap;align-items:center;min-width:0}
.cfdwb-field-select{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;color:var(--cfd-ink-2);min-width:0;max-width:100%}
.cfdwb-field-select select{max-width:100%;min-height:30px;border:1px solid var(--cfd-line-2);border-radius:9px;background:var(--cfd-surface);color:var(--cfd-ink);font:inherit;font-size:12px;padding:3px 8px;cursor:pointer}
.cfdwb-field-select select:focus-visible{outline:2px solid var(--cfd-brand);outline-offset:2px}
.cfdwb-field-chips{display:flex;gap:6px;flex-wrap:wrap;min-width:0}
.cfdwb-field-chip{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;max-width:100%;padding:4px 9px;border-radius:10px;border:1px solid var(--cfd-line);background:var(--cfd-surface-2);font-size:12px;line-height:1.5;color:var(--cfd-ink);overflow-wrap:anywhere}
.cfdwb-field-chip-val{font-variant-numeric:tabular-nums;font-weight:650;color:var(--cfd-ink)}
.cfdwb-field-chip-at{font-size:11px;color:var(--cfd-ink-3);font-variant-numeric:tabular-nums}
.cfdwb-field-errors{font-size:12px;line-height:1.6;color:var(--cfd-amber-ink);overflow-wrap:anywhere}
.cfdwb-force-chart .axis{stroke:var(--cfd-chart-axis);stroke-width:1;opacity:.55}
.cfdwb-force-chart .grid{stroke:var(--cfd-chart-grid);stroke-width:1;stroke-dasharray:2 5}
.cfdwb-force-chart polyline{fill:none;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round}
.cfdwb-force-chart circle{stroke:var(--cfd-surface);stroke-width:1.4}
.cfdwb-force-chart .force-dot{stroke:var(--cfd-surface);stroke-width:1.2}
.cfdwb-jobs-chart{width:100%;height:auto;display:block;overflow:visible}
.cfdwb-jobs-chart text{fill:var(--cfd-chart-axis);font-size:11px;font-family:"Segoe UI","Noto Sans SC",sans-serif}
.cfdwb-jobs-chart .axis{stroke:var(--cfd-chart-axis);stroke-width:1;opacity:.55}
.cfdwb-jobs-chart .grid{stroke:var(--cfd-chart-grid);stroke-width:1;stroke-dasharray:2 5}
.cfdwb-jobs-chart .pending-rect{fill:var(--cfd-chart-pending);stroke:none}
.cfdwb-jobs-chart .pending-line{stroke:var(--cfd-line-2);stroke-width:1;stroke-dasharray:3 4}
.cfdwb-jobs-chart polyline{fill:none;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round}
.cfdwb-jobs-chart circle{stroke:var(--cfd-surface);stroke-width:1.4}
.cfdwb-jobs-chart .series-continuity{stroke:var(--cfd-c-continuity)} .cfdwb-jobs-chart .dot-continuity{fill:var(--cfd-c-continuity)}
.cfdwb-jobs-chart .series-energy{stroke:var(--cfd-c-energy)} .cfdwb-jobs-chart .dot-energy{fill:var(--cfd-c-energy)}
.cfdwb-jobs-chart .series-xvel{stroke:var(--cfd-c-xvel)} .cfdwb-jobs-chart .dot-xvel{fill:var(--cfd-c-xvel)}
.cfdwb-jobs-chart .series-yvel{stroke:var(--cfd-c-yvel)} .cfdwb-jobs-chart .dot-yvel{fill:var(--cfd-c-yvel)}
.cfdwb-jobs-chart .series-zvel{stroke:var(--cfd-c-zvel)} .cfdwb-jobs-chart .dot-zvel{fill:var(--cfd-c-zvel)}
.cfdwb-jobs-chart .series-nut{stroke:var(--cfd-c-nut)} .cfdwb-jobs-chart .dot-nut{fill:var(--cfd-c-nut)}
.cfdwb-jobs-chart .series-tke{stroke:var(--cfd-c-energy)} .cfdwb-jobs-chart .dot-tke{fill:var(--cfd-c-energy)}
.cfdwb-jobs-chart .series-sdr{stroke:var(--cfd-c-nut)} .cfdwb-jobs-chart .dot-sdr{fill:var(--cfd-c-nut)}
.cfdwb-jobs-chart .series-k{stroke:var(--cfd-c-energy)} .cfdwb-jobs-chart .dot-k{fill:var(--cfd-c-energy)}
.cfdwb-jobs-chart .series-epsilon{stroke:var(--cfd-c-nut)} .cfdwb-jobs-chart .dot-epsilon{fill:var(--cfd-c-nut)}
.cfdwb-jobs-chart .series-other{stroke:var(--cfd-c-other)} .cfdwb-jobs-chart .dot-other{fill:var(--cfd-c-other)}
.cfdwb-chart-caption{font-size:11.5px;line-height:1.6;color:var(--cfd-ink-3)}
.cfdwb-res-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr));gap:7px 10px;margin-top:10px;min-width:0}
.cfdwb-res-item{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:2px 7px;align-items:center;background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:10px;padding:6px 9px;min-width:0}
.cfdwb-res-item .ri-dot{width:8px;height:8px;border-radius:50%;display:inline-block;background:var(--cfd-c-other)}
.cfdwb-res-item .ri-name{font-size:11.5px;font-weight:600;color:var(--cfd-ink-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cfdwb-res-item .ri-val{font-size:12px;font-weight:750;color:var(--cfd-ink);font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;white-space:nowrap}
.cfdwb-res-item.ri-continuity .ri-dot{background:var(--cfd-c-continuity)} .cfdwb-res-item.ri-energy .ri-dot{background:var(--cfd-c-energy)}
.cfdwb-res-item.ri-xvel .ri-dot{background:var(--cfd-c-xvel)} .cfdwb-res-item.ri-yvel .ri-dot{background:var(--cfd-c-yvel)}
.cfdwb-res-item.ri-zvel .ri-dot{background:var(--cfd-c-zvel)} .cfdwb-res-item.ri-nut .ri-dot{background:var(--cfd-c-nut)}
.cfdwb-res-item.ri-tke .ri-dot{background:var(--cfd-c-energy)} .cfdwb-res-item.ri-sdr .ri-dot{background:var(--cfd-c-nut)}
.cfdwb-res-item.ri-k .ri-dot{background:var(--cfd-c-energy)} .cfdwb-res-item.ri-epsilon .ri-dot{background:var(--cfd-c-nut)}
.cfdwb-trend-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,150px),1fr));gap:9px;min-width:0}
.cfdwb-trend-card{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:14px;padding:10px 11px 8px;display:flex;flex-direction:column;gap:3px;min-width:0}
.cfdwb-trend-head{display:flex;align-items:center;gap:5px;font-size:11.5px;font-weight:650;color:var(--cfd-ink-2);line-height:1.45}
.cfdwb-trend-head .tdot{width:7px;height:7px;border-radius:50%;display:inline-block;flex:0 0 auto;background:var(--cfd-ink-muted)}
.cfdwb-trend-card.t-force .tdot{background:var(--cfd-c-force)} .cfdwb-trend-card.t-moment .tdot{background:var(--cfd-c-moment)} .cfdwb-trend-card.t-coef .tdot{background:var(--cfd-c-coef)}
.cfdwb-trend-val{font-size:16px;font-weight:780;color:var(--cfd-ink);line-height:1.35;font-variant-numeric:tabular-nums;letter-spacing:-.01em;overflow-wrap:anywhere}
.cfdwb-trend-val.missing{font-size:13px;font-weight:600;color:var(--cfd-ink-3)}
.cfdwb-trend-change{font-size:11.5px;font-weight:600;color:var(--cfd-ink-3);line-height:1.45}
.cfdwb-spark{width:100%;height:auto;display:block;margin-top:3px}
.cfdwb-spark polyline{fill:none;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round}
.cfdwb-spark circle{stroke:var(--cfd-surface);stroke-width:1.5}
.cfdwb-spark.s-force polyline{stroke:var(--cfd-c-force)} .cfdwb-spark.s-force circle{fill:var(--cfd-c-force)}
.cfdwb-spark.s-moment polyline{stroke:var(--cfd-c-moment)} .cfdwb-spark.s-moment circle{fill:var(--cfd-c-moment)}
.cfdwb-spark.s-coef polyline{stroke:var(--cfd-c-coef)} .cfdwb-spark.s-coef circle{fill:var(--cfd-c-coef)}
.cfdwb-spark.s-residual polyline{stroke:var(--run-solid,var(--cfd-brand-solid))} .cfdwb-spark.s-residual circle{fill:var(--run-solid,var(--cfd-brand-solid))}
.cfdwb-live-trend-note{font-size:11.5px;line-height:1.6;color:var(--cfd-ink-3);margin-top:2px}
.cfdwb-live-empty{border:1px dashed var(--cfd-line-2);border-radius:12px;padding:14px 12px;text-align:center;font-size:12.5px;line-height:1.65;color:var(--cfd-ink-3);background:var(--cfd-surface-2)}
.cfdwb-live-notice{margin-top:12px;border:1px solid var(--cfd-amber-line);background:var(--cfd-amber-soft);border-radius:12px;padding:10px 12px;display:flex;gap:8px;align-items:flex-start;font-size:12.5px;font-weight:600;line-height:1.65;color:var(--cfd-ink)}
.cfdwb-live-notice .ln-ico{flex:0 0 auto;width:20px;height:20px;border-radius:50%;background:var(--cfd-amber-ink);color:var(--cfd-surface);display:inline-flex;align-items:center;justify-content:center;font-size:11px;font-weight:800;margin-top:1px}
.cfdwb-force-block{margin-top:12px;border-top:1px solid var(--cfd-line);padding-top:10px;min-width:0}
.cfdwb-force-block .cfdwb-jobs-h4{margin-top:0}
.cfdwb-jobs-timeline{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:2px}
.cfdwb-jobs-stage{display:grid;grid-template-columns:28px minmax(0,1fr) auto;gap:10px;padding:9px 8px;border-radius:11px;align-items:flex-start;border:1px solid transparent;min-width:0}
.cfdwb-jobs-stage.is-current{background:var(--cfd-surface-2);border-color:var(--cfd-line)}
.cfdwb-jobs-stage .st-ico{width:24px;height:24px;border-radius:50%;display:flex;align-items:center;justify-content:center;border:1.5px solid var(--cfd-line-2);font-size:11.5px;font-weight:800;line-height:1;color:var(--cfd-ink-3);box-sizing:border-box;background:var(--cfd-surface)}
.cfdwb-jobs-stage.st-done .st-ico{color:var(--cfd-pass-ink);border-color:var(--cfd-pass-line);background:var(--cfd-pass-soft)}
.cfdwb-jobs-stage.st-running .st-ico{color:#fff;border-color:var(--cfd-brand-solid);background:var(--cfd-brand-solid)}
.cfdwb-jobs-stage.st-failed .st-ico{color:var(--cfd-red-ink);border-color:var(--cfd-red);background:var(--cfd-red-soft)}
.cfdwb-jobs-stage.st-warning .st-ico,.cfdwb-jobs-stage.st-pending .st-ico{color:var(--cfd-amber-ink);border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft)}
.cfdwb-jobs-stage.st-not_run .st-ico,.cfdwb-jobs-stage.st-skipped .st-ico,.cfdwb-jobs-stage.st-unknown .st-ico{border-style:dashed;color:var(--cfd-ink-3);background:transparent}
.cfdwb-jobs-stage.st-not_run .st-title{color:var(--cfd-ink-3)}
.cfdwb-jobs-stage .st-title{font-size:13px;font-weight:700;line-height:1.5;color:var(--cfd-ink)}
.cfdwb-jobs-stage .st-desc{font-size:12px;color:var(--cfd-ink-3);line-height:1.6;margin-top:1px}
.cfdwb-jobs-stage .st-side{font-size:11.5px;color:var(--cfd-ink-3);text-align:right;line-height:1.55;white-space:nowrap;font-variant-numeric:tabular-nums}
.cfdwb-jobs-stage.is-current .st-title{color:var(--cfd-brand)}
.cfdwb-jobs-stage.is-failed .st-error{border:1px solid var(--cfd-red-line);background:var(--cfd-red-soft);border-radius:8px;padding:6px 8px;margin-top:5px;font-size:12px;color:var(--cfd-red-ink);line-height:1.55}
.cfdwb-jobs-segbar{display:flex;height:10px;border-radius:999px;overflow:hidden;background:var(--cfd-track);gap:1px}
.cfdwb-jobs-segbar>span{display:block;min-width:2px}
.cfdwb-jobs-segbar .seg-completed{background:var(--cfd-pass)}
.cfdwb-jobs-segbar .seg-running{background:var(--cfd-brand-solid)}
.cfdwb-jobs-segbar .seg-pending{background:var(--cfd-ink-muted);opacity:.55}
.cfdwb-jobs-segbar .seg-failed{background:var(--cfd-red)}
.cfdwb-jobs-segbar .seg-cancelled{background:var(--cfd-ink-3);opacity:.55}
.cfdwb-jobs-legend{display:flex;flex-wrap:wrap;gap:6px 12px;font-size:12px;color:var(--cfd-ink-3);line-height:1.55}
.cfdwb-jobs-legend .dot{display:inline-block;width:8px;height:8px;border-radius:999px;margin-right:4px}
.cfdwb-jobs-artrow{display:flex;gap:8px;align-items:flex-start;justify-content:space-between;padding:10px 0;border-top:1px solid var(--cfd-line);font-size:12.5px;line-height:1.55;min-width:0}
.cfdwb-jobs-artrow:first-child{border-top:0;padding-top:0}
.cfdwb-jobs-artmeta{display:flex;flex-direction:column;gap:3px;min-width:0}
.cfdwb-jobs-kbresults{max-height:520px;overflow:auto;padding-right:4px;scrollbar-width:thin}
.cfdwb-jobs-pulse{animation:cfdwbPulse 1.7s ease-in-out infinite}
@keyframes cfdwbPulse{0%,100%{opacity:1}50%{opacity:.45}}
/* Per-task focus metrics (read-only additive cards/summary; no status-green is used here) */
.cfdwb-focus-summary{border:1px solid var(--cfd-line);background:var(--cfd-surface);border-radius:16px;padding:12px 16px;display:flex;flex-direction:column;gap:7px;min-width:0;box-shadow:var(--cfd-shadow-card)}
.cfdwb-focus-summary-head{display:flex;align-items:baseline;gap:5px 10px;flex-wrap:wrap;min-width:0}
.cfdwb-focus-summary-title{font-size:13.5px;font-weight:750;color:var(--cfd-ink);line-height:1.45;white-space:nowrap}
.cfdwb-focus-summary-note{font-size:11.5px;color:var(--cfd-ink-3);line-height:1.5;min-width:0;overflow-wrap:anywhere}
.cfdwb-focus-summary-head .cfdwb-focus-summary-note{flex:1 1 260px}
.cfdwb-focus-summary-list{display:flex;flex-direction:column;gap:5px;min-width:0}
.cfdwb-focus-sum-item{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 9px;min-width:0;padding-top:5px;border-top:1px dashed var(--cfd-line)}
.cfdwb-focus-sum-item:first-child{border-top:0;padding-top:0}
.cfdwb-focus-sum-dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--cfd-ink-muted);flex:0 0 auto;margin-right:5px}
.cfdwb-focus-sum-dot.tone-run{background:var(--cfd-brand-solid)}
.cfdwb-focus-sum-dot.tone-warn,.cfdwb-focus-sum-dot.tone-diag{background:var(--cfd-amber)}
.cfdwb-focus-sum-dot.tone-danger{background:var(--cfd-red)}
.cfdwb-focus-sum-name{font-size:12.5px;font-weight:680;color:var(--cfd-ink);line-height:1.5;min-width:0;flex:0 1 auto;overflow-wrap:anywhere}
.cfdwb-focus-sum-metrics{display:flex;flex-wrap:wrap;gap:2px 10px;min-width:0;flex:1 1 240px}
.cfdwb-focus-sum-metric{font-size:11.5px;line-height:1.55;color:var(--cfd-ink-2);min-width:0;overflow-wrap:anywhere}
.cfdwb-focus-sum-metric b{font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;font-weight:700;color:var(--cfd-ink);font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.cfdwb-focus-sum-metric .cfdwb-focus-sum-stage{color:var(--cfd-ink-3);margin-left:3px}
.cfdwb-focus-sum-metric.is-missing{color:var(--cfd-ink-3)}
.cfdwb-focus-box{display:flex;flex-direction:column;gap:6px;min-width:0;border-top:1px solid var(--cfd-line);padding-top:10px;margin-top:1px}
.cfdwb-jobcard .cfdwb-focus-box,.cfdwb-jobs-jobcard .cfdwb-focus-box{border-top:1px dashed var(--cfd-line);margin-top:2px;padding-top:9px}
.cfdwb-run-panel .cfdwb-focus-box{border-top:0;padding-top:0;margin-top:0;gap:5px}
.cfdwb-focus-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 8px;min-width:0}
.cfdwb-focus-title{font-size:12px;font-weight:750;color:var(--cfd-ink-2);line-height:1.5}
.cfdwb-focus-source{font-size:11px;color:var(--cfd-ink-3);line-height:1.5;min-width:0;overflow-wrap:anywhere}
.cfdwb-focus-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,128px),1fr));gap:6px;min-width:0}
.cfdwb-focus-item{display:flex;flex-direction:column;gap:1px;min-width:0;padding:6px 9px 7px;border:1px solid var(--cfd-line);border-radius:11px;background:var(--cfd-surface-2)}
.cfdwb-run-card .cfdwb-focus-item{background:var(--cfd-surface);padding:5px 8px 6px}
.cfdwb-focus-item.is-missing{border-style:dashed;background:var(--cfd-surface)}
.cfdwb-focus-label{font-size:11.5px;font-weight:650;color:var(--cfd-ink-2);line-height:1.45;overflow-wrap:anywhere;display:flex;align-items:center;gap:5px;min-width:0}
.cfdwb-focus-dot{width:6px;height:6px;border-radius:50%;background:var(--cfd-ink-muted);flex:0 0 auto}
.cfdwb-focus-item.cat-residual .cfdwb-focus-dot{background:var(--cfd-c-continuity)}
.cfdwb-focus-item.cat-force .cfdwb-focus-dot{background:var(--cfd-c-force)}
.cfdwb-focus-item.cat-moment .cfdwb-focus-dot{background:var(--cfd-c-moment)}
.cfdwb-focus-item.cat-coefficient .cfdwb-focus-dot{background:var(--cfd-c-coef)}
.cfdwb-focus-value{font-size:13px;font-weight:750;color:var(--cfd-ink);font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;line-height:1.5;overflow-wrap:anywhere;word-break:break-word;font-variant-numeric:tabular-nums;min-width:0}
.cfdwb-focus-item.is-missing .cfdwb-focus-value{font-family:inherit;font-weight:650;font-size:12px;color:var(--cfd-ink-3)}
.cfdwb-focus-unit{font-size:11px;font-weight:600;color:var(--cfd-ink-3);margin-left:0;font-family:inherit;white-space:nowrap}
.cfdwb-focus-stage{font-size:10.5px;color:var(--cfd-ink-3);line-height:1.45;overflow-wrap:anywhere}
.cfdwb-focus-item.is-missing .cfdwb-focus-stage{font-style:italic}
.cfdwb-focus-area{display:flex;flex-direction:column;gap:6px;min-width:0}
.cfdwb-focus-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0}
.cfdwb-focus-action-hint{font-size:11px;color:var(--cfd-ink-3);line-height:1.5;overflow-wrap:anywhere}
.cfdwb-focus-saved{font-size:12px;font-weight:650;color:var(--cfd-ink-2);border:1px solid var(--cfd-line);border-radius:9px;padding:6px 9px;background:var(--cfd-surface-2);line-height:1.5;overflow-wrap:anywhere}
.cfdwb-focus-panel{border:1px solid var(--cfd-line-2);border-radius:12px;background:var(--cfd-surface);padding:11px 12px;display:flex;flex-direction:column;gap:8px;min-width:0;box-shadow:var(--cfd-shadow-card)}
.cfdwb-focus-panel:focus{outline:2px solid var(--cfd-brand);outline-offset:2px}
.cfdwb-focus-panel-head{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;flex-wrap:wrap;min-width:0}
.cfdwb-focus-panel-title{margin:0;font-size:13px;font-weight:750;color:var(--cfd-ink);line-height:1.45;overflow-wrap:anywhere}
.cfdwb-focus-panel-desc{margin:3px 0 0;font-size:11.5px;color:var(--cfd-ink-3);line-height:1.55;overflow-wrap:anywhere}
.cfdwb-focus-panel-note{font-size:11.5px;color:var(--cfd-ink-3);line-height:1.55;overflow-wrap:anywhere}
.cfdwb-focus-panel-error{font-size:12px;color:var(--cfd-red-ink);background:var(--cfd-red-soft);border:1px solid var(--cfd-red-line);border-radius:8px;padding:6px 9px;line-height:1.5;overflow-wrap:anywhere}
.cfdwb-focus-options-hint,.cfdwb-focus-selected{font-size:11.5px;color:var(--cfd-ink-2);line-height:1.55}
.cfdwb-focus-options{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr));gap:5px;max-height:260px;overflow:auto;padding:2px;scrollbar-width:thin}
.cfdwb-focus-option{display:flex;align-items:flex-start;gap:6px;border:1px solid var(--cfd-line);border-radius:9px;padding:6px 8px;background:var(--cfd-surface-2);cursor:pointer;min-width:0;line-height:1.4}
.cfdwb-focus-option:hover{border-color:var(--cfd-brand)}
.cfdwb-focus-option.is-selected{border-color:var(--cfd-brand);background:var(--cfd-brand-soft)}
.cfdwb-focus-option.is-disabled{opacity:.55;cursor:not-allowed}
.cfdwb-focus-option input{flex:0 0 auto;margin:2px 0 0;accent-color:var(--cfd-brand)}
.cfdwb-focus-option-text{display:flex;flex-direction:column;gap:1px;min-width:0}
.cfdwb-focus-option-text strong{font-size:12px;font-weight:680;color:var(--cfd-ink);overflow-wrap:anywhere}
.cfdwb-focus-option-meta{font-size:10.5px;color:var(--cfd-ink-3);overflow-wrap:anywhere}
.cfdwb-focus-note-label{font-size:11.5px;font-weight:650;color:var(--cfd-ink-2);line-height:1.45}
.cfdwb-focus-note{width:100%;box-sizing:border-box;min-height:52px;border:1px solid var(--cfd-line-2);border-radius:9px;background:var(--cfd-surface-2);color:var(--cfd-ink);padding:7px 9px;font:inherit;font-size:12px;line-height:1.5;resize:vertical}
.cfdwb-focus-note:focus{outline:2px solid var(--cfd-brand);outline-offset:1px}
.cfdwb-focus-panel-actions{display:flex;justify-content:flex-end;gap:7px;flex-wrap:wrap}
/* Default field slices (read-only; only real backend PNG URLs) */
.cfdwb-field-slices-block{margin-top:12px;min-width:0}
.cfdwb-slices{border:1px solid var(--cfd-line);border-radius:12px;background:var(--cfd-surface-2);min-width:0;overflow:hidden}
.cfdwb-slices-empty{padding:9px 11px;display:flex;flex-direction:column;gap:4px}
.cfdwb-slices-summary{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;padding:9px 11px;cursor:pointer;font-size:12.5px;font-weight:700;color:var(--cfd-ink);line-height:1.5;list-style-position:inside}
.cfdwb-slices-summary-static{font-size:12.5px;font-weight:700;color:var(--cfd-ink);line-height:1.5;overflow-wrap:anywhere}
.cfdwb-slices-summary-text{min-width:0;overflow-wrap:anywhere}
.cfdwb-slices-toggle-hint{font-size:11px;font-weight:600;color:var(--cfd-ink-3);white-space:nowrap}
.cfdwb-slices-close-hint{display:none}
.cfdwb-slices[open] .cfdwb-slices-open-hint{display:none}
.cfdwb-slices[open] .cfdwb-slices-close-hint{display:inline}
.cfdwb-slices-empty-reason{font-size:12px;color:var(--cfd-ink-3);line-height:1.6;overflow-wrap:anywhere}
.cfdwb-slices-body{padding:0 11px 11px;display:flex;flex-direction:column;gap:10px;min-width:0}
.cfdwb-slice-card{border-top:1px dashed var(--cfd-line);padding-top:9px;min-width:0}
.cfdwb-slice-title{margin:0 0 7px;font-size:12px;font-weight:700;color:var(--cfd-ink-2);line-height:1.5;overflow-wrap:anywhere}
.cfdwb-slice-status{font-weight:600;color:var(--cfd-ink-3)}
.cfdwb-slice-reason{font-size:11.5px;color:var(--cfd-ink-3);line-height:1.55;margin-bottom:6px;overflow-wrap:anywhere}
.cfdwb-slice-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:9px;min-width:0}
.cfdwb-slice-figure{margin:0;border:1px solid var(--cfd-line);border-radius:10px;background:var(--cfd-surface);padding:7px;display:flex;flex-direction:column;gap:6px;min-width:0}
.cfdwb-slice-img{display:block;width:100%;height:auto;border-radius:7px;border:1px solid var(--cfd-line);background:var(--cfd-surface-2)}
.cfdwb-slice-fallback{min-height:96px;display:flex;align-items:center;justify-content:center;text-align:center;padding:12px;border:1px dashed var(--cfd-line-2);border-radius:7px;background:var(--cfd-surface-2);font-size:12px;color:var(--cfd-ink-3);line-height:1.55;overflow-wrap:anywhere}
.cfdwb-slice-caption{font-size:11px;color:var(--cfd-ink-3);line-height:1.5;overflow-wrap:anywhere}
.cfdwb-slice-caption strong{color:var(--cfd-ink-2);font-weight:700}
.cfdwb-slices-note{font-size:11px;color:var(--cfd-ink-3);line-height:1.55;overflow-wrap:anywhere}
.cfdwb-detail-focus{margin:0 0 12px;padding:10px 12px;border:1px solid var(--cfd-line);border-radius:12px;background:var(--cfd-surface-2);min-width:0}
`;

    const V2_CSS_C = `
.cfdwb-root[data-cfd-theme="dark"] .cfdwb-badge-solid.diag{color:#FEF3C7;background:#36270D;border-color:#654813}
.cfdwb-root[data-cfd-theme="dark"] .cfdwb-badge-solid.fail{color:#FFE4E6;background:#361523;border-color:#6A2A3D}
.cfdwb-offline{background:var(--cfd-surface);border:1px solid var(--cfd-red-line);border-radius:18px;padding:16px 18px;box-shadow:var(--cfd-shadow-card);min-width:0}
.cfdwb-offline-head{display:flex;align-items:center;gap:8px;font-weight:750;font-size:14.5px;color:var(--cfd-red-ink);margin-bottom:4px}
.cfdwb-offline .cfdwb-jobs-errorbox{border:0;background:transparent;padding:0}
.cfdwb-archive-actions{display:flex;justify-content:flex-end;flex-wrap:wrap;gap:8px}
.cfdwb-toggle-btn{appearance:none;width:100%;background:var(--cfd-surface);border:1px solid var(--cfd-line-2);border-radius:14px;padding:12px 16px;min-height:48px;display:flex;align-items:center;justify-content:space-between;gap:10px;text-align:left;font-size:13.5px;font-weight:650;color:var(--cfd-ink);cursor:pointer;box-shadow:var(--cfd-shadow-card);line-height:1.5}
.cfdwb-toggle-btn:hover{border-color:var(--cfd-brand);color:var(--cfd-brand)}
.cfdwb-toggle-btn .toggle-arrow{transition:transform .15s;color:var(--cfd-brand);flex:0 0 auto;font-size:15px}
.cfdwb-toggle-btn[aria-expanded="true"] .toggle-arrow{transform:rotate(90deg)}
.cfdwb-archive-alert{min-width:0}
.cfdwb-subcard{border:1px solid var(--cfd-line);border-radius:14px;padding:12px 14px;background:var(--cfd-surface-2);min-width:0}
.cfdwb-section-label{font-size:12.5px;font-weight:750;letter-spacing:.02em;color:var(--cfd-ink-2);margin:0 0 6px;line-height:1.5}
.cfdwb-chipset{display:flex;flex-wrap:wrap;gap:6px;min-width:0}
.cfdwb-passline{font-size:12.5px;font-weight:650;line-height:1.6;color:var(--cfd-pass-ink);display:flex;gap:6px;align-items:flex-start}
.cfdwb-failline{font-size:12.5px;font-weight:650;line-height:1.6;color:var(--cfd-red-ink);display:flex;gap:6px;align-items:flex-start}
.cfdwb-warnline{font-size:12.5px;line-height:1.65;color:var(--cfd-amber-ink);display:flex;gap:6px;align-items:flex-start}

/* Knowledge search */
.cfdwb-search-card{border-color:var(--cfd-brand-line);background:linear-gradient(180deg,var(--cfd-brand-soft) 0%,var(--cfd-surface) 30%)}
.cfdwb-search-head{display:flex;align-items:flex-start;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.cfdwb-search-head .sh-main{display:flex;gap:10px;align-items:flex-start;min-width:0}
.cfdwb-search-ico{width:38px;height:38px;border-radius:12px;background:var(--cfd-brand-solid);color:#fff;display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto}
.cfdwb-search-title{margin:0 0 2px;font-size:18px;font-weight:750;color:var(--cfd-ink);line-height:1.4}
.cfdwb-search-sub{margin:0;font-size:12.5px;line-height:1.6;color:var(--cfd-ink-2)}
.cfdwb-searchbar{display:flex;gap:8px;align-items:center;flex-wrap:nowrap;background:var(--cfd-surface);border:1px solid var(--cfd-brand-line);border-radius:16px;padding:7px;box-shadow:var(--cfd-shadow-card);min-width:0}
.cfdwb-searchbar .cfdwb-search-input{flex:1 1 auto;min-width:0;min-height:46px;font-size:15px;border-color:transparent;background:transparent;padding:8px 12px}
.cfdwb-searchbar .cfdwb-search-input:focus{border-color:transparent;box-shadow:none}
.cfdwb-searchbar .cfdwb-search-input:focus-visible{outline:none}
.cfdwb-search-input::-webkit-search-cancel-button,.cfdwb-search-input::-webkit-search-decoration{-webkit-appearance:none;display:none}
.cfdwb-searchbar:focus-within{border-color:var(--cfd-brand);box-shadow:0 0 0 3px color-mix(in srgb,var(--cfd-brand) 18%,transparent)}
.cfdwb-search-clear{appearance:none;border:0;background:var(--cfd-surface-2);color:var(--cfd-ink-3);min-width:34px;min-height:34px;border-radius:999px;cursor:pointer;font-size:15px;line-height:1;display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto}
.cfdwb-search-clear:hover{color:var(--cfd-ink);background:var(--cfd-nav-bg)}
.cfdwb-search-btn{min-height:46px;padding:10px 24px;border-radius:12px;font-size:14px;flex:0 0 auto}
.cfdwb-search-scope{display:flex;justify-content:space-between;gap:6px 16px;flex-wrap:wrap;margin-top:9px;font-size:12px;line-height:1.6;color:var(--cfd-ink-3)}
.cfdwb-search-results-head{display:flex;justify-content:space-between;align-items:center;gap:6px 12px;flex-wrap:wrap;margin-top:14px;padding-top:12px;border-top:1px solid var(--cfd-line);font-size:12.5px;color:var(--cfd-ink-3);line-height:1.55}
.cfdwb-search-results-head strong{color:var(--cfd-ink);font-size:14px;font-weight:750}
.cfdwb-kb-status{margin:4px 0 10px;font-size:12.5px;color:var(--cfd-ink-3);line-height:1.6}
.cfdwb-evidence-list{display:flex;flex-direction:column;gap:10px;margin-top:4px;min-width:0}
.cfdwb-evidence-card{position:relative;background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:16px;padding:15px 16px 13px 18px;min-width:0;box-shadow:var(--cfd-shadow-card);display:flex;flex-direction:column;gap:8px;overflow:hidden}
.cfdwb-evidence-card.lead{border-color:var(--cfd-brand-line);background:linear-gradient(180deg,var(--cfd-brand-soft) 0%,var(--cfd-surface) 24%)}
.cfdwb-evidence-card.lead::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--cfd-brand-solid)}
.cfdwb-ev-head{display:flex;align-items:center;gap:7px;flex-wrap:wrap;min-width:0}
.cfdwb-ev-id{font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;font-size:12px;font-weight:700;color:var(--cfd-brand);background:var(--cfd-brand-soft);border:1px solid var(--cfd-brand-line);border-radius:8px;padding:2px 8px;line-height:1.5;overflow-wrap:anywhere}
.cfdwb-ev-tier{font-size:11.5px;font-weight:700;padding:2px 9px;border-radius:999px;border:1px solid var(--cfd-pass-line);background:var(--cfd-pass-soft);color:var(--cfd-pass-ink);line-height:1.5}
.cfdwb-ev-tier.vendor{border-color:var(--cfd-violet-line);background:var(--cfd-violet-soft);color:var(--cfd-violet-ink)}
.cfdwb-ev-tier.internal{border-color:var(--cfd-brand-line);background:var(--cfd-brand-soft);color:var(--cfd-brand-ink)}
.cfdwb-ev-tier.secondary{border-color:var(--cfd-line-2);background:var(--cfd-surface-2);color:var(--cfd-ink-2)}
.cfdwb-ev-meta{margin-left:auto;display:flex;gap:5px 10px;flex-wrap:wrap;font-size:11.5px;color:var(--cfd-ink-3);line-height:1.5}
.cfdwb-ev-meta .conf{color:var(--cfd-pass-ink);font-weight:700}
.cfdwb-ev-claim{margin:0;font-size:15.5px;font-weight:650;line-height:1.6;color:var(--cfd-ink)}
.cfdwb-ev-readtag{display:inline-block;font-size:11px;font-weight:700;letter-spacing:.04em;color:var(--cfd-brand);margin-bottom:2px}
.cfdwb-ev-boxes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:9px;min-width:0}
.cfdwb-ev-box{border-radius:12px;padding:10px 12px;border:1px solid var(--cfd-pass-line);background:var(--cfd-pass-soft);min-width:0}
.cfdwb-ev-box.caveat{border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft)}
.cfdwb-ev-box-title{display:flex;align-items:center;gap:6px;font-size:11.5px;font-weight:750;letter-spacing:.02em;color:var(--cfd-pass-ink);margin-bottom:3px;line-height:1.5}
.cfdwb-ev-box.caveat .cfdwb-ev-box-title{color:var(--cfd-amber-ink)}
.cfdwb-ev-box-text{font-size:12.5px;line-height:1.65;color:var(--cfd-ink);overflow-wrap:anywhere}
.cfdwb-ev-source{display:flex;justify-content:space-between;align-items:flex-start;gap:8px 12px;flex-wrap:wrap;padding-top:2px;min-width:0}
.cfdwb-ev-cite{display:flex;align-items:flex-start;gap:7px;font-size:12px;line-height:1.65;color:var(--cfd-ink-2);min-width:0;flex:1 1 260px}
.cfdwb-ev-cite .cite-ico{flex:0 0 auto;color:var(--cfd-brand);margin-top:2px}
.cfdwb-ev-actions{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.cfdwb-ev-details{border-top:1px solid var(--cfd-line);padding-top:7px}
.cfdwb-ev-details summary{cursor:pointer;font-size:12px;font-weight:650;color:var(--cfd-ink-2);min-height:34px;display:flex;align-items:center;gap:6px;line-height:1.5}
.cfdwb-ev-details summary:hover{color:var(--cfd-brand)}
.cfdwb-ev-quote{background:var(--cfd-surface-2);border:1px solid var(--cfd-line);border-radius:10px;padding:10px 12px;font-size:12px;line-height:1.7;color:var(--cfd-ink-2);display:flex;flex-direction:column;gap:6px}
.cfdwb-ev-quote .q-label{font-size:11px;font-weight:750;letter-spacing:.04em;color:var(--cfd-ink-3);text-transform:uppercase}
.cfdwb-ev-quote .q-text{white-space:pre-wrap;overflow-wrap:anywhere}
.cfdwb-pf-card{border-top:3px solid var(--cfd-cyan-line)}
.cfdwb-pf-head{display:flex;gap:10px;align-items:flex-start;margin-bottom:12px;min-width:0}
.cfdwb-pf-head .pf-ico{width:36px;height:36px;border-radius:11px;background:var(--cfd-cyan-soft);color:var(--cfd-cyan-ink);display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto}
.cfdwb-pf-intro{margin:2px 0 0;font-size:12.5px;line-height:1.6;color:var(--cfd-ink-3)}
.cfdwb-pf-form{display:flex;flex-direction:column;gap:9px;min-width:0}
.cfdwb-pf-row{display:flex;gap:8px;flex-wrap:wrap;min-width:0}
.cfdwb-pf-row .cfdwb-input{flex:1 1 200px;min-width:0}
.cfdwb-pf-result{margin-top:11px;border:1px solid var(--cfd-line);border-radius:14px;padding:12px 14px;background:var(--cfd-surface-2);min-width:0}
.cfdwb-pf-result.ok{border-color:var(--cfd-pass-line);background:var(--cfd-pass-soft)}
.cfdwb-pf-result.fail{border-color:var(--cfd-red-line);background:var(--cfd-red-soft)}
.cfdwb-pf-result-title{display:flex;align-items:center;gap:7px;font-size:14px;font-weight:750;line-height:1.5;margin-bottom:5px}
.cfdwb-pf-result.ok .cfdwb-pf-result-title{color:var(--cfd-pass-ink)}
.cfdwb-pf-result.fail .cfdwb-pf-result-title{color:var(--cfd-red-ink)}
.cfdwb-pf-result .err-list{display:flex;flex-direction:column;gap:4px;font-size:12.5px;line-height:1.6}

/* Assets & runs */
.cfdwb-artifacts{display:flex;flex-direction:column;gap:9px;min-width:0}
.cfdwb-artifact{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:14px;padding:12px 14px;min-width:0;display:flex;flex-direction:column;gap:5px}
.cfdwb-artifact-head{display:flex;align-items:center;gap:7px;flex-wrap:wrap;min-width:0}
.cfdwb-artifact-path{font-size:13px;font-weight:650;color:var(--cfd-ink);overflow-wrap:anywhere;word-break:break-word;line-height:1.5;min-width:0}
.cfdwb-artifact-modified{margin-left:auto;font-size:11.5px;color:var(--cfd-ink-3);line-height:1.5;white-space:nowrap}
.cfdwb-artifact-metrics{display:flex;gap:5px 6px;flex-wrap:wrap;min-width:0}
.cfdwb-artifact-meta{font-size:11.5px;line-height:1.6;color:var(--cfd-ink-3);overflow-wrap:anywhere}
.cfdwb-runrows{display:flex;flex-direction:column;gap:2px;min-width:0}
.cfdwb-runrow{display:flex;gap:6px 12px;align-items:baseline;flex-wrap:wrap;padding:9px 0;border-top:1px solid var(--cfd-line);font-size:12.5px;line-height:1.6;min-width:0}
.cfdwb-runrow:first-child{border-top:0;padding-top:2px}
.cfdwb-runrow-time{color:var(--cfd-ink-3);min-width:128px;font-variant-numeric:tabular-nums;font-size:12px}
.cfdwb-runrow-name{font-weight:650;color:var(--cfd-ink);min-width:0;overflow-wrap:anywhere}
.cfdwb-runrow-status{font-size:11.5px;font-weight:700;padding:2px 8px;border-radius:999px;background:var(--cfd-pass-soft);color:var(--cfd-pass-ink);border:1px solid var(--cfd-pass-line);line-height:1.5}
.cfdwb-runrow-status.fail{background:var(--cfd-red-soft);color:var(--cfd-red-ink);border-color:var(--cfd-red-line)}
.cfdwb-runrow-status.neutral{background:var(--cfd-surface-2);color:var(--cfd-ink-2);border-color:var(--cfd-line-2)}
.cfdwb-runrow-metric{font-size:11.5px;color:var(--cfd-ink-3);font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace}
.cfdwb-runrow-msg{font-size:11.5px;color:var(--cfd-ink-3);min-width:0;flex:1 1 180px}
.cfdwb-storage-row{display:flex;justify-content:space-between;gap:8px;padding:3px 0;font-size:12px;line-height:1.6;color:var(--cfd-ink-3)}
.cfdwb-topic-toggle{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:6px}
.cfdwb-topic-text{font-size:12px;line-height:1.65;color:var(--cfd-ink-3);overflow-wrap:anywhere}

@media (max-width:1040px){
  .cfdwb-verdict{grid-template-columns:minmax(0,1fr)}
  .cfdwb-detail-grid{grid-template-columns:minmax(0,1fr)}
  .cfdwb-next{grid-template-columns:minmax(0,1fr)}
  .cfdwb-live-grid{grid-template-columns:minmax(0,1fr)}
}
@media (max-width:900px){
  .cfdwb-shell{padding:20px 16px 32px;gap:13px}
  .cfdwb-topbar-in{padding:10px 16px}
  .cfdwb-h1{font-size:30px}
  .cfdwb-detail-title{font-size:26px}
  .cfdwb-verdict-title{font-size:23px}
  .cfdwb-kpi-strip{grid-template-columns:repeat(2,minmax(0,1fr))}
  .cfdwb-listbar{align-items:stretch}
  .cfdwb-listbar-right{justify-content:flex-end}
}
@media (max-width:640px){
  .cfdwb-shell{padding:16px 12px 28px;gap:12px}
  .cfdwb-h1{font-size:26px;margin-bottom:6px}
  .cfdwb-lead{font-size:13.5px}
  .cfdwb-detail-title{font-size:23px}
  .cfdwb-topbar{position:static}
  .cfdwb-topbar-in{padding:10px 12px;gap:8px}
  .cfdwb-top-right{width:100%;justify-content:space-between;gap:8px}
  .cfdwb-appearance{flex:1 1 100%;width:100%;justify-content:space-between;order:3}
  .cfdwb-appearance-label{padding-left:7px}
  .cfdwb-appearance-btn{flex:1 1 auto;justify-content:center;min-height:38px;padding:6px 6px}
  .cfdwb-lang{order:2;margin-left:auto}
  .cfdwb-lang-btn{min-height:36px;padding:5px 10px}
  .cfdwb-top-refresh{min-height:40px}
  .cfdwb-tab{padding:9px 10px;min-height:42px;font-size:12.5px}
  .cfdwb-tab-extra{display:none}
  .cfdwb-tabs{border-radius:14px}
  .cfdwb-card,.cfdwb-detail-main>.cfdwb-card,.cfdwb-detail-side>.cfdwb-card{padding:15px;border-radius:17px}
  .cfdwb-verdict{padding:13px;border-radius:18px;gap:13px}
  .cfdwb-verdict-main{padding:2px}
  .cfdwb-verdict-title{font-size:22px;line-height:1.35}
  .cfdwb-verdict-desc{font-size:13px}
  .cfdwb-gradepanel{padding:13px 13px;border-radius:14px}
  .cfdwb-run-card{padding:15px 14px 12px;border-radius:18px}
  .cfdwb-run-panel{grid-template-columns:minmax(0,1fr)}
  .cfdwb-run-title{font-size:17.5px}
  .cfdwb-run-meta{align-items:flex-start;text-align:left}
  .cfdwb-run-num{font-size:28px}
  .cfdwb-jobcard,.cfdwb-jobs-jobcard{padding:15px 14px 12px 15px;border-radius:17px}
  .cfdwb-job-title{font-size:17px}
  .cfdwb-job-verdict{font-size:13.5px}
  .cfdwb-job-bottom{align-items:flex-start}
  .cfdwb-job-side{align-items:flex-start;margin-left:0}
  .cfdwb-job-id{text-align:left}
  .cfdwb-job-fact+.cfdwb-job-fact::before{margin:0 5px}
  .cfdwb-jobs-kv{grid-template-columns:minmax(0,1fr);gap:0}
  .cfdwb-jobs-kv dt{border-bottom:0;padding:7px 0 0;font-size:11.5px}
  .cfdwb-jobs-kv dd{border-bottom:1px solid var(--cfd-line);padding:1px 0 7px}
  .cfdwb-kvrow{flex-direction:column;gap:1px;align-items:flex-start}
  .cfdwb-kv-label{flex:1 1 auto;font-size:11.5px}
  .cfdwb-kv-value{text-align:left}
  .cfdwb-next{padding:15px;border-radius:17px}
  .cfdwb-next-title{font-size:16.5px}
  .cfdwb-filterbar{padding:9px 10px;gap:7px}
  .cfdwb-jobs-chip{min-height:40px}
  .cfdwb-jobs-btn,.cfdwb-btn{min-height:42px}
  .cfdwb-jobs-btn-small{min-height:38px}
  .cfdwb-jobs-stage{grid-template-columns:24px minmax(0,1fr);gap:7px;padding:8px 4px}
  .cfdwb-jobs-stage .st-side{grid-column:2;text-align:left;white-space:normal}
  .cfdwb-grade-stats{grid-template-columns:minmax(0,1fr)}
  .cfdwb-run-grid{grid-template-columns:minmax(0,1fr)}
  .cfdwb-searchbar{flex-wrap:wrap;padding:6px}
  .cfdwb-searchbar .cfdwb-search-input{flex:1 1 180px}
  .cfdwb-search-btn{width:100%}
  .cfdwb-search-clear{min-width:38px;min-height:38px}
  .cfdwb-evidence-card{padding:13px 12px 11px 15px}
  .cfdwb-ev-claim{font-size:14.5px}
  .cfdwb-ev-meta{margin-left:0;width:100%}
  .cfdwb-ev-actions,.cfdwb-ev-source{width:100%}
  .cfdwb-artifact-modified{white-space:normal;margin-left:0}
  .cfdwb-runrow-time{min-width:0}
  .cfdwb-footer{gap:12px}
}
@media (max-width:480px){
  .cfdwb-tabs{flex-wrap:wrap;white-space:normal;overflow:visible}
  .cfdwb-tab{flex:1 1 calc(50% - 4px);justify-content:center;min-height:40px}
}
@media (max-width:380px){
  .cfdwb-kpi-strip{grid-template-columns:minmax(0,1fr)}
  .cfdwb-res-grid{grid-template-columns:minmax(0,1fr)}
  .cfdwb-brand-sep,.cfdwb-brand-sub{display:none}
  .cfdwb-appearance-btn{font-size:11.5px;gap:3px;padding:6px 4px}
  .cfdwb-lang-btn{font-size:11.5px;padding:5px 7px}
  .cfdwb-trend-grid{grid-template-columns:minmax(0,1fr)}
  .cfdwb-h1{font-size:24px}
}
@media (prefers-reduced-motion: reduce){
  .cfdwb-root *{transition:none!important;animation:none!important;scroll-behavior:auto!important}
  .cfdwb-jobs-pulse{animation:none}
}
/* ===== Global hover help panel (right side on desktop, bottom on narrow screens) ===== */
.cfdwb-layout{display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:18px;max-width:1560px;margin:0 auto;padding:0 24px;align-items:start;min-width:0}
.cfdwb-layout>.cfdwb-shell{max-width:none;width:100%;margin:0;padding:26px 0 40px}
.cfdwb-topbar>.cfdwb-topbar-in{max-width:1560px;padding-left:24px;padding-right:24px}
.cfdwb-help{position:sticky;top:74px;align-self:start;max-height:calc(100vh - 96px);display:flex;flex-direction:column;background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:20px;box-shadow:var(--cfd-shadow-card);overflow:hidden;min-width:0;margin-top:26px}
.cfdwb-help.is-locked{border-color:var(--cfd-brand-line)}
.cfdwb-help-head{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;padding:14px 16px 10px;border-bottom:1px solid var(--cfd-line);background:var(--cfd-surface-2);flex:0 0 auto}
.cfdwb-help-headtext{min-width:0;flex:1 1 auto}
.cfdwb-help-kicker{font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--cfd-brand);line-height:1.4}
.cfdwb-help-title{margin:3px 0 0;font-size:15px;font-weight:700;line-height:1.45;color:var(--cfd-ink);overflow-wrap:anywhere}
.cfdwb-help-state{display:inline-flex;align-items:center;gap:5px;flex:0 0 auto;padding:3px 9px;border-radius:999px;border:1px solid var(--cfd-line-2);background:var(--cfd-surface);color:var(--cfd-ink-3);font-size:11.5px;font-weight:650;line-height:1.5;max-width:150px;white-space:normal;text-align:center;cursor:help}
.cfdwb-help.is-locked .cfdwb-help-state{color:var(--cfd-brand-ink);border-color:var(--cfd-brand-line);background:var(--cfd-brand-soft)}
.cfdwb-help-body{padding:13px 16px 16px;overflow-y:auto;overflow-x:hidden;min-height:120px;max-height:calc(100vh - 190px);overscroll-behavior:contain;scrollbar-width:thin;flex:1 1 auto;outline-offset:-3px}
.cfdwb-help-lead{margin:0;color:var(--cfd-ink-2);font-size:13px;line-height:1.75}
.cfdwb-help-text{margin:0 0 9px;color:var(--cfd-ink);font-size:13px;line-height:1.8;overflow-wrap:anywhere}
.cfdwb-help-text:last-child{margin-bottom:0}
.cfdwb-help-note{margin:10px 0 0;padding-top:9px;border-top:1px dashed var(--cfd-line);color:var(--cfd-ink-3);font-size:12px;line-height:1.7;overflow-wrap:anywhere}
.cfdwb-help-formula{margin:10px 0;padding:10px 12px;border:1px solid var(--cfd-line);border-radius:12px;background:var(--cfd-surface-2);overflow-x:auto;overflow-y:hidden;text-align:center}
.cfdwb-help-tip{margin:12px 0 0;padding:9px 11px;border-radius:12px;border:1px solid var(--cfd-brand-line);background:var(--cfd-brand-soft);color:var(--cfd-ink-2);font-size:12px;line-height:1.7}
.cfdwb-help-foot{flex:0 0 auto;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;padding:9px 16px;border-top:1px solid var(--cfd-line);color:var(--cfd-ink-3);font-size:11.5px;line-height:1.55}
.cfdwb-help-toggle{min-height:32px;padding:4px 10px;border-radius:9px;font-size:11.5px;font-weight:600;background:var(--cfd-surface);border:1px solid var(--cfd-line-2);color:var(--cfd-ink-2);cursor:pointer;font-family:inherit}
.cfdwb-help-toggle:hover{border-color:var(--cfd-brand);color:var(--cfd-brand)}
.cfdwb-help.is-collapsed .cfdwb-help-body{display:none}
.cfdwb-help.is-collapsed{max-height:none}
.cfdwb-math{font-family:"Cambria Math","STIX Two Math","Times New Roman",serif;font-size:1.05em;line-height:1.45;white-space:nowrap;color:var(--cfd-ink);font-style:italic}
.cfdwb-math-display{display:block;font-size:1.14em;line-height:1.6;white-space:normal;padding:2px 0}
.cfdwb-math-rm,.cfdwb-math-text{font-style:normal}
.cfdwb-math-bf{font-weight:700;font-style:normal}
.cfdwb-math-it{font-style:italic}
.cfdwb-math-op{font-style:normal;padding:0 .06em}
.cfdwb-math-bigop{font-style:normal;font-size:1.5em;line-height:1;vertical-align:-.12em;padding:0 .1em}
.cfdwb-math-frac{display:inline-flex;flex-direction:column;vertical-align:middle;text-align:center;font-size:.92em;margin:0 .14em;line-height:1.25}
.cfdwb-math-num{display:block;padding:0 .18em .05em;border-bottom:1px solid currentColor}
.cfdwb-math-den{display:block;padding:.05em .18em 0}
.cfdwb-math-sqrt{display:inline-flex;align-items:stretch;vertical-align:middle;margin:0 .08em}
.cfdwb-math-radical{font-style:normal;line-height:1.2;padding-right:.02em}
.cfdwb-math-radicand{border-top:1px solid currentColor;padding:.05em .16em 0;line-height:1.3}
.cfdwb-math-acc{position:relative;display:inline-block;line-height:1.15}
.cfdwb-math-acc::after{content:"˙";position:absolute;left:50%;top:-.62em;transform:translateX(-50%);font-style:normal;font-size:.9em;line-height:1}
.cfdwb-math-acc.acc-ddot::after{content:"¨";top:-.66em}
.cfdwb-math-acc.acc-hat::after{content:"^";top:-.55em}
.cfdwb-math-acc.acc-bar::after{content:"¯";top:-.52em;font-size:1em}
.cfdwb-math-acc.acc-vec::after{content:"→";top:-.62em;font-size:.78em}
.cfdwb-math-acc.acc-tilde::after{content:"~";top:-.52em}
.cfdwb-math sub,.cfdwb-math sup{font-size:.72em;line-height:0}
.cfdwb-math-fallback{font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;font-style:normal;font-size:.92em;white-space:pre-wrap;overflow-wrap:anywhere}
.cfdwb-math-err{display:inline-block;margin-left:5px;padding:1px 6px;border-radius:6px;border:1px solid var(--cfd-amber-line);background:var(--cfd-amber-soft);color:var(--cfd-amber-ink);font-family:inherit;font-size:11px;font-style:normal;white-space:normal;vertical-align:middle}
@media (max-width:1180px){
  .cfdwb-layout{display:flex;flex-direction:column;gap:0;padding:0 16px;max-width:none}
  .cfdwb-layout>.cfdwb-shell{max-width:none;padding:20px 0 22px}
  .cfdwb-topbar>.cfdwb-topbar-in{padding-left:16px;padding-right:16px}
  .cfdwb-help{position:static;max-height:none;margin:0 0 22px;width:100%}
  .cfdwb-help-body{max-height:48vh}
}
@media (max-width:640px){
  .cfdwb-layout{padding:0 12px}
  .cfdwb-layout>.cfdwb-shell{padding:16px 0 18px}
  .cfdwb-topbar>.cfdwb-topbar-in{padding-left:12px;padding-right:12px}
  .cfdwb-help{border-radius:17px;margin-bottom:18px}
  .cfdwb-help-head{padding:12px 13px 9px}
  .cfdwb-help-body{padding:11px 13px 13px;max-height:52vh}
  .cfdwb-help-foot{padding:8px 13px}
}
`;

    const V2_CSS_KM = `
/* ===== Knowledge maps (read-only layered graph + routes + timeline/lessons) ===== */
.cfdwb-km-tone-indigo{--km-ink:var(--cfd-brand-ink);--km-soft:var(--cfd-brand-soft);--km-line:var(--cfd-brand-line);--km-solid:var(--cfd-brand-solid)}
.cfdwb-km-tone-blue{--km-ink:var(--cfd-blue-ink);--km-soft:var(--cfd-blue-soft);--km-line:var(--cfd-blue-line);--km-solid:var(--cfd-blue)}
.cfdwb-km-tone-slate{--km-ink:var(--cfd-ink-2);--km-soft:var(--cfd-surface-2);--km-line:var(--cfd-line-2);--km-solid:var(--cfd-ink-3)}
.cfdwb-km-tone-amber{--km-ink:var(--cfd-amber-ink);--km-soft:var(--cfd-amber-soft);--km-line:var(--cfd-amber-line);--km-solid:var(--cfd-amber)}
.cfdwb-km-tone-sky{--km-ink:var(--cfd-cyan-ink);--km-soft:var(--cfd-cyan-soft);--km-line:var(--cfd-cyan-line);--km-solid:var(--cfd-cyan)}
.cfdwb-km-tone-violet{--km-ink:var(--cfd-violet-ink);--km-soft:var(--cfd-violet-soft);--km-line:var(--cfd-violet-line);--km-solid:var(--cfd-violet)}
.cfdwb-km-tone-cyan{--km-ink:var(--cfd-cyan-ink);--km-soft:var(--cfd-cyan-soft);--km-line:var(--cfd-cyan-line);--km-solid:var(--cfd-cyan)}
.cfdwb-km-tone-sand{--km-ink:var(--cfd-amber-ink);--km-soft:var(--cfd-amber-soft);--km-line:var(--cfd-amber-line);--km-solid:var(--cfd-amber)}
.cfdwb-km-tone-magenta{--km-ink:#9D174D;--km-soft:#FCE7F3;--km-line:#F9A8D4;--km-solid:#DB2777}
.cfdwb-root[data-cfd-theme="dark"] .cfdwb-km-tone-magenta{--km-ink:#F9A8D4;--km-soft:#3B122B;--km-line:#7A2A55;--km-solid:#F472B6}
.cfdwb-km-tone-rose{--km-ink:var(--cfd-red-ink);--km-soft:var(--cfd-red-soft);--km-line:var(--cfd-red-line);--km-solid:var(--cfd-red)}
.cfdwb-km-tone-teal{--km-ink:var(--cfd-pass-ink);--km-soft:var(--cfd-pass-soft);--km-line:var(--cfd-pass-line);--km-solid:var(--cfd-pass)}
.cfdwb-km-tone-navy{--km-ink:var(--cfd-brand-ink);--km-soft:var(--cfd-brand-soft);--km-line:var(--cfd-brand-line);--km-solid:var(--cfd-brand)}

.cfdwb-km-stack{display:flex;flex-direction:column;gap:14px;min-width:0}
.cfdwb-km-card{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:20px;padding:20px;box-shadow:var(--cfd-shadow-card);min-width:0;box-sizing:border-box}
.cfdwb-km-switch{display:flex;gap:6px;background:var(--cfd-nav-bg);border:1px solid var(--cfd-line);border-radius:16px;padding:5px;flex-wrap:wrap;min-width:0}
.cfdwb-km-switch-btn{appearance:none;flex:1 1 240px;border:1px solid transparent;background:transparent;border-radius:12px;padding:9px 12px;min-height:48px;display:flex;flex-direction:column;gap:1px;align-items:flex-start;text-align:left;cursor:pointer;color:var(--cfd-ink-2);min-width:0}
.cfdwb-km-switch-btn:hover{color:var(--cfd-ink)}
.cfdwb-km-switch-btn[aria-selected="true"]{background:var(--cfd-tab-active);border-color:var(--cfd-brand-line);color:var(--cfd-brand);box-shadow:0 2px 8px rgba(16,24,64,.08)}
.cfdwb-km-switch-name{font-size:14px;font-weight:750;line-height:1.35;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.cfdwb-km-switch-meta{font-size:11.5px;line-height:1.5;color:var(--cfd-ink-3);font-weight:500}
.cfdwb-km-switch-btn[aria-selected="true"] .cfdwb-km-switch-name{color:var(--cfd-brand)}
.cfdwb-km-switch-btn[aria-selected="true"] .cfdwb-km-switch-meta{color:var(--cfd-brand-ink)}
.cfdwb-km-switch-btn:disabled{opacity:.6;cursor:not-allowed}
.cfdwb-km-head{display:flex;flex-direction:column;gap:9px;min-width:0}
.cfdwb-km-title-row{display:flex;justify-content:space-between;align-items:flex-start;gap:8px 14px;flex-wrap:wrap;min-width:0}
.cfdwb-km-title{margin:0;font-size:22px;font-weight:780;line-height:1.35;letter-spacing:-.01em;color:var(--cfd-ink);min-width:0}
.cfdwb-km-badges{display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0}
.cfdwb-km-offline{display:inline-flex;align-items:center;gap:5px;padding:3px 9px;border-radius:999px;border:1px solid var(--cfd-line-2);background:var(--cfd-surface-2);font-size:11.5px;font-weight:650;line-height:1.45;color:var(--cfd-ink-2);white-space:nowrap}
.cfdwb-km-offline.readonly{border-color:var(--cfd-pass-line);background:var(--cfd-pass-soft);color:var(--cfd-pass-ink)}
.cfdwb-km-offline.amber{border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft);color:var(--cfd-amber-ink)}
.cfdwb-km-subtitle{margin:0;font-size:13.5px;line-height:1.7;color:var(--cfd-ink-2)}
.cfdwb-km-meta-line{display:flex;align-items:center;gap:4px 12px;flex-wrap:wrap;font-size:12px;line-height:1.6;color:var(--cfd-ink-3);min-width:0}
.cfdwb-km-meta-line strong{color:var(--cfd-ink);font-weight:700}
.cfdwb-km-meta-line .km-sep{color:var(--cfd-ink-3)}
.cfdwb-km-note{font-size:12px;line-height:1.65;color:var(--cfd-ink-3);margin:0}
.cfdwb-km-legend{border-top:1px solid var(--cfd-line);margin-top:3px;padding-top:11px;display:flex;flex-direction:column;gap:9px;min-width:0}
.cfdwb-km-legend-block{display:flex;gap:7px 12px;align-items:flex-start;flex-wrap:wrap;min-width:0}
.cfdwb-km-legend-title{font-size:11.5px;font-weight:750;letter-spacing:.02em;color:var(--cfd-ink-2);line-height:1.6;flex:0 0 auto;padding-top:2px}
.cfdwb-km-legend-items{display:flex;gap:6px 12px;align-items:center;flex-wrap:wrap;min-width:0;flex:1 1 320px}
.cfdwb-km-line-item{display:inline-flex;align-items:center;gap:6px;font-size:11.5px;line-height:1.55;color:var(--cfd-ink-2)}
.cfdwb-km-line-sample{display:inline-block;width:30px;height:0;border-top:2px solid var(--cfd-km-solid);flex:0 0 auto;position:relative}
.cfdwb-km-line-sample.solid{--cfd-km-solid:var(--cfd-blue)}
.cfdwb-km-line-sample.solid::after{content:"";position:absolute;right:-2px;top:-5px;border-left:6px solid var(--cfd-blue);border-top:4px solid transparent;border-bottom:4px solid transparent}
.cfdwb-km-line-sample.dashed{--cfd-km-solid:var(--cfd-amber);border-top-style:dashed}
.cfdwb-km-line-sample.dashed::after{content:"";position:absolute;right:-2px;top:-5px;border-left:6px solid var(--cfd-amber);border-top:4px solid transparent;border-bottom:4px solid transparent}
.cfdwb-km-legend-grid{display:flex;flex-wrap:wrap;gap:6px;min-width:0;flex:1 1 320px}
.cfdwb-km-status-chip{display:inline-flex;align-items:center;gap:5px;font-size:11.5px;line-height:1.5;color:var(--km-ink);font-weight:600;min-width:0}
.cfdwb-km-symbol{width:20px;height:20px;min-width:20px;display:inline-flex;align-items:center;justify-content:center;font-size:10.5px;font-weight:800;line-height:1;color:var(--km-ink);background:var(--km-soft);border:1.5px solid var(--km-solid);border-radius:50%;box-sizing:border-box;flex:0 0 auto}
.cfdwb-km-symbol.shape-square{border-radius:4px}
.cfdwb-km-symbol.shape-pill{border-radius:999px}
.cfdwb-km-symbol.shape-hex{clip-path:polygon(25% 0,75% 0,100% 50%,75% 100%,25% 100%,0 50%);border-radius:0}
.cfdwb-km-symbol.shape-diamond,.cfdwb-km-symbol.shape-dashedDiamond{clip-path:polygon(50% 0,100% 50%,50% 100%,0 50%);border-radius:0}
.cfdwb-km-symbol.shape-dashedSquare{border-style:dashed;border-radius:4px}
.cfdwb-km-symbol.shape-dashedDiamond{border-style:dashed}
.cfdwb-km-symbol.shape-ring{border-radius:50%;background:transparent}
.cfdwb-km-symbol.shape-triangle{clip-path:polygon(50% 0,100% 100%,0 100%);border-radius:0}
.cfdwb-km-symbol.shape-octagon{clip-path:polygon(30% 0,70% 0,100% 30%,100% 70%,70% 100%,30% 100%,0 70%,0 30%);border-radius:0}
.cfdwb-km-symbol.shape-book{border-radius:4px 11px 4px 11px}
.cfdwb-km-symbol.shape-seal{border-radius:50%;box-shadow:inset 0 0 0 2px var(--cfd-surface)}
.cfdwb-km-symbol.sm{width:17px;height:17px;min-width:17px;font-size:9.5px;border-width:1.5px}
.cfdwb-km-callout{border:1px solid var(--cfd-line);background:var(--cfd-surface-2);border-radius:12px;padding:10px 12px;font-size:12.5px;line-height:1.65;color:var(--cfd-ink);min-width:0}
.cfdwb-km-callout.amber{border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft)}
.cfdwb-km-callout .km-callout-title{font-weight:750;color:var(--cfd-ink);margin-bottom:2px}
.cfdwb-km-controls{display:flex;flex-direction:column;gap:10px;min-width:0}
.cfdwb-km-toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;min-width:0}
.cfdwb-km-searchbox{display:flex;align-items:center;gap:7px;flex:1 1 260px;min-width:0;background:var(--cfd-input-bg);border:1px solid var(--cfd-line-2);border-radius:12px;padding:0 8px 0 10px;min-height:42px}
.cfdwb-km-searchbox:focus-within{border-color:var(--cfd-brand);box-shadow:0 0 0 3px color-mix(in srgb,var(--cfd-brand) 18%,transparent)}
.cfdwb-km-searchbox svg{color:var(--cfd-ink-3);flex:0 0 auto}
.cfdwb-km-searchbox input{appearance:none;border:0;background:transparent;color:var(--cfd-ink);font-size:13px;min-width:0;flex:1 1 auto;padding:8px 0;outline:none;font-family:inherit}
.cfdwb-km-searchbox input::placeholder{color:var(--cfd-ink-3);opacity:1}
.cfdwb-km-searchbox input:focus-visible{outline:none}
.cfdwb-km-searchbox input::-webkit-search-cancel-button{-webkit-appearance:none;display:none}
.cfdwb-km-searchclear{appearance:none;border:0;background:var(--cfd-surface-2);color:var(--cfd-ink-3);width:28px;height:28px;border-radius:50%;cursor:pointer;font-size:13px;line-height:1;flex:0 0 auto}
.cfdwb-km-searchclear:hover{color:var(--cfd-ink);background:var(--cfd-nav-bg)}
.cfdwb-km-selects{display:flex;gap:7px;flex-wrap:wrap;align-items:center;min-width:0}
.cfdwb-km-selects select{min-height:40px;font-size:12.5px;padding:7px 9px;max-width:100%}
.cfdwb-km-reset{min-height:40px;padding:7px 12px;font-size:12.5px}
.cfdwb-km-match{font-size:12px;line-height:1.6;color:var(--cfd-ink-3);margin:0}
.cfdwb-km-subnav{display:flex;gap:5px;flex-wrap:wrap;align-items:center;padding-top:3px;border-top:1px solid var(--cfd-line);min-width:0}
.cfdwb-km-subbtn{appearance:none;border:1px solid transparent;background:transparent;color:var(--cfd-ink-2);font-size:12.5px;font-weight:650;padding:7px 12px;min-height:36px;border-radius:10px;cursor:pointer;white-space:nowrap;display:inline-flex;align-items:center;gap:6px}
.cfdwb-km-subbtn:hover{color:var(--cfd-ink);background:var(--cfd-surface-2)}
.cfdwb-km-subbtn[aria-pressed="true"]{background:var(--cfd-brand-soft);color:var(--cfd-brand);border-color:var(--cfd-brand-line);font-weight:750}
.cfdwb-km-subcount{display:inline-flex;align-items:center;justify-content:center;min-width:20px;height:19px;padding:0 6px;border-radius:999px;background:var(--cfd-surface-2);border:1px solid var(--cfd-line);font-size:10.5px;font-weight:750;color:var(--cfd-ink-2);font-variant-numeric:tabular-nums}
.cfdwb-km-subbtn[aria-pressed="true"] .cfdwb-km-subcount{background:var(--cfd-tab-active);border-color:var(--cfd-brand-line);color:var(--cfd-brand)}
.cfdwb-km-board-title-row{display:flex;justify-content:space-between;align-items:center;gap:6px 12px;flex-wrap:wrap;margin:2px 0 2px;min-width:0}
.cfdwb-km-board-title{margin:0;font-size:14px;font-weight:750;color:var(--cfd-ink);line-height:1.45;display:flex;align-items:center;gap:7px}
.cfdwb-km-board-hint{font-size:11.5px;line-height:1.55;color:var(--cfd-ink-3)}
.cfdwb-km-board-scroll{overflow:auto;border:1px solid var(--cfd-line);border-radius:14px;background:var(--cfd-surface-2);max-width:100%;min-width:0;scrollbar-width:thin;padding:6px 8px 10px;box-sizing:border-box}
.cfdwb-km-board-scroll:focus-visible{outline:2px solid var(--cfd-focus);outline-offset:2px}
.cfdwb-km-board{position:relative;margin:0 auto}
.cfdwb-km-edges{position:absolute;inset:0;overflow:visible;pointer-events:none;z-index:1}
.cfdwb-km-edge{fill:none;stroke:var(--cfd-blue);stroke-width:1.8;opacity:.62;transition:opacity .15s,stroke .15s}
.cfdwb-km-edge.dashed{stroke:var(--cfd-amber);stroke-dasharray:6 5;opacity:.9;stroke-width:1.9}
.cfdwb-km-edge.is-incident{opacity:1;stroke-width:2.2;stroke:var(--cfd-brand)}
.cfdwb-km-edge.dashed.is-incident{stroke:var(--cfd-amber);stroke-width:2.4}
.cfdwb-km-edge.is-selected{opacity:1;stroke-width:3;stroke:var(--cfd-brand)}
.cfdwb-km-edge.dashed.is-selected{stroke:var(--cfd-amber);stroke-width:3.2}
.cfdwb-km-edge.is-dim{opacity:.18}
.cfdwb-km-edge-hit{fill:none;stroke:transparent;stroke-width:14;pointer-events:stroke;cursor:pointer}
.cfdwb-km-arrow-solid{fill:var(--cfd-blue)}
.cfdwb-km-arrow-suggest{fill:var(--cfd-amber)}
.cfdwb-km-colhead{position:absolute;z-index:2;display:flex;align-items:center;gap:6px;min-width:0;pointer-events:none;padding:0 2px;box-sizing:border-box}
.cfdwb-km-colhead-label{font-size:11.5px;font-weight:750;letter-spacing:.01em;color:var(--cfd-ink-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.cfdwb-km-colhead-count{display:inline-flex;align-items:center;justify-content:center;min-width:20px;height:18px;padding:0 5px;border-radius:999px;background:var(--cfd-surface);border:1px solid var(--cfd-line);font-size:10px;font-weight:750;color:var(--cfd-ink-3);flex:0 0 auto}
.cfdwb-km-node{position:absolute;z-index:3;appearance:none;display:flex;flex-direction:column;align-items:flex-start;justify-content:flex-start;gap:4px;text-align:left;padding:7px 8px 6px;background:var(--cfd-surface);border:1.5px solid var(--cfd-line-2);border-left:4px solid var(--km-solid,var(--cfd-line-2));border-radius:11px;color:var(--cfd-ink);cursor:pointer;box-shadow:0 4px 12px -8px rgba(16,24,64,.25);overflow:hidden;font-family:inherit;line-height:1.3;box-sizing:border-box}
.cfdwb-km-node:hover{border-color:var(--km-solid,var(--cfd-brand));box-shadow:var(--cfd-shadow-card);z-index:4}
.cfdwb-km-node[aria-pressed="true"]{border-color:var(--cfd-brand);box-shadow:0 0 0 2px var(--cfd-brand-soft),0 0 0 4px var(--cfd-brand);z-index:5}
.cfdwb-km-node.is-pending{border-style:dashed;border-left-style:solid}
.cfdwb-km-node .node-top{display:flex;align-items:center;justify-content:space-between;gap:4px;width:100%;min-width:0}
.cfdwb-km-node .node-kind{font-size:10px;font-weight:750;color:var(--km-ink,var(--cfd-ink-2));line-height:1.4;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;text-align:left}
.cfdwb-km-node .node-label{font-size:12px;font-weight:700;line-height:1.35;color:var(--cfd-ink);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;width:100%;text-align:left;word-break:break-word}
.cfdwb-km-node .node-status{font-size:10px;font-weight:650;line-height:1.35;color:var(--km-ink,var(--cfd-ink-3));white-space:nowrap;overflow:hidden;text-overflow:ellipsis;width:100%;text-align:left;margin-top:auto}
.cfdwb-km-node .node-pending{display:inline-block;font-size:9.5px;font-weight:750;color:var(--cfd-amber-ink);line-height:1.3;flex:0 0 auto}
.cfdwb-km-empty{display:flex;flex-direction:column;align-items:center;gap:9px;padding:24px 14px;border:1px dashed var(--cfd-line-2);border-radius:14px;background:var(--cfd-surface-2);text-align:center;color:var(--cfd-ink-3);font-size:13px;line-height:1.65}
.cfdwb-km-empty strong{color:var(--cfd-ink);font-size:14.5px;font-weight:700}
.cfdwb-km-loading{display:flex;flex-direction:column;gap:10px;min-width:0}
.cfdwb-km-skel{height:54px;border-radius:12px;background:var(--cfd-surface-2);border:1px solid var(--cfd-line)}
.cfdwb-km-error{display:flex;flex-direction:column;gap:8px;min-width:0}
.cfdwb-km-error .err-title{font-size:14.5px;font-weight:750;color:var(--cfd-red-ink);display:flex;align-items:center;gap:7px}
.cfdwb-km-lower-grid{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(280px,.85fr);gap:14px;align-items:start;margin-top:14px;min-width:0}
.cfdwb-km-detail-col,.cfdwb-km-routes-col{display:flex;flex-direction:column;gap:14px;min-width:0}
.cfdwb-km-detail-card,.cfdwb-km-routes-card{padding:18px;border-radius:18px}
.cfdwb-km-detail-head{display:flex;justify-content:space-between;align-items:flex-start;gap:8px 12px;flex-wrap:wrap;margin-bottom:9px;min-width:0}
.cfdwb-km-detail-title{margin:0;font-size:18px;font-weight:760;line-height:1.4;color:var(--cfd-ink);display:flex;align-items:flex-start;gap:8px;min-width:0;flex-wrap:wrap}
.cfdwb-km-detail-title .km-detail-label{font-size:12px;font-weight:750;letter-spacing:.04em;color:var(--cfd-brand);width:100%;display:block;margin-bottom:3px}
.cfdwb-km-detail-label{font-size:11.5px;font-weight:750;letter-spacing:.04em;color:var(--cfd-brand);line-height:1.5}
.cfdwb-km-chiprow{display:flex;gap:6px;flex-wrap:wrap;align-items:center;min-width:0}
.cfdwb-km-chip{display:inline-flex;align-items:center;gap:5px;padding:4px 9px;border-radius:999px;border:1px solid var(--cfd-line-2);background:var(--cfd-surface-2);color:var(--cfd-ink-2);font-size:11.5px;font-weight:650;line-height:1.45;max-width:100%;white-space:normal}
.cfdwb-km-chip.soft{background:var(--km-soft);border-color:var(--km-line);color:var(--km-ink)}
.cfdwb-km-chip.amber{background:var(--cfd-amber-soft);border-color:var(--cfd-amber-line);color:var(--cfd-amber-ink)}
.cfdwb-km-chip.mono{font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;font-weight:500;font-size:11px}
.cfdwb-km-text{margin:0;font-size:13px;line-height:1.72;color:var(--cfd-ink-2);overflow-wrap:anywhere}
.cfdwb-km-text.strong{font-weight:600;color:var(--cfd-ink)}
.cfdwb-km-section{margin-top:11px;min-width:0}
.cfdwb-km-section-title{margin:0 0 5px;font-size:12px;font-weight:750;letter-spacing:.02em;color:var(--cfd-ink-2);line-height:1.5;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.cfdwb-km-kv{display:grid;grid-template-columns:minmax(72px,110px) minmax(0,1fr);gap:0;margin:0;font-size:12px;line-height:1.65;min-width:0}
.cfdwb-km-kv dt{color:var(--cfd-ink-3);padding:5px 0;border-bottom:1px solid var(--cfd-line);margin:0}
.cfdwb-km-kv dd{color:var(--cfd-ink);padding:5px 0;border-bottom:1px solid var(--cfd-line);margin:0;overflow-wrap:anywhere}
.cfdwb-km-cite{background:var(--cfd-surface-2);border:1px solid var(--cfd-line);border-left:3px solid var(--cfd-violet);border-radius:9px;padding:9px 11px;font-size:12.5px;line-height:1.7;color:var(--cfd-ink-2);white-space:pre-wrap;overflow-wrap:anywhere;margin:0}
.cfdwb-km-src-list{display:flex;flex-direction:column;gap:5px;margin:0;padding:0;list-style:none;min-width:0}
.cfdwb-km-src{display:block;font-family:"Cascadia Mono","Cascadia Code",Consolas,monospace;font-size:11.5px;line-height:1.6;color:var(--cfd-ink-2);background:var(--cfd-surface-2);border:1px solid var(--cfd-line);border-radius:8px;padding:5px 8px;overflow-wrap:anywhere;word-break:break-word}
.cfdwb-km-src-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:6px;min-width:0}
.cfdwb-km-relation-list{display:flex;flex-direction:column;gap:6px;margin:0;padding:0;list-style:none;min-width:0}
.cfdwb-km-relation-btn{appearance:none;width:100%;display:flex;flex-direction:column;gap:4px;align-items:stretch;text-align:left;background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:11px;padding:8px 10px;cursor:pointer;color:var(--cfd-ink);font-family:inherit;min-width:0;box-sizing:border-box}
.cfdwb-km-relation-btn:hover{border-color:var(--cfd-brand);background:var(--cfd-surface-2)}
.cfdwb-km-relation-btn[aria-pressed="true"]{border-color:var(--cfd-brand);box-shadow:0 0 0 2px var(--cfd-brand-soft)}
.cfdwb-km-relation-btn.pending{border-left:3px dashed var(--cfd-amber);border-left-style:dashed;background:var(--cfd-amber-soft)}
.cfdwb-km-rel-top{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:12px;line-height:1.5;min-width:0}
.cfdwb-km-rel-dir{font-weight:700;color:var(--cfd-ink);min-width:0;overflow-wrap:anywhere}
.cfdwb-km-rel-arrow{color:var(--cfd-brand);font-weight:750}
.cfdwb-km-rel-rel{font-weight:650;color:var(--cfd-ink-2)}
.cfdwb-km-edge-card{border:1px solid var(--cfd-line);border-left:4px solid var(--cfd-ink-3);border-radius:13px;padding:12px 13px;background:var(--cfd-surface-2);display:flex;flex-direction:column;gap:7px;min-width:0}
.cfdwb-km-edge-card.pending{border-left-color:var(--cfd-amber);border-left-style:dashed;background:var(--cfd-amber-soft)}
.cfdwb-km-edge-path{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:13px;font-weight:750;line-height:1.5;color:var(--cfd-ink);min-width:0}
.cfdwb-km-edge-path .ep-arrow{color:var(--cfd-brand);flex:0 0 auto}
.cfdwb-km-edge-path .ep-node{overflow-wrap:anywhere}
.cfdwb-km-route-list{display:flex;flex-direction:column;gap:6px;min-width:0}
.cfdwb-km-route-btn{appearance:none;width:100%;display:flex;align-items:center;justify-content:space-between;gap:8px;text-align:left;background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:11px;padding:8px 10px;min-height:40px;cursor:pointer;font-family:inherit;color:var(--cfd-ink);font-size:12.5px;font-weight:650;line-height:1.5;box-sizing:border-box}
.cfdwb-km-route-btn:hover{border-color:var(--cfd-brand);color:var(--cfd-brand)}
.cfdwb-km-route-btn[aria-pressed="true"]{border-color:var(--cfd-brand-line);background:var(--cfd-brand-soft);color:var(--cfd-brand);font-weight:750}
.cfdwb-km-route-meta{display:inline-flex;align-items:center;gap:5px;flex-wrap:wrap;font-size:11px;font-weight:550;color:var(--cfd-ink-3);flex:0 0 auto}
.cfdwb-km-route-detail{margin-top:11px;border-top:1px solid var(--cfd-line);padding-top:10px;min-width:0}
.cfdwb-km-route-title{margin:0 0 4px;font-size:14.5px;font-weight:750;line-height:1.45;color:var(--cfd-ink)}
.cfdwb-km-route-desc{margin:0 0 7px;font-size:12px;line-height:1.65;color:var(--cfd-ink-2)}
.cfdwb-km-step-list{display:flex;flex-direction:column;gap:4px;margin:0;padding:0;list-style:none;min-width:0}
.cfdwb-km-step-btn{appearance:none;width:100%;display:grid;grid-template-columns:24px minmax(0,1fr);gap:2px 7px;align-items:start;text-align:left;background:transparent;border:1px solid transparent;border-radius:10px;padding:6px 7px;cursor:pointer;font-family:inherit;color:var(--cfd-ink);min-width:0;box-sizing:border-box}
.cfdwb-km-step-btn:hover{background:var(--cfd-surface-2);border-color:var(--cfd-line)}
.cfdwb-km-step-btn.is-current{background:var(--cfd-brand-soft);border-color:var(--cfd-brand-line)}
.cfdwb-km-step-num{width:22px;height:22px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;font-size:11px;font-weight:750;background:var(--cfd-surface);border:1px solid var(--cfd-line-2);color:var(--cfd-ink-2);grid-row:1/3}
.cfdwb-km-step-btn.is-current .cfdwb-km-step-num{background:var(--cfd-brand-solid);border-color:var(--cfd-brand-solid);color:#fff}
.cfdwb-km-step-name{font-size:12.5px;font-weight:700;line-height:1.5;color:var(--cfd-ink);min-width:0;overflow-wrap:anywhere}
.cfdwb-km-step-note{grid-column:2;font-size:11.5px;line-height:1.6;color:var(--cfd-ink-3);min-width:0;overflow-wrap:anywhere}
.cfdwb-km-route-nav{display:flex;align-items:center;justify-content:space-between;gap:7px;flex-wrap:wrap;margin-top:8px;min-width:0}
.cfdwb-km-step-indicator{font-size:11.5px;font-weight:650;color:var(--cfd-ink-3);line-height:1.5}
.cfdwb-km-route-nav .cfdwb-jobs-btn{min-height:38px;padding:6px 10px;font-size:12px}
.cfdwb-km-hlist{display:flex;flex-direction:column;gap:10px;min-width:0}
.cfdwb-km-tl-item,.cfdwb-km-lesson-item,.cfdwb-km-question-item{border:1px solid var(--cfd-line);border-radius:14px;background:var(--cfd-surface);padding:13px 14px;display:flex;flex-direction:column;gap:6px;min-width:0}
.cfdwb-km-tl-head,.cfdwb-km-item-head{display:flex;align-items:center;justify-content:space-between;gap:6px 10px;flex-wrap:wrap;min-width:0}
.cfdwb-km-tl-date{font-size:11.5px;font-weight:700;color:var(--cfd-ink-3);font-variant-numeric:tabular-nums;line-height:1.5;flex:0 0 auto}
.cfdwb-km-tl-title,.cfdwb-km-lesson-title,.cfdwb-km-question-title{margin:0;font-size:14px;font-weight:750;line-height:1.5;color:var(--cfd-ink)}
.cfdwb-km-tl-summary,.cfdwb-km-item-text{margin:0;font-size:12.5px;line-height:1.68;color:var(--cfd-ink-2);overflow-wrap:anywhere}
.cfdwb-km-item-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:6px;min-width:0}
.cfdwb-km-item-label{display:block;font-size:11px;font-weight:750;letter-spacing:.02em;color:var(--cfd-ink-3);line-height:1.5;margin-bottom:2px}
.cfdwb-km-item-guard{border:1px solid var(--cfd-pass-line);background:var(--cfd-pass-soft);border-radius:9px;padding:8px 10px;font-size:12.5px;line-height:1.65;color:var(--cfd-ink)}
.cfdwb-km-node-links{display:flex;gap:5px;flex-wrap:wrap;min-width:0}
.cfdwb-km-node-link{appearance:none;border:1px solid var(--cfd-line-2);background:var(--cfd-surface-2);color:var(--cfd-brand);font-family:inherit;font-size:11.5px;font-weight:650;line-height:1.45;padding:4px 9px;min-height:30px;border-radius:999px;cursor:pointer;text-align:left;max-width:100%;overflow-wrap:anywhere}
.cfdwb-km-node-link:hover{border-color:var(--cfd-brand);background:var(--cfd-brand-soft)}
.cfdwb-km-changelog{border:1px dashed var(--cfd-line-2);border-radius:12px;padding:11px 13px;background:var(--cfd-surface-2);display:flex;flex-direction:column;gap:5px;min-width:0}
.cfdwb-km-warn-list{display:flex;flex-direction:column;gap:4px;font-size:11.5px;line-height:1.6;color:var(--cfd-amber-ink);overflow-wrap:anywhere}
@media (max-width:1100px){
  .cfdwb-km-lower-grid{grid-template-columns:minmax(0,1fr)}
}
@media (max-width:640px){
  .cfdwb-km-card{padding:15px;border-radius:17px}
  .cfdwb-km-detail-card,.cfdwb-km-routes-card{padding:15px;border-radius:16px}
  .cfdwb-km-title{font-size:19px}
  .cfdwb-km-switch{gap:5px;padding:4px}
  .cfdwb-km-switch-btn{flex:1 1 100%;min-height:46px}
  .cfdwb-km-subnav{flex-wrap:wrap;overflow:visible}
  .cfdwb-km-subbtn{flex:1 1 calc(50% - 4px);justify-content:center;min-height:38px;padding:7px 8px}
  .cfdwb-km-toolbar{gap:7px}
  .cfdwb-km-searchbox{flex:1 1 100%}
  .cfdwb-km-selects{width:100%}
  .cfdwb-km-selects select{flex:1 1 130px;min-width:0}
  .cfdwb-km-kv{grid-template-columns:minmax(0,1fr)}
  .cfdwb-km-kv dt{border-bottom:0;padding-bottom:0;padding-top:6px}
  .cfdwb-km-kv dd{padding-top:1px}
  .cfdwb-km-item-head{gap:4px}
  .cfdwb-km-tl-item,.cfdwb-km-lesson-item,.cfdwb-km-question-item{padding:12px}
  .cfdwb-km-edge-path{font-size:12.5px}
}
`;

    const V2_CSS_START = `
.cfdwb-start{margin:0;padding:15px 17px;border:1px solid var(--cfd-brand-line);border-radius:16px;background:var(--cfd-surface);box-shadow:var(--cfd-shadow-card);display:flex;flex-direction:column;gap:10px;min-width:0}
.cfdwb-start-main{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;min-width:0}
.cfdwb-start-copy{display:flex;align-items:flex-start;gap:12px;min-width:0;flex:1 1 380px}
.cfdwb-start-ico{width:38px;height:38px;border-radius:12px;background:var(--cfd-brand-soft);border:1px solid var(--cfd-brand-line);color:var(--cfd-brand-ink);display:flex;align-items:center;justify-content:center;flex:0 0 auto}
.cfdwb-start-kicker{margin:0 0 2px;font-size:11.5px;font-weight:700;letter-spacing:.04em;color:var(--cfd-brand-ink);line-height:1.4}
.cfdwb-start-title{margin:0;font-size:16px;font-weight:700;line-height:1.45;color:var(--cfd-ink)}
.cfdwb-start-lead{margin:3px 0 0;font-size:12.5px;line-height:1.65;color:var(--cfd-ink-2)}
.cfdwb-start-actions{display:flex;flex-direction:column;align-items:flex-end;gap:6px;flex:0 1 auto;min-width:0}
.cfdwb-start-btn{min-height:42px;padding:9px 16px;font-size:13.5px;white-space:nowrap}
.cfdwb-start-hint{margin:0;max-width:310px;font-size:11.5px;line-height:1.55;color:var(--cfd-ink-3);text-align:right}
.cfdwb-start-fallback{border-top:1px dashed var(--cfd-line-2);padding-top:10px;display:flex;flex-direction:column;gap:6px;min-width:0}
.cfdwb-start-fallback-title{margin:0;font-size:12.5px;font-weight:700;line-height:1.55;color:var(--cfd-amber-ink)}
.cfdwb-start-steps{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:3px;font-size:12.5px;line-height:1.65;color:var(--cfd-ink-2)}
.cfdwb-start-prompt{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:2px;padding:7px 10px;border:1px solid var(--cfd-brand-line);border-radius:10px;background:var(--cfd-brand-soft);min-width:0}
.cfdwb-start-prompt code{flex:1 1 220px;min-width:0;font-family:inherit;font-size:12.5px;font-weight:650;line-height:1.5;color:var(--cfd-ink);user-select:all;overflow-wrap:anywhere}
@media (max-width:640px){.cfdwb-start{padding:13px}.cfdwb-start-actions{align-items:stretch;width:100%}.cfdwb-start-hint{max-width:none;text-align:left}.cfdwb-start-copy{gap:10px}.cfdwb-start-ico{width:32px;height:32px;border-radius:10px}.cfdwb-start-btn{width:100%;justify-content:center}}
.cfdwb-onb{margin:0;padding:13px 16px;border:1px solid var(--cfd-brand-line);border-radius:18px;background:var(--cfd-brand-soft);min-width:0;box-sizing:border-box}
.cfdwb-onb-head{display:flex;flex-wrap:wrap;align-items:center;gap:4px 10px;min-width:0}
.cfdwb-onb-badge{display:inline-flex;align-items:center;gap:5px;flex:0 0 auto;padding:3px 9px;border-radius:999px;border:1px solid var(--cfd-brand-line);background:var(--cfd-surface);color:var(--cfd-brand-ink);font-size:12px;font-weight:700;line-height:1.5}
.cfdwb-onb-title{margin:0;font-size:16px;line-height:1.4;font-weight:700;color:var(--cfd-ink);overflow-wrap:anywhere}
.cfdwb-onb-hint{margin:2px 0 0;flex:1 1 100%;font-size:12px;line-height:1.6;color:var(--cfd-ink-3);overflow-wrap:anywhere}
.cfdwb-onb-rows{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px 16px;margin-top:9px;min-width:0}
.cfdwb-onb-row{min-width:0}
.cfdwb-onb-q{display:block;margin-bottom:1px;font-size:12px;font-weight:700;line-height:1.5;color:var(--cfd-brand-ink);overflow-wrap:anywhere}
.cfdwb-onb-a{margin:0;font-size:12.5px;line-height:1.6;color:var(--cfd-ink);overflow-wrap:anywhere}
.cfdwb-onb-faq{margin-top:8px;padding-top:2px;border-top:1px solid var(--cfd-brand-line);min-width:0}
.cfdwb-onb-faq>summary{cursor:pointer;display:flex;align-items:center;gap:6px;min-height:34px;font-size:12.5px;font-weight:650;line-height:1.5;color:var(--cfd-ink-2);overflow-wrap:anywhere}
.cfdwb-onb-faq>summary:hover{color:var(--cfd-brand)}
.cfdwb-onb-faq[open]>summary{color:var(--cfd-brand);margin-bottom:3px}
.cfdwb-onb-faq-a{padding:0 2px 4px;font-size:13px;line-height:1.65;color:var(--cfd-ink-2);overflow-wrap:anywhere}
.cfdwb-onb-faq-card{background:var(--cfd-surface);border:1px solid var(--cfd-line);border-radius:14px;padding:8px 14px;margin-top:8px;box-sizing:border-box}
.cfdwb-onb-plain{margin:6px 0 4px;font-size:13.5px;line-height:1.6;font-weight:600;color:var(--cfd-ink);overflow-wrap:anywhere}
.cfdwb-onb-summary{margin:0 0 8px;font-size:13px;line-height:1.6;color:var(--cfd-ink-2);overflow-wrap:anywhere}
.cfdwb-shell:has(.cfdwb-detail-head) > .cfdwb-onb{display:none}
.cfdwb-onb-fold-card{padding:0;overflow:hidden}
.cfdwb-onb-fold-card>summary.cfdwb-onb-fold-summary{list-style:none;display:flex;flex-wrap:wrap;align-items:center;gap:5px 10px;cursor:pointer;min-height:44px;padding:13px 18px;box-sizing:border-box}
.cfdwb-onb-fold-card>summary.cfdwb-onb-fold-summary::-webkit-details-marker{display:none}
.cfdwb-onb-fold-card>summary.cfdwb-onb-fold-summary:hover .cfdwb-onb-fold-title{color:var(--cfd-brand)}
.cfdwb-onb-fold-title{display:inline-flex;align-items:center;gap:6px;min-width:0;font-size:15px;font-weight:650;line-height:1.4;color:var(--cfd-ink);overflow-wrap:anywhere}
.cfdwb-onb-fold-line{flex:1 1 180px;min-width:0;font-size:12.5px;line-height:1.55;color:var(--cfd-ink-3);overflow-wrap:anywhere}
.cfdwb-onb-fold-hint{flex:0 0 auto;font-size:12px;font-weight:650;color:var(--cfd-brand);white-space:nowrap}
.cfdwb-onb-fold-hint::after{content:' ▾';display:inline-block}
.cfdwb-onb-fold-hint .cfdwb-onb-hint-close{display:none}
.cfdwb-onb-fold-card[open] .cfdwb-onb-fold-hint .cfdwb-onb-hint-open{display:none}
.cfdwb-onb-fold-card[open] .cfdwb-onb-fold-hint .cfdwb-onb-hint-close{display:inline}
.cfdwb-onb-fold-card[open]>summary.cfdwb-onb-fold-summary{border-bottom:1px solid var(--cfd-line)}
.cfdwb-onb-fold-card[open] .cfdwb-onb-fold-hint::after{content:' ▴'}
.cfdwb-onb-fold-body{padding:12px 18px 16px;min-width:0}
.cfdwb-onb-fold{border-top:1px solid var(--cfd-line);margin-top:8px;padding-top:6px;min-width:0}
.cfdwb-onb-fold>summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:6px;min-height:34px;font-size:12.5px;font-weight:650;line-height:1.5;color:var(--cfd-ink-2);overflow-wrap:anywhere}
.cfdwb-onb-fold>summary::-webkit-details-marker{display:none}
.cfdwb-onb-fold>summary::before{content:'▸';flex:0 0 auto;font-size:12px;color:var(--cfd-brand)}
.cfdwb-onb-fold[open]>summary::before{content:'▾'}
.cfdwb-onb-fold>summary:hover{color:var(--cfd-brand)}
.cfdwb-onb-artifact-detail{margin-top:5px}
@media (max-width:1000px){.cfdwb-onb-rows{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:640px){
.cfdwb-onb{padding:12px 13px;border-radius:14px}
.cfdwb-onb-rows{grid-template-columns:minmax(0,1fr)}
.cfdwb-onb-fold-card>summary.cfdwb-onb-fold-summary{padding:12px 14px}
.cfdwb-onb-fold-body{padding:10px 14px 14px}
}


`;

    const V2_CSS_FEEDBACK = `
/* ===== Feedback-driven container layout, compact first screen and readable details ===== */
.cfdwb-root{container-type:inline-size;container-name:cfdwb;overflow-x:clip}
.cfdwb-shell{padding-top:18px;gap:12px}
.cfdwb-eyebrow{margin-bottom:3px;font-size:11.5px}
.cfdwb-h1{font-size:32px;margin-bottom:4px}
.cfdwb-lead{font-size:13px;line-height:1.6}
.cfdwb-panels{gap:12px}
.cfdwb-tabs{padding:4px;border-radius:14px}
.cfdwb-tab{padding:7px 13px;min-height:36px;font-size:13px}
.cfdwb-root.is-help-rail-hidden .cfdwb-layout{display:block;padding:0 16px;max-width:none}
.cfdwb-root.is-help-rail-hidden .cfdwb-layout>.cfdwb-shell{max-width:none;width:100%;margin:0;padding:14px 0 28px;gap:10px}
.cfdwb-root.is-help-rail-hidden .cfdwb-topbar>.cfdwb-topbar-in{max-width:none;padding:8px 16px}
.cfdwb-root.is-help-rail-hidden .cfdwb-layout>.cfdwb-help:not(.is-drawer){display:none}
.cfdwb-root.is-help-rail-hidden .cfdwb-eyebrow{margin-bottom:1px;font-size:11px}
.cfdwb-root.is-help-rail-hidden .cfdwb-h1{font-size:28px;margin-bottom:2px}
.cfdwb-root.is-help-rail-hidden .cfdwb-lead{font-size:12px;line-height:1.5}
.cfdwb-root.is-help-rail-hidden .cfdwb-tabs{padding:3px;border-radius:13px}
.cfdwb-root.is-help-rail-hidden .cfdwb-tab{min-height:34px;padding:6px 12px;font-size:12.5px}
.cfdwb-help-open{min-height:36px;padding:5px 11px;display:inline-flex;align-items:center;gap:5px;white-space:nowrap}
.cfdwb-help-open .help-q{display:inline-flex;align-items:center;justify-content:center;width:17px;height:17px;border-radius:50%;border:1.5px solid currentColor;font-size:11px;font-weight:800;line-height:1;flex:0 0 auto}
.cfdwb-help.is-drawer{display:flex!important;position:fixed;top:0;right:0;bottom:0;width:min(420px,calc(100vw - 28px));height:100vh;height:100dvh;max-height:100vh;max-height:100dvh;margin:0;z-index:90;border-radius:18px 0 0 18px;box-shadow:-12px 0 36px rgba(15,23,42,.24);overflow:hidden}
.cfdwb-help.is-drawer .cfdwb-help-body{max-height:none;min-height:0;flex:1 1 auto;padding-bottom:14px}
.cfdwb-help.is-drawer .cfdwb-help-head{padding-top:14px}
.cfdwb-help-drawer-close{min-height:32px;padding:5px 10px;border-radius:9px;font-size:12px;font-weight:650;background:var(--cfd-surface);border:1px solid var(--cfd-line-2);color:var(--cfd-ink-2);cursor:pointer;font-family:inherit}
.cfdwb-help-drawer-close:hover{border-color:var(--cfd-brand);color:var(--cfd-brand)}
.cfdwb-help-drawer-x{width:30px;height:30px;padding:0;border-radius:9px;border:1px solid var(--cfd-line-2);background:var(--cfd-surface);color:var(--cfd-ink-2);font-size:17px;line-height:1;cursor:pointer;font-family:inherit}
.cfdwb-help-drawer-x:hover{border-color:var(--cfd-brand);color:var(--cfd-brand)}
.cfdwb-help-backdrop{position:fixed;inset:0;z-index:80;display:block;width:100%;height:100%;margin:0;padding:0;border:0;background:rgba(15,23,42,.36);cursor:pointer}
/* Compact onboarding: summary bar + expandable full four-question guide */
.cfdwb-onb.cfdwb-onb-compact{display:block;margin:0;padding:0;border-radius:14px;background:var(--cfd-brand-soft);overflow:hidden;box-sizing:border-box}
.cfdwb-onb-compact>summary.cfdwb-onb-summary-bar{list-style:none;display:flex;flex-wrap:wrap;align-items:center;gap:2px 8px;min-width:0;min-height:36px;padding:6px 11px;cursor:pointer;box-sizing:border-box}
.cfdwb-onb-compact>summary.cfdwb-onb-summary-bar::-webkit-details-marker{display:none}
.cfdwb-onb-compact>summary.cfdwb-onb-summary-bar::after{content:'▾';margin-left:auto;flex:0 0 auto;font-size:11px;color:var(--cfd-brand);font-weight:700}
.cfdwb-onb-compact[open]>summary.cfdwb-onb-summary-bar::after{content:'▴'}
.cfdwb-onb-compact>summary.cfdwb-onb-summary-bar:hover .cfdwb-onb-title{color:var(--cfd-brand)}
.cfdwb-onb-compact .cfdwb-onb-badge{padding:1px 7px;font-size:10.5px;line-height:1.5}
.cfdwb-onb-compact .cfdwb-onb-title{font-size:13px;line-height:1.4;margin:0}
.cfdwb-onb-compact .cfdwb-onb-sum-hint{font-size:11px;line-height:1.4;color:var(--cfd-ink-2);min-width:0;overflow-wrap:anywhere;flex:1 1 260px}
.cfdwb-onb-compact .cfdwb-onb-body{padding:4px 12px 10px;border-top:1px solid var(--cfd-brand-line);min-width:0}
.cfdwb-onb-compact .cfdwb-onb-rows{grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr));gap:5px 12px;margin-top:5px}
.cfdwb-onb-compact .cfdwb-onb-q{font-size:11.5px;line-height:1.4}
.cfdwb-onb-compact .cfdwb-onb-a{font-size:11.5px;line-height:1.55}
.cfdwb-onb-compact .cfdwb-onb-faq{margin-top:4px;padding-top:0;padding-bottom:0}
.cfdwb-onb-compact .cfdwb-onb-faq>summary{min-height:30px;font-size:11.5px}
.cfdwb-onb-compact .cfdwb-onb-faq-a{font-size:12px;line-height:1.6}
/* Compact start-analysis bar (keeps the full existing copy and button contract) */
.cfdwb-start{padding:8px 12px;gap:3px;border-radius:14px}
.cfdwb-start-main{gap:7px 10px;flex-wrap:nowrap;align-items:center}
.cfdwb-start-copy{gap:8px;flex:1 1 280px;align-items:center}
.cfdwb-start-ico{width:30px;height:30px;border-radius:9px}
.cfdwb-start-kicker{font-size:10.5px;margin-bottom:1px;line-height:1.3}
.cfdwb-start-title{font-size:13px;line-height:1.35}
.cfdwb-start-lead{font-size:11px;line-height:1.4;margin-top:1px}
.cfdwb-start-actions{flex-direction:row;align-items:center;gap:7px;flex:0 1 auto;min-width:0}
.cfdwb-start-btn{min-height:34px;padding:5px 11px;font-size:12.5px}
.cfdwb-start-hint{max-width:230px;font-size:10.5px;line-height:1.4;text-align:left}
/* Jobs toolbar + card density for a task-first first screen */
.cfdwb-jobs-shell{gap:8px}
.cfdwb-focus-summary{padding:8px 11px;gap:4px;border-radius:14px}
.cfdwb-focus-summary-title{font-size:12.5px}
.cfdwb-focus-summary-note{font-size:11px;line-height:1.45}
.cfdwb-focus-sum-list{gap:3px}
.cfdwb-focus-sum-item{padding:4px 7px;gap:1px 7px;font-size:11.5px}
.cfdwb-brief{padding:7px 10px;font-size:11.5px;line-height:1.55;border-radius:12px;gap:7px}
.cfdwb-brief .brief-ico{width:18px;height:18px;font-size:11px}
.cfdwb-filterbar{padding:6px 8px;gap:5px;border-radius:13px}
.cfdwb-solver-filter{gap:4px}
.cfdwb-jobs-chip{min-height:30px;padding:4px 9px;font-size:11.5px;gap:4px}
.cfdwb-jobs-input,.cfdwb-jobs-select{min-height:32px;padding:4px 8px;font-size:12px;border-radius:10px}
.cfdwb-jobs-btn-small{min-height:32px;padding:4px 9px}
.cfdwb-section{gap:6px}
.cfdwb-section-title{font-size:13.5px}
.cfdwb-section-count{min-width:22px;height:20px;font-size:11px}
.cfdwb-section-head{padding:0 1px}
.cfdwb-job-stack{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,430px),1fr));gap:10px;align-items:start;min-width:0}
.cfdwb-jobcard,.cfdwb-jobs-jobcard{padding:11px 14px 9px;gap:4px;border-radius:15px}
.cfdwb-job-top{gap:4px 10px}
.cfdwb-job-title{font-size:16px;line-height:1.36;margin-top:1px}
.cfdwb-onb-plain{margin:2px 0 1px;font-size:12.5px;line-height:1.5}
.cfdwb-job-verdict{font-size:12.5px;line-height:1.5}
.cfdwb-job-bottom{gap:4px 10px;margin-top:1px}
.cfdwb-job-facts{font-size:11.5px;line-height:1.45;gap:1px 0}
.cfdwb-job-id{font-size:10.5px;line-height:1.35}
.cfdwb-job-side{gap:0}
.cfdwb-job-side .cfdwb-jobs-btn-link{min-height:30px;padding:3px 4px;font-size:12px}
.cfdwb-jobs-btn-link{min-height:32px}
/* Detail layout follows the measured workbench container, not only the window. */
.cfdwb-root.is-detail-narrow .cfdwb-detail-grid{grid-template-columns:minmax(0,1fr)}
.cfdwb-root.is-detail-narrow .cfdwb-detail-side{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:12px;align-items:start}
.cfdwb-root.is-detail-narrow .cfdwb-detail-main,.cfdwb-root.is-detail-narrow .cfdwb-detail-side{gap:12px}
.cfdwb-detail-focus{margin:1px 0 10px;min-width:0}
.cfdwb-root.is-help-rail-hidden .cfdwb-detail-head{scroll-margin-top:70px}
.cfdwb-live-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr));gap:14px}
.cfdwb-live-grid.single{grid-template-columns:minmax(0,1fr)}
.cfdwb-res-chart-box{padding:8px 9px 6px;min-width:0}
.cfdwb-res-chart-box svg,.cfdwb-force-chart-box svg{display:block;width:100%;min-width:0;height:auto}
.cfdwb-res-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,215px),1fr));gap:6px 8px;margin-top:8px}
.cfdwb-res-item{align-items:start;padding:6px 8px;gap:2px 6px}
.cfdwb-res-item .ri-name{white-space:normal;overflow:visible;text-overflow:clip;overflow-wrap:anywhere;min-width:0;line-height:1.38;font-size:11.5px}
.cfdwb-res-item .ri-val{white-space:nowrap;align-self:start;font-size:11.5px;line-height:1.4}
.cfdwb-res-item .ri-dot{margin-top:4px}
.cfdwb-trend-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr));gap:8px}
.cfdwb-trend-card{padding:9px 10px 8px}
/* Focus confirmation panel: full-width card flow, readable option grid, visible sticky action bar. */
.cfdwb-focus-panel{width:100%;box-sizing:border-box;padding:13px 15px;gap:9px;border-radius:14px;scroll-margin-top:72px}
.cfdwb-focus-panel-head{gap:8px 12px}
.cfdwb-focus-panel-title{font-size:14px}
.cfdwb-focus-panel-desc{font-size:12px;line-height:1.6}
.cfdwb-focus-options{grid-template-columns:repeat(auto-fit,minmax(min(100%,200px),1fr));gap:7px;max-height:none;overflow:visible;padding:0}
.cfdwb-focus-option{padding:8px 9px;gap:7px;border-radius:10px;min-height:44px}
.cfdwb-focus-option input{margin-top:3px;width:16px;height:16px}
.cfdwb-focus-option-text{gap:1px}
.cfdwb-focus-option-text strong{font-size:13px;line-height:1.35;font-weight:680}
.cfdwb-focus-option-meta{font-size:11px;line-height:1.4;color:var(--cfd-ink-3);overflow-wrap:anywhere}
.cfdwb-focus-selected,.cfdwb-focus-options-hint,.cfdwb-focus-note-label,.cfdwb-focus-panel-note{font-size:12px;line-height:1.55}
.cfdwb-focus-note{min-height:50px;font-size:12.5px;line-height:1.55;padding:8px 10px}
.cfdwb-focus-panel-actions{position:sticky;bottom:-1px;z-index:5;display:flex;justify-content:flex-end;align-items:center;gap:8px;flex-wrap:wrap;margin-top:1px;padding:9px 0 5px;background:var(--cfd-surface);border-top:1px solid var(--cfd-line)}
.cfdwb-focus-panel-actions .cfdwb-jobs-btn{min-height:36px;padding:6px 12px;font-size:12.5px}
.cfdwb-detail-goal-orig{margin:3px 0 0;font-size:11.5px;line-height:1.55;color:var(--cfd-ink-3);min-width:0}
.cfdwb-detail-goal-orig>summary{cursor:pointer;display:inline-flex;align-items:center;gap:4px;min-height:26px;color:var(--cfd-brand);font-weight:600}
.cfdwb-detail-goal-orig>p{margin:4px 0 0;padding:6px 8px;border-left:2px solid var(--cfd-line-2);background:var(--cfd-surface-2);border-radius:0 8px 8px 0;color:var(--cfd-ink-2);overflow-wrap:anywhere;font-size:11.5px;line-height:1.55}
@media (max-width:760px){
  .cfdwb-root.is-help-rail-hidden .cfdwb-layout{padding:0 10px}
  .cfdwb-root.is-help-rail-hidden .cfdwb-shell{padding-top:10px}
  .cfdwb-start{padding:8px 10px}
  .cfdwb-start-main{flex-wrap:wrap}
  .cfdwb-start-actions{flex:1 1 100%;flex-wrap:wrap;gap:5px 8px}
  .cfdwb-start-btn{min-height:36px}
  .cfdwb-start-hint{max-width:none;flex:1 1 180px}
  .cfdwb-focus-panel{padding:11px 11px;border-radius:12px}
  .cfdwb-focus-options{grid-template-columns:minmax(0,1fr)}
  .cfdwb-job-stack{grid-template-columns:minmax(0,1fr)}
  .cfdwb-help.is-drawer{width:min(420px,calc(100vw - 12px));border-radius:16px 0 0 16px}
}
`;

    /* ---------- v2 presentational helpers (pure, no business writes) ---------- */
    /* ===== Hover help: bilingual registry, safe math renderer, inference, panel ===== */
    const HELP_UI = {
      zh: {
        kicker: '悬停帮助', regionLabel: '悬停帮助与公式说明', title: '界面说明', bodyLabel: '帮助内容', formulaLabel: '公式',
        lead: '把鼠标移到任意界面元素上查看说明；按住 Alt（左右均可）锁定帮助后，可把鼠标移入这里上下滚动查看（支持公式）。',
        stateTracking: '自动跟随', lockedHint: '已锁定（松开 Alt 解锁）',
        lockTip: '按住 Alt 键（左右均可，含 AltGraph）锁定当前说明；松开即解锁并恢复跟随悬停。窗口失焦也会自动解锁。',
        followFoot: '悬停或 Tab 聚焦更新 · 可上下滚动', lockedFoot: '已锁定 · 可用滚轮或触控板滚动',
        collapse: '折叠', expand: '展开', unknownRegion: '当前页面',
        fallbackTitle: '界面元素：{kind}',
        fallbackBody: '这是一个{kind}，可见文字：“{text}”。它位于“{region}”区域。没有针对它的单独词条，以上说明来自元素类型、可见文字与所在区域；如需更具体的解释，可把这段文字和所在位置告诉助手。',
        fallbackNoText: '（无可见文字）', fallbackAria: '无障碍标签：“{label}”。',
        fallbackTip: '提示：主要指标、卡片、标签和表头都有详细词条；悬停其标题或徽章即可查看。',
        kinds: { button: '按钮', link: '链接', input: '输入框', select: '下拉选择', textarea: '多行输入', label: '表单标签', summary: '可展开条目', th: '表头', td: '表格单元格', code: '代码或字面值', heading: '标题', text: '文字', image: '图形', region: '区域', generic: '界面元素' },
        parseError: '公式未能解析，显示原文',
      },
      en: {
        kicker: 'Hover help', regionLabel: 'Hover help and formula explanations', title: 'Interface guide', bodyLabel: 'Help content', formulaLabel: 'Formula',
        lead: 'Move the pointer over any interface element to see its explanation. Hold Alt (left or right) to lock the help, then move into this panel and scroll (formulas supported).',
        stateTracking: 'Follows pointer', lockedHint: 'Locked (release Alt to unlock)',
        lockTip: 'Hold Alt (left or right, including AltGraph) to lock the current entry; release to unlock and resume following the pointer. Window blur also unlocks.',
        followFoot: 'Updates on hover or Tab focus · scrollable', lockedFoot: 'Locked · scroll with wheel or touchpad',
        collapse: 'Collapse', expand: 'Expand', unknownRegion: 'current page',
        fallbackTitle: 'Interface element: {kind}',
        fallbackBody: 'This is a {kind} with visible text: "{text}". It sits in the "{region}" area. No dedicated entry exists for it; this explanation is inferred from the element type, visible text and region. Ask the assistant with this text and location for a more specific explanation.',
        fallbackNoText: '(no visible text)', fallbackAria: 'Accessible label: "{label}".',
        fallbackTip: 'Tip: key metrics, cards, tabs and headers have dedicated entries; hover their title or badge.',
        kinds: { button: 'button', link: 'link', input: 'input', select: 'select', textarea: 'textarea', label: 'form label', summary: 'disclosure summary', th: 'table header', td: 'table cell', code: 'code or literal', heading: 'heading', text: 'text', image: 'graphic', region: 'region', generic: 'interface element' },
        parseError: 'Formula could not be parsed — showing raw text',
      },
    };
    const HELP_ENTRIES = {
      "copyAction": {
        "zh": { "title": "复制与文本操作", "body": "只把当前按钮对应的文字复制到剪贴板，不会发送消息、启动计算或修改任务；复制结果会明确显示成功或失败。", "note": "" },
        "en": { "title": "Copy and text actions", "body": "Copies only the text for this button to the clipboard; it never sends a message, starts compute or edits tasks. Success and failure are reported explicitly.", "note": "" },
      },
      "routeB": {
        "zh": {
          "title": "已有网格 · 直接配置计算（通用路径）",
          "body": "“已有网格”是通用求解路径：在已有或经确认的网格与边界命名上配置工况，交给求解器迭代，再读取力、残差与后处理结果。它适合“已有网格 + 边界区域命名 + 明确关注量”的任务；工作台只展示这类任务的状态与证据，不会在这里启动计算。",
          "note": "怎么看：先确认任务卡片里的路线、网格标签与工况，再核对状态和结果证据。"
        },
        "en": {
          "title": "Existing mesh · direct case setup (generic path)",
          "body": "The existing-mesh path is the generic solve path: configure a case on an existing or approved mesh with named boundary zones, let the solver iterate, then read forces, residuals and postprocessing. It fits tasks with a mesh, named zones and a clear quantity of interest; this workbench only shows status and evidence and never starts compute here.",
          "note": "How to read: check the route, mesh label and case on the task card, then verify status and result evidence."
        }
      },
      "routeA": {
        "zh": {
          "title": "从几何到网格（规划中的分阶段准备）",
          "body": "这是一条规划中的分阶段准备路径：解析几何、确认配方、建立外域与网格、检查质量，再交给已有网格的通用计算路径。当前尚未开放，界面不会为它伪造任务或进度；真实求解仍需你另行确认与授权。",
          "note": "怎么看：该路径尚未开放；当前可用的是已有网格的直接计算路径。"
        },
        "en": {
          "title": "Geometry to mesh (planned staged preparation)",
          "body": "This is a planned staged-preparation path: parse geometry, confirm the recipe, build the enclosure and mesh, check quality, then hand off to the generic existing-mesh compute path. It is not available yet and the UI never fabricates tasks or progress for it; real solves still need separate confirmation and authorization.",
          "note": "How to read: this path is not available yet; the existing-mesh direct compute path is available."
        }
      },
      "status": {
        "zh": {
          "title": "任务状态与“未收敛”",
          "body": "状态徽章汇总任务所处阶段与结果判定：运行中、等待批准、已完成、失败或取消。“未收敛”表示迭代结束或停止时没有满足全部收敛判据；它不等于“算错了”，但结果只能作有限参考，不能当作已收敛或验证通过的结论。绿色只留给严格收敛、无警告且证据齐全的结果。",
          "note": "怎么看：同时看状态徽章、判定说明和 caveat；有疑问时以证据记录为准。"
        },
        "en": {
          "title": "Task status and \"not converged\"",
          "body": "The status badge summarizes the task stage and outcome: running, waiting for approval, completed, failed or cancelled. \"Not converged\" means the iteration stopped without satisfying every convergence criterion; it does not mean the numbers are wrong, but they are only a bounded reference, not a converged or verified conclusion. Green is reserved for strictly converged, warning-free results with complete evidence.",
          "note": "How to read: read the badge together with the verdict text and caveats; evidence records take precedence."
        }
      },
      "heartbeat": {
        "zh": {
          "title": "心跳（Heartbeat）",
          "body": "心跳是运行中的求解器或后端定期写出的“仍活着”时间戳。新鲜心跳表示最近仍有更新；心跳超时只说明界面暂时收不到新信号，可能卡住、已中断或只是上报延迟，不能据此断言任务仍在运行或已经失败。",
          "note": "怎么看：结合阶段、进度和最后更新时间一起判断；没有心跳的旧任务不会补造心跳。"
        },
        "en": {
          "title": "Heartbeat",
          "body": "A heartbeat is a periodic \"still alive\" timestamp written by the running solver or backend. A fresh heartbeat means recent updates; a stale heartbeat only means the UI has not received a new signal recently, so the task may be stuck, interrupted or merely delayed in reporting. Do not treat it as proof that the task is running or has failed.",
          "note": "How to read: judge together with stage, progress and last update time; legacy tasks without heartbeats never get an invented one."
        }
      },
      "progress": {
        "zh": {
          "title": "任务进度",
          "body": "任务进度由已完成步数与目标步数（或工况完成数）构成。进度条只反映“跑了多少步”，不代表“结果有多准”；步数达到上限时仍可能未收敛。进度未上报的旧任务只按最终结果重建，不绘制实时曲线，也不伪造心跳。",
          "note": "怎么看：进度百分比与状态徽章分开理解；达到 100% 不等于已收敛。"
        },
        "en": {
          "title": "Task progress",
          "body": "Task progress combines completed steps over target steps (or completed cases over total cases). The bar only says how far the run has gone, not how accurate the result is; a run can reach its step limit and still be unconverged. Legacy tasks without progress reports are reconstructed from final results only, with no live curves and no invented heartbeat.",
          "note": "How to read: treat progress separately from the status badge; reaching 100% is not convergence."
        }
      },
      "batchProgress": {
        "zh": {
          "title": "批量运行进度",
          "body": "批量运行把同一计划里的多个工况按顺序执行，每个工况都有完成、失败、跳过或未运行的计数。这里只读取既有的批量记录与状态文件：显示批次 id、状态、进度条、当前项与最后更新时间；不会启动、恢复或批准任何运行，也不展示本机路径、错误消息或审批人。状态文件损坏时只显示计划记录并标注进度不可读。",
          "note": "怎么看：进度百分比按已完成工况数 / 总工况数计算；达到 100% 不等于每个工况都成功，还要看失败与跳过计数。"
        },
        "en": {
          "title": "Batch run progress",
          "body": "A batch runs the cases of one plan sequentially and counts each case as completed, failed, skipped or not run. This panel only reads existing batch records and state files: it shows the batch id, status, progress bar, current item and last update time; it never starts, resumes or approves a run and never shows local paths, error messages or approvers. If a state file is corrupt, only the plan record is shown and progress is marked unreadable.",
          "note": "How to read: progress is completed cases over total cases; reaching 100% does not mean every case succeeded, so also check the failed and skipped counts."
        }
      },
      "residuals": {
        "zh": {
          "title": "残差（Residuals）",
          "body": "残差衡量每一步迭代后各守恒方程的不平衡程度，通常用对数坐标显示；曲线整体下降并趋于平台，说明离散方程逐步被满足。残差只是收敛判据的一部分：不同求解器与方程的缩放方式不同，不能只看某一条曲线或绝对值大小下结论。",
          "formula": "$$R_k=\\left\\|r_k\\right\\|$$",
          "note": "示意：把第 k 个方程的不平衡量 r_k 取范数；实际缩放方式与阈值以求解器输出和任务判据为准。"
        },
        "en": {
          "title": "Residuals",
          "body": "Residuals measure how far each conservation equation is from balance after an iteration, usually plotted on a log scale. A falling curve that levels off suggests the discrete equations are being satisfied. Residuals are only part of convergence: solvers and equations scale residuals differently, so do not judge from one curve or an absolute magnitude alone.",
          "formula": "$$R_k=\\left\\|r_k\\right\\|$$",
          "note": "Illustration: the norm of the imbalance r_k for equation k; actual scaling and thresholds follow the solver output and the task criteria."
        }
      },
      "convergence": {
        "zh": {
          "title": "收敛判据",
          "body": "收敛判据是预先设定的停止条件组合，常见包括残差阈值、监测量（力或系数）随迭代趋稳、质量或能量守恒等。达到迭代上限、残差下降但未达阈值、或监测量仍漂移，都应如实标为未收敛或“仅实时观测”。看到“已完成”时还要看它是否真正收敛、是否有警告与证据复核。",
          "note": "怎么看：先看判定说明里声明了哪些判据，再看哪些满足、哪些缺失；不要用单一指标替代全部判据。"
        },
        "en": {
          "title": "Convergence criteria",
          "body": "Convergence criteria are a predefined set of stopping conditions, commonly residual thresholds, stable monitored forces or coefficients, and mass or energy balance. Hitting the iteration cap, residuals falling without reaching thresholds, or still-drifting monitors should all be reported honestly as unconverged or live-observation-only. When a task says completed, still check whether it truly converged, whether there are warnings, and whether evidence was rechecked.",
          "note": "How to read: see which criteria the verdict declares, then which are met and which are missing; never let one indicator stand in for all criteria."
        }
      },
      "coefficients": {
        "zh": {
          "title": "CD / CL 与参考值",
          "body": "阻力系数与升力系数把力和来流动压、参考面积联系起来，便于不同工况对比。参考值（密度 $\\rho$、速度 $U$、参考面积 $A$、参考长度）必须与任务设定一致，否则系数不可比。下标 x/y 或 axial/normal 表示坐标轴方向；不同软件的轴向约定可能不同，比较前先核对。",
          "formula": "$$C_D=\\frac{F_x}{\\frac12\\rho U^2 A},\\qquad C_L=\\frac{F_L}{\\frac12\\rho U^2 A}$$",
          "note": "动压 $q_\\infty=\\frac12\\rho U^2$；$Re=\\frac{\\rho U D}{\\mu}$ 用来判断流态。以上是定义式，实际符号与参考量以算例配置为准。"
        },
        "en": {
          "title": "CD / CL and reference values",
          "body": "Drag and lift coefficients relate force to free-stream dynamic pressure and reference area so cases can be compared. Reference values (density $\\rho$, velocity $U$, reference area $A$, reference length) must match the case setup, or coefficients are not comparable. Subscripts x/y or axial/normal denote axis directions; axis conventions can differ between codes, so check them before comparing.",
          "formula": "$$C_D=\\frac{F_x}{\\frac12\\rho U^2 A},\\qquad C_L=\\frac{F_L}{\\frac12\\rho U^2 A}$$",
          "note": "Dynamic pressure $q_\\infty=\\frac12\\rho U^2$; $Re=\\frac{\\rho U D}{\\mu}$ characterizes the flow regime. These are definitions; actual signs and references follow the case configuration."
        }
      },
      "reynolds": {
        "zh": {
          "title": "雷诺数 Re",
          "body": "雷诺数衡量惯性力与黏性力的相对大小，决定流动由层流还是湍流主导。特征长度 $D$（圆管直径、弦长或模型长度）与物性取值必须说明清楚，否则同一个 Re 可能对应完全不同的工况。",
          "formula": "$$Re=\\frac{\\rho U D}{\\mu}=\\frac{U D}{\\nu}$$",
          "note": "$\\rho$ 为密度，$U$ 为来流速度，$\\mu$ 为动力黏度，$\\nu=\\mu/\\rho$ 为运动黏度。"
        },
        "en": {
          "title": "Reynolds number Re",
          "body": "The Reynolds number compares inertial and viscous effects and indicates whether a flow is laminar- or turbulence-dominated. The characteristic length $D$ (diameter, chord or model length) and fluid properties must be stated clearly; otherwise the same Re can describe very different cases.",
          "formula": "$$Re=\\frac{\\rho U D}{\\mu}=\\frac{U D}{\\nu}$$",
          "note": "$\\rho$ is density, $U$ free-stream speed, $\\mu$ dynamic viscosity and $\\nu=\\mu/\\rho$ kinematic viscosity."
        }
      },
      "forces": {
        "zh": {
          "title": "力与力矩",
          "body": "合力是所有壁面压力与黏性剪切应力的积分，按 x/y/z 分量显示；力矩是力对指定参考点的叉积，会随参考点变化。正方向、坐标系与参考点必须与设置一致，比较不同任务或论文数值前先统一这些约定。",
          "formula": "$$\\mathbf{F}=\\int_A\\left(-p\\mathbf{n}+\\mathbf{\\tau}\\right)dA,\\qquad \\mathbf{M}=\\mathbf{r}\\times\\mathbf{F}$$",
          "note": "分量为 0 或缺失时界面会如实显示“未上报/不完整”，不会用 0 补齐。"
        },
        "en": {
          "title": "Forces and moments",
          "body": "Net force is the integral of pressure and viscous shear stress over the walls, shown as x/y/z components; moment is the cross product of force with the lever arm about a chosen reference point and changes with that point. Sign conventions, axes and reference points must match the setup before comparing across tasks or with papers.",
          "formula": "$$\\mathbf{F}=\\int_A\\left(-p\\mathbf{n}+\\mathbf{\\tau}\\right)dA,\\qquad \\mathbf{M}=\\mathbf{r}\\times\\mathbf{F}$$",
          "note": "Zero or missing components are shown honestly as not reported or incomplete, never padded with zeros."
        }
      },
      "fieldWatch": {
        "zh": {
          "title": "实时流场探针（关注量）",
          "body": "当 YAML 的 results.watch 声明了点探针与变量后，瞬态 driver 每 N 个时间步从真实 PyFluent 会话读取这些坐标处的标量场值（压力、速度分量/速度幅值、涡量幅值等），写入 *_field_history.json，再投影到任务进度的 sample_batch.fields 并显示在这里。位置是固定的点探针，不是全场云图或切片快照；未采样、读取失败或字段不可用时不画点、不用 0 代替，并记录失败次数。",
          "note": "怎么看：先看探针位置、变量单位、最新采样步/时间与采样方式；曲线只连接已上报的真实采样点，单点不画线；瞬时值不代表收敛或验证级结论。"
        },
        "en": {
          "title": "Live flow-field probes (quantities of interest)",
          "body": "When the YAML results.watch declares point probes and variables, the transient driver reads scalar field values at those coordinates from the real PyFluent session every N time steps (pressure, velocity components/magnitude, vorticity magnitude and similar), writes *_field_history.json, then projects rows into job-progress sample_batch.fields for display here. These are fixed point probes, not full-field contour or slice snapshots; unsampled, failed or unavailable values are never drawn or replaced by 0, and failures are counted.",
          "note": "How to read: check probe position, variable unit, latest sampled step/time and sampling method first; curves connect reported real samples only and a single point is not drawn as a line; instantaneous values are not convergence or validation claims."
        }
      },
      "strouhal": {
        "zh": {
          "title": "St（斯特劳哈尔数）与周期",
          "body": "对周期性脱落或振荡的流动，斯特劳哈尔数把频率 $f$、特征长度 $D$ 与来流速度 $U$ 无量纲化；周期 $T$ 是频率的倒数。只有信号确实呈周期振荡时，从频谱主峰或峰值间隔读出的 $f$ 才有意义，否则不要硬算 St。",
          "formula": "$$St=\\frac{f D}{U},\\qquad T=\\frac{1}{f},\\qquad f=\\frac{St\\,U}{D}$$",
          "note": "怎么看：先确认时程已进入统计平稳段，再从频谱主峰或相邻周期取平均频率。"
        },
        "en": {
          "title": "Strouhal number St and period",
          "body": "For periodic shedding or oscillation, the Strouhal number makes frequency $f$, characteristic length $D$ and free-stream speed $U$ dimensionless; period $T$ is the reciprocal of frequency. Only when the signal is genuinely periodic does a frequency read from a spectral peak or peak spacing mean anything; otherwise do not force a St value.",
          "formula": "$$St=\\frac{f D}{U},\\qquad T=\\frac{1}{f},\\qquad f=\\frac{St\\,U}{D}$$",
          "note": "How to read: first confirm the time history has reached a statistically steady window, then take the dominant frequency or average spacing between peaks."
        }
      },
      "mesh": {
        "zh": {
          "title": "网格 · 单元数 · 质量",
          "body": "网格卡片展示节点、面、单元数量、网格质量摘要与文件哈希状态，帮助判断网格文件是否完整可用。文件校验通过只说明文件与记录一致，不代表体网格质量、求解收敛或验证通过。",
          "note": "怎么看：把单元数、质量摘要、文件哈希与残差、监测量放在一起看；文件复核通过不代表求解收敛。"
        },
        "en": {
          "title": "Mesh · cell count · quality",
          "body": "The mesh card shows node, face and cell counts, quality summary and file-hash status to help judge whether the mesh file is complete and usable. A file recheck pass only means the file matches the record, not volume-mesh quality, solve convergence or verification.",
          "note": "How to read: review cell count, quality summary and file hash together with residuals and monitors; a file recheck pass does not imply solve convergence."
        }
      },
      "yplus": {
        "zh": {
          "title": "y+（壁面无量纲距离）",
          "body": "y+ 描述第一层网格到壁面的距离相对于黏性底层尺度的位置；壁面函数与低雷诺数方法对 y+ 的期望范围不同，应以所选湍流模型的要求为准。界面里的“实测 y+”来自壁面数据；“离线初值”只是估算，不能当作求解后结果。",
          "formula": "$$y^+=\\frac{u_\\tau y}{\\nu},\\qquad u_\\tau=\\sqrt{\\frac{\\tau_w}{\\rho}}$$",
          "note": "怎么看：同时看均值、最大值与覆盖率或分布；只有单个均值时不要推断整面都满足要求。"
        },
        "en": {
          "title": "y+ (dimensionless wall distance)",
          "body": "y+ locates the first grid layer relative to the viscous sublayer scale. Wall-function and low-Reynolds approaches expect different y+ ranges, so follow the chosen turbulence model. A measured y+ comes from wall data; an offline initial guess is only an estimate and never a post-solve result.",
          "formula": "$$y^+=\\frac{u_\\tau y}{\\nu},\\qquad u_\\tau=\\sqrt{\\frac{\\tau_w}{\\rho}}$$",
          "note": "How to read: check mean, maximum and coverage or distribution together; one mean value does not prove the whole wall meets the target."
        }
      },
      "addedMass": {
        "zh": {
          "title": "附加质量与 $\\lambda_{22}$",
          "body": "附加质量表示物体在流体中加速时，周围流体随之加速所产生的等效惯性力；它与物体形状、邻近边界、振荡频率和流动状态有关。下面的公式是一种常见的无量纲化写法：把横向（2 方向）附加质量写成密度、参考长度三次方与无量纲加速度导数的组合。",
          "formula": "$$\\lambda_{22}=\\frac12\\rho L^3 Y'_{\\dot v}$$",
          "note": "$Y'_{\\dot v}$ 为无量纲横荡加速度导数，$L$ 为参考长度；系数定义与符号约定因文献和坐标轴而异，套用前请核对来源与参考量。"
        },
        "en": {
          "title": "Added mass and $\\lambda_{22}$",
          "body": "Added mass is the equivalent inertia from fluid accelerated with a body moving through it; it depends on body shape, nearby boundaries, oscillation frequency and flow state. The formula below is one common nondimensional form: lateral (2-direction) added mass as density, reference length cubed and a dimensionless acceleration derivative.",
          "formula": "$$\\lambda_{22}=\\frac12\\rho L^3 Y'_{\\dot v}$$",
          "note": "$Y'_{\\dot v}$ is the dimensionless sway acceleration derivative and $L$ a reference length; definitions and sign conventions vary by source and axes, so verify them before use."
        }
      },
      "caseLibrary": {
        "zh": {
          "title": "算例库 / 项目库 / 导入",
          "body": "算例库保存可复用的工况定义（几何或网格引用、边界条件、求解设置与参考值）；项目库按研究或项目把多个算例、运行与报告归在一起。导入是把外部已有配置或结果登记进来，不等于重新计算，也不代表数据已通过复核。",
          "note": "怎么看：先确认引用的是哪份网格或文件、哈希与版本是否一致，再看运行状态；工作台只读展示，导入和计算需由助手在获得授权后执行。"
        },
        "en": {
          "title": "Case library / project library / import",
          "body": "A case library stores reusable case definitions (geometry or mesh references, boundary conditions, solver settings and reference values); a project library groups cases, runs and reports by study or project. Importing registers an existing external configuration or result; it neither re-runs the case nor means the data passed a recheck.",
          "note": "How to read: confirm which mesh or file is referenced and whether hashes and versions match, then check run status; the workbench is read-only and import or compute is done by the assistant after approval."
        }
      },
      "csvOffline": {
        "zh": {
          "title": "CSV 与离线后处理",
          "body": "CSV 是逐行保存的表格数据，常见列包括迭代步或时间、残差、力与系数；离线后处理是在求解结束后读取保存的结果文件（而不是实时流）再计算监测量。离线结果与实时采样可能取点不同，报告中应注明来源、采样窗口以及是否同一保存态。",
          "note": "怎么看：先核对表头、单位、分隔符与缺测值；不要把缺失值当作 0，也不要混用不同时刻或不同参考量的列。"
        },
        "en": {
          "title": "CSV and offline postprocessing",
          "body": "CSV is row-based tabular data, commonly with iteration or time, residuals, forces and coefficients as columns. Offline postprocessing reads saved result files after the solve instead of a live stream. Offline and live samples may use different points, so reports should state the source, sampling window and whether it is the same saved state.",
          "note": "How to read: check headers, units, delimiters and missing values first; never treat missing values as 0 or mix columns from different times or references."
        }
      },
      "reportExport": {
        "zh": {
          "title": "报告与导出",
          "body": "报告把工况、设置、证据、结果、caveat 与文件哈希汇总成可审阅文档；导出只是把已有内容另存，不会启动求解，也不会改变原始数据。报告中的结论仍以证据记录为准，未收敛或带 caveat 的结果应保留限制说明。",
          "note": "怎么看：先看报告日期与对应任务，再核对关键数字是否与任务详情一致；本页不提供计算或批准操作。"
        },
        "en": {
          "title": "Reports and export",
          "body": "A report gathers case setup, evidence, results, caveats and file hashes into a reviewable document; export only saves existing content, never starts a solve and never changes raw data. Conclusions in a report still rely on the evidence records, and unconverged or caveated results must keep their limitations.",
          "note": "How to read: check the report date and matching task first, then confirm key numbers agree with the task details; this page offers no compute or approval action."
        }
      },
      "helpLock": {
        "zh": {
          "title": "锁定帮助（Alt，左右均可）",
          "body": "把鼠标移到任意界面元素上，右侧帮助区会显示对应说明。按住 Alt 键（左右均可，部分键盘标为 AltGr）即可锁定当前条目；锁定期间悬停其他元素不会替换内容，你可以把鼠标移入帮助区用滚轮或触控板上下滚动，公式会正常渲染。松开 Alt 即解锁并恢复跟随；窗口失焦也会自动解锁，避免卡住。",
          "note": "快捷键只拦截 Alt（左右均可）/ AltGraph，不影响正常输入。"
        },
        "en": {
          "title": "Lock help (Alt, left or right)",
          "body": "Hover any interface element and the help panel shows its explanation. Hold Alt (left or right; labelled AltGr on some keyboards) to lock the current entry; while locked, hovering other elements will not replace it, and you can move into the help panel to scroll with the wheel or touchpad while formulas render normally. Release Alt to unlock and resume following; window blur also unlocks so it never gets stuck.",
          "note": "Alt (left or right) and AltGraph are intercepted; normal typing is untouched."
        }
      },
      "helpPanel": {
        "zh": {
          "title": "悬停帮助区",
          "body": "帮助区固定在桌面端右侧（窄屏移到内容下方，可折叠），在任何标签页和任务详情页都可用。鼠标悬停、键盘 Tab 聚焦都会更新说明；普通元素没有专门词条时，会按元素类型、可见文字和所在区域给出兜底说明。条目里的公式由本地轻量渲染器排版，不加载外部资源。",
          "note": "怎么看：先看标题和正文，再看公式与提示；如果仍不清楚，可把元素文字连同所在标签页发给助手追问。"
        },
        "en": {
          "title": "Hover help panel",
          "body": "The help panel is sticky on the right on desktop (below the content on narrow screens, collapsible) and is available on every tab and task-detail page. Pointer hover and keyboard Tab focus both update it; plain elements without a dedicated entry get a fallback based on element type, visible text and region. Formulas are typeset by a small local renderer with no external resources.",
          "note": "How to read: start with the title and body, then formulas and tips; if still unclear, send the element text and active tab to the assistant."
        }
      },
      "evidence": {
        "zh": {
          "title": "已核验证据与知识检索",
          "body": "知识检索只返回知识库里通过核验的证据条目，并附带来源层级、原文引用与定位信息；未核验的线索不会混入结果。相关度分数只表示匹配程度，不等于证据可信度，引用时应看来源与 caveat。",
          "note": "怎么看：先看证据的来源层级与引用原文，再判断它是否适用于当前工况。"
        },
        "en": {
          "title": "Verified evidence and knowledge search",
          "body": "Knowledge search returns only verified evidence items from the knowledge base, with trust tier, source quote and locator; unverified leads are not mixed in. A relevance score only reflects text match, not trustworthiness, so cite the source and caveat.",
          "note": "How to read: check the trust tier and quoted source first, then decide whether it applies to the current case."
        }
      },
      "preflight": {
        "zh": {
          "title": "YAML 预检",
          "body": "预检只读取并检查配置文件的结构、字段与明显问题，不启动求解，也不代表真实网格或边界名已经确认。通过预检只说明配置形状没问题；真正运行前仍需核对 zone 与边界名称、工况和资源预算。",
          "note": "怎么看：把预检警告与错误逐条核对；预检通过不是运行许可，也不是收敛证明。"
        },
        "en": {
          "title": "YAML preflight",
          "body": "Preflight only reads and checks configuration structure, fields and obvious problems. It does not start a solve and does not confirm real mesh or boundary names. Passing preflight only means the config shape is valid; before any real run, still verify zone and boundary names, operating conditions and resource budgets.",
          "note": "How to read: review every warning and error; a preflight pass is neither run approval nor proof of convergence."
        }
      },
      "knowledgeMap": {
        "zh": {
          "title": "知识地图",
          "body": "知识地图以离线快照展示节点（概念、方法、证据或问题）与关系（推导、支撑、待确认等），并给出阅读路径、时间线与经验教训。虚线琥珀色关系表示“待确认的建议”，不能当作已验证结论；地图不会自动更新，也不代表实时状态。",
          "note": "怎么看：点选节点或连线查看依据与限制；带待确认标记的内容需要人工核对来源。"
        },
        "en": {
          "title": "Knowledge map",
          "body": "The knowledge map is an offline snapshot of nodes (concepts, methods, evidence, questions) and relations (derivation, support, pending confirmation) with reading paths, timeline and lessons. Amber dashed relations are pending suggestions, not verified conclusions; the map does not auto-update and is not live state.",
          "note": "How to read: select a node or edge to inspect its basis and limits; pending items need manual source checking."
        }
      },
      "archive": {
        "zh": {
          "title": "验证归档与限制说明",
          "body": "验证归档标签页是只读入口：本公开版不展示特定历史项目的专用验收卡片，而是说明如何核对结果可用性、限制与证据。未收敛、带警告或仅初步排查的结果不能当作验证通过的定量结论或设计依据。",
          "note": "怎么看：先看任务详情里的结果可用性与限制，再到“产物与环境”核对证据；所有数值都必须连同限制一起阅读。"
        },
        "en": {
          "title": "Verification archive and limitations",
          "body": "The Verification archive tab is a read-only entry: this public version does not show project-specific legacy acceptance cards; it explains how to review result usability, limitations and evidence. Unconverged, warned or preliminary-check results are not verified quantitative conclusions or a design basis.",
          "note": "How to read: check result usability and limitations in task detail first, then verify evidence in Artifacts & environment; always read values together with their limitations."
        }
      },
      "artifacts": {
        "zh": {
          "title": "产物与环境",
          "body": "产物列表展示运行目录中的关键文件（报告、日志、后处理结果等）、大小与哈希状态；环境卡片展示检测到的 ANSYS 版本、安装根和只读服务状态。文件状态为“就绪”只说明文件已生成并通过基本检查，不等于结果已收敛或已验证。",
          "note": "怎么看：核对文件名、大小与哈希是否与任务记录一致；敏感日志与私有文件不会在这里展示。"
        },
        "en": {
          "title": "Artifacts and environment",
          "body": "The artifact list shows key files in run folders (reports, logs, postprocessing results), their sizes and hash status; the environment card shows detected ANSYS versions, install roots and read-only service status. A ready file only means it exists and passed basic checks, not that results converged or were validated.",
          "note": "How to read: confirm names, sizes and hashes match the task record; private or sensitive logs are never shown here."
        }
      },
      "focus": {
        "zh": {
          "title": "关注指标",
          "body": "关注指标是任务在运行或结束时重点上报的数值（如升力、力矩、系数、残差）。配置了用户关注指标时，卡片按设定顺序展示；未配置时仅显示系统默认占位（连续性残差、净总力 X、横滚力矩 Mx），并标注“系统占位指标（尚未由用户确认）”，不代表项目目标或用户选择。你可以在未确认任务的占位区点击“选择关注指标”，从后端注册表勾选 1–4 项并亲自确认；面板不会预选默认项，只有点击确认才会写入本机关注指标记录，不会启动计算或修改方案。卡片会标注数值来源阶段（实时步、仅终态、等待最终结果或缺失）；“未上报/等待最终结果”表示该阶段还没有可用数值，界面不会用 0 或估计值代替。",
          "note": "怎么看：留意指标来源阶段与单位；实时步数值只是过程快照，终态数值才用于最终判定。"
        },
        "en": {
          "title": "Focus metrics",
          "body": "Focus metrics are the values a task reports as important while running or at the end (lift, moments, coefficients, residuals). When user-selected focus metrics are configured, cards keep that order. When none are configured, only system placeholders are shown (continuity residual, net force X, rolling moment Mx), labelled “System placeholder metrics (not confirmed by user)”; they are not the project goal or your choice. On an unconfirmed task, click “Choose focus metrics” to pick 1–4 entries from the backend registry and confirm them yourself; the panel never preselects defaults, and only clicking Confirm writes the local focus ledger — it never starts compute or edits plans. Cards mark the source stage (live step, final only, awaiting final result or missing); not reported or awaiting means no value is available yet, never zero or a guess.",
          "note": "How to read: note the source stage and units; live-step values are process snapshots, while final values drive the final verdict."
        }
      },
      "fieldSlices": {
        "zh": {
          "title": "默认速度 / 压力场切片",
          "body": "默认切片在运行终态只采样一次：2D 取一个 XY 全场面，3D 取过域中心的三个正交面（YZ/XZ/XY，即法向 X/Y/Z），变量为速度幅值和压力。详情页只展开查看后端返回的真实采样 PNG；首屏摘要显示面数与变量数。未采样、已关闭、不可用、缺图或图片加载失败都会明确说明原因，不显示占位假图。STAR-CCM+ 3D 稳态运行现在也会在终态只读导出场切片（旧任务是显式回填；2D 仅离线参数测试；不是求解期实时场）。",
          "note": "怎么读：图片来自真实终态场采样，仅用于观察流场形态；分辨率受 max_grid 限制，不等同于收敛或验证结论。"
        },
        "en": {
          "title": "Default velocity / pressure field slices",
          "body": "Default slices are sampled once at run end: a 2D run gets one full XY plane, and a 3D run gets three orthogonal planes through the domain center (YZ/XZ/XY, normals X/Y/Z) for velocity magnitude and pressure. The detail page only expands real sampled PNGs returned by the backend; the summary shows plane and variable counts. Not sampled, disabled, unavailable, missing-image and load-failure states each state their reason and never show a fake placeholder. STAR-CCM+ 3D steady runs now also export field slices read-only at run end (older runs can be backfilled; 2D is offline-tested only; not live during the solve).",
          "note": "How to read: images come from real final field samples for flow-pattern insight; max_grid limits their resolution and does not imply convergence or validation."
        }
      },
      "appearance": {
        "zh": {
          "title": "外观（自动 / 浅色 / 深色）",
          "body": "外观切换只改变本工作台的配色，“自动”跟随系统浅色或深色偏好；选择保存在本地浏览器存储中，不会发送到后端。浅色与深色使用同一套语义色令牌，帮助区也会同步换色。",
          "note": "怎么看：用左右方向键可在选项间切换；该设置不影响任何任务或数据。"
        },
        "en": {
          "title": "Appearance (auto / light / dark)",
          "body": "Appearance only changes this workbench palette; auto follows the system light or dark preference, and the choice is kept in local browser storage without being sent to the backend. Light and dark share the same semantic colour tokens, and the help panel switches with them.",
          "note": "How to read: arrow keys move between options; this setting affects no task or data."
        }
      },
      "tabs": {
        "zh": {
          "title": "标签页导航",
          "body": "工作台分为运行进度、验证归档、知识与预检、知识地图、产物与环境几个只读标签页；可用鼠标点击，也可用方向键、Home/End 在标签间切换。切换标签不会启动或取消任何任务。",
          "note": "怎么看：当前标签会高亮并标出 aria-current；下方只显示当前标签对应的面板。"
        },
        "en": {
          "title": "Tab navigation",
          "body": "The workbench has read-only tabs for run progress, verification archive, knowledge and preflight, knowledge maps, and artifacts and environment. Use a click or the arrow keys, Home and End to switch; changing tabs never starts or cancels a task.",
          "note": "How to read: the active tab is highlighted and marked aria-current; only its panel is shown below."
        }
      },
      "jobCard": {
        "zh": {
          "title": "任务卡片",
          "body": "任务卡片概括一个已发起的计算：状态徽章、研究标题、路线与网格、完成步数、阶段与心跳、关注指标和更新时间。实时任务会显示当前采样，已结束任务显示最终判定与查看详情的入口；卡片本身只读。",
          "note": "怎么看：点“查看进度/查看结果”进入详情，逐项核对判定、指标来源与 caveat。"
        },
        "en": {
          "title": "Task card",
          "body": "A task card summarizes one initiated computation: status badge, study title, route and mesh, completed steps, stage and heartbeat, focus metrics and update time. Running tasks show current samples; finished tasks show the final verdict and a details entry. The card itself is read-only.",
          "note": "How to read: open details to verify the verdict, metric sources and caveats item by item."
        }
      },
      "about": {
        "zh": {
          "title": "这个工作台解决什么问题",
          "body": "它把 CFD 仿真的完整链路——网格与工况、运行进度、验证证据、知识依据和最终产物——放进一个可追溯的界面：让你看懂每一步在做什么、结果从哪里来、现在能不能用。它帮助你提问、核对证据和判断适用范围，但不替代你的工程判断，也不会在本页直接启动求解。",
          "note": "定位：CFD 仿真自动化 + 可复现验证 + 证据与知识管理。"
        },
        "en": {
          "title": "What this workbench solves",
          "body": "It puts the whole CFD chain — mesh and case setup, run progress, verification evidence, knowledge sources and final artifacts — into one traceable view so you can see what each step does, where results come from and whether they are usable yet. It helps you ask, check evidence and judge scope; it does not replace engineering judgement and never starts a solve from this page.",
          "note": "Focus: CFD automation, reproducible verification, and evidence and knowledge management."
        }
      },
      "dataProvenance": {
        "zh": {
          "title": "数据从哪来",
          "body": "页面上的数字与状态来自本地只读服务读取的真实记录：任务状态、进度与心跳来自运行记录；残差、力与系数来自求解器上报的采样或保存态结果；知识证据来自已核验知识库；归档与产物带有文件哈希与校验记录。没有上报的值显示“未上报/等待”，不会用 0、估算或假曲线补齐。",
          "note": "怎么看：每个卡片会标明来源（实时上报、最终结果、离线快照或历史归档）；悬停对应条目可看说明。"
        },
        "en": {
          "title": "Where the data comes from",
          "body": "Numbers and statuses come from real records read by the local read-only service: task state, progress and heartbeat from run records; residuals, forces and coefficients from solver-reported samples or saved-state results; knowledge evidence from the verified knowledge base; archive and artifacts carry file hashes and recheck records. Missing values show as not reported or waiting, never padded with zeros, guesses or invented curves.",
          "note": "How to read: each card states its source (live reporting, final results, offline snapshot or historical archive); hover an entry for details."
        }
      },
      "usability": {
        "zh": {
          "title": "这个数能不能用",
          "body": "先看三件事：① 是否收敛——残差与监测量是否满足判据，而不是只看步数；② 是否通过验证与复核——单网格、仅初步排查、带警告或未严格收敛都只能作有限参考；③ 用途是否匹配——趋势判断、初步筛选、工程参考还是可用于定量结论。未满足条件时，请把结果当作线索而不是定论。",
          "note": "怎么看：绿色只留给严格收敛、无警告且证据齐全的结果；其余结果仍可帮助理解趋势，但请保留限制说明。"
        },
        "en": {
          "title": "Is this number usable",
          "body": "Check three things first: (1) convergence — do residuals and monitors meet the criteria, not just the step count; (2) verification and recheck — single-mesh, preliminary screening, warned or not-strictly-converged results are bounded references only; (3) fitness for purpose — trend insight, initial screening, engineering reference or a quantitative conclusion. When conditions are not met, treat results as clues rather than conclusions.",
          "note": "How to read: green is reserved for strictly converged, warning-free results with complete evidence; other results can still inform trends but must keep their limitations."
        }
      }
    };

    function helpUiFor(T) { return isZhDict(T) ? HELP_UI.zh : HELP_UI.en; }
    function helpEntryFor(id, T) {
      const e = Object.prototype.hasOwnProperty.call(HELP_ENTRIES, id) ? HELP_ENTRIES[id] : null;
      if (!e) return null;
      const zh = isZhDict(T);
      return (zh ? e.zh : e.en) || e.en || e.zh || null;
    }
    function helpCleanText(s, max) {
      const t = String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
      const m = max || 160;
      return t.length > m ? t.slice(0, m - 1) + '…' : t;
    }
    function helpPlainText(s, max) {
      // Neutralise dollar signs in dynamic page text so it is never parsed as math.
      return helpCleanText(s, max).replace(/\$/g, '＄');
    }
    const HELP_SEMANTIC_SELECTOR = 'button,a,input,select,textarea,label,summary,th,td,code,kbd,pre,h1,h2,h3,h4,h5,h6,[role]';
    const HELP_KEYWORDS = [
      { id: 'helpLock', re: /(\balt\b|altgr|帮助锁定|lock(?:ed)?\s+help)/i },
      { id: 'helpPanel', re: /(悬停帮助|帮助区|hover\s+help|help\s+panel)/i },
      { id: 'routeB', re: /(路线\s*b|route\s*b|通用路径|generic\s+(?:path|route))/i },
      { id: 'routeA', re: /(从几何到网格|几何到网格|route\s*a|geometry\s+to\s+mesh)/i },
      { id: 'addedMass', re: /(附加质量|added[\s-]*mass)/i },
      { id: 'strouhal', re: /(斯特劳哈尔|strouhal|\bst\b)/i },
      { id: 'reynolds', re: /(雷诺数|reynolds|\bre\b)/i },
      { id: 'yplus', re: /(y\s*\+|yplus|壁面无量纲|wall\s+shear)/i },
      { id: 'residuals', re: /(残差|residual)/i },
      { id: 'convergence', re: /(收敛判据|未收敛|严格收敛|converg(?:ence|ed|ing)?|unconverged|not\s+converged)/i },
      { id: 'heartbeat', re: /(心跳|heartbeat)/i },
      { id: 'caseLibrary', re: /(算例库|项目库|导入|case\s+librar|project\s+librar|\bimport(?:ed|ing)?\b)/i },
      { id: 'csvOffline', re: /(\bcsv\b|离线后处理|offline\s+post)/i },
      { id: 'reportExport', re: /(报告|导出|\breport(?:s|ed|ing)?\b|\bexport(?:s|ed|ing)?\b)/i },
      { id: 'knowledgeMap', re: /(知识地图|knowledge\s+map)/i },
      { id: 'preflight', re: /(预检|preflight)/i },
      { id: 'evidence', re: /(已核验|证据|知识检索|evidence|verified\s+source)/i },
      { id: 'archive', re: /(归档|验收|\barchive\b|acceptance)/i },
      { id: 'artifacts', re: /(产物|artifact)/i },
      { id: 'focus', re: /(关注指标|关注|focus)/i },
      { id: 'appearance', re: /(外观|主题|浅色|深色|appearance|theme)/i },
      { id: 'tabs', re: /(标签页|标签|\btabs?\b)/i },
      { id: 'coefficients', re: /(阻力系数|升力系数|\bcd\b|\bcl\b|参考值|reference\s+value)/i },
      { id: 'forces', re: /(力矩|合力|\bmoments?\b|\bforces?\b)/i },
      { id: 'mesh', re: /(网格|\bmesh\b|单元数|\bcells?\b)/i },
      { id: 'progress', re: /(进度|\bprogress\b|迭代|\biterations?\b)/i },
      { id: 'status', re: /(状态|\bstatus\b|已完成|未完成|失败|\bfailed\b|\bcompleted\b)/i },
      { id: 'jobCard', re: /(任务卡片|job\s+card)/i },
    ];
    function helpElementFrom(target) {
      if (!target) return null;
      if (target.nodeType === 1) return target;
      if (target.parentElement) return target.parentElement;
      return null;
    }
    function helpDataKey(el, rootEl) {
      let node = el;
      while (node && node !== rootEl) {
        if (node.getAttribute) {
          const k = node.getAttribute('data-help');
          if (k && Object.prototype.hasOwnProperty.call(HELP_ENTRIES, k)) return k;
        }
        node = node.parentElement;
      }
      return '';
    }
    function helpLabelText(el) {
      if (!el || !el.getAttribute) return '';
      const bits = [];
      const al = el.getAttribute('aria-label'); if (al) bits.push(al);
      const ti = el.getAttribute('title'); if (ti) bits.push(ti);
      const ph = el.getAttribute('placeholder'); if (ph) bits.push(ph);
      return helpCleanText(bits.join(' · '), 120);
    }
    function helpElementText(el) {
      if (!el) return '';
      const tag = String(el.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea') {
        const type = el.getAttribute ? String(el.getAttribute('type') || '').toLowerCase() : '';
        if (type !== 'password' && el.value != null && String(el.value).trim()) return helpCleanText(el.value, 120);
        return '';
      }
      if (tag === 'select') return '';
      const raw = typeof el.innerText === 'string' && el.innerText ? el.innerText : (typeof el.textContent === 'string' ? el.textContent : '');
      return helpCleanText(raw, 180);
    }
    function helpKindOf(el) {
      const tag = String((el && el.tagName) || '').toLowerCase();
      const role = el && el.getAttribute ? String(el.getAttribute('role') || '').toLowerCase() : '';
      if (tag === 'button' || role === 'button' || role === 'tab' || role === 'radio') return 'button';
      if (tag === 'a') return 'link';
      if (tag === 'select') return 'select';
      if (tag === 'textarea') return 'textarea';
      if (tag === 'input') return 'input';
      if (tag === 'label') return 'label';
      if (tag === 'summary') return 'summary';
      if (tag === 'th') return 'th';
      if (tag === 'td') return 'td';
      if (tag === 'code' || tag === 'kbd' || tag === 'pre' || tag === 'samp') return 'code';
      if (tag === 'h1' || tag === 'h2' || tag === 'h3' || tag === 'h4' || tag === 'h5' || tag === 'h6') return 'heading';
      if (tag === 'svg' || tag === 'canvas' || role === 'img') return 'image';
      if (role) return 'region';
      if (helpElementText(el)) return 'text';
      return 'generic';
    }
    function helpRegionOf(el, rootEl) {
      let node = el;
      let steps = 0;
      while (node && node !== rootEl && steps < 16) {
        steps += 1;
        if (node.getAttribute) {
          const al = node.getAttribute('aria-label');
          const tag = String(node.tagName || '').toLowerCase();
          const role = String(node.getAttribute('role') || '').toLowerCase();
          const isBox = tag === 'section' || tag === 'article' || tag === 'aside' || tag === 'nav' || role === 'region' || role === 'tabpanel' || role === 'dialog';
          if (isBox) {
            let head = null;
            try { head = node.querySelector ? node.querySelector('h1,h2,h3,h4,.cfdwb-card-title,.cfdwb-section-title') : null; } catch (e) { head = null; }
            const ht = head ? helpCleanText(head.textContent, 70) : '';
            if (ht) return ht;
            if (al) return helpCleanText(al, 70);
          }
        }
        node = node.parentElement;
      }
      let h1 = null;
      try { h1 = rootEl && rootEl.querySelector ? rootEl.querySelector('.cfdwb-h1') : null; } catch (e) { h1 = null; }
      return h1 ? helpCleanText(h1.textContent, 70) : '';
    }
    function helpResolveTarget(target, rootEl, T) {
      const el = helpElementFrom(target);
      if (!el) return null;
      const key = helpDataKey(el, rootEl);
      if (key) return { id: key };
      let semantic = null;
      try { semantic = el.closest ? el.closest(HELP_SEMANTIC_SELECTOR) : null; } catch (e) { semantic = null; }
      if (semantic && rootEl && rootEl.contains && !rootEl.contains(semantic)) semantic = null;
      const base = semantic || el;
      const label = helpLabelText(base);
      const text = helpElementText(base) || helpElementText(el);
      const hay = (label + ' ' + text).slice(0, 320);
      for (let i = 0; i < HELP_KEYWORDS.length; i++) {
        if (HELP_KEYWORDS[i].re.test(hay)) return { id: HELP_KEYWORDS[i].id };
      }
      return { id: '', kind: helpKindOf(base), text: text || label, region: helpRegionOf(base, rootEl), label: label };
    }
    function helpRefSame(a, b) {
      if (!a || !b) return !a && !b;
      if (a.id || b.id) return a.id === b.id;
      return a.kind === b.kind && a.text === b.text && a.region === b.region && a.label === b.label;
    }
    function helpFallbackEntry(ref, T) {
      const ui = helpUiFor(T);
      const k = (ui.kinds && ui.kinds[ref.kind]) || ui.kinds.generic;
      const safeText = helpPlainText(ref.text || ref.label || '', 160) || ui.fallbackNoText;
      const safeRegion = helpPlainText(ref.region || '', 70) || ui.unknownRegion;
      const safeLabel = helpPlainText(ref.label || '', 120);
      let body = ui.fallbackBody.replace('{kind}', k).replace('{text}', safeText).replace('{region}', safeRegion);
      if (safeLabel && safeLabel !== safeText) body += ' ' + ui.fallbackAria.replace('{label}', safeLabel);
      return { title: ui.fallbackTitle.replace('{kind}', k), body: body, formula: '', note: ui.fallbackTip };
    }
    const HELP_MATH_SYMBOLS = {
      alpha: 'α', beta: 'β', gamma: 'γ', delta: 'δ', epsilon: 'ε', varepsilon: 'ε', zeta: 'ζ', eta: 'η', theta: 'θ', vartheta: 'ϑ',
      iota: 'ι', kappa: 'κ', lambda: 'λ', mu: 'μ', nu: 'ν', xi: 'ξ', pi: 'π', rho: 'ρ', varrho: 'ϱ', sigma: 'σ', varsigma: 'ς', tau: 'τ',
      upsilon: 'υ', phi: 'φ', varphi: 'φ', chi: 'χ', psi: 'ψ', omega: 'ω',
      Gamma: 'Γ', Delta: 'Δ', Theta: 'Θ', Lambda: 'Λ', Xi: 'Ξ', Pi: 'Π', Sigma: 'Σ', Phi: 'Φ', Psi: 'Ψ', Omega: 'Ω',
      partial: '∂', nabla: '∇', infty: '∞', times: '×', cdot: '·', div: '÷', pm: '±', mp: '∓', approx: '≈', le: '≤', leq: '≤', ge: '≥', geq: '≥',
      ne: '≠', neq: '≠', sim: '∼', propto: '∝', to: '→', rightarrow: '→', leftarrow: '←', Rightarrow: '⇒', Leftarrow: '⇐', leftrightarrow: '↔',
      cdots: '⋯', ldots: '…', dots: '…', prime: '′', degree: '°', circ: '∘', ast: '∗', star: '⋆', in: '∈', forall: '∀', exists: '∃',
      langle: '⟨', rangle: '⟩', lvert: '|', rvert: '|', vert: '|', Vert: '‖', colon: ':',
    };
    const HELP_MATH_FUNCS = ['sin', 'cos', 'tan', 'cot', 'sec', 'csc', 'arcsin', 'arccos', 'arctan', 'sinh', 'cosh', 'tanh', 'ln', 'log', 'exp', 'lim', 'max', 'min', 'sup', 'inf', 'det', 'dim', 'gcd', 'deg', 'arg'];
    const HELP_MATH_BIGOPS = { sum: '∑', prod: '∏', coprod: '∐', int: '∫', iint: '∬', iiint: '∭', oint: '∮', bigcup: '⋃', bigcap: '⋂' };
    const HELP_MATH_ACCENTS = { dot: 'acc-dot', ddot: 'acc-ddot', hat: 'acc-hat', widehat: 'acc-hat', bar: 'acc-bar', overline: 'acc-bar', vec: 'acc-vec', tilde: 'acc-tilde', widetilde: 'acc-tilde' };
    const HELP_MATH_DELIMS = { '{': '{', '}': '}', '|': '‖', langle: '⟨', rangle: '⟩', lvert: '|', rvert: '|', Vert: '‖', vert: '|', lfloor: '⌊', rfloor: '⌋', lceil: '⌈', rceil: '⌉', lbrace: '{', rbrace: '}' };
    function parseLatexMath(src) {
      const s = String(src == null ? '' : src);
      let pos = 0;
      let uid = 0;
      const fail = (msg) => { throw new Error(msg + ' @' + pos); };
      const mk = (type, props, children) => h(type, Object.assign({ key: 'm' + (uid++) }, props || {}), ...(children || []));
      const skipWs = () => { while (pos < s.length && /\s/.test(s.charAt(pos))) pos += 1; };
      const readCommand = () => {
        pos += 1;
        if (pos >= s.length) fail('dangling backslash');
        const ch = s.charAt(pos);
        if (/[A-Za-z]/.test(ch)) {
          const start = pos;
          while (pos < s.length && /[A-Za-z]/.test(s.charAt(pos))) pos += 1;
          return s.slice(start, pos);
        }
        pos += 1;
        return ch;
      };
      const readRawGroup = () => {
        skipWs();
        if (s.charAt(pos) !== '{') fail('expected {');
        pos += 1;
        let depth = 1;
        let out = '';
        while (pos < s.length) {
          const ch = s.charAt(pos);
          if (ch === '\\' && pos + 1 < s.length) {
            const nx = s.charAt(pos + 1);
            if (nx === '{' || nx === '}' || nx === '\\' || nx === '$' || nx === '%' || nx === '_' || nx === '&' || nx === '#') { out += nx; pos += 2; continue; }
            if (nx === ' ' || nx === ',') { out += ' '; pos += 2; continue; }
          }
          if (ch === '{') { depth += 1; out += ch; pos += 1; continue; }
          if (ch === '}') { depth -= 1; pos += 1; if (depth === 0) return out; out += ch; continue; }
          out += ch; pos += 1;
        }
        return fail('unclosed group');
      };
      const materialize = (items) => items.map((it) => {
        if (it.sub == null && it.sup == null) return it.node;
        const kids = [it.node];
        if (it.sub != null) kids.push(mk('sub', null, it.sub));
        if (it.sup != null) kids.push(mk('sup', null, it.sup));
        return mk('span', { className: 'cfdwb-math-scripted' }, kids);
      });
      const parseArg = () => {
        skipWs();
        if (pos >= s.length) return fail('missing argument');
        if (s.charAt(pos) === '{') {
          pos += 1;
          const nodes = parseSequence('}');
          skipWs();
          if (s.charAt(pos) !== '}') fail('expected }');
          pos += 1;
          return nodes;
        }
        // TeX's unbraced argument is a single token: \frac12 means 1/2,
        // not numerator "12". parseAtom would otherwise consume multi-digit numbers.
        if (/[0-9]/.test(s.charAt(pos))) {
          const d = s.charAt(pos);
          pos += 1;
          return [mk('span', { className: 'cfdwb-math-rm' }, [d])];
        }
        return [parseAtom()];
      };
      const parseAtom = () => {
        skipWs();
        if (pos >= s.length) return fail('unexpected end');
        const ch = s.charAt(pos);
        if (ch === '{') {
          pos += 1;
          const nodes = parseSequence('}');
          skipWs();
          if (s.charAt(pos) !== '}') fail('expected }');
          pos += 1;
          return mk('span', { className: 'cfdwb-math-group' }, nodes);
        }
        if (ch === '\\') {
          const cmd = readCommand();
          if (cmd === '\\') return mk('br', null, []);
          if (cmd === ',' || cmd === ':' || cmd === ';' || cmd === '!' || cmd === ' ' || cmd === '>' || cmd === 'quad' || cmd === 'qquad' || cmd === 'enspace') {
            return mk('span', { className: 'cfdwb-math-space' }, [cmd === 'qquad' ? '\u2003\u2003' : (cmd === ',' || cmd === ':' ? '\u2009' : ' ')]);
          }
          if (cmd === 'frac' || cmd === 'dfrac' || cmd === 'tfrac') {
            const num = parseArg();
            const den = parseArg();
            return mk('span', { className: 'cfdwb-math-frac', role: 'group' }, [
              mk('span', { className: 'cfdwb-math-num' }, num),
              mk('span', { className: 'cfdwb-math-den' }, den),
            ]);
          }
          if (cmd === 'sqrt') {
            skipWs();
            let index = null;
            if (s.charAt(pos) === '[') {
              pos += 1;
              index = parseSequence(']');
              skipWs();
              if (s.charAt(pos) !== ']') fail('expected ]');
              pos += 1;
            }
            const body = parseArg();
            const parts = [];
            if (index) parts.push(mk('sup', { className: 'cfdwb-math-root-index' }, index));
            parts.push(mk('span', { className: 'cfdwb-math-radical', 'aria-hidden': true }, ['√']));
            parts.push(mk('span', { className: 'cfdwb-math-radicand' }, body));
            return mk('span', { className: 'cfdwb-math-sqrt' }, parts);
          }
          if (Object.prototype.hasOwnProperty.call(HELP_MATH_ACCENTS, cmd)) {
            const body = parseArg();
            return mk('span', { className: 'cfdwb-math-acc ' + HELP_MATH_ACCENTS[cmd] }, body);
          }
          if (cmd === 'text' || cmd === 'textrm' || cmd === 'mbox' || cmd === 'operatorname') {
            return mk('span', { className: 'cfdwb-math-rm cfdwb-math-text' }, [readRawGroup()]);
          }
          if (cmd === 'mathrm' || cmd === 'mathbf' || cmd === 'mathit' || cmd === 'mathsf' || cmd === 'mathtt') {
            const body = parseArg();
            const cls = cmd === 'mathrm' ? 'cfdwb-math-rm' : (cmd === 'mathbf' ? 'cfdwb-math-bf' : (cmd === 'mathit' ? 'cfdwb-math-it' : 'cfdwb-math-rm cfdwb-math-' + cmd.slice(4)));
            return mk('span', { className: cls }, body);
          }
          if (cmd === 'left' || cmd === 'right' || cmd === 'middle') {
            skipWs();
            let d = '';
            if (s.charAt(pos) === '\\') {
              const dc = readCommand();
              d = Object.prototype.hasOwnProperty.call(HELP_MATH_DELIMS, dc) ? HELP_MATH_DELIMS[dc] : '';
            } else if (s.charAt(pos) === '.') {
              pos += 1;
            } else if (pos < s.length) {
              d = s.charAt(pos);
              pos += 1;
            }
            return d ? mk('span', { className: 'cfdwb-math-rm cfdwb-math-delim' }, [d]) : mk('span', { className: 'cfdwb-math-space' }, ['']);
          }
          if (Object.prototype.hasOwnProperty.call(HELP_MATH_BIGOPS, cmd)) return mk('span', { className: 'cfdwb-math-bigop' }, [HELP_MATH_BIGOPS[cmd]]);
          if (HELP_MATH_FUNCS.indexOf(cmd) >= 0) return mk('span', { className: 'cfdwb-math-rm cfdwb-math-fn' }, [cmd]);
          if (Object.prototype.hasOwnProperty.call(HELP_MATH_SYMBOLS, cmd)) return mk('span', { className: 'cfdwb-math-sym' }, [HELP_MATH_SYMBOLS[cmd]]);
          return fail('unsupported command \\' + cmd);
        }
        if (/[0-9]/.test(ch)) {
          const start = pos;
          while (pos < s.length && /[0-9.]/.test(s.charAt(pos))) pos += 1;
          return mk('span', { className: 'cfdwb-math-rm' }, [s.slice(start, pos)]);
        }
        if (/[A-Za-z]/.test(ch)) { pos += 1; return ch; }
        pos += 1;
        if (ch === '&' || ch === '~') return mk('span', { className: 'cfdwb-math-space' }, [' ']);
        if (ch === '-') return mk('span', { className: 'cfdwb-math-rm cfdwb-math-op' }, ['−']);
        if ('+=<>()[],.;:!|/*'.indexOf(ch) >= 0) return mk('span', { className: 'cfdwb-math-rm cfdwb-math-op' }, [ch]);
        return ch;
      };
      const parseSequence = (stopAt) => {
        const items = [];
        while (true) {
          skipWs();
          if (pos >= s.length) {
            if (stopAt) fail('missing ' + stopAt);
            break;
          }
          const ch = s.charAt(pos);
          if (stopAt && ch === stopAt) break;
          if (ch === '}') {
            if (stopAt) break;
            fail('unexpected }');
          }
          if (ch === '^' || ch === '_') {
            pos += 1;
            const arg = parseArg();
            if (!items.length) items.push({ node: '' });
            const last = items[items.length - 1];
            if (ch === '^') last.sup = arg; else last.sub = arg;
            continue;
          }
          if (ch === "'") {
            let primes = '';
            while (pos < s.length && s.charAt(pos) === "'") { primes += '′'; pos += 1; }
            if (!items.length) { items.push({ node: mk('span', { className: 'cfdwb-math-rm' }, [primes]) }); continue; }
            const last = items[items.length - 1];
            last.sup = (last.sup || []).concat([primes]);
            continue;
          }
          items.push({ node: parseAtom() });
        }
        return materialize(items);
      };
      const nodes = parseSequence('');
      return mk('span', { className: 'cfdwb-math-inner' }, nodes);
    }
    function renderMathSegment(src, display, key, T) {
      const ui = helpUiFor(T);
      try {
        return h('span', {
          key: key, className: 'cfdwb-math' + (display ? ' cfdwb-math-display' : ''),
          'data-math-display': display ? '1' : '0',
        }, parseLatexMath(src));
      } catch (err) {
        return h('span', {
          key: key, className: 'cfdwb-math cfdwb-math-fallback', 'data-math-error': '1',
          title: String((err && err.message) || err || ''),
        }, String(src), h('span', { className: 'cfdwb-math-err' }, ui.parseError));
      }
    }
    function splitHelpSegments(text) {
      const s = String(text == null ? '' : text);
      const out = [];
      let i = 0;
      let buf = '';
      while (i < s.length) {
        const ch = s.charAt(i);
        if (ch === '$') {
          const display = s.charAt(i + 1) === '$';
          const delim = display ? '$$' : '$';
          const start = i + delim.length;
          const end = s.indexOf(delim, start);
          if (end >= 0 && end > start) {
            if (buf) { out.push({ type: 'text', value: buf }); buf = ''; }
            out.push({ type: 'math', display: display, value: s.slice(start, end) });
            i = end + delim.length;
            continue;
          }
        }
        buf += ch;
        i += 1;
      }
      if (buf) out.push({ type: 'text', value: buf });
      return out;
    }
    function renderHelpRich(text, T, keyPrefix) {
      const raw = String(text == null ? '' : text);
      if (raw.indexOf('$') < 0) return raw;
      const segs = splitHelpSegments(raw);
      if (!segs.some(seg => seg.type === 'math')) return raw;
      const out = [];
      for (let i = 0; i < segs.length; i++) {
        const seg = segs[i];
        if (seg.type === 'text') { if (seg.value) out.push(seg.value); continue; }
        out.push(renderMathSegment(seg.value, seg.display, (keyPrefix || 'h') + '_' + i, T));
      }
      return out;
    }
    function HelpPanel({ T, helpRef, locked, collapsed, onToggle, panelRef, titleRef, isDrawer, onCloseDrawer }) {
      const ui = helpUiFor(T);
      const entry = !helpRef ? null : (helpRef.id ? helpEntryFor(helpRef.id, T) : helpFallbackEntry(helpRef, T));
      const title = entry ? entry.title : ui.title;
      const stateText = locked ? ui.lockedHint : ui.stateTracking;
      return h('aside', {
        className: 'cfdwb-help' + (locked ? ' is-locked' : '') + (collapsed ? ' is-collapsed' : '') + (isDrawer ? ' is-drawer' : ''),
        role: 'complementary', 'aria-label': ui.regionLabel,
        'aria-labelledby': 'cfdwb-help-title',
        'data-cfd-help-panel': 'true', 'data-help-locked': locked ? 'true' : 'false',
        'data-cfd-help-drawer': isDrawer ? 'true' : 'false',
        'data-help-current': helpRef ? (helpRef.id || ('fallback:' + helpRef.kind)) : '',
        tabIndex: isDrawer ? -1 : undefined,
        ref: panelRef,
      },
        h('div', { className: 'cfdwb-help-head' },
          h('div', { className: 'cfdwb-help-headtext' },
            h('div', { className: 'cfdwb-help-kicker' }, ui.kicker),
            h('h2', { id: 'cfdwb-help-title', className: 'cfdwb-help-title', tabIndex: -1, ref: titleRef }, renderHelpRich(title, T, 'ht'))),
          h('div', { style: { display: 'flex', alignItems: 'center', gap: '6px', flex: '0 0 auto' } },
            h('span', { className: 'cfdwb-help-state', 'data-help': 'helpLock', title: ui.lockTip }, stateText),
            isDrawer ? h('button', { type: 'button', className: 'cfdwb-help-drawer-x', 'aria-label': T.helpClose || ui.collapse || 'Close', title: T.helpClose || ui.collapse || 'Close', onClick: onCloseDrawer }, '×') : null)),
        h('div', { className: 'cfdwb-help-body', id: 'cfdwb-help-body', role: 'region', 'aria-label': ui.bodyLabel, 'aria-live': 'polite', tabIndex: 0 },
          entry
            ? h(React.Fragment, null,
                h('div', { className: 'cfdwb-help-text' }, renderHelpRich(entry.body, T, 'hb')),
                entry.formula ? h('div', { className: 'cfdwb-help-formula', role: 'math', 'aria-label': ui.formulaLabel }, renderHelpRich(entry.formula, T, 'hf')) : null,
                entry.note ? h('div', { className: 'cfdwb-help-note' }, renderHelpRich(entry.note, T, 'hn')) : null,
                h('p', { className: 'cfdwb-help-tip' }, ui.lockTip))
            : h('p', { className: 'cfdwb-help-lead' }, ui.lead)),
        h('div', { className: 'cfdwb-help-foot' },
          h('span', null, locked ? ui.lockedFoot : ui.followFoot),
          isDrawer
            ? h('button', { type: 'button', className: 'cfdwb-help-drawer-close', onClick: onCloseDrawer, 'data-help': 'helpPanel' }, T.helpClose || ui.collapse || 'Close')
            : h('button', { type: 'button', className: 'cfdwb-help-toggle', onClick: onToggle, 'aria-expanded': collapsed ? 'false' : 'true', 'aria-controls': 'cfdwb-help-body', 'data-help': 'helpPanel' }, collapsed ? ui.expand : ui.collapse)));
    }

    const ICON_PATHS = {
      monitor: ['M4 5h16a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z', 'M8 20h8', 'M12 16v4'],
      sun: [{ tag: 'circle', attrs: { cx: 12, cy: 12, r: 4 } }, 'M12 2v2', 'M12 20v2', 'M4.9 4.9l1.4 1.4', 'M17.7 17.7l1.4 1.4', 'M2 12h2', 'M20 12h2', 'M4.9 19.1l1.4-1.4', 'M17.7 6.3l1.4-1.4'],
      moon: ['M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z'],
      refresh: ['M20.5 12a8.5 8.5 0 1 1-2.5-6', 'M20.5 3.5V9H15'],
      search: [{ tag: 'circle', attrs: { cx: 11, cy: 11, r: 7 } }, 'm20.5 20.5-4-4'],
      info: [{ tag: 'circle', attrs: { cx: 12, cy: 12, r: 9 } }, 'M12 11v5', 'M12 7.8h.01'],
      check: ['M20 6 9 17l-5-5'],
      alert: ['M12 9v4', 'M12 17h.01', 'M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z'],
      x: ['M18 6 6 18', 'M6 6l12 12'],
      copy: ['M9 9h10a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H9a1 1 0 0 1-1-1V10a1 1 0 0 1 1-1Z', 'M5 15V5a1 1 0 0 1 1-1h10'],
      arrowRight: ['M5 12h14', 'M13 6l6 6-6 6'],
      activity: ['M2 12h4l3-8 6 16 3-8h4'],
      terminal: ['m4 17 6-5-6-5', 'M12 19h8'],
      book: ['M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2V5Z', 'M19 19v2H6'],
      shield: ['M12 3 4.5 6v5.5c0 4.5 3 7.8 7.5 9.5 4.5-1.7 7.5-5 7.5-9.5V6L12 3Z', 'M9 12l2 2 4-4'],
      clock: [{ tag: 'circle', attrs: { cx: 12, cy: 12, r: 9 } }, 'M12 7v5l3 2'],
      flask: ['M9 3h6', 'M10 3v6L4.5 19a1.5 1.5 0 0 0 1.3 2h12.4a1.5 1.5 0 0 0 1.3-2L14 9V3', 'M7.5 15h9'],
      cubebox: ['M12 3 4 7.5v9L12 21l8-4.5v-9L12 3Z', 'M4 7.5 12 12l8-4.5', 'M12 12v9'],
      file: ['M6 2h8l4 4v16H6z', 'M14 2v4h4'],
      pulse: ['M3 12h4l2.5-7 5 14 2.5-7h4'],
    };
    function Icon({ name, size, className }) {
      const parts = ICON_PATHS[name] || ICON_PATHS.info;
      const s = size || 16;
      return h('svg', {
        className: 'cfdwb-ico' + (className ? ' ' + className : ''), viewBox: '0 0 24 24', width: s, height: s,
        fill: 'none', stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round', strokeLinejoin: 'round',
        'aria-hidden': true, focusable: 'false',
      }, parts.map((p, i) => (typeof p === 'string' ? h('path', { key: i, d: p }) : h(p.tag, Object.assign({ key: i }, p.attrs)))));
    }
    function LanguageControl({ lang, onChange, T }) {
      const opts = [{ v: 'zh', label: T.langZh }, { v: 'en', label: T.langEn }];
      const current = normalizeLang(lang) || 'en';
      const onKeyDown = (e, idx) => {
        let next = idx;
        if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (idx + 1) % opts.length;
        else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (idx - 1 + opts.length) % opts.length;
        else if (e.key === 'Home') next = 0;
        else if (e.key === 'End') next = opts.length - 1;
        else return;
        e.preventDefault();
        onChange(opts[next].v);
        try { requestAnimationFrame(() => { const el = document.getElementById('cfdwb-lang-' + opts[next].v); if (el) el.focus(); }); } catch (err) { /* ignore */ }
      };
      return h('div', { className: 'cfdwb-lang', role: 'group', 'aria-label': T.langLabel, 'data-cfd-lang': current },
        opts.map((o, idx) => h('button', {
          key: o.v, id: 'cfdwb-lang-' + o.v, type: 'button', className: 'cfdwb-lang-btn',
          'aria-pressed': current === o.v, lang: o.v === 'zh' ? 'zh-CN' : 'en',
          onClick: () => onChange(o.v), onKeyDown: e => onKeyDown(e, idx),
        }, o.label)));
    }
    function AppearanceControl({ appearance, onChange, T }) {
      const opts = [
        { v: 'auto', label: T.appearanceAuto, icon: 'monitor' },
        { v: 'light', label: T.appearanceLight, icon: 'sun' },
        { v: 'dark', label: T.appearanceDark, icon: 'moon' },
      ];
      const onKeyDown = (e, idx) => {
        let next = idx;
        if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (idx + 1) % opts.length;
        else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (idx - 1 + opts.length) % opts.length;
        else if (e.key === 'Home') next = 0;
        else if (e.key === 'End') next = opts.length - 1;
        else return;
        e.preventDefault();
        onChange(opts[next].v);
        try { requestAnimationFrame(() => { const el = document.getElementById('cfdwb-appearance-' + opts[next].v); if (el) el.focus(); }); } catch (err) { /* ignore */ }
      };
      return h('div', { className: 'cfdwb-appearance', role: 'radiogroup', 'aria-label': T.appearanceLabel, 'data-help': 'appearance' },
        h('span', { className: 'cfdwb-appearance-label', 'aria-hidden': true }, T.appearanceLabel),
        opts.map((o, idx) => h('button', {
          key: o.v, id: 'cfdwb-appearance-' + o.v, type: 'button', role: 'radio', className: 'cfdwb-appearance-btn',
          'aria-checked': appearance === o.v, tabIndex: appearance === o.v ? 0 : -1,
          onClick: () => onChange(o.v), onKeyDown: e => onKeyDown(e, idx),
        }, h(Icon, { name: o.icon, size: 14 }), h('span', null, o.label))));
    }
    const SUPERSCRIPT = { '0': '⁰', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵', '6': '⁶', '7': '⁷', '8': '⁸', '9': '⁹', '-': '⁻', '+': '' };
    function toSup(n) { return String(n).split('').map(c => SUPERSCRIPT[c] || c).join(''); }
    function fmtSci(v, digits) {
      if (v == null || v === '') return '—';
      const n = Number(v);
      if (!isFinite(n)) return '—';
      if (n === 0) return '0';
      const abs = Math.abs(n);
      if (abs >= 1e4 || abs < 1e-2) {
        const e = n.toExponential(digits == null ? 2 : Math.min(digits, 2)).split('e');
        return e[0] + '×10' + toSup(Number(e[1]));
      }
      return n.toPrecision(3);
    }
    function toNum(v) {
      if (v == null || v === '' || typeof v === 'boolean') return null;
      const n = Number(v);
      return isFinite(n) ? n : null;
    }
    function jobSolverOf(job) {
      if (!job || typeof job !== 'object') return 'fluent';
      const raw = String(job.solver == null ? '' : job.solver).toLowerCase();
      if (/star[\s_-]*ccm/.test(raw)) return 'starccm';
      if (/fluent/.test(raw)) return 'fluent';
      const hay = [job.owner_label, job.study_id, job.case_id, job.case_label].map(v => v == null ? '' : String(v)).join(' ').toLowerCase();
      if (/star[\s_-]*ccm/.test(hay)) return 'starccm';
      return 'fluent';
    }
    function solverDisplayName(solver) { return solver === 'starccm' ? 'STAR-CCM+' : 'Fluent'; }
    function SolverBadge({ job, T }) {
      const solver = jobSolverOf(job);
      return h('span', { className: 'cfdwb-solver-badge is-' + solver, 'data-solver': solver }, solverDisplayName(solver));
    }
    function isTestNoiseJob(job) {
      if (!job || typeof job !== 'object') return false;
      const owner = String(job.owner_label == null ? '' : job.owner_label).trim().toLowerCase();
      const study = String(job.study_id == null ? '' : job.study_id).toLowerCase();
      return owner.indexOf('test.') === 0 || study.indexOf('_smoke') >= 0;
    }
    function eqKeyFor(eq) {
      const s = String(eq || '').toLowerCase().replace(/_/g, '-');
      if (s.indexOf('continu') >= 0) return 'continuity';
      if (s.indexOf('energy') >= 0) return 'energy';
      if (s === 'k' || s === 'k-turbulent-kinetic-energy') return 'k';
      if (s === 'epsilon' || s === 'eps' || s.indexOf('turbulence-dissipation') >= 0) return 'epsilon';
      if (s.indexOf('tke') >= 0 || s.indexOf('turbulent-kinetic') >= 0 || s.indexOf('kinetic-energy') >= 0) return 'tke';
      if (s.indexOf('sdr') >= 0 || s.indexOf('specific-dissipation') >= 0 || s.indexOf('dissipation-rate') >= 0) return 'sdr';
      if (s.indexOf('nut') >= 0 || s.indexOf('turb') >= 0 || s.indexOf('visc') >= 0) return 'nut';
      if (/x[\s-]*momentum/.test(s)) return 'xvel';
      if (/y[\s-]*momentum/.test(s)) return 'yvel';
      if (/z[\s-]*momentum/.test(s)) return 'zvel';
      if (/x[\s-]*vel|^x$|vx/.test(s)) return 'xvel';
      if (/y[\s-]*vel|^y$|vy/.test(s)) return 'yvel';
      if (/z[\s-]*vel|^z$|vz/.test(s)) return 'zvel';
      return 'other';
    }
    function eqLabel(T, eq) {
      const k = eqKeyFor(eq);
      const raw = String(eq || '').trim();
      const map = { continuity: T.resContinuity, energy: T.resEnergy, xvel: T.resXvel, yvel: T.resYvel, zvel: T.resZvel, nut: T.resNut, tke: T.resTke || 'Tke', sdr: T.resSdr || 'Sdr', k: T.resK || 'k (turbulent kinetic energy)', epsilon: T.resEpsilon || 'epsilon (turbulent dissipation rate)' };
      if (/momentum/i.test(raw) && (k === 'xvel' || k === 'yvel' || k === 'zvel')) return raw + ' · ' + (map[k] || raw);
      return map[k] || raw || '—';
    }
    function residualKeysOf(residuals) {
      const r = residuals || {};
      const samples = (r.samples && typeof r.samples === 'object') ? r.samples : {};
      const latest = (r.latest && typeof r.latest === 'object') ? r.latest : {};
      const all = Object.keys(samples).concat(Object.keys(latest));
      const keys = [];
      ['continuity', 'energy', 'xvel', 'yvel', 'zvel', 'nut', 'tke', 'sdr', 'k', 'epsilon'].forEach(k => { if (all.some(eq => eqKeyFor(eq) === k)) keys.push(k); });
      all.forEach(eq => { const k = eqKeyFor(eq); if (keys.indexOf(k) < 0) keys.push(k); });
      return keys;
    }
    function residualInfoFor(residuals, key) {
      const r = residuals || {};
      const samples = (r.samples && typeof r.samples === 'object') ? r.samples : {};
      const latest = (r.latest && typeof r.latest === 'object') ? r.latest : {};
      const eqs = Object.keys(samples).concat(Object.keys(latest)).filter(eq => eqKeyFor(eq) === key);
      let eqName = eqs[0] || key;
      let val = null;
      eqs.forEach(eq => {
        const lv = toNum(latest[eq]);
        if (lv != null && val == null) { val = lv; eqName = eq; }
        const pts = (Array.isArray(samples[eq]) ? samples[eq] : []).filter(p => p && toNum(p.v) != null);
        if (pts.length && val == null) { val = toNum(pts[pts.length - 1].v); eqName = eq; }
      });
      return { eq: eqName, value: val };
    }
    function vecX(v) {
      if (v == null || v === '') return null;
      if (Array.isArray(v)) return v.length ? toNum(v[0]) : null;
      if (typeof v === 'object') {
        const direct = ['x', 'X', 'fx', 'Fx', 'FX'];
        for (let i = 0; i < direct.length; i++) { const n = toNum(v[direct[i]]); if (n != null) return n; }
        const nested = ['vector', 'vec', 'value', 'total', 'net'];
        for (let i = 0; i < nested.length; i++) { if (v[nested[i]] != null) { const n = vecX(v[nested[i]]); if (n != null) return n; } }
        return null;
      }
      return toNum(v);
    }
    function coefValue(v) {
      if (v == null || v === '') return null;
      if (typeof v === 'object') {
        const cands = ['Cx', 'cx', 'CX', 'CD_axial', 'CD_axial_force', 'CD', 'cd', 'axial_coefficient', 'force_coefficient_x'];
        for (let i = 0; i < cands.length; i++) { const n = toNum(v[cands[i]]); if (n != null) return n; }
        return null;
      }
      return toNum(v);
    }
    function seriesFromSamples(samples, kind) {
      const out = [];
      (Array.isArray(samples) ? samples : []).forEach((s, idx) => {
        if (!s || typeof s !== 'object') return;
        const vals = (s.values && typeof s.values === 'object') ? s.values : s;
        let val = null;
        if (kind === 'force') {
          const cands = ['net_total', 'net_force', 'total_force', 'force_total', 'netTotal', 'net_total_N'];
          for (let i = 0; i < cands.length && val == null; i++) { if (vals[cands[i]] != null) val = vecX(vals[cands[i]]); }
          if (val == null) val = vecX(vals);
        } else if (kind === 'moment') {
          const cands = ['net_total_moment', 'net_moment', 'moment_total', 'total_moment', 'netTotalMoment', 'net_total_moment_Nm'];
          for (let i = 0; i < cands.length && val == null; i++) { if (vals[cands[i]] != null) val = vecX(vals[cands[i]]); }
          if (val == null) { const mx = ['mx', 'Mx', 'MX', 'x', 'X']; for (let i = 0; i < mx.length && val == null; i++) val = toNum(vals[mx[i]]); }
        } else {
          const cands = ['Cx', 'cx', 'CX', 'CD_axial', 'CD_axial_force', 'CD', 'cd', 'axial_coefficient', 'force_coefficient_x'];
          for (let i = 0; i < cands.length && val == null; i++) if (vals[cands[i]] != null) val = coefValue(vals[cands[i]]);
          if (val == null) val = coefValue(vals);
        }
        if (val != null && isFinite(val)) {
          const i = toNum(s.i);
          out.push({ i: i != null ? i : idx + 1, v: val });
        }
      });
      return out;
    }
    function seriesChange(points) {
      if (!Array.isArray(points) || points.length < 2) return null;
      const a = points[points.length - 2].v, b = points[points.length - 1].v;
      if (!isFinite(a) || !isFinite(b)) return null;
      if (a === 0) return { arrow: '→', pct: '—', dir: 'flat' };
      const raw = ((b - a) / Math.abs(a)) * 100;
      const arrow = raw < -0.05 ? '↓' : (raw > 0.05 ? '↑' : '→');
      return { arrow, pct: (raw > 0 ? '+' : '') + raw.toFixed(1) + '%', dir: arrow === '↓' ? 'down' : (arrow === '↑' ? 'up' : 'flat'), raw };
    }
    function dirWord(dir, T) {
      const zh = isZhDict(T);
      if (dir === 'down') return zh ? '下降' : 'down';
      if (dir === 'up') return zh ? '上升' : 'up';
      return zh ? '持平' : 'flat';
    }
    function Sparkline({ points, kind, T, label }) {
      const pts = Array.isArray(points) ? points.filter(p => p && isFinite(Number(p.v))) : [];
      if (!pts.length) return null;
      const W = 140, H = 46, PX = 5, PY = 6;
      const vals = pts.map(p => Number(p.v));
      let min = Math.min.apply(null, vals), max = Math.max.apply(null, vals);
      if (max - min < 1e-12) { const pad = Math.max(Math.abs(max) * 0.05, 1e-9); max += pad; min -= pad; }
      const x = idx => PX + (pts.length === 1 ? (W - 2 * PX) / 2 : (idx / (pts.length - 1)) * (W - 2 * PX));
      const y = v => PY + (1 - ((v - min) / (max - min))) * (H - 2 * PY);
      const desc = (label || '') + ': ' + pts.map(p => fmtSci(p.v)).join(' → ') + ' (' + T.liveVsPrev + ': ' + pts.length + ')';
      const coords = pts.map((p, i) => x(i).toFixed(2) + ',' + y(Number(p.v)).toFixed(2)).join(' ');
      return h('svg', { className: 'cfdwb-spark s-' + kind, viewBox: '0 0 ' + W + ' ' + H, role: 'img', 'aria-label': desc },
        h('title', null, desc),
        h('polyline', { points: coords, fill: 'none', className: 'spark-line' }),
        h('circle', { cx: x(pts.length - 1).toFixed(2), cy: y(Number(pts[pts.length - 1].v)).toFixed(2), r: 3 }));
    }
    function TrendCard({ T, kind, label, series, unit }) {
      const pts = Array.isArray(series) ? series : [];
      const has = pts.length > 0;
      const last = has ? pts[pts.length - 1] : null;
      const change = seriesChange(pts);
      const valText = has ? fmtSci(last.v, 3) + (unit ? (unit === '%' ? '%' : ' ' + unit) : '') : T.liveUnreported;
      const changeText = change ? (T.liveVsPrev + ' ' + change.arrow + ' ' + change.pct) : '';
      const changeAria = change ? T.liveVsPrev + ' ' + dirWord(change.dir, T) + ' ' + change.pct : '';
      return h('div', { className: 'cfdwb-trend-card t-' + kind, 'data-help': kind === 'coef' ? 'coefficients' : 'forces' },
        h('div', { className: 'cfdwb-trend-head' }, h('span', { className: 'tdot', 'aria-hidden': true }), h('span', null, label)),
        h('div', { className: 'cfdwb-trend-val' + (has ? '' : ' missing') }, valText),
        change ? h('div', { className: 'cfdwb-trend-change', 'aria-label': changeAria, title: changeAria }, changeText) : null,
        has ? h(Sparkline, { points: pts, kind, T, label }) : null);
    }
    function residualChips(T, residuals) {
      const keys = residualKeysOf(residuals);
      if (!keys.length) return null;
      return h('div', { className: 'cfdwb-res-grid' }, keys.map(k => {
        const info = residualInfoFor(residuals, k);
        return h('div', { key: k, className: 'cfdwb-res-item ri-' + k },
          h('span', { className: 'ri-dot', 'aria-hidden': true }),
          h('span', { className: 'ri-name' }, eqLabel(T, info.eq || k)),
          h('span', { className: 'ri-val' }, info.value != null ? fmtSci(info.value, 3) : T.liveUnreported));
      }));
    }

    function ResidualChartV2({ T, residuals, progress, running }) {
      const r = residuals || {};
      const samples = (r.samples && typeof r.samples === 'object') ? r.samples : {};
      const allSeries = Object.keys(samples).sort().map((eq) => {
        const pts = [];
        (Array.isArray(samples[eq]) ? samples[eq] : []).forEach(p => {
          if (p && toNum(p.v) != null && Number(p.v) > 0) pts.push({ i: toNum(p.i) != null ? Number(p.i) : pts.length + 1, v: Number(p.v) });
        });
        if (pts.length > 80) {
          const step = Math.ceil(pts.length / 80);
          const down = [];
          for (let k = 0; k < pts.length; k += step) down.push(pts[k]);
          if (down[down.length - 1] !== pts[pts.length - 1]) down.push(pts[pts.length - 1]);
          pts.length = 0; pts.push.apply(pts, down);
        }
        return { eq, key: eqKeyFor(eq), pts };
      }).filter(s => s.pts.length >= 1).slice(0, 6);
      if (!r.available || !allSeries.length) {
        return h('div', { className: 'cfdwb-live-empty', role: 'status' },
          r.reconstruction === 'final_only' ? T.detailResidualsFinalOnly : T.detailResidualsUnavailable);
      }
      const allVals = [];
      allSeries.forEach(s => s.pts.forEach(p => allVals.push(Math.log10(p.v))));
      let minY = Math.min.apply(null, allVals), maxY = Math.max.apply(null, allVals);
      if (!isFinite(minY) || !isFinite(maxY)) return h('div', { className: 'cfdwb-live-empty' }, T.detailResidualsUnavailable);
      if (maxY - minY < 0.2) { maxY += 0.1; minY -= 0.1; }
      const allI = [];
      allSeries.forEach(s => s.pts.forEach(p => allI.push(p.i)));
      const minI = Math.min.apply(null, allI), maxI = Math.max.apply(null, allI);
      const target = toNum(progress && progress.target);
      const xMin = (target && target >= maxI && target > 0) ? 1 : (minI === maxI ? minI - 0.4 : minI);
      const xMax = (target && target > maxI) ? target : (minI === maxI ? maxI + 0.4 : maxI);
      const W = 560, H = 224, PL = 46, PR = 14, PT = 14, PB = 34;
      const x = i => PL + ((i - xMin) / (xMax - xMin)) * (W - PL - PR);
      const y = v => PT + (1 - ((Math.log10(v) - minY) / (maxY - minY))) * (H - PT - PB);
      const desc = T.detailResidualsTitle + ': ' + allSeries.map(s => eqLabel(T, s.eq) + ' (' + s.pts.length + ' pts)').join(', ') + '; ' + T.detailResidualsNote;
      const ticks = 4;
      const grid = [];
      for (let t = 0; t <= ticks; t++) {
        const val = minY + (maxY - minY) * (t / ticks);
        const yy = PT + (1 - t / ticks) * (H - PT - PB);
        grid.push(h('line', { key: 'g' + t, className: 'grid', x1: PL, y1: yy, x2: W - PR, y2: yy }));
        grid.push(h('text', { key: 'gt' + t, x: PL - 6, y: yy + 3.5, textAnchor: 'end' }, '1e' + val.toFixed(1)));
      }
      let xticks = [];
      if (target && target >= 1 && target <= 12 && Number.isInteger(target) && xMin === 1) {
        for (let k = 1; k <= target; k++) xticks.push(k);
      } else if (xMax - xMin <= 8) {
        for (let k = Math.ceil(xMin); k <= Math.floor(xMax); k++) xticks.push(k);
      } else {
        for (let t = 0; t <= 4; t++) xticks.push(Math.round(xMin + (xMax - xMin) * t / 4));
      }
      xticks = xticks.filter((v, i, a) => a.indexOf(v) === i);
      const pending = (running && target && target > maxI) ? (() => {
        const x0 = Math.min(W - PR, x(maxI + 0.5));
        const x1 = Math.min(W - PR, x(target + 0.4));
        if (x1 - x0 < 8) return null;
        return h('g', { key: 'pending' },
          h('rect', { className: 'pending-rect', x: x0, y: PT, width: x1 - x0, height: H - PT - PB, rx: 4 }),
          h('line', { className: 'pending-line', x1: x0, y1: PT, x2: x0, y2: H - PB }),
          h('text', { x: (x0 + x1) / 2, y: PT + (H - PT - PB) / 2 - 3, textAnchor: 'middle', style: { fontWeight: 700 } }, T.livePendingStep),
          h('text', { x: (x0 + x1) / 2, y: PT + (H - PT - PB) / 2 + 12, textAnchor: 'middle' }, T.detailResidualsNote ? '' : ''));
      })() : null;
      const svg = h('svg', { className: 'cfdwb-jobs-chart', viewBox: '0 0 ' + W + ' ' + H, role: 'img', 'aria-label': desc },
        h('title', null, r.source ? T.detailResidualsTitle + ' · ' + r.source : T.detailResidualsTitle),
        h('desc', null, desc),
        grid,
        pending,
        h('line', { className: 'axis', x1: PL, y1: H - PB, x2: W - PR, y2: H - PB }),
        h('line', { className: 'axis', x1: PL, y1: PT, x2: PL, y2: H - PB }),
        xticks.map(k => h('text', { key: 'xt' + k, x: x(k), y: H - PB + 17, textAnchor: 'middle' }, '#' + k)),
        h('text', { x: 12, y: (PT + H - PB) / 2, textAnchor: 'middle', transform: 'rotate(-90 12 ' + ((PT + H - PB) / 2) + ')' }, 'log10 residual'),
        allSeries.map(s => s.pts.length >= 2 ? h('polyline', {
          key: 'l_' + s.eq, className: 'series-' + s.key,
          points: s.pts.map(p => x(p.i).toFixed(2) + ',' + y(p.v).toFixed(2)).join(' '),
        }) : null),
        allSeries.map(s => s.pts.map((p, j) => h('circle', {
          key: s.eq + '_' + j, cx: x(p.i).toFixed(2), cy: y(p.v).toFixed(2), r: s.pts.length > 30 ? 1.6 : 2.6,
          className: 'dot-' + s.key,
        }))));
      return h('div', { className: 'cfdwb-res-chart-box', 'data-help': 'residuals' }, svg);
    }

    function forceHistorySeries(forces) {
      const f = (forces && typeof forces === 'object') ? forces : {};
      const samples = Array.isArray(f.samples) ? f.samples : [];
      const rows = [];
      const vecComp = (v, idx) => {
        if (v == null) return null;
        if (Array.isArray(v)) return toNum(v[idx]);
        if (typeof v === 'object') {
          const keys = idx === 0 ? ['x', 'X', 'fx', 'Fx'] : ['y', 'Y', 'fy', 'Fy'];
          for (let k = 0; k < keys.length; k++) { const n = toNum(v[keys[k]]); if (n != null) return n; }
        }
        return toNum(v);
      };
      samples.forEach((s, idx) => {
        if (!s || typeof s !== 'object') return;
        const vals = (s.values && typeof s.values === 'object') ? s.values : {};
        const ntv = vals.net_total != null ? vals.net_total : (vals.force != null ? vals.force : vals.vector);
        const i = toNum(s.i);
        const fx = toNum(vals.Fx) != null ? toNum(vals.Fx) : vecComp(ntv, 0);
        const fy = toNum(vals.Fy) != null ? toNum(vals.Fy) : vecComp(ntv, 1);
        rows.push({
          i: i != null ? i : idx + 1, t: toNum(vals.time_s),
          CD: toNum(vals.CD), CL: toNum(vals.CL), Fx: fx, Fy: fy,
        });
      });
      if (!rows.length && f.net && typeof f.net === 'object') {
        const n = f.net;
        const ntv = n.net_total != null ? n.net_total : (n.force != null ? n.force : n.vector);
        rows.push({
          i: null, t: toNum(n.time_s), CD: toNum(n.CD), CL: toNum(n.CL),
          Fx: toNum(n.Fx) != null ? toNum(n.Fx) : vecComp(ntv, 0),
          Fy: toNum(n.Fy) != null ? toNum(n.Fy) : vecComp(ntv, 1),
        });
      }
      const defs = [
        { key: 'CD', label: 'CD', color: 'var(--cfd-c-force)', unit: '' },
        { key: 'CL', label: 'CL', color: 'var(--cfd-c-coef)', unit: '' },
        { key: 'Fx', label: 'Fx', color: 'var(--cfd-c-force)', unit: 'N' },
        { key: 'Fy', label: 'Fy', color: 'var(--cfd-c-moment)', unit: 'N' },
      ];
      const timeVals = rows.map(r => r.t).filter(v => v != null && isFinite(v));
      const hasTime = timeVals.length >= 2 &&
        Math.max.apply(null, timeVals) > Math.min.apply(null, timeVals);
      const plotRows = hasTime ? rows.filter(r => r.t != null && isFinite(r.t)) : rows;
      const build = (ds) => ds.map(d => ({
        key: d.key, label: d.label, color: d.color, unit: d.unit,
        pts: plotRows.filter(r => r[d.key] != null && isFinite(r[d.key]))
          .map(r => ({ x: r.i, i: r.i, t: r.t, v: r[d.key] })),
      })).filter(p => p.pts.length > 0);
      const coefPanels = build(defs.slice(0, 2));
      const forcePanels = build(defs.slice(2));
      const panels = coefPanels.length ? coefPanels : forcePanels;
      panels.forEach(p => p.pts.forEach(pt => { pt.x = hasTime ? pt.t : pt.i; }));
      return { panels, coefPanels, forcePanels, hasTime, count: plotRows.length };
    }

    function ForceHistoryChart({ T, forces, running }) {
      const data = forceHistorySeries(forces);
      const maxPts = data.panels.reduce((m, p) => Math.max(m, p.pts.length), 0);
      if (!data.panels.length || maxPts < 2) {
        let msg = running ? T.detailForceHistoryWaiting : T.detailForceHistoryUnavailable;
        if (maxPts === 1) msg = T.detailForceHistoryWaitingMore.replace('{n}', '1');
        return h('div', { className: 'cfdwb-live-empty', role: 'status' }, msg);
      }
      const W = 560, PL = 52, PR = 14, PT = 8, PB = 36, panelH = 122, gap = 14;
      const H = data.panels.length * (panelH + gap) - gap + PT + PB;
      const xs = [];
      data.panels.forEach(p => p.pts.forEach(pt => xs.push(pt.x)));
      let xMin = Math.min.apply(null, xs), xMax = Math.max.apply(null, xs);
      if (!isFinite(xMin) || !isFinite(xMax)) { xMin = 0; xMax = 1; }
      if (xMax - xMin < 1e-12) { xMin -= 1; xMax += 1; }
      const x = (v) => PL + ((v - xMin) / (xMax - xMin)) * (W - PL - PR);
      const tick = (v) => (Math.abs(v) >= 1000 || (Math.abs(v) > 0 && Math.abs(v) < 1e-3))
        ? fmtSci(v, 3) : String(Number(v.toPrecision(5)));
      const panels = data.panels.map((p, pi) => {
        const yTop = PT + pi * (panelH + gap), y0 = yTop + 22, y1 = yTop + panelH - 4;
        const vals = p.pts.map(pt => pt.v);
        let minV = Math.min.apply(null, vals), maxV = Math.max.apply(null, vals);
        if (!isFinite(minV) || !isFinite(maxV)) { minV = 0; maxV = 1; }
        if (maxV - minV < 1e-12) {
          const pad = Math.max(Math.abs(maxV) * 0.05, 0.01);
          minV -= pad; maxV += pad;
        } else {
          const pad = (maxV - minV) * 0.08;
          minV -= pad; maxV += pad;
        }
        const y = (v) => y1 - ((v - minV) / (maxV - minV)) * (y1 - y0);
        const grid = [];
        for (let k = 0; k <= 2; k++) {
          const val = minV + (maxV - minV) * (k / 2), yy = y(val);
          grid.push(h('line', { key: 'g' + pi + k, className: 'grid', x1: PL, y1: yy, x2: W - PR, y2: yy }));
          grid.push(h('text', { key: 'gt' + pi + k, x: PL - 6, y: yy + 3.5, textAnchor: 'end' }, tick(val)));
        }
        const last = p.pts[p.pts.length - 1];
        const line = p.pts.length >= 2 ? h('polyline', {
          key: 'l' + pi, className: 'force-line series-' + p.key,
          points: p.pts.map(pt => x(pt.x).toFixed(2) + ',' + y(pt.v).toFixed(2)).join(' '),
          style: { stroke: p.color },
        }) : null;
        const showDots = p.pts.length <= 30;
        const dots = (showDots ? p.pts : [last]).map((pt, j) => h('circle', {
          key: 'd' + pi + j, cx: x(pt.x).toFixed(2), cy: y(pt.v).toFixed(2),
          r: showDots ? 2.6 : 3.4, className: 'force-dot dot-' + p.key, style: { fill: p.color },
        }));
        return h('g', { key: 'panel_' + p.key },
          h('text', { x: PL, y: yTop + 12, style: { fontWeight: 700 } }, p.label),
          h('text', { x: W - PR, y: yTop + 12, textAnchor: 'end' },
            T.detailForceHistoryLatest + ': ' + fmtSci(last.v, 5) + (p.unit ? ' ' + p.unit : '')),
          h('line', { className: 'axis', x1: PL, y1: y1, x2: W - PR, y2: y1 }),
          h('line', { className: 'axis', x1: PL, y1: y0, x2: PL, y2: y1 }),
          grid, line, dots);
      });
      const xticks = [];
      for (let k = 0; k <= 4; k++) xticks.push(xMin + (xMax - xMin) * (k / 4));
      const xLabels = xticks.map((v, i) => h('text', {
        key: 'xt' + i, x: x(v), y: H - 19, textAnchor: 'middle',
      }, data.hasTime ? tick(v) : ('#' + Math.round(v))));
      const desc = T.detailForceHistoryTitle + ': ' + data.panels.map(p =>
        p.label + ' (' + p.pts.length + ' pts, latest ' + fmtSci(p.pts[p.pts.length - 1].v, 4) + ')'
      ).join(', ') + '; ' + T.detailForceHistoryNote;
      const svg = h('svg', {
        className: 'cfdwb-force-chart', viewBox: '0 0 ' + W + ' ' + H,
        role: 'img', 'aria-label': desc,
      },
        h('title', null, T.detailForceHistoryTitle + (forces && forces.source ? ' · ' + forces.source : '')),
        h('desc', null, desc),
        panels,
        xLabels,
        h('text', { x: (PL + W - PR) / 2, y: H - 3, textAnchor: 'middle' },
          data.hasTime ? T.detailForceHistoryXTime : T.detailForceHistoryXIter));
      return h('div', { className: 'cfdwb-res-chart-box cfdwb-force-chart-box', 'data-help': 'forces' }, svg);
    }

    function fieldHistorySeries(fields) {
      const f = (fields && typeof fields === 'object') ? fields : {};
      const series = (f.series && typeof f.series === 'object') ? f.series : {};
      const latest = (f.latest && typeof f.latest === 'object') ? f.latest : {};
      const units = (f.units && typeof f.units === 'object') ? f.units : {};
      const panels = [];
      const probeNames = [];
      const varNames = [];
      const seenVars = {};
      Object.keys(series).forEach(pn => {
        const byVar = (series[pn] && typeof series[pn] === 'object') ? series[pn] : {};
        Object.keys(byVar).forEach(vn => {
          const arr = Array.isArray(byVar[vn]) ? byVar[vn] : [];
          const pts = [];
          arr.forEach((pt, idx) => {
            if (!pt || typeof pt !== 'object') return;
            const v = toNum(pt.v);
            if (v == null) return;
            const i = toNum(pt.i);
            const t = toNum(pt.t);
            pts.push({ i: i != null ? i : idx + 1, t, v });
          });
          if (!pts.length) return;
          if (probeNames.indexOf(pn) < 0) probeNames.push(pn);
          if (!seenVars[vn]) { seenVars[vn] = true; varNames.push(vn); }
          const lastPt = pts[pts.length - 1];
          const lat = (latest[pn] && latest[pn][vn] && typeof latest[pn][vn] === 'object') ? latest[pn][vn] : {};
          const latVal = toNum(lat.value);
          const latStep = toNum(lat.step);
          const latTime = toNum(lat.time_s);
          const unitRaw = (typeof lat.unit === 'string' && lat.unit) ? lat.unit : ((typeof units[vn] === 'string') ? units[vn] : '');
          panels.push({
            probe: pn, variable: vn, key: pn + '__' + vn, unit: unitRaw,
            pts, latestValue: latVal != null ? latVal : lastPt.v,
            latestStep: latStep != null ? latStep : lastPt.i,
            latestTime: latTime != null ? latTime : lastPt.t,
          });
        });
      });
      const metaProbes = Array.isArray(f.probes) ? f.probes.filter(p => p && typeof p.name === 'string' && p.name).map(p => p.name) : [];
      const metaVars = Array.isArray(f.variables) ? f.variables.filter(n => typeof n === 'string' && n) : [];
      metaProbes.forEach(n => { if (probeNames.indexOf(n) < 0) probeNames.push(n); });
      metaVars.forEach(n => { if (!seenVars[n]) { seenVars[n] = true; varNames.push(n); } });
      const errors = Array.isArray(f.errors) ? f.errors.filter(e => e && typeof e === 'object' && (typeof e.error === 'string' && e.error)) : [];
      const sampleCount = panels.reduce((m, p) => m + p.pts.length, 0);
      return { panels, probes: probeNames, variables: varNames, units, errors, sampleCount, available: panels.length > 0 };
    }

    function FieldHistoryChart({ T, fields, running }) {
      const all = fieldHistorySeries(fields);
      const panels = [];
      const timeVals = [];
      all.panels.forEach(p => p.pts.forEach(pt => { if (pt.t != null) timeVals.push(pt.t); }));
      const hasTime = timeVals.length >= 2 && Math.max.apply(null, timeVals) > Math.min.apply(null, timeVals);
      all.panels.forEach(p => {
        const plot = (hasTime ? p.pts.filter(pt => pt.t != null) : p.pts).map(pt => ({
          i: pt.i, t: pt.t, v: pt.v, x: hasTime ? pt.t : pt.i,
        }));
        if (plot.length) panels.push(Object.assign({}, p, { plot }));
      });
      const maxPts = panels.reduce((m, p) => Math.max(m, p.plot.length), 0);
      if (!panels.length || maxPts < 2) {
        let msg = running ? T.detailFieldsWaiting : T.detailFieldsUnavailable;
        if (maxPts === 1) msg = T.detailFieldsWaitingMore.replace('{n}', '1');
        return h('div', { className: 'cfdwb-live-empty', role: 'status' }, msg);
      }
      const W = 560, PL = 52, PR = 14, PT = 8, PB = 36, panelH = 122, gap = 14;
      const H = panels.length * (panelH + gap) - gap + PT + PB;
      const xs = [];
      panels.forEach(p => p.plot.forEach(pt => xs.push(pt.x)));
      let xMin = Math.min.apply(null, xs), xMax = Math.max.apply(null, xs);
      if (!isFinite(xMin) || !isFinite(xMax)) { xMin = 0; xMax = 1; }
      if (xMax - xMin < 1e-12) { xMin -= 1; xMax += 1; }
      const x = (v) => PL + ((v - xMin) / (xMax - xMin)) * (W - PL - PR);
      const tick = (v) => (Math.abs(v) >= 1000 || (Math.abs(v) > 0 && Math.abs(v) < 1e-3))
        ? fmtSci(v, 3) : String(Number(v.toPrecision(5)));
      const groups = panels.map((p, pi) => {
        const yTop = PT + pi * (panelH + gap), y0 = yTop + 22, y1 = yTop + panelH - 4;
        const vals = p.plot.map(pt => pt.v);
        let minV = Math.min.apply(null, vals), maxV = Math.max.apply(null, vals);
        if (!isFinite(minV) || !isFinite(maxV)) { minV = 0; maxV = 1; }
        if (maxV - minV < 1e-12) {
          const pad = Math.max(Math.abs(maxV) * 0.05, 0.01);
          minV -= pad; maxV += pad;
        } else {
          const pad = (maxV - minV) * 0.08;
          minV -= pad; maxV += pad;
        }
        const y = (v) => y1 - ((v - minV) / (maxV - minV)) * (y1 - y0);
        const grid = [];
        for (let k = 0; k <= 2; k++) {
          const val = minV + (maxV - minV) * (k / 2), yy = y(val);
          grid.push(h('line', { key: 'g' + pi + k, className: 'grid', x1: PL, y1: yy, x2: W - PR, y2: yy }));
          grid.push(h('text', { key: 'gt' + pi + k, x: PL - 6, y: yy + 3.5, textAnchor: 'end' }, tick(val)));
        }
        const last = p.plot[p.plot.length - 1];
        const line = h('polyline', {
          key: 'l' + pi, className: 'force-line field-series series-' + p.variable,
          points: p.plot.map(pt => x(pt.x).toFixed(2) + ',' + y(pt.v).toFixed(2)).join(' '),
          style: { stroke: 'var(--cfd-c-coef)' },
        });
        const showDots = p.plot.length <= 30;
        const dots = (showDots ? p.plot : [last]).map((pt, j) => h('circle', {
          key: 'd' + pi + j, cx: x(pt.x).toFixed(2), cy: y(pt.v).toFixed(2),
          r: showDots ? 2.6 : 3.4, className: 'force-dot dot-field dot-' + p.variable,
          style: { fill: 'var(--cfd-c-coef)' },
        }));
        return h('g', { key: 'panel_' + p.key, 'data-probe': p.probe, 'data-variable': p.variable },
          h('text', { x: PL, y: yTop + 12, style: { fontWeight: 700 } }, p.probe + ' · ' + p.variable),
          h('text', { x: W - PR, y: yTop + 12, textAnchor: 'end' },
            T.detailFieldsLatest + ': ' + fmtSci(p.latestValue, 5) + (p.unit ? ' ' + p.unit : '')),
          h('line', { className: 'axis', x1: PL, y1: y1, x2: W - PR, y2: y1 }),
          h('line', { className: 'axis', x1: PL, y1: y0, x2: PL, y2: y1 }),
          grid, line, dots);
      });
      const xticks = [];
      for (let k = 0; k <= 4; k++) xticks.push(xMin + (xMax - xMin) * (k / 4));
      const xLabels = xticks.map((v, i) => h('text', {
        key: 'xt' + i, x: x(v), y: H - 19, textAnchor: 'middle',
      }, hasTime ? tick(v) : ('#' + Math.round(v))));
      const desc = T.detailFieldsTitle + ': ' + panels.map(p =>
        p.probe + ' ' + p.variable + ' (' + p.plot.length + ' pts, latest ' +
        fmtSci(p.latestValue, 4) + (p.unit ? ' ' + p.unit : '') + ')'
      ).join(', ') + '; ' + T.detailFieldsNote;
      const svg = h('svg', {
        className: 'cfdwb-force-chart', viewBox: '0 0 ' + W + ' ' + H,
        role: 'img', 'aria-label': desc,
      },
        h('title', null, T.detailFieldsTitle + (fields && fields.source ? ' · ' + fields.source : '')),
        h('desc', null, desc),
        groups,
        xLabels,
        h('text', { x: (PL + W - PR) / 2, y: H - 3, textAnchor: 'middle' },
          hasTime ? T.detailFieldsXTime : T.detailFieldsXIter));
      return h('div', { className: 'cfdwb-res-chart-box cfdwb-force-chart-box cfdwb-field-chart-box', 'data-help': 'fieldWatch' }, svg);
    }

    function FieldWatchPanel({ T, fields, running }) {
      const all = fieldHistorySeries(fields);
      const [probeSel, setProbeSel] = React.useState('all');
      const [varSel, setVarSel] = React.useState('all');
      const activeProbe = (probeSel !== 'all' && all.probes.indexOf(probeSel) >= 0) ? probeSel : 'all';
      const activeVar = (varSel !== 'all' && all.variables.indexOf(varSel) >= 0) ? varSel : 'all';
      const shownPanels = all.panels.filter(p =>
        (activeProbe === 'all' || p.probe === activeProbe) && (activeVar === 'all' || p.variable === activeVar));
      const chips = shownPanels.map(p => h('span', {
        key: 'chip_' + p.key, className: 'cfdwb-field-chip', 'data-probe': p.probe, 'data-variable': p.variable,
      },
        h('strong', null, p.probe + ' · ' + p.variable),
        h('span', { className: 'cfdwb-field-chip-val' }, fmtSci(p.latestValue, 5) + (p.unit ? ' ' + p.unit : '')),
        h('span', { className: 'cfdwb-field-chip-at' },
          (p.latestStep != null ? '#' + p.latestStep : '') +
          (p.latestTime != null ? ' · t=' + fmtSci(p.latestTime, 4) + ' s' : ''))));
      const selects = (all.probes.length || all.variables.length) ? h('div', { className: 'cfdwb-field-selects' },
        h('label', { className: 'cfdwb-field-select' }, h('span', null, T.detailFieldsProbe),
          h('select', { value: activeProbe, 'aria-label': T.detailFieldsProbe, 'data-help': 'fieldWatch',
            onChange: (e) => setProbeSel(e && e.target ? e.target.value : 'all') },
            h('option', { value: 'all' }, T.detailFieldsAll),
            all.probes.map(pn => h('option', { key: 'op_' + pn, value: pn }, pn)))),
        h('label', { className: 'cfdwb-field-select' }, h('span', null, T.detailFieldsVariable),
          h('select', { value: activeVar, 'aria-label': T.detailFieldsVariable, 'data-help': 'fieldWatch',
            onChange: (e) => setVarSel(e && e.target ? e.target.value : 'all') },
            h('option', { value: 'all' }, T.detailFieldsAll),
            all.variables.map(vn => h('option', { key: 'ov_' + vn, value: vn }, vn))))) : null;
      const shownFields = (activeProbe === 'all' && activeVar === 'all') ? fields : (() => {
        const series = {};
        all.panels.forEach(p => {
          if (activeProbe !== 'all' && p.probe !== activeProbe) return;
          if (activeVar !== 'all' && p.variable !== activeVar) return;
          if (!series[p.probe]) series[p.probe] = {};
          series[p.probe][p.variable] = p.pts.map(pt => ({ i: pt.i, t: pt.t, v: pt.v }));
        });
        return Object.assign({}, (fields && typeof fields === 'object') ? fields : {}, { series });
      })();
      return h(React.Fragment, null,
        selects,
        chips.length ? h('div', { className: 'cfdwb-field-chips', 'aria-live': 'polite' }, chips) : null,
        h(FieldHistoryChart, { T, fields: shownFields, running }),
        all.errors.length ? h('div', { className: 'cfdwb-field-errors', role: 'status' },
          T.detailFieldsErrors.replace('{n}', String(all.errors.length))) : null);
    }

    function fieldSliceSafePngUrl(jobId, url) {
      if (typeof jobId !== 'string' || typeof url !== 'string') return null;
      const m = /^\/api\/jobs\/([A-Za-z0-9][A-Za-z0-9_.-]{0,79})\/field_slices\/([A-Za-z0-9][A-Za-z0-9_.-]{0,159}\.png)$/.exec(url);
      if (!m || m[1] !== jobId || m[2].indexOf('..') >= 0) return null;
      return url;
    }
    function fieldSliceVarLabel(varName, T) {
      if (varName === 'velocity-magnitude') return (T && T.fieldSlicesVarVelocity) || 'velocity-magnitude';
      if (varName === 'pressure') return (T && T.fieldSlicesVarPressure) || 'pressure';
      return String(varName || '');
    }
    function fieldSlicePlaneLabel(sl, T) {
      const s = sl && typeof sl === 'object' ? sl : {};
      const axis = (s.axis === 'x' || s.axis === 'y' || s.axis === 'z') ? s.axis : '';
      const plane = (s.plane === 'xy' || s.plane === 'yz' || s.plane === 'zx') ? s.plane
        : (axis === 'x' ? 'yz' : (axis === 'y' ? 'zx' : (axis === 'z' ? 'xy' : '')));
      let label = '';
      if (plane === 'xy') label = T.fieldSlicesPlaneXY || 'XY';
      else if (plane === 'yz') label = T.fieldSlicesPlaneYZ || 'YZ';
      else if (plane === 'zx') label = T.fieldSlicesPlaneZX || 'ZX';
      else label = (T.fieldSlicesPlane || 'Plane') + (s.id ? ' ' + String(s.id) : '');
      const pos = toNum(s.position);
      const posText = (pos != null && Math.abs(pos) < 1e-9) ? '0' : (pos != null ? fmtSci(pos, 4) : '');
      if (axis) label += ' · ' + (T.fieldSlicesNormal || 'normal') + ' ' + axis.toUpperCase() + (pos != null ? '=' + posText + (s.unit ? ' ' + s.unit : '') : '');
      else if (pos != null) label += ' · ' + posText + (s.unit ? ' ' + s.unit : '');
      return label;
    }
    function fieldSlicesModel(raw, jobId) {
      const source = raw && typeof raw === 'object' ? raw : null;
      const statusRaw = source && typeof source.status === 'string' ? source.status : '';
      const dimRaw = source && typeof source.dimension === 'string' ? source.dimension.toLowerCase() : '';
      const dimension = (dimRaw === '2d' || dimRaw === '3d') ? dimRaw : '';
      const sourceAvail = !!(source && source.available === true);
      const rawSlices = source && Array.isArray(source.slices) ? source.slices : [];
      const varIds = [];
      const slices = [];
      rawSlices.forEach((sl, si) => {
        if (!sl || typeof sl !== 'object') return;
        const varsMap = sl.variables && typeof sl.variables === 'object' ? sl.variables : {};
        const pref = ['velocity-magnitude', 'pressure'];
        const keys = pref.filter(k => varsMap[k] && typeof varsMap[k] === 'object')
          .concat(Object.keys(varsMap).filter(k => pref.indexOf(k) < 0 && varsMap[k] && typeof varsMap[k] === 'object'));
        const vars = keys.map(vn => {
          const vi = varsMap[vn] && typeof varsMap[vn] === 'object' ? varsMap[vn] : {};
          const png0 = (vi.png && typeof vi.png === 'object') ? vi.png
            : ((sl.pngs && sl.pngs[vn] && typeof sl.pngs[vn] === 'object') ? sl.pngs[vn] : null);
          const rawPngUrl = png0 && typeof png0.url === 'string' ? png0.url : '';
          const safeUrl = fieldSliceSafePngUrl(jobId, rawPngUrl);
          if (varIds.indexOf(vn) < 0) varIds.push(vn);
          return {
            id: vn, label: fieldSliceVarLabel(vn, null), available: vi.available === true,
            unit: typeof vi.unit === 'string' ? vi.unit : '',
            min: toNum(vi.min), max: toNum(vi.max), mean: toNum(vi.mean),
            sampleCount: toNum(vi.sample_count), pngUrl: safeUrl, rawPngUrl,
            reason: typeof vi.reason === 'string' ? vi.reason : '',
            pngReason: typeof vi.png_reason === 'string' ? vi.png_reason : '',
          };
        });
        const axis = (sl.axis === 'x' || sl.axis === 'y' || sl.axis === 'z') ? sl.axis : '';
        const plane = (sl.plane === 'xy' || sl.plane === 'yz' || sl.plane === 'zx') ? sl.plane
          : (axis === 'x' ? 'yz' : (axis === 'y' ? 'zx' : (axis === 'z' ? 'xy' : '')));
        const sliceStatus = typeof sl.status === 'string' ? sl.status : '';
        slices.push({
          key: (typeof sl.id === 'string' && sl.id) ? sl.id : ('slice_' + si),
          id: typeof sl.id === 'string' ? sl.id : ('slice_' + si),
          axis, plane, position: toNum(sl.position), unit: typeof sl.unit === 'string' ? sl.unit : '',
          status: sliceStatus,
          loadable: sourceAvail && (sliceStatus === 'ok' || sliceStatus === 'partial'),
          reason: typeof sl.reason === 'string' ? sl.reason : '',
          nx: toNum(sl.nx), ny: toNum(sl.ny), vars,
        });
      });
      let state = 'ok';
      if (!source) state = 'missing';
      else if (statusRaw === 'not_sampled') state = 'not_sampled';
      else if (statusRaw === 'disabled') state = 'disabled';
      else if (statusRaw === 'unavailable') state = 'unavailable';
      else if (!slices.length) state = sourceAvail ? 'unavailable' : 'not_sampled';
      else if (!sourceAvail) state = 'unavailable';
      else if (!slices.some(s => s.loadable && s.vars.some(v => v.available))) state = 'unavailable';
      else if (statusRaw === 'partial' || statusRaw !== 'sampled'
        || slices.some(s => !s.loadable || s.vars.some(v => !v.available))) state = 'partial';
      const errors = [];
      if (source && Array.isArray(source.errors)) {
        source.errors.slice(0, 4).forEach(e => {
          const msg = typeof e === 'string' ? e : (e && typeof e.error === 'string' ? e.error : '');
          if (msg && errors.indexOf(msg) < 0) errors.push(msg);
        });
      }
      return {
        state, status: statusRaw || state, dimension, slices, varIds, errors,
        available: sourceAvail,
        supported: source && typeof source.supported === 'boolean' ? source.supported : null,
        driver: source && typeof source.driver === 'string' ? source.driver : '',
        reason: source && typeof source.reason === 'string' ? source.reason : '',
        configError: source && typeof source.config_error === 'string' ? source.config_error : '',
        updatedAt: source && typeof source.updated_at === 'string' ? source.updated_at : '',
      };
    }
    function fieldSlicesSummaryText(model, T) {
      const m = model || { state: 'missing', dimension: '', slices: [], varIds: [] };
      const head = T.fieldSlicesTitle || '';
      if (m.state === 'missing' || m.state === 'not_sampled') return head + ' · ' + (T.fieldSlicesNotSampledShort || '');
      if (m.state === 'disabled') return head + ' · ' + (T.fieldSlicesDisabledShort || '');
      if (m.state === 'unavailable') return head + ' · ' + (T.fieldSlicesUnavailableShort || '');
      const parts = [];
      if (m.dimension) parts.push(m.dimension.toUpperCase());
      if (m.state === 'partial') parts.push(T.fieldSlicesPartialShort || '');
      parts.push(String(m.slices.length) + ' ' + (T.fieldSlicesPlanesUnit || ''));
      if (m.varIds.length) {
        const labels = m.varIds.map(id => fieldSliceVarLabel(id, T));
        parts.push(String(m.varIds.length) + ' ' + (T.fieldSlicesVarsUnit || '') + (T.fieldSlicesVarsSep || ': ') + labels.join(' / '));
      }
      return head + ' · ' + parts.join(' · ');
    }
    function fieldSlicesEmptyReason(model, T, solver) {
      const m = model || {};
      if (m.state === 'missing' || m.state === 'not_sampled') {
        const starReason = /starccm|star-ccm/i.test(String(m.reason || '')) || m.supported === false || /^starccm/i.test(String(m.driver || ''));
        if ((solver === 'starccm' || starReason) && T.fieldSlicesStarNotWired) return T.fieldSlicesStarNotWired;
        return T.fieldSlicesNotSampled || '';
      }
      if (m.state === 'disabled') return T.fieldSlicesDisabled || '';
      if (m.state === 'unavailable') {
        const sliceReasons = (m.slices || []).map(s => s && s.reason).filter(Boolean);
        const extra = [m.reason, m.configError].concat(sliceReasons, m.errors || []).filter(Boolean).slice(0, 3).join(' · ');
        return (T.fieldSlicesUnavailable || '') + (extra ? ' (' + publicScrubText(extra) + ')' : '');
      }
      return '';
    }
    function FieldSlicesPanel({ fieldSlices, jobId, T, solver }) {
      const model = fieldSlicesModel(fieldSlices, jobId);
      const [failedImgs, setFailedImgs] = React.useState({});
      if (model.state !== 'ok' && model.state !== 'partial') {
        return h('div', {
          className: 'cfdwb-slices cfdwb-slices-empty', 'data-field-slices': 'true',
          'data-slices-state': model.state, 'data-slices-count': '0',
          'data-slices-variables': '', role: 'status',
        },
          h('div', { className: 'cfdwb-slices-summary-static' }, fieldSlicesSummaryText(model, T)),
          h('div', { className: 'cfdwb-slices-empty-reason' }, fieldSlicesEmptyReason(model, T, solver)));
      }
      const statsText = (v) => {
        const bits = [];
        if (v.min != null) bits.push((T.fieldSlicesMin || 'min') + ' ' + fmtSci(v.min, 4));
        if (v.max != null) bits.push((T.fieldSlicesMax || 'max') + ' ' + fmtSci(v.max, 4));
        if (v.mean != null) bits.push((T.fieldSlicesMean || 'mean') + ' ' + fmtSci(v.mean, 4));
        return bits.join(' · ') + (v.unit ? ' ' + v.unit : '');
      };
      const reasonText = (v, sl) => {
        if (!model.available || !sl || !sl.loadable) return publicScrubText((sl && sl.reason) || '') || (T.fieldSlicesUnavailable || '');
        if (!v.available) return (T.fieldSlicesVarUnavailable || '') + (v.reason ? ' (' + publicScrubText(v.reason) + ')' : '');
        if (failedImgs[v.pngUrl]) return T.fieldSlicesPngFailed || '';
        if (!v.pngUrl) return v.rawPngUrl ? (T.fieldSlicesPngRejected || '') : publicScrubText(v.pngReason || v.reason) || T.fieldSlicesNoPng || '';
        return '';
      };
      return h('details', {
        className: 'cfdwb-slices', 'data-field-slices': 'true', 'data-slices-state': model.state,
        'data-slices-count': String(model.slices.length), 'data-slices-variables': model.varIds.join(','),
        'data-help': 'fieldSlices',
      },
        h('summary', { className: 'cfdwb-slices-summary', 'data-slices-summary': 'true' },
          h('span', { className: 'cfdwb-slices-summary-text' }, fieldSlicesSummaryText(model, T)),
          h('span', { className: 'cfdwb-slices-toggle-hint' },
            h('span', { className: 'cfdwb-slices-open-hint' }, T.fieldSlicesShow || ''),
            h('span', { className: 'cfdwb-slices-close-hint' }, T.fieldSlicesHide || ''))),
        h('div', { className: 'cfdwb-slices-body' },
          model.slices.map(sl => {
            const planeLabel = publicScrubText(fieldSlicePlaneLabel(sl, T));
            return h('section', {
              key: sl.key, className: 'cfdwb-slice-card', 'data-slice-id': sl.id,
              'data-slice-axis': sl.axis, 'data-slice-plane': sl.plane,
            },
              h('h4', { className: 'cfdwb-slice-title' }, planeLabel,
                sl.status !== 'ok' ? h('span', { className: 'cfdwb-slice-status' }, ' · ' + sl.status) : null),
              sl.reason ? h('div', { className: 'cfdwb-slice-reason' }, publicScrubText(sl.reason)) : null,
              h('div', { className: 'cfdwb-slice-grid' },
                sl.vars.map(v => {
                  const vLabel = fieldSliceVarLabel(v.id, T);
                  const why = reasonText(v, sl);
                  const showImg = model.available && sl.loadable && v.available && !!v.pngUrl && !failedImgs[v.pngUrl];
                  return h('figure', {
                    key: v.id, className: 'cfdwb-slice-figure',
                    'data-variable': v.id, 'data-slice-available': v.available ? 'true' : 'false',
                  },
                    showImg
                      ? h('img', {
                          className: 'cfdwb-slice-img', src: API + v.pngUrl,
                          alt: (T.fieldSlicesTitle || '') + ' · ' + planeLabel + ' · ' + vLabel,
                          loading: 'lazy', decoding: 'async', referrerPolicy: 'no-referrer',
                          onError: () => setFailedImgs(prev => Object.assign({}, prev, { [v.pngUrl]: true })),
                        })
                      : h('div', { className: 'cfdwb-slice-fallback', role: 'status' }, why || (T.fieldSlicesNoPng || '')),
                    h('figcaption', { className: 'cfdwb-slice-caption' },
                      h('strong', null, vLabel), statsText(v) ? h('span', null, ' · ' + statsText(v)) : null));
                })
              )
            );
          }),
          h('div', { className: 'cfdwb-slices-note' }, T.fieldSlicesNote || '')
        ));
    }

    function jobFailureCleanup(job, err) {
      const cleanup = (job && job.cleanup) || {};
      if (cleanup.status === 'failed' || cleanup.cleanup_ok === false) return true;
      const hay = String((err && err.code) || '') + ' ' + String((job && job.display_state) || '') + ' ' + String((job && job.status) || '');
      return /cleanup|scratch/i.test(hay) && job && job.status === 'failed';
    }

    /* ---------- Newcomer onboarding: plain-language summaries and folds ---------- */
    function onbClip(v, max) {
      const s = String(v == null ? '' : v).replace(/\s+/g, ' ').trim();
      if (!max || s.length <= max) return s;
      return s.slice(0, Math.max(1, max - 1)) + '…';
    }
    function jobPlainUseTier(job) {
      if (!job || typeof job !== 'object') return 'none';
      const st = job.status;
      if (st === 'failed' || st === 'cancelled') return 'none';
      if (st === 'pending_approval' || st === 'queued') return 'pending';
      if (st === 'running') return 'running';
      if (job.display_state === 'unknown') return 'unknown';
      const grade = effectiveOutcomeGrade(job);
      if (grade === 'diagnostic_only') return 'trend';
      if (strictConvergedJob(job)) return 'quant';
      if (grade === 'unconverged' || grade === 'warning' || grade === 'converged_unvalidated') return 'trend';
      if (st === 'completed' || st === 'completed_with_warnings') return 'trend';
      return 'none';
    }
    function scrubGoalTestTerms(text, zh) {
      let s = String(text == null ? '' : text);
      if (!s) return '';
      if (zh) {
        s = s.replace(/工程\s*路径\s*smoke\s*(?:测试)?\s*非验证级?/gi, '工程路径短跑检查，仅用于验证运行路径，不是验证级结果')
          .replace(/工程\s*smoke\s*(?:测试)?\s*非验证级?/gi, '工程路径短跑检查，仅用于验证运行路径，不是验证级结果')
          .replace(/工程路径\s*smoke(?:\s*测试)?/gi, '工程路径短跑检查')
          .replace(/工程\s*smoke(?:\s*测试)?/gi, '工程路径短跑检查')
          .replace(/\bsmoke[-\s]?tests?\b/gi, '短跑检查')
          .replace(/\bsmoke\b/gi, '短跑检查');
        return s;
      }
      s = s.replace(/工程\s*路径\s*smoke\s*(?:测试)?\s*非验证级?/gi, 'engineering short-run check; for validating the run path only, not a validation-grade result')
        .replace(/工程\s*smoke\s*(?:测试)?\s*非验证级?/gi, 'engineering short-run check; for validating the run path only, not a validation-grade result')
        .replace(/工程路径\s*smoke(?:\s*测试)?/gi, 'engineering short-run check')
        .replace(/工程\s*smoke(?:\s*测试)?/gi, 'engineering short-run check')
        .replace(/\bsmoke[-\s]?tests?\b/gi, 'short-run check')
        .replace(/\bsmoke\b/gi, 'short-run check');
      return s;
    }
    function jobPlainSummary(job, T) {
      if (!job || typeof job !== 'object') return '';
      const zh = isZhDict(T);
      const title = onbClip(publicText(jobDisplayTitle(job, T), T.onbUnknownWhat), 48);
      const goal = onbClip(scrubGoalTestTerms(publicScrubText(job.goal_summary || ''), zh), zh ? 56 : 90);
      const what = zh
        ? ('这个任务在研究「' + title + '」：' + (goal || '一个气动计算任务'))
        : ('This task studies “' + title + '”: ' + (goal || 'an aerodynamic computing task'));
      const tier = jobPlainUseTier(job);
      const grade = effectiveOutcomeGrade(job);
      const recon = isReconstructedJob(job);
      let state, use;
      if (job.status === 'failed') { state = T.onbStateFailed; use = T.onbUseNone; }
      else if (job.status === 'cancelled') { state = T.onbStateCancelled; use = T.onbUseNone; }
      else if (tier === 'pending') { state = T.onbStateWaiting; use = T.onbUsePending; }
      else if (tier === 'running') { state = T.onbStateRunning; use = T.onbUseTrend; }
      else if (tier === 'unknown') { state = T.onbStateUnknown; use = T.onbUseUnknown; }
      else if (tier === 'quant') { state = (recon ? T.onbStateRecon + ' ' : '') + T.onbStateDoneQuant; use = T.onbUseQuant; }
      else if (tier === 'trend') { state = (grade === 'diagnostic_only' ? T.onbStateDiag : T.onbStateDoneTrend) + (recon ? ' ' + T.onbStateRecon : ''); use = T.onbUseTrend; }
      else { state = T.onbStateNotAssessed; use = T.onbUseNone; }
      return what + (zh ? '。' : '. ') + state + (zh ? '' : ' ') + use;
    }
    function artifactPlainSummary(g, T) {
      const st = String((g && g.status) || '');
      if (st === 'local_engineering_feasibility_accepted') return T.onbArtifactAccepted;
      if (st === 'acceptance_unverified') return T.onbArtifactUnverified;
      if (st === 'file_verification_failed' || st === 'failed' || st === 'invalid') return T.onbArtifactFailed;
      if (st === 'recorded_with_caveats') return T.onbArtifactCaveat;
      if (st === 'done' || st === 'validated') return T.onbArtifactDone;
      return T.onbArtifactGeneric;
    }
    function OnbGuide({ T, tab }) {
      const keys = { tasks: 'Tasks', archive: 'Archive', knowledge: 'Knowledge', maps: 'Maps', assets: 'Assets' };
      const k = keys[tab] || 'Tasks';
      const rows = [
        [T.onbQWhat, T['onb' + k + 'What']],
        [T.onbQNow, T['onb' + k + 'Now']],
        [T.onbQFirst, T['onb' + k + 'First']],
        [T.onbQDetail, T['onb' + k + 'Detail']],
      ];
      return h('details', { className: 'cfdwb-onb cfdwb-onb-compact', 'data-onb-guide': tab, 'data-help': 'about', 'aria-labelledby': 'cfdwb-onb-title-' + tab },
        h('summary', { className: 'cfdwb-onb-summary-bar' },
          h('span', { className: 'cfdwb-onb-badge' }, h(Icon, { name: 'info', size: 13 }), h('span', null, T.onbGuideTitle)),
          h('h2', { id: 'cfdwb-onb-title-' + tab, className: 'cfdwb-onb-title' }, T['onb' + k + 'Title']),
          h('span', { className: 'cfdwb-onb-sum-hint' }, T.onbCompactHint || T.onbGuideHint)),
        h('div', { className: 'cfdwb-onb-body' },
          h('div', { className: 'cfdwb-onb-rows' }, rows.map(([q, a], i) => h('div', { key: i, className: 'cfdwb-onb-row' },
            h('span', { className: 'cfdwb-onb-q' }, q), h('p', { className: 'cfdwb-onb-a' }, a)))),
          h('details', { className: 'cfdwb-onb-faq', 'data-onb-faq': 'page' },
            h('summary', null, T.onbFaqQ),
            h('div', { className: 'cfdwb-onb-faq-a' }, T['onb' + k + 'Faq']))));
    }

    function titleClean(v) {
      return String(v == null ? '' : v).replace(/\s+/g, ' ').trim().slice(0, 300);
    }
    function titleDedupe(v) {
      const s = titleClean(v);
      if (!s) return '';
      const parts = s.split(/\s*(?:·|—|\||\s-\s)\s*/).map(x => x.trim()).filter(Boolean);
      const out = [];
      parts.forEach(p => { if (!out.length || out[out.length - 1].toLowerCase() !== p.toLowerCase()) out.push(p); });
      return out.length ? out.join(' · ') : s;
    }
    function titleProblemFor(studyId, fallback) {
      const sid = titleClean(studyId).toLowerCase();
      const map = {
        'bull2013_bfs_2d': { zh: '二维后台阶分离流（Re=132,000）', en: '2D backward-facing step separation flow (Re=132,000)' },
        'rae2822_2d': { zh: 'RAE2822 二维跨音速翼型', en: 'RAE2822 2D transonic airfoil' },
        'naca0012_2d': { zh: 'NACA 0012 二维翼型 SST', en: 'NACA 0012 2D airfoil SST' },
        'starccm_sphere_3d': { zh: '三维球体外流', en: '3D sphere external flow' },
        'starccm_cylinder_3d': { zh: '三维圆柱外流', en: '3D cylinder external flow' },
      };
      if (map[sid]) return map[sid];
      if (sid.indexOf('cylinder2d_re100') === 0) return { zh: '二维圆柱绕流 Re=100', en: '2D cylinder flow Re=100' };
      const keys = Object.keys(map);
      for (let i = 0; i < keys.length; i++) { if (sid.indexOf(keys[i]) === 0) return map[keys[i]]; }
      const fb = titleDedupe(fallback);
      return { zh: fb, en: fb };
    }
    function titleIterText(job) {
      let n = toNum(job && job.iterations_completed);
      if (n == null) n = toNum(job && job.iterations_budget);
      if (n == null && job && job.progress) n = toNum(job.progress.target);
      return n != null && n > 0 ? String(Math.round(n)) + ' iter' : '';
    }
    function titleDetailFor(job) {
      const j = job || {};
      const sid = titleClean(j.study_id).toLowerCase();
      const title = titleClean(j.study_title);
      const caseLabel = titleClean(j.case_label);
      const caseId = titleClean(j.case_id);
      const name = titleClean(j.name);
      const hay = [title, caseLabel, caseId, name].join(' ').toLowerCase();
      const iter = titleIterText(j);
      if (sid.indexOf('bull2013_bfs_2d') === 0) {
        let run = '';
        const m = title.match(/\(([^()]+)\)\s*$/);
        if (m) run = titleClean(m[1]);
        if (!run) {
          [caseLabel, caseId].some(src => {
            const low = src.toLowerCase();
            if (low.indexOf('bull2013_bfs_2d_') === 0) {
              run = src.slice('bull2013_bfs_2d_'.length).replace(/_(?:kepsilon|k-epsilon|swf|komega|k-omega|sa)(?:_.*)?$/i, '').replace(/^_+|_+$/g, '');
              return !!run;
            }
            return false;
          });
        }
        let model = '';
        if (hay.indexOf('k-epsilon') >= 0 || hay.indexOf('kepsilon') >= 0 || hay.indexOf('k epsilon') >= 0) model = (hay.indexOf('swf') >= 0 || hay.indexOf('wall function') >= 0 || hay.indexOf('wall-function') >= 0) ? 'standard k-epsilon + SWF' : 'standard k-epsilon';
        else if (hay.indexOf('k-omega') >= 0 || hay.indexOf('komega') >= 0 || hay.indexOf('k omega') >= 0) model = hay.indexOf('sst') >= 0 ? 'SST k-omega' : 'k-omega';
        else if (/(?:^|[_\s-])sa(?:[_\s-]|$)/.test(hay)) model = 'SA';
        const parts = [run, model, iter].filter(Boolean);
        if (parts.length) return parts.join(' · ');
      }
      if (sid.indexOf('rae2822_2d') === 0) {
        const parts = [];
        let m = hay.match(/\bcase\s*([0-9]+)\b/); if (m) parts.push('Case ' + m[1]);
        m = hay.match(/\bm\s*=\s*([0-9.]+)/); if (m) parts.push('M=' + m[1]);
        m = hay.match(/(?:α|alpha)\s*=\s*([0-9.]+)\s*(?:°|deg)?/); if (m) parts.push('α=' + m[1] + '°');
        if (iter) parts.push(iter);
        if (parts.length) return parts.join(' · ');
      }
      if (sid.indexOf('naca0012_2d') === 0) {
        const parts = [];
        let m = hay.match(/(?:α|alpha)\s*=\s*([0-9.]+)\s*(?:°|deg)?/); if (m) parts.push('α=' + m[1] + '°');
        if (hay.indexOf('sst') >= 0) parts.push((hay.indexOf('k-ω') >= 0 || hay.indexOf('k-omega') >= 0 || hay.indexOf('komega') >= 0) ? 'SST k-ω' : 'SST');
        let run = '';
        [caseLabel, caseId].some(src => {
          const low = src.toLowerCase();
          if (low.indexOf('naca0012_2d_sst_') === 0) { run = src.slice('naca0012_2d_sst_'.length); return true; }
          return false;
        });
        if (run) parts.push(run);
        if (iter) parts.push(iter);
        if (parts.length) return parts.join(' · ');
      }
      if (sid.indexOf('cylinder2d_re100') === 0) {
        let run = '';
        [caseLabel, caseId].some(src => {
          const low = src.toLowerCase();
          if (low.indexOf('cylinder2d_re100_') === 0) { run = src.slice('cylinder2d_re100_'.length); return true; }
          return false;
        });
        const parts = [run, iter].filter(Boolean);
        if (parts.length) return parts.join(' · ');
      }
      if (sid.indexOf('starccm_sphere_3d') === 0 || sid.indexOf('starccm_cylinder_3d') === 0) {
        let run = caseLabel || caseId || name;
        if (run.toLowerCase() === sid || run.toLowerCase() === title.toLowerCase()) run = '';
        const parts = [run, iter].filter(Boolean);
        if (parts.length) return parts.join(' · ');
      }
      let run = '';
      [caseLabel, caseId, name].some(src => {
        if (src && src.toLowerCase() !== sid && src.toLowerCase() !== title.toLowerCase()) { run = src; return true; }
        return false;
      });
      const parts = [run, iter].filter(Boolean);
      return parts.join(' · ');
    }
    function jobTitleParts(job, T) {
      const j = job || {};
      const tp = j.title_parts && typeof j.title_parts === 'object' ? j.title_parts : null;
      if (tp && tp.problem && typeof tp.problem === 'object' && (tp.problem.zh || tp.problem.en)) {
        return { problem: { zh: titleClean(tp.problem.zh), en: titleClean(tp.problem.en) }, project: titleClean(tp.project), detail: titleClean(tp.detail) };
      }
      const studyId = titleClean(j.study_id || j.case_id || j.job_id);
      const fallback = titleClean(j.study_title || j.name || j.case_label || j.case_id || studyId);
      return { problem: titleProblemFor(studyId, fallback), project: studyId, detail: titleDetailFor(j) };
    }
    function jobDisplayTitle(job, T) {
      const parts = jobTitleParts(job, T);
      const zh = isZhDict(T);
      const first = titleClean(parts.problem ? (zh ? (parts.problem.zh || parts.problem.en) : (parts.problem.en || parts.problem.zh)) : '');
      const segs = [first, titleClean(parts.project), titleClean(parts.detail)].filter(Boolean);
      const out = [];
      segs.forEach(seg => { if (!out.some(x => x.toLowerCase() === seg.toLowerCase())) out.push(seg); });
      return out.join(' · ');
    }
    function jobVerdictText(job, T, meta, grade, recon) {
      const failed = job.status === 'failed';
      const err = job.error || {};
      if (failed) {
        let txt = errorSummary(job, T);
        if (jobFailureCleanup(job, err)) txt += (isZhDict(T) ? ' ' : ' ') + T.jobFailedCleanupVerdict;
        return txt;
      }
      if (grade === 'diagnostic_only' && job.status !== 'cancelled') return T.jobDiagVerdict;
      if (strictConvergedJob(job)) return T.jobStrictVerdict;
      if (recon && meta && meta.desc) return meta.desc;
      return (meta && meta.desc) || '';
    }
    function routeShort(T, job) { return job && job.route === 'A' ? T.jobRouteShortA : T.jobRouteShortB; }
    function iterText(T, cur, total) {
      const zh = isZhDict(T);
      const c = cur != null && cur !== '' ? cur : '—';
      const t = total != null && total !== '' ? ' / ' + total : '';
      return (zh ? '迭代 ' : 'Iterations ') + c + t;
    }
    function elapsedText(T, s) { return (isZhDict(T) ? '用时 ' : 'Elapsed ') + fmtDuration(s); }
    function residualSeriesPoints(residuals, key) {
      const samples = (residuals && residuals.samples && typeof residuals.samples === 'object') ? residuals.samples : {};
      const eq = Object.keys(samples).find(k => eqKeyFor(k) === key) || Object.keys(samples)[0];
      if (!eq) return [];
      return (Array.isArray(samples[eq]) ? samples[eq] : [])
        .filter(p => p && toNum(p.v) != null && Number(p.v) > 0)
        .map((p, idx) => ({ i: toNum(p.i) != null ? Number(p.i) : idx + 1, v: Number(p.v) }));
    }
    function metricSeriesInfo(job) {
      const m = (job && job.metrics) || {};
      const forces = m.forces || {}, moments = m.moments || {};
      let force = seriesFromSamples(forces.samples, 'force');
      if (!force.length && forces.available) { const v = vecX(forces.net != null ? forces.net : forces.latest); if (v != null) force = [{ i: null, v }]; }
      let moment = seriesFromSamples(moments.samples, 'moment');
      if (!moment.length && moments.available) { const v = vecX(moments.net != null ? moments.net : moments.latest); if (v != null) moment = [{ i: null, v }]; }
      let coef = seriesFromSamples(forces.samples, 'coef');
      if (!coef.length && forces.available) { const v = coefValue(forces); if (v != null) coef = [{ i: null, v }]; }
      const continuity = residualInfoFor(m.residuals || {}, 'continuity');
      return { force, moment, coef, continuity };
    }

    function fmtFocusNumber(v) {
      const n = toNum(v);
      if (n == null) return null;
      if (n === 0) return '0';
      const abs = Math.abs(n);
      if (abs >= 1e6 || abs < 1e-3) return n.toExponential(5).replace(/\.?0+e/, 'e');
      return String(Number(n.toPrecision(6)));
    }
    function focusMetricLabel(m, zh) {
      if (!m || typeof m !== 'object') return '';
      if (zh) return m.label_zh || m.label || m.id || '';
      return m.label_en || m.label || m.id || '';
    }
    function focusStageText(m, T) {
      const zh = isZhDict(T);
      if (m && typeof m === 'object') {
        const txt = zh ? (m.stage_label || m.stage_label_zh) : (m.stage_label_en || m.stage_label);
        if (txt) return String(txt);
      }
      return focusMissingText(m, T);
    }
    function focusMissingText(m, T) {
      const zh = isZhDict(T);
      const stage = m && typeof m === 'object' ? (zh ? (m.stage_label || m.stage_label_zh) : (m.stage_label_en || m.stage_label)) : '';
      if (stage) return String(stage);
      const reason = m && m.reason;
      if (reason === 'awaiting_final_result') return T.focusAwaitFinal || T.focusUnreported;
      if (reason === 'not_applicable') return T.focusNotApplicable || T.focusUnreported;
      return T.focusUnreported;
    }
    function focusAvailabilityText(m, T) {
      const zh = isZhDict(T);
      if (!m || typeof m !== 'object') return '';
      return String(zh ? (m.availability_zh || m.availability || '') : (m.availability_en || m.availability || ''));
    }
    function focusUnitText(m) {
      const raw = m && m.unit != null ? String(m.unit) : '';
      return (raw && raw !== '1' && raw !== '—' && raw !== '-') ? raw : '';
    }
    function FocusMetrics({ focus, T }) {
      if (!focus || !Array.isArray(focus.metrics) || !focus.metrics.length) return null;
      const zh = isZhDict(T);
      const configured = focus.configured === true;
      const title = configured ? T.focusTitleConfigured : T.focusTitleDefault;
      const note = focus.note ? String(focus.note) : '';
      const metrics = focus.metrics.filter(x => x && typeof x === 'object').slice(0, 4);
      if (!metrics.length) return null;
      return h('div', { className: 'cfdwb-focus-box', 'data-focus-configured': configured ? 'true' : 'false', 'data-focus-count': metrics.length, 'data-focus-source': focus.source || (configured ? 'job' : 'default'), 'data-help': 'focus' },
        h('div', { className: 'cfdwb-focus-head' },
          h('span', { className: 'cfdwb-focus-title' }, title),
          configured && note ? h('span', { className: 'cfdwb-focus-source' }, (T.focusNotePrefix || '') + note) : null,
          !configured ? h('span', { className: 'cfdwb-focus-source' }, T.focusDefaultNote + (note ? ' ' + (T.focusNotePrefix || '') + note : '')) : null),
        h('div', { className: 'cfdwb-focus-grid' },
          metrics.map((m, i) => {
            const id = String(m.id || ('metric_' + i));
            const n = m.available === false ? null : toNum(m.value);
            const unit = focusUnitText(m);
            const missingText = focusMissingText(m, T);
            return h('div', {
              key: id + '_' + i,
              className: 'cfdwb-focus-item cat-' + String(m.category || 'other') + (n == null ? ' is-missing' : ''),
              'data-metric-id': id,
              'data-source-stage': m.source_stage || 'none',
              'data-metric-state': n == null ? 'missing' : 'available',
              title: m.source_field ? ((zh ? '数据来源：' : 'Source: ') + String(m.source_field)) : undefined,
            },
              h('div', { className: 'cfdwb-focus-label' }, h('span', { className: 'cfdwb-focus-dot', 'aria-hidden': true }), focusMetricLabel(m, zh) || id),
              n == null
                ? h('div', { className: 'cfdwb-focus-value' }, missingText)
                : h('div', { className: 'cfdwb-focus-value' }, fmtFocusNumber(n), unit ? h('span', { className: 'cfdwb-focus-unit' }, ' ' + unit) : null),
              h('div', { className: 'cfdwb-focus-stage' }, n == null ? focusAvailabilityText(m, T) : focusStageText(m, T)));
          })));
    }
    function focusMetricMetaText(m, T) {
      const zh = isZhDict(T);
      const catRaw = String((m && m.category) || '').toLowerCase();
      const catMap = {
        force: T.focusCatForce || (zh ? '力' : 'Force'),
        moment: T.focusCatMoment || (zh ? '力矩' : 'Moment'),
        coefficient: T.focusCatCoefficient || (zh ? '系数' : 'Coefficient'),
        residual: T.focusCatResidual || (zh ? '残差' : 'Residual'),
      };
      const cat = catMap[catRaw] || '';
      const unitRaw = String((m && m.unit != null) ? m.unit : '').trim();
      const unit = (!unitRaw || unitRaw === '1' || unitRaw === '-') ? (T.focusUnitDimensionless || (zh ? '无量纲' : 'dimensionless')) : unitRaw;
      return [cat, unit].filter(Boolean).join(' · ');
    }
    function FocusConfirmPanel({ jobId, T, onClose, onConfirmed, panelId }) {
      const [loadState, setLoadState] = React.useState({ loading: true, error: '', metrics: [], max: 4 });
      const [selected, setSelected] = React.useState([]);
      const [note, setNote] = React.useState('');
      const [saving, setSaving] = React.useState(false);
      const [saveError, setSaveError] = React.useState('');
      const panelRef = React.useRef(null);
      React.useEffect(() => {
        let cancelled = false;
        setLoadState({ loading: true, error: '', metrics: [], max: 4 });
        getJson('/api/job_focus/options').then(data => {
          if (cancelled) return;
          if (!data || data.ok !== true || !Array.isArray(data.metrics)) {
            throw new Error((data && data.message) || T.focusOptionsError || T.error);
          }
          const maxRaw = toNum(data.max_metrics);
          const max = maxRaw != null ? Math.min(4, Math.max(1, Math.floor(maxRaw))) : 4;
          setLoadState({ loading: false, error: '', metrics: data.metrics, max });
        }).catch(e => {
          if (cancelled) return;
          setLoadState(prev => Object.assign({}, prev, { loading: false, error: (e && e.message) || T.focusOptionsError || T.error }));
        });
        return () => { cancelled = true; };
      }, [T]);
      React.useEffect(() => {
        try { if (panelRef.current && typeof panelRef.current.focus === 'function') panelRef.current.focus(); } catch (e) { /* focus best-effort */ }
      }, []);
      const max = loadState.max || 4;
      const toggle = (id, checked) => {
        setSaveError('');
        setSelected(prev => {
          if (checked) {
            if (prev.indexOf(id) >= 0 || prev.length >= max) return prev;
            return prev.concat([id]);
          }
          return prev.filter(x => x !== id);
        });
      };
      const submit = async () => {
        if (saving) return;
        if (!selected.length) { setSaveError(T.focusPickAtLeastOne || ''); return; }
        if (selected.length > max) { setSaveError(String(T.focusMaxHint || '').replace('{n}', String(max))); return; }
        setSaving(true); setSaveError('');
        try {
          const payload = { job_id: jobId, metrics: selected.slice() };
          const noteText = note.trim();
          if (noteText) payload.note = noteText;
          const data = await postJson('/api/job_focus', payload);
          if (!data || data.ok !== true) throw new Error((data && data.message) || T.focusSaveFailed || T.error);
          if (typeof onConfirmed === 'function') onConfirmed(data);
        } catch (e) {
          setSaveError(publicScrubText((e && e.message) ? e.message : (T.focusSaveFailed || T.error)));
        } finally {
          setSaving(false);
        }
      };
      const zh = isZhDict(T);
      const title = T.focusPanelTitle || T.focusChoose || '';
      return h('section', {
        className: 'cfdwb-focus-panel', id: panelId, ref: panelRef, tabIndex: -1,
        role: 'region', 'aria-labelledby': panelId + '-title',
        'data-focus-confirm': 'true', 'data-focus-job': jobId || '',
        onKeyDown: (e) => { if (e && e.key === 'Escape') { e.preventDefault(); if (typeof onClose === 'function') onClose(); } },
      },
        h('div', { className: 'cfdwb-focus-panel-head' },
          h('div', { style: { minWidth: 0 } },
            h('h4', { className: 'cfdwb-focus-panel-title', id: panelId + '-title' }, title),
            h('p', { className: 'cfdwb-focus-panel-desc' }, T.focusPanelDesc || '')),
          h('button', {
            type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small cfdwb-focus-panel-close',
            'aria-label': T.focusCancel || 'Cancel', onClick: onClose,
          }, T.focusCancel || 'Cancel')),
        loadState.loading
          ? h('div', { className: 'cfdwb-focus-panel-note', role: 'status', 'aria-live': 'polite' }, T.focusOptionsLoading || '')
          : (loadState.error
            ? h('div', { className: 'cfdwb-focus-panel-error', role: 'alert' }, T.focusOptionsError || T.error, ': ' + publicScrubText(loadState.error))
            : h(React.Fragment, null,
                h('div', { className: 'cfdwb-focus-options-hint' }, String(T.focusMaxHint || '').replace('{n}', String(max))),
                h('div', { className: 'cfdwb-focus-options', role: 'group', 'aria-label': T.focusOptionsLabel || title },
                  loadState.metrics.filter(m => m && typeof m === 'object' && typeof m.id === 'string').map(m => {
                    const id = m.id;
                    const checked = selected.indexOf(id) >= 0;
                    const disabled = !checked && selected.length >= max;
                    const label = zh ? (m.label_zh || m.label || id) : (m.label_en || m.label || id);
                    return h('label', {
                      key: id, className: 'cfdwb-focus-option' + (checked ? ' is-selected' : '') + (disabled ? ' is-disabled' : ''),
                      'data-metric-option': id,
                    },
                      h('input', {
                        type: 'checkbox', checked, disabled,
                        'data-metric-checkbox': id,
                        onChange: e => toggle(id, !!(e && e.target && e.target.checked)),
                      }),
                      h('span', { className: 'cfdwb-focus-option-text' },
                        h('strong', null, label),
                        h('span', { className: 'cfdwb-focus-option-meta' }, focusMetricMetaText(m, T))));
                  })),
                h('div', { className: 'cfdwb-focus-selected', role: 'status', 'aria-live': 'polite' },
                  String(T.focusSelected || '').replace('{n}', String(selected.length)).replace('{max}', String(max))),
                h('label', { className: 'cfdwb-focus-note-label', htmlFor: panelId + '-note' }, T.focusNoteLabel || ''),
                h('textarea', {
                  id: panelId + '-note', className: 'cfdwb-focus-note', rows: 2, maxLength: 500,
                  value: note, placeholder: T.focusNotePlaceholder || '',
                  onChange: e => setNote(e && e.target ? e.target.value : ''),
                }),
                saveError ? h('div', { className: 'cfdwb-focus-panel-error', role: 'alert', 'aria-live': 'assertive' }, saveError) : null,
                h('div', { className: 'cfdwb-focus-panel-note' }, T.focusPanelFoot || ''),
                h('div', { className: 'cfdwb-focus-panel-actions' },
                  h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', onClick: onClose, disabled: saving }, T.focusCancel || 'Cancel'),
                  h('button', {
                    type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary cfdwb-jobs-btn-small', 'data-focus-submit': 'true',
                    disabled: saving || !selected.length, onClick: submit,
                  }, saving ? (T.focusConfirmSaving || T.loading) : (T.focusConfirm || ''))))));
    }
    function FocusArea({ focus, jobId, T, onFocusChanged }) {
      const [open, setOpen] = React.useState(false);
      const [saved, setSaved] = React.useState('');
      if (!focus || !Array.isArray(focus.metrics) || !focus.metrics.length) return null;
      const configured = focus.configured === true;
      const canEdit = !configured && !!jobId;
      const panelId = 'cfdwb-focus-panel-' + String(jobId || 'job').replace(/[^A-Za-z0-9_-]/g, '_');
      const onConfirmed = (data) => {
        setOpen(false);
        setSaved(T.focusSaved || '');
        if (typeof onFocusChanged === 'function') onFocusChanged(jobId, data);
      };
      return h('div', { className: 'cfdwb-focus-area', 'data-focus-area': jobId || '', 'data-help': 'focus' },
        saved ? h('div', { className: 'cfdwb-focus-saved', role: 'status', 'aria-live': 'polite' }, saved) : null,
        h(FocusMetrics, { focus, T }),
        canEdit ? h('div', { className: 'cfdwb-focus-actions' },
          h('button', {
            type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small cfdwb-focus-open', 'data-focus-open': jobId || '',
            'aria-expanded': open ? 'true' : 'false', 'aria-controls': panelId,
            onClick: () => { setSaved(''); setOpen(v => !v); },
          }, T.focusChoose || ''),
          !open ? h('span', { className: 'cfdwb-focus-action-hint' }, T.focusChooseHint || '') : null) : null,
        canEdit && open ? h(FocusConfirmPanel, { jobId, T, panelId, onClose: () => setOpen(false), onConfirmed }) : null);
    }
    function focusSummaryJobs(jobs) {
      const list = Array.isArray(jobs) ? jobs.filter(j => j && typeof j === 'object') : [];
      const usable = j => !!(j.focus && Array.isArray(j.focus.metrics) && j.focus.metrics.length);
      const rank = j => (j.status === 'running' ? 0 : (isJobActive(j) ? 1 : 2));
      const configured = list.filter(j => usable(j) && j.focus.configured === true).sort((a, b) => rank(a) - rank(b));
      const activeDefault = list.filter(j => usable(j) && j.focus.configured !== true && isJobActive(j) && j.status !== 'pending_approval').sort((a, b) => rank(a) - rank(b));
      return configured.concat(activeDefault);
    }
    function FocusSummaryBar({ jobs, T }) {
      const all = focusSummaryJobs(jobs);
      const shown = all.slice(0, 6);
      const more = Math.max(0, all.length - shown.length);
      const hasDefault = shown.some(j => j && j.focus && j.focus.configured !== true);
      const zh = isZhDict(T);
      return h('section', { className: 'cfdwb-focus-summary', 'aria-label': T.focusSummaryTitle, 'data-focus-summary': 'true', 'data-help': 'focus' },
        h('div', { className: 'cfdwb-focus-summary-head' },
          h('h3', { className: 'cfdwb-focus-summary-title' }, T.focusSummaryTitle),
          h('span', { className: 'cfdwb-focus-summary-note' }, shown.length ? (hasDefault ? (T.focusSummaryDefaultNote || T.focusSummaryNote) : T.focusSummaryNote) : T.focusSummaryEmpty)),
        shown.length ? h('div', { className: 'cfdwb-focus-summary-list' },
          shown.map(j => {
            const f = j.focus || {};
            const meta = statusMeta(j, T);
            const title = publicScrubText(jobDisplayTitle(j, T));
            const metrics = (Array.isArray(f.metrics) ? f.metrics : []).filter(x => x && typeof x === 'object').slice(0, 4);
            return h('div', {
              key: j.job_id || title, className: 'cfdwb-focus-sum-item',
              'data-job-id': j.job_id || '', 'data-focus-configured': f.configured === true ? 'true' : 'false',
              'data-tone': meta.tone || 'neutral',
            },
              h('span', { className: 'cfdwb-focus-sum-name' },
                h('span', { className: 'cfdwb-focus-sum-dot tone-' + (meta.tone || 'neutral'), 'aria-hidden': true, title: meta.label }),
                title),
              h('div', { className: 'cfdwb-focus-sum-metrics' },
                metrics.map((m, i) => {
                  const label = focusMetricLabel(m, zh) || String(m.id || '');
                  const n = m.available === false ? null : toNum(m.value);
                  const unit = focusUnitText(m);
                  const stage = n == null ? focusMissingText(m, T) : focusStageText(m, T);
                  return h('span', {
                    key: String(m.id || i) + '_' + i,
                    className: 'cfdwb-focus-sum-metric' + (n == null ? ' is-missing' : ''),
                    'data-metric-id': m.id || '',
                  },
                    label + ' ',
                    n == null ? h('b', null, stage) : h('b', null, fmtFocusNumber(n) + (unit ? ' ' + unit : '')),
                    n == null || !stage ? null : h('span', { className: 'cfdwb-focus-sum-stage' }, ' · ' + stage));
                })));
          })) : null,
        more ? h('div', { className: 'cfdwb-focus-summary-note' }, String(T.focusSummaryMore || '').replace('{n}', String(more))) : null,
        h('div', { className: 'cfdwb-focus-summary-note' }, T.focusReadOnlyHint || ''));
    }

    function RunCard({ job, live, T, onOpen, index, onFocusChanged }) {
      const liveJob = live && live.job ? live.job : null;
      const d = liveJob ? Object.assign({}, job, liveJob) : job;
      const meta = statusMeta(d, T);
      const recon = isReconstructedJob(d);
      const prog = d.progress || {};
      const stage = d.stage || {};
      const hb = d.heartbeat || {};
      const targetRaw = toNum(prog.target) != null ? toNum(prog.target) : toNum(d.iterations_budget);
      const cur = toNum(prog.current) != null ? toNum(prog.current) : toNum(d.iterations_completed);
      const hasPct = prog.kind === 'determinate' && targetRaw > 0 && cur != null;
      const pct = hasPct ? Math.max(0, Math.min(100, (cur / targetRaw) * 100)) : 0;
      const idClass = 'run-' + ['a', 'b', 'c'][index % 3];
      const idLetter = ['A', 'B', 'C'][index % 3];
      const zh = isZhDict(T);
      const idLabel = (zh ? '任务 ' : 'Task ') + idLetter;
      let stageText = stage && stage.id ? jobStageLabel(T, stage) : T.jobProgressUnreported;
      if (stage && stage.id && stage.status) stageText += ' · ' + jobStageStatus(T, stage.status);
      let hbClass = 'missing', hbText = T.jobHeartbeatMissing;
      if (d.status === 'running') {
        if (hb.state === 'fresh') { hbClass = 'fresh'; hbText = T.jobHeartbeatFresh + ' · ' + fmtAge(hb.age_s, T); }
        else if (hb.state === 'stale') { hbClass = 'stale'; hbText = T.stUnknown + ' · ' + fmtAge(hb.age_s, T); }
      } else if (d.status === 'pending_approval') { hbText = T.stPendingApproval; }
      else if (d.status === 'queued') { hbText = T.stQueued; }
      const hasMetrics = !!(d.metrics && typeof d.metrics === 'object');
      const info = hasMetrics ? metricSeriesInfo(d) : { force: [], moment: [], coef: [], continuity: { value: null, eq: '' } };
      const residualKeys = hasMetrics ? residualKeysOf(d.metrics.residuals) : [];
      const sparkKey = residualKeys.indexOf('continuity') >= 0 ? 'continuity' : (residualKeys[0] || null);
      const sparkPts = sparkKey ? residualSeriesPoints(d.metrics.residuals, sparkKey) : [];
      const sparkLabel = sparkKey ? eqLabel(T, sparkKey) : '';
      const updateText = d.finished_at ? T.jobFinished + ' ' + fmtClock(d.finished_at) : (d.updated_at ? T.jobUpdated + ' ' + fmtClock(d.updated_at) : '');
      const miniRow = (label, dotColor, series, singleVal) => {
        const pts = Array.isArray(series) ? series : [];
        const hasVal = pts.length > 0 && pts[pts.length - 1].v != null;
        const val = hasVal ? pts[pts.length - 1].v : singleVal;
        const chg = pts.length >= 2 ? seriesChange(pts) : null;
        return h('div', { className: 'cfdwb-mini-metric', key: label },
          h('span', { className: 'mm-name' }, h('span', { className: 'mm-dot', 'aria-hidden': true, style: { background: dotColor } }), label),
          h('span', { className: 'mm-val' }, val != null && isFinite(Number(val)) ? fmtSci(val, 3) : T.liveUnreported),
          chg ? h('span', { className: 'mm-chg' }, T.liveVsPrev + ' ' + chg.arrow + ' ' + chg.pct) : null);
      };
      const metricsBlock = !hasMetrics
        ? h('div', { className: 'cfdwb-run-metrics' }, h('div', { className: 'cfdwb-run-sparkbox' }, h('div', { className: 'spark-empty' }, T.jobProgressUnreported)))
        : h('div', { className: 'cfdwb-run-metrics' },
            miniRow(T.resContinuity, 'var(--cfd-c-continuity)', [], info.continuity ? info.continuity.value : null),
            miniRow(T.trendForce, 'var(--cfd-c-force)', info.force, null),
            miniRow(T.trendMoment, 'var(--cfd-c-moment)', info.moment, null));
      const sparkBlock = !hasMetrics
        ? null
        : (sparkPts.length >= 2
            ? h('div', { className: 'cfdwb-run-sparkbox' },
                h(Sparkline, { points: sparkPts, kind: 'residual', T, label: sparkLabel }),
                h('div', { className: 'spark-cap' }, sparkLabel + ' · ' + T.liveBadgeLive))
            : h('div', { className: 'cfdwb-run-sparkbox' }, h('div', { className: 'spark-cap' }, T.liveResidualTitle), h('div', { className: 'spark-empty' }, T.liveNoStepData)));
      const focusNode = d.focus && Array.isArray(d.focus.metrics) && d.focus.metrics.length
        ? h(FocusArea, { focus: d.focus, jobId: d.job_id || job.job_id || '', T, onFocusChanged }) : null;
      return h('article', { className: 'cfdwb-run-card ' + idClass + (isJobActive(d) ? '' : ' tone-neutral'), 'data-tone': meta.tone, 'data-help': 'jobCard' },
        h('div', { className: 'cfdwb-run-top' },
          h('div', { className: 'cfdwb-jobs-row' },
            h(StatusPill, { job: d, T }),
            recon ? h('span', { className: 'cfdwb-jobs-badge final' }, T.jobFinalOnlyShort) : null,
            h(SolverBadge, { job: d, T })),
          h('span', { className: 'cfdwb-run-ident' }, h('span', { className: 'ident-dot', 'aria-hidden': true }), idLabel + (job.case_label ? ' · ' + publicScrubText(job.case_label) : ''))),
        h('h3', { className: 'cfdwb-run-title' }, publicText(jobDisplayTitle(d, T))),
        h('p', { className: 'cfdwb-onb-plain', 'data-onb-plain': 'run' }, jobPlainSummary(d, T)),
        h('div', { className: 'cfdwb-run-sub' },
          h('span', null, routeShort(T, d)),
          d.mesh && d.mesh.label ? h('span', null, publicScrubText(d.mesh.label)) : null,
          h('span', { className: 'mono' }, d.job_id || '')),
        h('div', { className: 'cfdwb-run-progrow' },
          h('div', { className: 'cfdwb-run-prog' },
            h('span', { className: 'cfdwb-run-kick' }, zh ? '已完成迭代' : 'Completed iterations'),
            h('span', { className: 'cfdwb-run-big' }, h('span', { className: 'cfdwb-run-num' }, cur != null ? String(cur) : '—'), targetRaw != null ? h('span', { className: 'cfdwb-run-target' }, '/ ' + targetRaw + (zh ? ' 步' : '')) : null)),
          h('div', { className: 'cfdwb-run-meta' },
            h('span', { className: 'meta-line' }, T.detailKpiStage + ' · ', h('strong', null, stageText)),
            h('span', { className: 'cfdwb-run-hb ' + hbClass }, h('span', { className: 'hb-dot', 'aria-hidden': true }), hbText))),
        hasPct
          ? h('div', { className: 'cfdwb-jobs-progressline', role: 'progressbar', 'aria-label': zh ? '已完成迭代比例' : 'Completed iteration fraction', 'aria-valuemin': 0, 'aria-valuemax': targetRaw, 'aria-valuenow': cur, 'aria-valuetext': cur + ' / ' + targetRaw }, h('span', { style: { width: pct.toFixed(1) + '%' } }))
          : h('div', { className: 'cfdwb-jobs-progressline is-indeterminate', role: 'progressbar', 'aria-label': zh ? '迭代进度未上报' : 'Iteration progress not reported', 'aria-valuetext': T.jobProgressUnreported }),
        sparkBlock || metricsBlock || focusNode ? h('div', { className: 'cfdwb-run-panel' + (!sparkBlock && focusNode ? ' is-single' : '') }, sparkBlock || (focusNode ? null : h('div', null)), focusNode || metricsBlock) : null,
        h('div', { className: 'cfdwb-run-foot' },
          h('span', { className: 'run-time' }, updateText || T.detailRemainingUnknown),
          h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-link', onClick: () => onOpen(job.job_id) }, T.jobViewProgress)));
    }

    function JobCardV2({ job, T, onOpen, onFocusChanged }) {
      const meta = statusMeta(job, T);
      const recon = isReconstructedJob(job);
      const grade = effectiveOutcomeGrade(job);
      const err = job.error || {};
      const cleanup = job.cleanup || {};
      const cp = (job.progress && job.progress.case_progress) || job.study_progress || {};
      const zh = isZhDict(T);
      const failed = job.status === 'failed';
      const cancelled = job.status === 'cancelled';
      const diag = grade === 'diagnostic_only' && !failed && !cancelled;
      const strict = strictConvergedJob(job);
      const failedCleanup = failed && jobFailureCleanup(job, err);
      const artifactsReady = !!(job.artifacts_summary && Number(job.artifacts_summary.ready) > 0);
      const iter = job.iterations_completed;
      const produced = !!(artifactsReady || (iter != null && Number(iter) > 0));
      const verdict = jobVerdictText(job, T, meta, grade, recon);
      const updateText = job.finished_at ? T.jobFinished + ' ' + fmtClock(job.finished_at) : (job.updated_at ? T.jobUpdated + ' ' + fmtClock(job.updated_at) : '');
      const seeLabel = failed || cancelled ? T.jobViewFailure : (['completed', 'completed_with_warnings'].includes(job.status) ? T.jobViewResults : T.jobViewProgress);
      const focusNode = job.focus && Array.isArray(job.focus.metrics) && job.focus.metrics.length
        ? h(FocusArea, { focus: job.focus, jobId: job.job_id || '', T, onFocusChanged }) : null;
      const facts = [];
      facts.push(routeShort(T, job));
      if (job.case_label) facts.push(T.jobCase + ': ' + publicScrubText(job.case_label));
      facts.push(iterText(T, job.iterations_completed, job.iterations_budget));
      if (job.elapsed_s != null) facts.push(elapsedText(T, job.elapsed_s));
      if (failedCleanup || cleanup.cleanup_ok === false) facts.push(T.jobCleanupNeedConfirm);
      return h('article', { className: 'cfdwb-jobs-jobcard tone-' + (meta.tone || 'neutral'), 'data-tone': meta.tone, 'data-help': 'jobCard' },
        h('div', { className: 'cfdwb-job-top' },
          h('div', { className: 'cfdwb-jobs-row' },
            h(StatusPill, { job, T }),
            diag ? h('span', { className: 'cfdwb-badge-solid diag' }, T.jobNotConverged) : null,
            diag ? h('span', { className: 'cfdwb-badge-solid diag' }, T.jobDiagOnly) : null,
            failed ? h('span', { className: 'cfdwb-badge-solid fail' }, failedCleanup ? T.jobNotPassedCleanup : T.jobNotPassedInterrupted) : null,
            failed ? h('span', { className: 'cfdwb-badge-solid neutral' }, produced ? T.jobResultUnavailable : T.jobNoResult) : null,
            recon ? h('span', { className: 'cfdwb-jobs-badge final' }, T.jobFinalOnlyShort) : null,
            h(SolverBadge, { job, T })),
          updateText ? h('span', { className: 'cfdwb-job-time' }, updateText) : null),
        h('h3', { className: 'cfdwb-job-title' }, publicText(jobDisplayTitle(job, T))),
        h('p', { className: 'cfdwb-onb-plain', 'data-onb-plain': 'job' }, jobPlainSummary(job, T)),
        h('p', { className: 'cfdwb-job-verdict' }, verdict),
        focusNode,
        h('div', { className: 'cfdwb-job-bottom' },
          h('div', { className: 'cfdwb-job-facts' }, facts.map((f, i) => h('span', { key: i, className: 'cfdwb-job-fact' }, f))),
          h('div', { className: 'cfdwb-job-side' },
            h('span', { className: 'cfdwb-job-id' }, job.job_id || ''),
            h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-link', onClick: () => onOpen(job.job_id) }, seeLabel))));
    }

    function readHashState() {
      try {
        const raw = String((typeof window !== 'undefined' && window.location && window.location.hash) || '').replace(/^#/, '');
        if (!raw) return {};
        const out = {};
        raw.split('&').forEach(pair => {
          const i = pair.indexOf('=');
          if (i > 0) {
            try { out[decodeURIComponent(pair.slice(0, i))] = decodeURIComponent(pair.slice(i + 1)); } catch (e) { /* ignore */ }
          }
        });
        return out;
      } catch (e) { return {}; }
    }
    function writeHashState(patch) {
      try {
        if (typeof window === 'undefined' || !window.history) return;
        const cur = readHashState();
        const next = Object.assign({}, cur, patch || {});
        const parts = [];
        Object.keys(next).forEach(k => {
          if (next[k] !== undefined && next[k] !== null && next[k] !== '') parts.push(encodeURIComponent(k) + '=' + encodeURIComponent(String(next[k])));
        });
        const url = window.location.pathname + window.location.search + (parts.length ? '#' + parts.join('&') : '');
        window.history.replaceState(null, '', url);
      } catch (e) { /* optional deep-link persistence */ }
    }
    function storageGet(key) {
      try { return typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(key) : null; } catch (e) { return null; }
    }
    function storageSet(key, val) {
      try { if (typeof sessionStorage !== 'undefined') sessionStorage.setItem(key, val == null ? '' : String(val)); } catch (e) { /* ignore */ }
    }
    function copyTextAsync(text) {
      const s = String(text == null ? '' : text);
      const fallback = () => {
        try {
          const ta = document.createElement('textarea');
          ta.value = s; ta.setAttribute('readonly', 'readonly');
          ta.style.position = 'fixed'; ta.style.left = '-9999px'; ta.style.top = '0';
          document.body.appendChild(ta); ta.select();
          const ok = document.execCommand('copy');
          document.body.removeChild(ta);
          return Promise.resolve(ok);
        } catch (e) { return Promise.resolve(false); }
      };
      try {
        if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
          return navigator.clipboard.writeText(s).then(() => true).catch(() => fallback());
        }
      } catch (e) { /* fallback */ }
      return fallback();
    }
    function friendlyReasonText(raw, T) {
      const s = String(raw == null ? '' : raw).trim();
      if (!s) return '';
      const zh = isZhDict(T);
      const k = s.toLowerCase();
      if (k === 'not_yet_extracted' || k === 'not_extracted' || k === 'extraction_pending') return T.reasonNotExtracted || (zh ? '尚未提取到这一步' : 'Not extracted yet at this stage');
      if (k === 'no_field_slices_event' || k === 'no_field_slices' || k === 'not_sampled') return T.reasonNoSlice || (zh ? '尚未收到场切片记录' : 'No field-slice record received yet');
      if (k.indexOf('starccm') >= 0 && k.indexOf('field') >= 0) return zh ? '该 STAR-CCM+ 运行没有可用的终态场切片' : 'No usable final-export field slices for this STAR-CCM+ run';
      if (k === 'disabled') return zh ? '切片采样已关闭' : 'Field-slice sampling is off';
      if (/^[A-Z][A-Z0-9_]*$/.test(s) || /^[a-z0-9]+(_[a-z0-9]+)+$/.test(s)) return T.reasonUnknown || (zh ? '尚未提供更多说明' : 'No further detail provided yet');
      return publicScrubText(s.length > 160 ? s.slice(0, 159) + '…' : s);
    }
    function verificationLevelLabel(raw, T) {
      const s = String(raw == null ? '' : raw).trim();
      if (!s) return '—';
      const zh = isZhDict(T);
      const k = s.toLowerCase();
      if (k === 'custom_run_lifecycle') return T.verificationCustomLifecycle || (zh ? '自定义运行流程（非标准验证级别）' : 'Custom run lifecycle (not a validation level)');
      if (/^[A-Z][A-Z0-9_]*$/.test(s) || /^[a-z0-9]+(_[a-z0-9]+)+$/.test(s)) return T.verificationInternal || (zh ? '内部记录级别（非标准验证级别）' : 'Internal record level (not a validation level)');
      return publicScrubText(s.length > 120 ? s.slice(0, 119) + '…' : s);
    }
    function goalPlainForDisplay(job, T) {
      const raw = String((job && (job.goal_summary || (job.plan && job.plan.goal))) || '').trim();
      if (!raw) return { plain: '—', original: '', changed: false };
      const zh = isZhDict(T);
      if (!zh) {
        const plainEn = scrubGoalTestTerms(raw, false);
        if (plainEn === raw) return { plain: publicScrubText(raw), original: publicScrubText(raw), changed: false };
        return { plain: publicScrubText(plainEn), original: publicScrubText(raw), changed: true };
      }
      const low = raw.toLowerCase();
      const cjk = /[\u4e00-\u9fff]/.test(raw);
      const ascii = (raw.match(/[A-Za-z]/g) || []).length;
      let plain = '';
      if (low.indexOf('bull 2013') >= 0 || low.indexOf('backward-facing step') >= 0) {
        plain = '用 Fluent 二维稳态标准 k-ε 与标准壁面函数、自建结构化四边形网格，复核 Bull 2013 第4章的后台阶分离流与再附着长度。';
      } else if (low.indexOf('rae2822') >= 0) {
        plain = '从已保存的 1500 步 RAE2822 SA 算例继续求解，最多再迭代 1200 步，做有界原型验证。';
      } else if (!cjk || ascii > raw.length * 0.6) {
        const clipped = raw.length > 108 ? raw.slice(0, 107).trim() + '…' : raw;
        plain = scrubGoalTestTerms(clipped, true);
      } else {
        plain = scrubGoalTestTerms(raw, true);
      }
      if (!plain || plain === raw) return { plain: publicScrubText(raw), original: publicScrubText(raw), changed: false };
      return { plain: publicScrubText(plain), original: publicScrubText(raw), changed: true };
    }
    function friendlyErr(e, T) {
      const raw = e && e.message ? String(e.message) : String(e || '');
      if (/Failed to fetch|NetworkError|Load failed|fetch failed|TypeError/i.test(raw)) return T.tasksLoadErrorDesc;
      if (!raw) return T.error;
      return raw.length > 240 ? raw.slice(0, 239) + '…' : raw;
    }
    function isJobActive(job) {
      return !!job && (['pending_approval', 'queued', 'running'].includes(job.status) || job.display_state === 'unknown');
    }
    function isReconstructedJob(job) {
      return !!job && (job.reconstructed === true || job.timeline_confidence === 'reconstructed_final_only');
    }
    function isZhDict(T) { return /[\u4e00-\u9fff]/.test(String(T.tabTasks || '')); }
    function fmtClock(iso) {
      if (!iso) return '—';
      const d = new Date(String(iso));
      if (isNaN(d.getTime())) return String(iso);
      try { return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }); } catch (e) { return String(iso); }
    }
    function fmtDateTime(iso) {
      if (!iso) return '—';
      const d = new Date(String(iso));
      if (isNaN(d.getTime())) return String(iso);
      try { return d.toLocaleString([], { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }); } catch (e) { return String(iso); }
    }
    function fmtAge(sec, T) {
      if (sec == null || !isFinite(Number(sec))) return '—';
      const n = Math.max(0, Math.round(Number(sec)));
      const zh = isZhDict(T);
      if (n < 60) return zh ? n + ' 秒' : n + 's';
      const m = Math.floor(n / 60), s = n % 60;
      if (m < 60) return zh ? (m + ' 分 ' + s + ' 秒') : (m + 'm ' + s + 's');
      return zh ? (Math.floor(m / 60) + ' 小时 ' + (m % 60) + ' 分') : (Math.floor(m / 60) + 'h ' + (m % 60) + 'm');
    }
    function fmtDuration(sec) {
      if (sec == null || !isFinite(Number(sec))) return '—';
      const n = Math.max(0, Number(sec));
      if (n < 60) return n.toFixed(n >= 10 ? 1 : 2) + ' s';
      const m = Math.floor(n / 60), s = n - m * 60;
      if (m < 60) return m + 'm ' + s.toFixed(0) + 's';
      return Math.floor(m / 60) + 'h ' + (m % 60) + 'm';
    }
    function fmtBytes(n) {
      if (n == null || !isFinite(Number(n))) return '—';
      const x = Number(n);
      if (x < 1024) return x + ' B';
      if (x < 1024 * 1024) return (x / 1024).toFixed(1) + ' KiB';
      return (x / (1024 * 1024)).toFixed(1) + ' MiB';
    }
    function shortHash(s, n) {
      if (!s) return '—';
      const str = String(s);
      return str.length > (n || 16) ? str.slice(0, n || 16) + '…' : str;
    }
    function safePathText(v) {
      const s = String(v == null ? '' : v);
      if (!s) return '—';
      if (!/^[A-Za-z]:[\\/]/.test(s) && s.charAt(0) !== '/') return s.replace(/\\/g, '/');
      const norm = s.replace(/\\/g, '/');
      const m = norm.match(/(?:^|\/)((?:data|runs|output|projects|examples|knowledge)\/.*)$/i);
      if (m) return m[1];
      const parts = norm.split('/').filter(Boolean);
      return parts.length > 2 ? '…/' + parts.slice(-2).join('/') : norm;
    }
    function jobHasWarningEvidence(job) {
      if (!job || typeof job !== 'object') return false;
      const wc = job.warnings_count;
      const wcPositive = wc !== undefined && wc !== null && wc !== '' && Number.isFinite(Number(wc)) && Number(wc) > 0;
      const warnArr = Array.isArray(job.warnings) ? job.warnings : [];
      return wcPositive || warnArr.length > 0;
    }
    function strictConvergedJob(job) {
      if (!job || typeof job !== 'object') return false;
      const hasEvidence = v => Array.isArray(v) ? v.length > 0 : (v && typeof v === 'object' ? Object.keys(v).length > 0 : Boolean(v));
      const st = job.status;
      const outcome = (job && job.outcome) || {};
      const grade = outcome.grade || 'not_assessed';
      const vlevel = String(outcome.verification_level || '').toUpperCase();
      const diagLevel = vlevel.indexOf('DIAGNOSTIC') >= 0 || vlevel.indexOf('SMOKE') >= 0;
      const wc = job.warnings_count;
      const warningsZero = wc !== undefined && wc !== null && wc !== '' && Number.isFinite(Number(wc)) && Number(wc) === 0;
      const warnArr = Array.isArray(job.warnings) ? job.warnings : [];
      const dsOk = job.display_state === undefined || job.display_state === 'completed';
      return st === 'completed' && grade === 'converged_unvalidated'
        && outcome.convergence_claimed === true && warningsZero && warnArr.length === 0
        && !diagLevel && dsOk && !hasEvidence(outcome.warnings_count) && !hasEvidence(outcome.caveats)
        && !hasEvidence(outcome.blocking_caveats) && !hasEvidence(outcome.error);
    }
    function effectiveOutcomeGrade(job) {
      const outcome = (job && job.outcome) || {};
      const grade = outcome.grade || 'not_assessed';
      if (grade === 'diagnostic_only') return grade;
      if (grade === 'converged_unvalidated' && !strictConvergedJob(job)) {
        return jobHasWarningEvidence(job) ? 'warning' : 'unconverged';
      }
      return grade;
    }
    function statusMeta(job, T) {
      const st = job && job.status;
      const ds = job && job.display_state;
      const outcome = (job && job.outcome) || {};
      const grade = effectiveOutcomeGrade(job);
      const replayDiag = grade === 'diagnostic_only' && st !== 'failed' && st !== 'cancelled';
      if (st === 'failed') return { label: T.stFailed, desc: T.stFailedDesc, tone: 'danger', icon: '×', cls: 'danger' };
      if (st === 'cancelled') return { label: T.stCancelled, desc: T.stCancelledDesc, tone: 'neutral', icon: '⊘', cls: 'neutral' };
      if (ds === 'unknown') return { label: T.stUnknown, desc: T.stUnknownDesc, tone: 'warn', icon: '?', cls: 'warn stale' };
      if (st === 'pending_approval') return { label: T.stPendingApproval, desc: T.stPendingDesc, tone: 'neutral', icon: '◷', cls: 'neutral' };
      if (st === 'queued') return { label: T.stQueued, desc: T.stQueuedDesc, tone: 'neutral', icon: '◷', cls: 'neutral' };
      if (st === 'running') return { label: T.stRunning, desc: T.stRunningDesc, tone: 'run', icon: '●', cls: 'run' };
      if (replayDiag) return { label: T.stDiagnostic, desc: T.stDiagnosticDesc, tone: 'diag', icon: '◉', cls: 'diag' };
      if (strictConvergedJob(job)) {
        return { label: T.stConverged, desc: T.stCompletedDesc, tone: 'ok', icon: '✓', cls: 'ok' };
      }
      if (st === 'completed_with_warnings' || st === 'completed') {
        if (grade === 'unconverged') return { label: T.stUnconverged, desc: T.stCompletedWithWarningsDesc, tone: 'warn', icon: '▲', cls: 'warn' };
        if (grade === 'warning') return { label: T.stWarningOutcome, desc: T.stCompletedWithWarningsDesc, tone: 'warn', icon: '▲', cls: 'warn' };
        if (grade === 'converged_unvalidated') return { label: T.stWarningOutcome, desc: T.stCompletedWithWarningsDesc, tone: 'warn', icon: '▲', cls: 'warn' };
        return { label: T.stWarningOutcome, desc: T.stCompletedWithWarningsDesc, tone: 'warn', icon: '▲', cls: 'warn' };
      }
      if (st === 'completed' && grade === 'diagnostic_only') return { label: T.stDiagnostic, desc: T.stDiagnosticDesc, tone: 'diag', icon: '◉', cls: 'diag' };
      return { label: T.stUnknown, desc: T.stUnknownDesc, tone: 'warn', icon: '?', cls: 'warn' };
    }
    function gradeLabel(grade, T) {
      const map = {
        not_assessed: T.stNotAssessed, converged_unvalidated: T.stConverged,
        diagnostic_only: T.stDiagnostic, unconverged: T.stUnconverged,
        warning: T.stWarningOutcome, none: T.stNoOutcome,
      };
      return map[grade] || T.stNotAssessed;
    }
    function StatusPill({ job, T, className }) {
      const m = statusMeta(job, T);
      return h('span', { className: 'cfdwb-jobs-pill ' + m.tone + (className ? ' ' + className : ''), 'data-help': 'status' },
        h('span', { className: 'ico' + (m.tone === 'run' ? ' cfdwb-jobs-pulse' : ''), 'aria-hidden': true }, m.icon),
        h('span', null, m.label));
    }
    function SegmentBar({ cp, T }) {
      if (!cp || !cp.total) return null;
      const total = Number(cp.total) || 0;
      if (total <= 0) return null;
      const keys = ['completed', 'running', 'pending', 'failed', 'cancelled'];
      const pct = k => Math.max(0, (Number(cp[k] || 0) / total) * 100);
      const label = T.detailCasesDone + ' ' + (cp.completed || 0) + ' · ' + T.detailCasesRunning + ' ' + (cp.running || 0) + ' · ' + T.detailCasesPending + ' ' + (cp.pending || 0) + ' · ' + T.detailCasesFailed + ' ' + (cp.failed || 0) + (cp.cancelled ? ' · ' + T.detailCasesCancelled + ' ' + cp.cancelled : '') + ' / ' + total;
      return h('div', null,
        h('div', { className: 'cfdwb-jobs-segbar', role: 'img', 'aria-label': label },
          keys.map(k => cp[k] ? h('span', { key: k, className: 'seg-' + k, style: { width: pct(k) + '%' } }) : null)),
        h('div', { className: 'cfdwb-jobs-legend', style: { marginTop: '6px' } },
          h('span', null, h('span', { className: 'dot', style: { background: 'var(--dsw-alias-state-success-primary)' } }), T.detailCasesDone + ' ' + (cp.completed || 0)),
          h('span', null, h('span', { className: 'dot', style: { background: 'var(--dsw-alias-brand-primary)' } }), T.detailCasesRunning + ' ' + (cp.running || 0)),
          h('span', null, h('span', { className: 'dot', style: { background: 'var(--dsw-alias-state-idle-primary)' } }), T.detailCasesPending + ' ' + (cp.pending || 0)),
          h('span', null, h('span', { className: 'dot', style: { background: 'var(--dsw-alias-state-error-primary)' } }), T.detailCasesFailed + ' ' + (cp.failed || 0)),
          cp.cancelled ? h('span', null, h('span', { className: 'dot', style: { background: 'var(--dsw-alias-label-secondary)' } }), T.detailCasesCancelled + ' ' + cp.cancelled) : null));
    }
    function Banner({ tone, icon, title, children, role }) {
      return h('div', { className: 'cfdwb-jobs-banner ' + (tone || 'neutral'), role: role || undefined, 'aria-live': role === 'alert' ? 'assertive' : undefined },
        h('span', { className: 'bar-icon', 'aria-hidden': true }, icon || 'i'),
        h('div', { className: 'bar-body' }, title ? h('div', { className: 'bar-title' }, title) : null, children ? h('div', { className: 'bar-desc' }, children) : null));
    }
    function jobStageLabel(T, stage) {
      if (!stage) return T.detailUnknownValue;
      const k = 'stage_' + (stage.id || '');
      return T[k] || stage.label_key || stage.id || T.detailUnknownValue;
    }
    function jobStageStatus(T, st) {
      const map = { done: T.detailStageDone, failed: T.detailStageFailed, warning: T.detailStageWarning, running: T.detailStageRunning, pending: T.detailStagePending, skipped: T.detailStageSkipped, unknown: T.detailStageUnknown, not_run: T.detailNotRunStage };
      return map[st] || st || T.detailStageUnknown;
    }
    function stageIcon(st) {
      const map = { done: '✓', failed: '×', warning: '!', running: '●', pending: '◷', skipped: '—', unknown: '?', not_run: '○' };
      return map[st] || '○';
    }
    function errorSummary(job, T) {
      const e = (job && job.error) || {};
      const key = 'errSummary_' + String(e.summary_key || '').replace(/^error\./, '').replace(/[^A-Za-z0-9_]/g, '_');
      return T[key] || T.errSummary_generic;
    }

    function CopyButton({ text, label, T, small, className }) {
      const [state, setState] = React.useState('');
      const onClick = () => {
        copyTextAsync(text).then(ok => {
          setState(ok ? 'ok' : 'fail');
          setTimeout(() => setState(''), 1800);
        });
      };
      return h('span', { style: { display: 'inline-flex', alignItems: 'center', gap: '5px', flexWrap: 'wrap' } },
        h('button', { type: 'button', className: 'cfdwb-jobs-btn' + (small ? ' cfdwb-jobs-btn-small' : '') + (className ? ' ' + className : ''), 'data-help': 'copyAction', onClick },
          state === 'ok' ? T.detailCopied : (state === 'fail' ? T.copyFailed : label)),
        state === 'ok' ? h('span', { className: 'cfdwb-jobs-copied', role: 'status', 'aria-live': 'polite' }, T.detailCopied) : null);
    }

    function NextStepCard({ T }) {
      return h('section', { className: 'cfdwb-guide-card' },
        h('h3', { className: 'cfdwb-jobs-h3' }, T.tasksNextTitle),
        h('div', { className: 'cfdwb-jobs-muted', style: { marginBottom: '8px' } }, T.tasksNextIntro),
        h('ol', { style: { margin: '0 0 10px', paddingLeft: '20px', fontSize: '13px', lineHeight: '1.65' } },
          h('li', null, T.tasksNextStep1), h('li', null, T.tasksNextStep2), h('li', null, T.tasksNextStep3)),
        h('div', { style: { border: '1px solid var(--dsw-alias-border-l1)', borderRadius: '8px', padding: '10px', background: 'var(--dsw-alias-bg-base)', fontSize: '12.5px', lineHeight: '1.6' } },
          h('div', { style: { fontWeight: 650, marginBottom: '4px' } }, T.tasksExampleLabel),
          h('div', null, T.tasksExampleText)),
        h('div', { style: { marginTop: '8px', display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' } },
          h(CopyButton, { text: T.tasksExampleText, label: T.tasksCopyExample, T, small: true }),
          h('span', { className: 'cfdwb-jobs-muted' }, isZhDict(T) ? '只复制文字，不会启动计算' : 'Copies text only — never starts compute')));
    }
    function RouteLegend({ T }) {
      return h('section', { className: 'cfdwb-guide-card' },
        h('h3', { className: 'cfdwb-jobs-h3' }, T.tasksRouteLegendTitle),
        h('div', { className: 'cfdwb-jobs-muted', style: { marginBottom: '8px' } }, T.tasksRouteLegendSub),
        h('div', { style: { border: '1px solid var(--dsw-alias-border-l1)', borderRadius: '9px', padding: '10px', marginBottom: '8px', background: 'var(--dsw-alias-bg-base)' } },
          h('div', { style: { display: 'flex', gap: '7px', alignItems: 'center', flexWrap: 'wrap', marginBottom: '4px' } },
            h('span', { className: 'cfdwb-jobs-pill run' }, 'B'), h('strong', { style: { fontSize: '13px' } }, T.tasksRouteBTitle)),
          h('div', { style: { fontSize: '12.5px', lineHeight: '1.55' } }, T.tasksRouteBDesc),
          h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '3px' } }, T.tasksRouteBFor)),
        h('div', { style: { border: '1px dashed var(--dsw-alias-border-l2)', borderRadius: '9px', padding: '10px', opacity: .88 } },
          h('div', { style: { display: 'flex', gap: '7px', alignItems: 'center', flexWrap: 'wrap', marginBottom: '4px' } },
            h('span', { className: 'cfdwb-jobs-pill neutral' }, 'A'), h('strong', { style: { fontSize: '13px' } }, T.tasksRouteATitle)),
          h('div', { style: { fontSize: '12.5px', lineHeight: '1.55' } }, T.tasksRouteADesc),
          h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '3px' } }, T.tasksRouteAFuture)));
    }

    function batchStatusLabel(T, status) {
      const map = {
        planned: T.batchStatusPlanned, running: T.batchStatusRunning,
        completed: T.batchStatusCompleted, completed_with_failures: T.batchStatusCompletedWithFailures,
        failed: T.batchStatusFailed, cancelled: T.batchStatusCancelled,
        budget_exhausted: T.batchStatusBudgetExhausted, aborted_env_error: T.batchStatusAbortedEnvError,
        incomplete: T.batchStatusIncomplete, unavailable: T.batchStatusUnavailable
      };
      return map[status] || T.batchStatusUnknown;
    }
    function batchStatusTone(status) {
      if (status === 'running') return 'is-running';
      if (status === 'completed') return 'is-ok';
      if (status === 'failed' || status === 'aborted_env_error') return 'is-bad';
      if (status === 'completed_with_failures' || status === 'cancelled' || status === 'budget_exhausted' || status === 'incomplete' || status === 'unavailable') return 'is-warn';
      return '';
    }
    function BatchProgressPanel({ T, active }) {
      const [payload, setPayload] = React.useState(null);
      const [loading, setLoading] = React.useState(false);
      const [error, setError] = React.useState(false);
      const seq = React.useRef(0);
      const payloadRef = React.useRef(null);
      const activeRef = React.useRef(active);
      React.useEffect(() => { activeRef.current = active; }, [active]);
      React.useEffect(() => { payloadRef.current = payload; }, [payload]);
      const fetchBatches = React.useCallback(async (initial) => {
        if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return true;
        const s = ++seq.current;
        if (initial) setLoading(true);
        try {
          const data = await getJson('/api/batches?limit=10');
          if (s !== seq.current) return false;
          if (!data || data.ok === false) throw new Error('batch progress unavailable');
          payloadRef.current = data;
          setPayload(data); setError(false);
          return true;
        } catch (e) {
          if (s === seq.current) setError(true);
          return false;
        } finally {
          if (s === seq.current) setLoading(false);
        }
      }, [T]);
      React.useEffect(() => {
        if (!active) return undefined;
        let cancelled = false; let timer = null;
        const schedule = (fn, ms) => { if (!cancelled) timer = setTimeout(fn, ms); };
        const run = async (initial) => {
          if (cancelled) return;
          const ok = await fetchBatches(initial);
          if (cancelled) return;
          const list = payloadRef.current && Array.isArray(payloadRef.current.batches) ? payloadRef.current.batches : [];
          const hasActive = list.some(b => b && (b.status === 'running' || b.status === 'planned'));
          if (ok !== false && hasActive) schedule(() => run(false), 5000);
        };
        run(true);
        const onVis = () => {
          if (typeof document !== 'undefined' && document.visibilityState === 'visible' && activeRef.current) fetchBatches(false);
        };
        if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVis);
        return () => {
          cancelled = true; if (timer) clearTimeout(timer);
          if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVis);
        };
      }, [active, fetchBatches]);
      const batches = payload && Array.isArray(payload.batches) ? payload.batches.filter(b => b && typeof b === 'object') : [];
      const rows = batches.map(b => {
        const total = Number(b.total) || 0;
        const done = Number(b.completed) || 0;
        const rawPct = Number(b.progress_pct);
        const pct = Math.max(0, Math.min(100, isFinite(rawPct) ? rawPct : (total > 0 ? done / total * 100 : 0)));
        const cur = b.current && typeof b.current === 'object' ? b.current : null;
        const curLabel = cur ? [cur.case_index != null ? ('#' + cur.case_index) : '', cur.name || cur.case_id || ''].filter(Boolean).join(' ') : '';
        return h('div', { key: String(b.batch_id || 'batch'), className: 'cfdwb-batch-row', 'data-batch-id': String(b.batch_id || '') },
          h('div', { className: 'cfdwb-batch-row-top' },
            h('span', { className: 'cfdwb-batch-id cfdwb-jobs-mono' }, String(b.batch_id || '—')),
            h('span', { className: 'cfdwb-batch-pill ' + batchStatusTone(b.status) }, batchStatusLabel(T, b.status))),
          h('div', { className: 'cfdwb-batch-bar', role: 'progressbar', 'aria-label': T.batchProgressLabel + ' ' + String(b.batch_id || ''), 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.round(pct) },
            h('span', { style: { width: pct + '%' } })),
          h('div', { className: 'cfdwb-batch-meta' },
            h('span', null, T.batchDone + ' ' + done + ' / ' + total + ' (' + Math.round(pct) + '%)'),
            h('span', null, T.batchFailed + ' ' + (Number(b.failed) || 0)),
            h('span', null, T.batchSkipped + ' ' + (Number(b.skipped) || 0)),
            h('span', null, T.batchPendingApproval + ' ' + (Number(b.pending_approval) || 0))),
          curLabel ? h('div', { className: 'cfdwb-batch-meta' }, h('b', null, T.batchCurrent + (isZhDict(T) ? '：' : ': ')), h('span', null, curLabel)) : null,
          b.updated_at ? h('div', { className: 'cfdwb-batch-meta' }, h('b', null, T.batchUpdated + (isZhDict(T) ? '：' : ': ')), h('span', null, fmtDateTime(b.updated_at))) : null,
          b.degraded ? h('div', { className: 'cfdwb-batch-meta' }, T.batchDegraded) : null);
      });
      let body;
      if (!payload && loading) body = h('div', { className: 'cfdwb-jobs-muted', role: 'status', 'aria-live': 'polite' }, T.batchLoading);
      else if (!payload && error) body = h('div', { className: 'cfdwb-jobs-muted', role: 'status' },
        T.batchError + ' ',
        h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', onClick: () => fetchBatches(false) }, T.batchRetry));
      else if (payload && batches.length === 0) body = h('div', { className: 'cfdwb-jobs-muted', role: 'status' }, h('strong', null, T.batchEmpty), ' · ' + T.batchEmptyDesc);
      else body = h('div', { className: 'cfdwb-batch-list' }, rows);
      return h('section', { className: 'cfdwb-batch-panel', 'data-help': 'batchProgress', 'aria-label': T.batchPanelTitle },
        h('div', { className: 'cfdwb-batch-head' },
          h('h3', { className: 'cfdwb-batch-title' }, T.batchPanelTitle),
          h('span', { className: 'cfdwb-batch-pill' }, T.batchReadOnlyTag),
          h('span', { className: 'cfdwb-batch-sub' }, T.batchPanelSub)),
        error && payload ? h('div', { className: 'cfdwb-batch-meta' }, T.batchError) : null,
        body);
    }

    function sortJobsForDisplay(jobs, order) {
      const list = (Array.isArray(jobs) ? jobs : []).filter(j => j && typeof j === 'object');
      if (order !== 'updated') return list;
      const ts = (v) => { const n = Date.parse(String(v == null ? '' : v)); return Number.isFinite(n) ? n : 0; };
      const activeStatus = { pending_approval: true, queued: true, running: true };
      const terminalStatus = { completed: true, completed_with_warnings: true, failed: true, cancelled: true };
      const key = (j) => {
        const st = String(j.status == null ? '' : j.status).trim().toLowerCase();
        const fin = ts(j.finished_at);
        const started = ts(j.started_at);
        if (activeStatus[st] || (!terminalStatus[st] && fin <= 0)) return [0, -ts(j.updated_at), -started];
        const primary = fin > 0 ? fin : ts(j.updated_at);
        return [1, -primary, -started];
      };
      return list.map((j, i) => ({ j, i })).sort((a, b) => {
        const ka = key(a.j), kb = key(b.j);
        for (let n = 0; n < ka.length; n += 1) { if (ka[n] !== kb[n]) return ka[n] - kb[n]; }
        return a.i - b.i;
      }).map(x => x.j);
    }
    function pageScrollSnapshot() {
      if (typeof window === 'undefined' || typeof document === 'undefined') return { x: 0, y: 0, els: [] };
      const els = [];
      const seen = [];
      const add = (el) => { if (el && typeof el.scrollTop === 'number' && seen.indexOf(el) < 0) { seen.push(el); els.push({ el, top: el.scrollTop }); } };
      add(document.scrollingElement);
      add(document.documentElement);
      add(document.body);
      let node = document.getElementById('cfdwb-main');
      for (let depth = 0; node && depth < 8; depth += 1) { add(node); node = node.parentElement; }
      return { x: typeof window.scrollX === 'number' ? window.scrollX : 0, y: typeof window.scrollY === 'number' ? window.scrollY : 0, els };
    }
    function scrollPageToTop() {
      if (typeof window === 'undefined' || typeof document === 'undefined') return;
      try { window.scrollTo(0, 0); } catch (e) { /* ignore */ }
      [document.scrollingElement, document.documentElement, document.body].forEach(el => { if (el) { try { el.scrollTop = 0; } catch (e) { /* ignore */ } } });
      let node = document.getElementById('cfdwb-main');
      for (let depth = 0; node && depth < 8; depth += 1) {
        try { node.scrollTop = 0; } catch (e) { /* ignore */ }
        node = node.parentElement;
      }
    }
    function restorePageScroll(snapshot) {
      if (!snapshot || typeof window === 'undefined') return;
      try { window.scrollTo(snapshot.x || 0, snapshot.y || 0); } catch (e) { /* ignore */ }
      (snapshot.els || []).forEach(item => { try { if (item && item.el) item.el.scrollTop = item.top || 0; } catch (e) { /* ignore */ } });
    }
    function JobsPanel({ T, active, onHealth, refreshTick, openJobRequest }) {
      const [payload, setPayload] = React.useState(null);
      const [loading, setLoading] = React.useState(false);
      const [jobsError, setJobsError] = React.useState('');
      const [lastJobsAt, setLastJobsAt] = React.useState(null);
      const [selectedJobId, setSelectedJobId] = React.useState(() => {
        const hs = readHashState();
        return hs.job || storageGet('cfdwb_selected_job') || '';
      });
      const [detail, setDetail] = React.useState(null);
      const [detailLoading, setDetailLoading] = React.useState(false);
      const [detailError, setDetailError] = React.useState('');
      const [detail404, setDetail404] = React.useState(false);
      const [lastDetailAt, setLastDetailAt] = React.useState(null);
      const [statusFilter, setStatusFilter] = React.useState('all');
      const [routeFilter, setRouteFilter] = React.useState('all');
      const [solverFilter, setSolverFilter] = React.useState('all');
      const [query, setQuery] = React.useState('');
      const [order, setOrder] = React.useState('updated');
      const [historyExpanded, setHistoryExpanded] = React.useState(false);
      const [loadingMore, setLoadingMore] = React.useState(false);
      const jobsSeq = React.useRef(0);
      const detailSeq = React.useRef(0);
      const payloadRef = React.useRef(null);
      const detailRef = React.useRef(null);
      const selectedRef = React.useRef(selectedJobId);
      const activeRef = React.useRef(active);
      const listScrollRef = React.useRef(null);
      const lastRefreshTickRef = React.useRef(Number(refreshTick) || 0);
      const [liveDetails, setLiveDetails] = React.useState({});
      const liveSeq = React.useRef(0);
      React.useEffect(() => { payloadRef.current = payload; }, [payload]);
      React.useEffect(() => { detailRef.current = detail; }, [detail]);
      React.useEffect(() => { selectedRef.current = selectedJobId; }, [selectedJobId]);
      React.useEffect(() => { activeRef.current = active; }, [active]);
      React.useEffect(() => {
        if (typeof onHealth === 'function') onHealth({ loading, error: jobsError, hasData: !!payload, reporting: payload && payload.reporting, activeCount: payload && Array.isArray(payload.jobs) ? payload.jobs.filter(j => isJobActive(j) && j.status !== 'pending_approval').length : 0 });
      }, [loading, jobsError, payload, onHealth]);
      // Read-only detail reads for active cards so live samples are real per-step records, never invented.
      React.useEffect(() => {
        if (!active || !payload || !Array.isArray(payload.jobs)) return undefined;
        const ids = payload.jobs.filter(j => j && isJobActive(j) && j.status !== 'pending_approval').map(j => j.job_id).filter(Boolean).slice(0, 8);
        if (!ids.length) return undefined;
        let cancelled = false;
        const seq = ++liveSeq.current;
        (async () => {
          const next = {};
          await Promise.all(ids.map(async (id) => {
            try {
              const data = await getJson('/api/jobs/' + encodeURIComponent(id));
              if (data && data.ok !== false && data.job) next[id] = data;
            } catch (e) { /* list summary still renders honestly if a live detail read fails */ }
          }));
          if (!cancelled && seq === liveSeq.current) setLiveDetails(prev => Object.assign({}, prev, next));
        })();
        return () => { cancelled = true; };
      }, [active, payload, T]);

      const fetchJobs = React.useCallback(async (isInitial) => {
        if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return true;
        const seq = ++jobsSeq.current;
        if (isInitial) setLoading(true);
        try {
          const data = await getJson('/api/jobs?status=all&limit=50&order=' + encodeURIComponent(order));
          if (seq !== jobsSeq.current) return true;
          if (!data || data.ok === false) throw new Error((data && data.message) || T.error);
          const rawJobs = Array.isArray(data.jobs) ? data.jobs.filter(j => j && typeof j === 'object') : [];
          const visibleJobs = sortJobsForDisplay(rawJobs.filter(j => !isTestNoiseJob(j)), order);
          const nextData = Object.assign({}, data, { jobs: visibleJobs, hidden_test_count: rawJobs.length - visibleJobs.length });
          payloadRef.current = nextData;
          setPayload(nextData); setJobsError(''); setLastJobsAt(new Date());
          return true;
        } catch (e) {
          if (seq !== jobsSeq.current) return true;
          setJobsError(friendlyErr(e, T));
          return false;
        } finally {
          if (seq === jobsSeq.current) setLoading(false);
        }
      }, [order, T]);

      const fetchDetail = React.useCallback(async (jobId, isInitial) => {
        if (!jobId || (typeof document !== 'undefined' && document.visibilityState === 'hidden')) return 'ok';
        const seq = ++detailSeq.current;
        if (isInitial) { setDetailLoading(true); setDetail404(false); }
        try {
          const data = await getJson('/api/jobs/' + encodeURIComponent(jobId));
          if (seq !== detailSeq.current) return 'ok';
          if (!data || data.ok === false) throw new Error((data && data.message) || T.error);
          detailRef.current = data;
          setDetail(data); setDetailError(''); setDetail404(false); setLastDetailAt(new Date());
          return 'ok';
        } catch (e) {
          if (seq !== detailSeq.current) return 'ok';
          const msg = friendlyErr(e, T);
          if (/not found|HTTP 404/i.test(msg)) { setDetail404(true); setDetailError(T.detailNotFound); setDetail(null); return 'notfound'; }
          setDetailError(msg);
          return 'error';
        } finally {
          if (seq === detailSeq.current) setDetailLoading(false);
        }
      }, [T]);
      const refreshAfterFocus = React.useCallback(() => {
        fetchJobs(false);
        if (selectedRef.current) fetchDetail(selectedRef.current, false);
      }, [fetchJobs, fetchDetail]);
      React.useEffect(() => {
        const tick = Number(refreshTick) || 0;
        if (tick === lastRefreshTickRef.current) return;
        lastRefreshTickRef.current = tick;
        if (tick > 0) {
          fetchJobs(false);
          if (selectedRef.current) fetchDetail(selectedRef.current, false);
        }
      }, [refreshTick, fetchJobs, fetchDetail]);

      // Jobs list polling: only while this tab is mounted/visible; stops when all jobs terminal and no error.
      React.useEffect(() => {
        if (!active) return undefined;
        let cancelled = false; let timer = null; let errorBackoff = 3000;
        const schedule = (fn, ms) => { if (!cancelled) timer = setTimeout(fn, ms); };
        const run = async (initial) => {
          if (cancelled) return;
          if (typeof document !== 'undefined' && document.visibilityState === 'hidden') { schedule(() => run(false), 1000); return; }
          const ok = await fetchJobs(initial);
          if (cancelled) return;
          if (ok === false) { errorBackoff = Math.min(15000, errorBackoff + 3000); schedule(() => run(false), errorBackoff); return; }
          const data = payloadRef.current;
          const hasActive = !!(data && Array.isArray(data.jobs) && data.jobs.some(isJobActive));
          if (hasActive) { errorBackoff = 3000; schedule(() => run(false), 5000); }
          else if (!data) { errorBackoff = Math.min(15000, errorBackoff + 3000); schedule(() => run(false), errorBackoff); }
          else if (loadingMore) { schedule(() => run(false), 5000); }
          else { /* terminal list: stop polling */ }
        };
        run(true);
        const onVis = () => {
          if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
            fetchJobs(false);
            if (selectedRef.current) fetchDetail(selectedRef.current, false);
          }
        };
        if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVis);
        return () => { cancelled = true; if (timer) clearTimeout(timer); if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVis); };
      }, [active, order, fetchJobs, fetchDetail]);

      // Detail polling only for a selected task.
      React.useEffect(() => {
        if (!active || !selectedJobId) return undefined;
        let cancelled = false; let timer = null; let errorBackoff = 3000;
        const schedule = (fn, ms) => { if (!cancelled) timer = setTimeout(fn, ms); };
        const run = async (initial) => {
          if (cancelled) return;
          if (typeof document !== 'undefined' && document.visibilityState === 'hidden') { schedule(() => run(false), 1000); return; }
          const result = await fetchDetail(selectedJobId, initial);
          if (cancelled) return;
          const d = detailRef.current && detailRef.current.job;
          if (d && !isJobActive(d)) return; // terminal: stop polling
          if (result === 'notfound') return;
          if (result === 'error') { errorBackoff = Math.min(15000, errorBackoff + 3000); schedule(() => run(false), errorBackoff); }
          else { errorBackoff = 3000; schedule(() => run(false), 3000); }
        };
        run(true);
        return () => { cancelled = true; if (timer) clearTimeout(timer); };
      }, [active, selectedJobId, fetchDetail]);

      const openJob = (jobId) => {
        listScrollRef.current = pageScrollSnapshot();
        setSelectedJobId(jobId); storageSet('cfdwb_selected_job', jobId); writeHashState({ job: jobId });
        setDetail(null); setDetailError(''); setDetail404(false);
        scrollPageToTop();
      };
      React.useEffect(() => {
        const wanted = openJobRequest && openJobRequest.jobId ? String(openJobRequest.jobId) : '';
        if (!wanted) return;
        openJob(wanted);
      }, [openJobRequest && openJobRequest.tick, openJobRequest && openJobRequest.jobId]);
      const back = () => {
        setSelectedJobId(''); storageSet('cfdwb_selected_job', ''); writeHashState({ job: '' });
        setDetail(null); setDetailError(''); setDetail404(false);
      };
      const usePageLayoutEffect = React.useLayoutEffect || React.useEffect;
      usePageLayoutEffect(() => {
        if (selectedJobId) {
          scrollPageToTop();
          return;
        }
        const snap = listScrollRef.current;
        if (!snap) return;
        restorePageScroll(snap);
        let t = null;
        try { t = setTimeout(() => { listScrollRef.current = null; restorePageScroll(snap); }, 0); } catch (e) { listScrollRef.current = null; }
        return () => { if (t != null) clearTimeout(t); };
      }, [selectedJobId]);
      const refreshAll = () => { fetchJobs(false); if (selectedJobId) fetchDetail(selectedJobId, false); };

      if (selectedJobId) {
        return h('div', { className: 'cfdwb-jobs-shell' + (detailLoading && !detail ? ' is-busy' : ''), 'aria-busy': detailLoading && !detail },
          h(JobDetailViewV2, {
            T, jobId: selectedJobId,
            detail: detail, detailError: detailError, detail404: detail404,
            detailLoading: detailLoading, lastDetailAt: lastDetailAt,
            onBack: back, onRefresh: () => { fetchJobs(false); fetchDetail(selectedJobId, false); },
            onFocusChanged: refreshAfterFocus,
          }),
          h(BatchProgressPanel, { T, active }));
      }

      const allJobs = sortJobsForDisplay((payload && Array.isArray(payload.jobs)) ? payload.jobs : [], order);
      const hiddenTestCount = (payload && Number(payload.hidden_test_count)) || 0;
      const reporting = (payload && payload.reporting && typeof payload.reporting === 'object') ? payload.reporting : {};
      const isReconMode = reporting.mode === 'reconstructed_final_only' || (allJobs.some(isReconstructedJob) && !reporting.live_progress_enabled);
      const q = query.trim().toLowerCase();
      const filtered = allJobs.filter(j => {
        if (routeFilter !== 'all' && String(j.route || 'B').toUpperCase() !== routeFilter) return false;
        if (solverFilter !== 'all' && jobSolverOf(j) !== solverFilter) return false;
        if (statusFilter === 'active' && !(isJobActive(j) && j.status !== 'pending_approval')) return false;
        if (statusFilter === 'waiting' && j.status !== 'pending_approval') return false;
        if (statusFilter === 'ended' && !['completed', 'completed_with_warnings', 'failed', 'cancelled'].includes(j.status)) return false;
        if (q) {
          const hay = [j.study_title, j.goal_summary, j.case_label, j.case_id, j.job_id, j.mesh && j.mesh.label].join(' ').toLowerCase();
          if (hay.indexOf(q) < 0) return false;
        }
        return true;
      });
      const activeJobs = filtered.filter(j => isJobActive(j) && j.status !== 'pending_approval');
      const waitingJobs = filtered.filter(j => j.status === 'pending_approval');
      const endedJobs = filtered.filter(j => !isJobActive(j) && j.status !== 'pending_approval');
      const shownEnded = historyExpanded ? endedJobs : endedJobs.slice(0, 5);
      const counts = {
        all: allJobs.length, active: allJobs.filter(j => isJobActive(j) && j.status !== 'pending_approval').length,
        waiting: allJobs.filter(j => j.status === 'pending_approval').length,
        ended: allJobs.filter(j => !isJobActive(j) && j.status !== 'pending_approval').length,
      };
      const solverCounts = {
        all: allJobs.length,
        fluent: allJobs.filter(j => jobSolverOf(j) === 'fluent').length,
        starccm: allJobs.filter(j => jobSolverOf(j) === 'starccm').length,
      };
      const busyRunCount = activeJobs.length;
      const clearFilters = () => { setStatusFilter('all'); setRouteFilter('all'); setSolverFilter('all'); setQuery(''); };
      const loadMore = async () => {
        if (!payload || !payload.next_cursor || loadingMore) return;
        setLoadingMore(true);
        try {
          const more = await getJson('/api/jobs?status=all&limit=50&order=' + encodeURIComponent(order) + '&cursor=' + encodeURIComponent(payload.next_cursor));
          if (more && more.ok) {
            const seen = new Set(allJobs.map(j => j.job_id));
            const moreRaw = (more.jobs || []).filter(j => j && typeof j === 'object');
            const moreVisible = moreRaw.filter(j => !isTestNoiseJob(j) && !seen.has(j.job_id));
            setPayload(Object.assign({}, payload, { jobs: allJobs.concat(moreVisible), hidden_test_count: hiddenTestCount + moreRaw.filter(isTestNoiseJob).length, next_cursor: more.next_cursor }));
          }
        } catch (e) { setJobsError(friendlyErr(e, T)); }
        finally { setLoadingMore(false); }
      };

      const zhUi = isZhDict(T);
      const hiddenNote = hiddenTestCount > 0 ? (zhUi ? ' · 已隐藏 ' + hiddenTestCount + ' 条测试任务（test.* / _smoke）' : ' · ' + hiddenTestCount + ' test task(s) hidden (test.* / _smoke)') : '';
      const diagCount = allJobs.filter(j => !['failed', 'cancelled'].includes(j.status) && effectiveOutcomeGrade(j) === 'diagnostic_only').length;
      const strictCount = allJobs.filter(strictConvergedJob).length;
      const failedCount = allJobs.filter(j => j.status === 'failed').length;
      const warnCount = allJobs.filter(j => { const g = effectiveOutcomeGrade(j); return g === 'unconverged' || g === 'warning'; }).length;
      const overviewText = zhUi
        ? ('共 ' + allJobs.length + ' 项任务 · 进行中 ' + counts.active + ' · 等待确认 ' + counts.waiting + ' · 已结束 ' + counts.ended + '（仅诊断证据 ' + diagCount + ' · 未收敛/有警告 ' + warnCount + ' · 严格收敛 ' + strictCount + ' · 未通过 ' + failedCount + '）' + hiddenNote)
        : (allJobs.length + ' task(s) · active ' + counts.active + ' · waiting ' + counts.waiting + ' · ended ' + counts.ended + ' (diagnostic only ' + diagCount + ' · unconverged/warned ' + warnCount + ' · strictly converged ' + strictCount + ' · failed ' + failedCount + ')' + hiddenNote);
      const section = (title, items, opts) => {
        opts = opts || {};
        if (!items.length) return null;
        return h('section', { className: 'cfdwb-section' },
          h('div', { className: 'cfdwb-section-head' },
            h('div', { className: 'cfdwb-section-title-wrap' },
              h('span', { className: 'cfdwb-section-dot ' + (opts.tone || 'neutral'), 'aria-hidden': true }),
              h('h3', { className: 'cfdwb-section-title' }, title),
              h('span', { className: 'cfdwb-section-count' }, String(items.length))),
            opts.note ? h('span', { className: 'cfdwb-section-note' }, opts.note) : null,
            opts.showMore ? h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', onClick: () => { setHistoryExpanded(v => !v); if (!historyExpanded && payload && payload.next_cursor) loadMore(); } }, historyExpanded ? T.detailPlanCollapse : T.tasksViewAllHistory) : null),
          opts.run
            ? h('div', { className: 'cfdwb-run-grid' }, items.map((j, i) => h(RunCard, { key: j.job_id, job: j, live: liveDetails[j.job_id], T, onOpen: openJob, index: i + (opts.indexOffset || 0), onFocusChanged: refreshAfterFocus })))
            : h('div', { className: 'cfdwb-job-stack' }, items.map(j => h(JobCardV2, { key: j.job_id, job: j, T, onOpen: openJob, onFocusChanged: refreshAfterFocus }))));
      };

      let content;
      if (!payload && loading) {
        content = h('div', { className: 'cfdwb-state-card', role: 'status', 'aria-busy': 'true', 'aria-live': 'polite' },
          h('div', { className: 'cfdwb-jobs-muted', style: { marginBottom: '10px' } }, T.tasksLoading),
          h('div', { className: 'cfdwb-skel-stack' },
            h('div', { className: 'cfdwb-jobs-skel' }),
            h('div', { className: 'cfdwb-jobs-skel', style: { height: '160px' } })));
      } else if (!payload && jobsError) {
        content = h('div', { className: 'cfdwb-jobs-errorbox', role: 'alert' },
          h('div', { style: { display: 'flex', gap: '8px', alignItems: 'center', fontSize: '15px', fontWeight: 750 } }, h(Icon, { name: 'alert', size: 18 }), h('span', null, T.tasksLoadErrorTitle)),
          h('div', { style: { marginTop: '5px' } }, T.tasksLoadErrorDesc),
          h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '5px' } }, jobsError),
          h('div', { style: { marginTop: '10px' } }, h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary', onClick: () => fetchJobs(true) }, T.tasksRetry)));
      } else if (payload && allJobs.length === 0) {
        const off = reporting.enabled === false;
        content = h('div', { className: 'cfdwb-state-card' },
          h('div', { className: 'cfdwb-jobs-empty', role: 'status' },
            h('div', { className: 'empty-ico', 'aria-hidden': true }, off ? '◌' : '◷'),
            h('strong', null, off ? T.tasksEmptyOffTitle : T.tasksEmptyEnabledTitle),
            h('div', null, off ? T.tasksEmptyOffDesc : T.tasksEmptyEnabledDesc),
            off ? h('div', { className: 'cfdwb-jobs-muted' }, T.tasksEmptyOffExtra) : null,
            hiddenTestCount > 0 ? h('div', { className: 'cfdwb-jobs-muted', 'data-hidden-tests': String(hiddenTestCount) }, zhUi ? '已隐藏 ' + hiddenTestCount + ' 条测试任务（test.* / _smoke）' : hiddenTestCount + ' test task(s) hidden (test.* / _smoke)') : null));
      } else {
        content = h(React.Fragment, null,
          h('div', { className: 'cfdwb-jobs-filterbar cfdwb-filterbar', role: 'group', 'aria-label': T.filterLabel },
            h('div', { className: 'cfdwb-solver-filter', role: 'group', 'aria-label': T.tasksSolverFilterLabel },
              [['all', T.tasksSolverAll, solverCounts.all], ['fluent', T.tasksSolverFluent, solverCounts.fluent], ['starccm', T.tasksSolverStarccm, solverCounts.starccm]].map(([k, label, n]) =>
                h('button', { key: 'solver-' + k, type: 'button', className: 'cfdwb-jobs-chip cfdwb-solver-chip', 'data-solver-filter': k, 'aria-pressed': solverFilter === k, onClick: () => setSolverFilter(k) }, label + ' ' + n))),
            [['all', T.tasksFilterAll, counts.all], ['active', T.tasksFilterActive, counts.active], ['waiting', T.tasksFilterWaiting, counts.waiting], ['ended', T.tasksFilterEnded, counts.ended]].map(([k, label, n]) =>
              h('button', { key: k, type: 'button', className: 'cfdwb-jobs-chip', 'aria-pressed': statusFilter === k, onClick: () => setStatusFilter(k) }, label + ' ' + n)),
            h('input', { className: 'cfdwb-jobs-input', type: 'search', value: query, placeholder: T.tasksSearchPlaceholder, 'aria-label': T.tasksSearchPlaceholder, style: { flex: '1 1 140px' }, onChange: e => setQuery(e.target.value) }),
            h('select', { className: 'cfdwb-jobs-select', 'aria-label': T.tasksRouteAll, value: routeFilter, onChange: e => setRouteFilter(e.target.value) },
              h('option', { value: 'all' }, T.tasksRouteAll), h('option', { value: 'B' }, T.tasksRouteB), h('option', { value: 'A', disabled: true }, T.tasksRouteA)),
            h('select', { className: 'cfdwb-jobs-select', 'aria-label': T.tasksSortLabel, value: order, onChange: e => setOrder(e.target.value) },
              h('option', { value: 'updated' }, T.tasksSortRecent), h('option', { value: 'started' }, T.tasksSortStarted), h('option', { value: 'status' }, T.tasksSortStatus))),
          filtered.length === 0 ? h('div', { className: 'cfdwb-state-card' },
            h('div', { className: 'cfdwb-jobs-empty', role: 'status' },
              h('div', { className: 'empty-ico', 'aria-hidden': true }, '⌕'),
              h('strong', null, T.tasksNoMatch),
              h('button', { type: 'button', className: 'cfdwb-jobs-btn', onClick: clearFilters }, T.tasksClearFilters))) :
            h(React.Fragment, null,
              section(T.tasksSectionActive, activeJobs, { run: true, tone: 'run', indexOffset: 0 }),
              section(T.tasksSectionWaiting, waitingJobs, { run: true, tone: 'neutral', indexOffset: busyRunCount }),
              section(T.tasksSectionEnded, shownEnded, { tone: 'diag', showMore: endedJobs.length > 5 || !!(payload && payload.next_cursor), note: endedJobs.length && endedJobs.every(isReconstructedJob) ? T.jobFinalOnlyShort : '' })),
          payload && payload.next_cursor && !historyExpanded ? h('div', null,
            h('button', { type: 'button', className: 'cfdwb-jobs-btn', disabled: loadingMore, onClick: loadMore }, loadingMore ? T.loading : T.tasksLoadMore)) : null);
      }

      const guidePanel = h('details', { className: 'cfdwb-guide', 'data-help': 'routeB' },
        h('summary', null, T.tasksGuideTitle),
        h('div', { className: 'cfdwb-guide-grid' },
          h(NextStepCard, { T }),
          h(RouteLegend, { T }),
          h('section', { className: 'cfdwb-guide-card' },
            h('h3', null, zhUi ? '没看到任务？两种正常情况' : 'No task visible? Two normal cases'),
            h('div', { className: 'cfdwb-jobs-muted' },
              h('div', null, '① ' + (zhUi ? '还没有任务：只有经你确认后的计算才出现；先让对话助手给出方案。' : 'No task yet: only confirmed compute appears here; ask the assistant for a plan first.')),
              h('div', { style: { marginTop: '6px' } }, '② ' + (zhUi ? '进度未上报/旧任务：只按最终结果重建，没有实时曲线或假心跳。' : 'Not reported / legacy: reconstructed from final artifacts only; no live curves or fake heartbeat.'))))));

      return h('div', { className: 'cfdwb-jobs-shell', 'aria-busy': loading && !payload, 'data-help': 'progress' },
        jobsError && payload ? h(Banner, { tone: 'stale', icon: '!', role: 'alert', title: T.tasksLoadErrorTitle },
          T.tasksCachedNotice + ' ' + T.lastRefresh + ': ' + (lastJobsAt ? fmtClock(lastJobsAt.toISOString()) : '—') + ' · ' + jobsError,
          h('div', { style: { marginTop: '6px' } }, h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', onClick: () => fetchJobs(false) }, T.tasksRetry))) : null,
        isReconMode && allJobs.length ? h(Banner, { tone: 'neutral', icon: 'i' }, T.tasksReconstructedBanner) : null,
        payload && allJobs.length ? h(FocusSummaryBar, { jobs: allJobs, T }) : null,
        payload && allJobs.length ? h('div', { className: 'cfdwb-listbar' },
          h('div', { className: 'cfdwb-brief', role: 'status', 'aria-live': 'polite' },
            h('span', { className: 'brief-ico', 'aria-hidden': true }, 'i'),
            h('span', null, h('strong', null, T.tasksOverviewPrefix + ' · '), overviewText)),
          h('div', { className: 'cfdwb-listbar-right' },
            lastJobsAt ? h('span', { className: 'cfdwb-jobs-muted' }, T.detailPageUpdated + ' ' + fmtClock(lastJobsAt.toISOString())) : null,
            h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', onClick: refreshAll, disabled: loading, title: T.tasksRefreshTitle || T.tasksRefresh }, h(Icon, { name: 'refresh', size: 14 }), loading ? T.loading : (T.tasksRefresh || T.refresh)))) : null,
        content,
        guidePanel,
        h(BatchProgressPanel, { T, active }));
    }

    function JobDetailViewV2({ T, jobId, detail, detailError, detail404, detailLoading, lastDetailAt, onBack, onRefresh, onFocusChanged }) {
      const job = detail && detail.job ? detail.job : null;
      const top = h('div', { className: 'cfdwb-crumbs' },
        h('div', { className: 'cfdwb-crumb-left' },
          h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', onClick: onBack }, T.detailBack),
          h('span', { className: 'crumb-sep', 'aria-hidden': true }, '/'),
          h('span', null, T.detailBreadcrumb),
          h('span', { className: 'crumb-sep', 'aria-hidden': true }, '/'),
          h('span', { className: 'crumb-now' }, (job && (job.study_id || job.job_id)) || jobId)),
        h('div', { className: 'cfdwb-crumb-right' },
          lastDetailAt ? h('span', { className: 'cfdwb-jobs-muted' }, T.detailPageUpdated + ' ' + fmtClock(lastDetailAt.toISOString())) : null,
          h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', onClick: onRefresh, disabled: detailLoading }, detailLoading ? T.detailUpdating : T.detailRefresh)));
      if (!job) {
        return h('div', { className: 'cfdwb-panel-stack' },
          top,
          detail404 ? h('div', { className: 'cfdwb-card', role: 'alert' },
            h('h2', { className: 'cfdwb-card-title' }, T.detailNotFound),
            h('div', { className: 'cfdwb-jobs-row', style: { marginTop: '10px' } },
              h('button', { type: 'button', className: 'cfdwb-jobs-btn', onClick: onBack }, T.detailBack),
              h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary', onClick: onRefresh }, T.detailRetry))) :
            detailError ? h('div', { className: 'cfdwb-jobs-errorbox', role: 'alert' },
              h('strong', null, T.detailLoadError),
              h('div', { style: { marginTop: '4px' } }, detailError),
              h('div', { style: { marginTop: '10px', display: 'flex', gap: '8px', flexWrap: 'wrap' } },
                h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary', onClick: onRefresh }, T.detailRetry),
                h('button', { type: 'button', className: 'cfdwb-jobs-btn', onClick: onBack }, T.detailBack))) :
            h('div', { className: 'cfdwb-card', role: 'status', 'aria-busy': 'true', 'aria-live': 'polite' },
              h('div', { className: 'cfdwb-muted' }, T.detailLoading),
              h('div', { className: 'cfdwb-skel-stack', style: { marginTop: '10px' } },
                h('div', { className: 'cfdwb-jobs-skel' }),
                h('div', { className: 'cfdwb-jobs-skel', style: { height: '160px' } }))));
      }
      const st = statusMeta(job, T);
      const recon = isReconstructedJob(job);
      const outcome = job.outcome || {};
      const grade = effectiveOutcomeGrade(job);
      const err = job.error || null;
      const hb = job.heartbeat || {};
      const stage = job.stage || {};
      const stages = Array.isArray(job.stages) ? job.stages : [];
      const plan = job.plan || {};
      const artifacts = Array.isArray(job.artifacts) ? job.artifacts : [];
      const cleanup = job.cleanup || {};
      const report = job.report || { status: 'not_requested' };
      const postprocess = job.postprocess || { status: 'not_run' };
      const metrics = job.metrics || {};
      const residuals = metrics.residuals || {};
      const forces = metrics.forces || {};
      const moments = metrics.moments || {};
      const fields = (metrics.fields && typeof metrics.fields === 'object') ? metrics.fields : {};
      const fieldSlices = metrics.field_slices;
      const detailFocus = (detail && detail.focus && typeof detail.focus === 'object') ? detail.focus : null;
      const cp = (job.progress && job.progress.case_progress) || job.study_progress || {};
      const prog = job.progress || {};
      const zh = isZhDict(T);
      const failed = job.status === 'failed';
      const cancelled = job.status === 'cancelled';
      const unknownState = job.display_state === 'unknown';
      const diag = grade === 'diagnostic_only' && !failed && !cancelled;
      const strict = strictConvergedJob(job);
      const runningLive = job.status === 'running' && !recon;
      const errorText = job.error ? errorSummary(job, T) : '';
      const stageName = jobStageLabel(T, stage);
      const failedCleanup = failed && jobFailureCleanup(job, err || {});

      const outcomeLabels = { not_assessed: T.stNotAssessed, converged_unvalidated: T.stConverged, diagnostic_only: T.stDiagnostic, unconverged: T.stUnconverged, warning: T.stWarningOutcome, none: T.stNoOutcome };
      const gradeText = outcomeLabels[grade] || T.stNotAssessed;
      const outcomeDesc = grade === 'not_assessed' ? T.detailOutcomeCurrentDesc : (grade === 'diagnostic_only' ? T.detailDiagnosticNote : (grade === 'converged_unvalidated' ? T.stCompletedDesc : ((grade === 'unconverged' || grade === 'warning') ? T.stCompletedWithWarningsDesc : T.detailNoData)));
      const outcomeCan = grade === 'diagnostic_only' ? T.archiveCanUseText : (grade === 'converged_unvalidated' ? T.stCompletedDesc : ((grade === 'unconverged' || grade === 'warning') ? T.stCompletedWithWarningsDesc : T.detailOutcomeCurrentDesc));
      const outcomeCannot = grade === 'diagnostic_only' ? T.detailOutcomeDiagnosticCannot : T.detailOutcomeNotValidation;
      const verificationRaw = String(outcome.verification_level || '');
      const goalForDisplay = goalPlainForDisplay(job, T);
      const forceReasonRaw = typeof forces.reason === 'string' ? forces.reason : '';
      const momentReasonRaw = typeof moments.reason === 'string' ? moments.reason : '';

      const kpiCaseValue = (cp.completed != null ? cp.completed : '—') + ' / ' + (cp.total != null ? cp.total : '—');
      let kpiStageValue = stageName;
      let kpiStageSub = jobStageStatus(T, stage.status);
      if (prog.kind === 'determinate' && prog.target > 0) {
        kpiStageValue = T.detailStageProgressIters.replace('{cur}', String(prog.current)).replace('{target}', String(prog.target));
        kpiStageSub = T.detailStageProgressBudget + (recon ? '' : ' · ' + T.detailRemainingUnknown);
      } else if (recon && job.iterations_completed != null) {
        kpiStageSub = T.jobIterations + ': ' + job.iterations_completed + (job.iterations_budget != null ? ' / ' + job.iterations_budget : '') + ' · ' + T.jobFinalOnlyShort;
      } else if (job.iterations_completed != null && (job.status === 'completed' || job.status === 'completed_with_warnings' || failed)) {
        kpiStageSub = T.jobIterations + ': ' + job.iterations_completed + (job.iterations_budget != null ? ' / ' + job.iterations_budget : '') + ' · ' + T.detailStageProgressBudget;
      }
      let kpiHeartbeatValue = T.detailHeartbeatMissing;
      let kpiHeartbeatSub = T.detailHeartbeatMissingNote;
      if (job.status === 'running') {
        if (hb.state === 'fresh') {
          kpiHeartbeatValue = T.detailHeartbeatFresh.replace('{age}', fmtAge(hb.age_s, T));
          kpiHeartbeatSub = T.detailHeartbeatInterval.replace('{n}', String(hb.stale_after_s || 90)) + ' · ' + T.detailHeartbeatNoAt + ' ' + fmtClock(hb.at);
        } else if (hb.state === 'stale') {
          kpiHeartbeatValue = T.detailHeartbeatStale.replace('{age}', fmtAge(hb.age_s, T));
          kpiHeartbeatSub = T.detailHeartbeatStaleNote.replace('{stale}', String(hb.stale_after_s || 90));
        }
      } else {
        kpiHeartbeatValue = job.finished_at ? T.jobFinished + ' ' + fmtClock(job.finished_at) : (recon ? T.stNotRun : T.detailHeartbeatMissing);
        kpiHeartbeatSub = recon ? T.detailFinalOnlyNote : (job.updated_at ? T.jobUpdated + ' ' + fmtClock(job.updated_at) : T.detailHeartbeatMissingNote);
      }

      const copySummaryText = () => {
        const parts = [
          publicScrubText(job.study_title || job.job_id) + ' [' + publicScrubText(job.job_id || '') + ']',
          T.tasksEyebrow + ': ' + st.label,
          T.detailOutcomeTitle + ': ' + gradeText,
          T.detailGoalPrefix + (publicScrubText(job.goal_summary || (plan && plan.goal)) || '—'),
          T.detailKpiCase + ': ' + (cp.completed ?? '—') + '/' + (cp.total ?? '—') + ' · ' + T.detailKpiStage + ': ' + stageName,
          recon ? T.detailFinalOnlyBanner : T.detailKpiElapsed + ': ' + fmtDuration(job.elapsed_s),
          T.detailOutcomeNotValidation,
        ];
        return parts.join('\n');
      };

      /* Verdict hero: process state and evidence grade stay separate; green only for strictConvergedJob. */
      let vTone = 'neutral', vKicker = st.label, vTitle = st.label, vDesc = st.desc, panelKind = 'grade', panelTitle = gradeText;
      let useItems = [];
      const stepCur = (prog.kind === 'determinate' && prog.current != null) ? prog.current : job.iterations_completed;
      const stepTotal = (prog.kind === 'determinate' && prog.target > 0) ? prog.target : job.iterations_budget;
      if (failed) {
        vTone = 'danger'; panelKind = 'fail';
        vKicker = failedCleanup ? T.jobNotPassedCleanup : T.jobNotPassedInterrupted;
        vTitle = errorText || T.stFailed;
        vDesc = (failedCleanup ? T.jobCleanupNeedConfirm + ' · ' : '') + T.stFailedDesc;
        panelTitle = T.stFailed;
        useItems = [
          { t: 'neutral', label: T.detailWhatHappened, text: errorText + (err && err.technical_stage ? ' · ' + err.technical_stage : '') },
          { t: 'bad', label: T.detailWhatDidNotHappen, text: T.stFailedDesc },
        ];
      } else if (cancelled) {
        vTone = 'danger'; panelKind = 'fail'; vKicker = T.stCancelled; vTitle = T.stCancelled; vDesc = T.stCancelledDesc; panelTitle = T.stCancelled;
        useItems = [{ t: 'neutral', label: T.detailWhatHappened, text: T.stCancelledDesc }];
      } else if (unknownState) {
        vTone = 'warn'; vKicker = T.stUnknown; vTitle = T.stUnknown; vDesc = T.stUnknownDesc; panelTitle = T.stUnknown;
        useItems = [{ t: 'neutral', label: T.liveCannotJudge, text: T.stUnknownDesc }];
      } else if (diag) {
        vTone = 'warn';
        vKicker = zh ? '流程结束 · 仅诊断证据' : 'Flow ended · diagnostic evidence only';
        vTitle = T.jobDiagVerdict; vDesc = T.detailDiagnosticNote; panelTitle = gradeText;
        useItems = [
          { t: 'good', label: T.detailOutcomeCanUse, text: outcomeCan },
          { t: 'bad', label: T.detailOutcomeCannotUse, text: outcomeCannot },
        ];
      } else if (job.status === 'running') {
        panelKind = 'live';
        if (hb.state === 'fresh') { vTone = 'run'; vKicker = T.liveBadgeLive + ' · ' + T.stRunning; panelTitle = T.liveBadgeUnconverged; }
        else if (hb.state === 'stale') { vTone = 'warn'; vKicker = T.stUnknown; panelTitle = T.stUnknown; }
        else { vTone = 'neutral'; vKicker = T.stRunning; panelTitle = T.jobHeartbeatMissing; }
        const doneTxt = stepCur != null ? String(stepCur) : '—';
        vTitle = zh
          ? ('还在计算：' + (stepTotal ? stepTotal + ' 步里已完成 ' + doneTxt + ' 步' : '已上报迭代 ' + doneTxt + ' 步') + (hb.state === 'fresh' && hb.age_s != null ? '，' + fmtAge(hb.age_s, T) + '前还有心跳。' : '。'))
          : ('Still computing: ' + doneTxt + (stepTotal ? ' of ' + stepTotal + ' steps done' : ' step(s) reported') + (hb.state === 'fresh' && hb.age_s != null ? ', heartbeat ' + fmtAge(hb.age_s, T) + ' ago.' : '.'));
        vDesc = hb.state === 'stale' ? T.detailHeartbeatStaleNote.replace('{stale}', String(hb.stale_after_s || 90)) : (st.desc + ' ' + (zh ? '页面只展示已上报的阶段与采样，不补点、不预测完成时间。' : 'Only reported stages and samples are shown; no points or ETAs are invented.'));
        useItems = [
          { t: 'good', label: T.liveCanConfirm, text: T.liveCanConfirmText },
          { t: 'bad', label: T.liveCannotJudge, text: T.liveCannotJudgeText },
        ];
      } else if (job.status === 'pending_approval' || job.status === 'queued') {
        vTone = 'neutral'; vKicker = job.status === 'queued' ? T.stQueued : T.stPendingApproval; vTitle = st.label; vDesc = st.desc; panelTitle = st.label;
        useItems = [{ t: 'neutral', label: T.liveCanConfirm, text: st.desc }];
      } else if (strict) {
        vTone = 'ok'; panelKind = 'ok'; vKicker = T.detailRunStateOk; vTitle = T.stConverged; vDesc = T.stCompletedDesc; panelTitle = gradeText;
        useItems = [
          { t: 'good', label: T.detailOutcomeCanUse, text: outcomeCan },
          { t: 'bad', label: T.detailOutcomeCannotUse, text: outcomeCannot },
        ];
      } else if (job.status === 'completed' || job.status === 'completed_with_warnings') {
        vTone = 'warn'; vKicker = st.label; vTitle = st.label; vDesc = st.desc; panelTitle = gradeText;
        useItems = [
          { t: 'good', label: T.detailOutcomeCanUse, text: outcomeCan },
          { t: 'bad', label: T.detailOutcomeCannotUse, text: outcomeCannot },
        ];
      } else {
        vTone = st.tone === 'run' ? 'run' : (st.tone === 'danger' ? 'danger' : (st.tone === 'warn' ? 'warn' : (st.tone === 'ok' ? 'ok' : 'neutral')));
        vKicker = st.label; panelTitle = gradeText;
      }
      const gpScope = diag ? T.jobDiagOnly : (strict ? (zh ? '严格收敛；仍须人工复核适用范围' : 'Strictly converged; manual scope review still required') : (job.status === 'running' ? (zh ? '仅实时观测，未作最终判定' : 'Live observation only; no final outcome yet') : (failed ? T.jobResultUnavailable : gradeText)));
      const gpStats = [
        { label: T.gradePanelClaim, value: outcome.convergence_claimed === true ? (zh ? '是（仍需人工复核）' : 'yes (manual review still required)') : (zh ? '否 / 未声明' : 'no / not claimed') },
        { label: T.detailKpiCase, value: kpiCaseValue },
        { label: T.gradePanelLevel, value: verificationLevelLabel(verificationRaw, T), raw: verificationRaw || undefined, wide: true },
        { label: T.gradePanelScope, value: gpScope, wide: true },
      ];
      const heroIcon = vTone === 'danger' ? '×' : (vTone === 'ok' ? '✓' : (vTone === 'run' ? '●' : '▲'));
      const hero = h('section', { className: 'cfdwb-verdict tone-' + vTone, 'aria-labelledby': 'cfdwb-verdict-title', 'data-help': 'status' },
        h('div', { className: 'cfdwb-verdict-main' },
          h('div', { className: 'cfdwb-verdict-kicker' }, h('span', { className: 'k-ico', 'aria-hidden': true }, heroIcon), h('span', null, vKicker)),
          h('h2', { id: 'cfdwb-verdict-title', className: 'cfdwb-verdict-title' }, vTitle),
          h('p', { className: 'cfdwb-verdict-desc' }, vDesc),
          useItems.length ? h('div', { className: 'cfdwb-use-grid' }, useItems.map((u, i) => h('div', { key: i, className: 'cfdwb-use ' + (u.t === 'good' ? '' : (u.t === 'bad' ? 'bad' : 'neutral')) },
            h('div', { className: 'cfdwb-use-label' }, h('span', { 'aria-hidden': true }, u.t === 'good' ? '✓' : (u.t === 'bad' ? '✕' : '•')), h('span', null, u.label)),
            h('div', { className: 'cfdwb-use-text' }, u.text)))) : null),
        h('aside', { className: 'cfdwb-gradepanel ' + panelKind, 'aria-label': runningLive ? T.livePanelKicker : T.gradePanelKicker },
          h('div', { className: 'cfdwb-grade-kicker' }, runningLive ? T.livePanelKicker : T.gradePanelKicker),
          h('div', { className: 'cfdwb-grade-title' }, panelTitle),
          h('div', { className: 'cfdwb-grade-stats' }, gpStats.map((g, i) => h('div', { key: i, className: 'cfdwb-grade-stat' + (g.wide ? ' wide' : '') },
            h('div', { className: 'cfdwb-grade-stat-label' }, g.label), h('div', { className: 'cfdwb-grade-stat-value', 'data-raw': g.raw || undefined }, g.value)))),
          h('div', { className: 'cfdwb-grade-foot' }, runningLive ? T.livePanelFoot : T.gradePanelFoot)));

      const nextActions = (err && Array.isArray(err.next_action_keys) && err.next_action_keys.length) ? err.next_action_keys : ['copy_error', 'ask_assistant', 'reauthorize_new_job', 'check_evidence'];
      const errorPanel = (failed || cancelled || err) ? h('section', { className: 'cfdwb-card', style: { borderColor: 'var(--cfd-red-line)' }, role: failed ? 'alert' : undefined },
        h('div', { className: 'cfdwb-card-head' },
          h('h3', { className: 'cfdwb-card-title' }, h(Icon, { name: 'alert', size: 17 }), h('span', null, failed ? T.detailFailureTitle : (cancelled ? T.stCancelled : T.detailFailureTitle))),
          h('span', { className: 'cfdwb-jobs-badge danger cfdwb-jobs-mono' }, publicScrubText((err && err.code) || job.status))),
        h('div', { style: { fontSize: '14px', fontWeight: 650, lineHeight: '1.65', marginBottom: '8px' } }, failed ? errorText : (cancelled ? T.stCancelledDesc : errorText)),
        err ? h('dl', { className: 'cfdwb-jobs-kv' },
          err.technical_stage ? h(React.Fragment, null, h('dt', null, T.detailErrorCode), h('dd', { className: 'cfdwb-jobs-mono' }, publicScrubText((err.code || '') + ' · ' + err.technical_stage))) : null) : null,
        err && Array.isArray(err.what_did_not_happen) && err.what_did_not_happen.length ? h('div', { style: { marginTop: '8px' } },
          h('div', { className: 'cfdwb-jobs-h4' }, T.detailWhatDidNotHappen),
          h('div', { className: 'cfdwb-chipset' }, err.what_did_not_happen.map((sid, i) => h('span', { key: sid + i, className: 'cfdwb-jobs-opchip' }, jobStageLabel(T, { id: sid }))))) : null,
        h('div', { className: 'cfdwb-jobs-h4' }, T.detailNextSteps),
        h('ol', { className: 'cfdwb-jobs-nextsteps' }, nextActions.map((k, i) => h('li', { key: k + i }, T['nextAction_' + k] || T.nextAction_check_evidence))),
        h('div', { style: { marginTop: '10px', display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' } },
          h(CopyButton, { text: copySummaryText(), label: T.detailCopyError, T, small: true }),
          h('span', { className: 'cfdwb-jobs-muted' }, T.detailNoRetryButtons))) : null;

      const nextText = copySummaryText();
      const nextBand = h('section', { className: 'cfdwb-next', 'aria-labelledby': 'cfdwb-next-title', 'data-help': 'reportExport' },
        h('div', { className: 'cfdwb-next-main' },
          h('div', { className: 'cfdwb-next-kicker' }, h(Icon, { name: 'copy', size: 14 }), h('span', null, T.footerTitle)),
          h('h2', { id: 'cfdwb-next-title', className: 'cfdwb-next-title' }, T.nextChatTitle),
          h('p', { className: 'cfdwb-next-desc' }, T.nextChatDesc)),
        h('div', { className: 'cfdwb-next-side' },
          h('div', { className: 'cfdwb-next-quote' }, nextText),
          h('div', { className: 'cfdwb-next-actions' },
            h(CopyButton, { text: nextText, label: T.nextChatCopy, T }),
            h('span', { className: 'cfdwb-next-hint' }, T.nextChatHint))));

      /* KPI strip */
      const kpiStrip = h('div', { className: 'cfdwb-kpi-strip' },
        h('div', { className: 'cfdwb-kpi', 'data-help': 'progress' },
          h('span', { className: 'kpi-label' }, T.detailKpiCase),
          h('span', { className: 'kpi-value kpi-big' }, kpiCaseValue + ' ' + T.detailCasesUnit),
          h('span', { className: 'kpi-sub' }, T.detailCasesDone + ' ' + (cp.completed ?? '—') + ' · ' + T.detailCasesRunning + ' ' + (cp.running ?? '—') + ' · ' + T.detailCasesPending + ' ' + (cp.pending ?? '—') + ' · ' + T.detailCasesFailed + ' ' + (cp.failed ?? '—'))),
        h('div', { className: 'cfdwb-kpi', 'data-help': 'progress' },
          h('span', { className: 'kpi-label' }, T.detailKpiStage),
          h('span', { className: 'kpi-value' }, kpiStageValue),
          h('span', { className: 'kpi-sub' }, kpiStageSub)),
        h('div', { className: 'cfdwb-kpi', 'data-help': 'progress' },
          h('span', { className: 'kpi-label' }, T.detailKpiElapsed),
          h('span', { className: 'kpi-value kpi-big' }, fmtDuration(job.elapsed_s)),
          h('span', { className: 'kpi-sub' }, T.detailRemainingUnknown)),
        h('div', { className: 'cfdwb-kpi', 'data-help': 'heartbeat' },
          h('span', { className: 'kpi-label' }, T.detailKpiHeartbeat),
          h('span', { className: 'kpi-value' }, kpiHeartbeatValue),
          h('span', { className: 'kpi-sub' }, kpiHeartbeatSub)));

      /* Live results / metrics card */
      const residualKeys = residualKeysOf(residuals);
      const maxPts = residualKeys.reduce((m, k) => {
        const info = residualInfoFor(residuals, k);
        const samples = (residuals.samples && typeof residuals.samples === 'object') ? residuals.samples : {};
        const arr = samples[info.eq];
        return Math.max(m, Array.isArray(arr) ? arr.length : 0);
      }, 0);
      const forceSeries = seriesFromSamples(forces.samples, 'force');
      let forceS = forceSeries;
      if (!forceS.length && forces.available) { const v = vecX(forces.net != null ? forces.net : forces.latest); if (v != null) forceS = [{ i: null, v }]; }
      const momentSeries = seriesFromSamples(moments.samples, 'moment');
      let momentS = momentSeries;
      if (!momentS.length && moments.available) { const v = vecX(moments.net != null ? moments.net : moments.latest); if (v != null) momentS = [{ i: null, v }]; }
      let coefS = seriesFromSamples(forces.samples, 'coef');
      if (!coefS.length && forces.available) { const v = coefValue(forces); if (v != null) coefS = [{ i: null, v }]; }
      const hasTrendData = !recon && (forceSeries.length > 0 || momentSeries.length > 0 || coefS.length > 0);
      const forceHist = !recon ? forceHistorySeries(forces) : { panels: [], hasTime: false, count: 0 };
      const forceHistPts = forceHist.panels.reduce((m, p) => Math.max(m, p.pts.length), 0);
      const fieldHist = fieldHistorySeries(fields);
      const fieldHistPts = fieldHist.panels.reduce((m, p) => Math.max(m, p.pts.length), 0);
      const showFieldsBlock = !recon || !!(fields.available || fieldHist.panels.length ||
        (Array.isArray(fields.probes) && fields.probes.length) || (Array.isArray(fields.variables) && fields.variables.length));
      const trendCards = hasTrendData ? [
        h(TrendCard, { key: 'force', T, kind: 'force', label: T.trendForce, series: forceS, unit: 'N' }),
        h(TrendCard, { key: 'moment', T, kind: 'moment', label: T.trendMoment, series: momentS, unit: 'N·m' }),
        h(TrendCard, { key: 'coef', T, kind: 'coef', label: T.trendCoef, series: coefS, unit: '' }),
      ] : null;
      let trendCol = null;
      if (runningLive) {
        trendCol = h('div', { className: 'cfdwb-live-col' },
          h('h4', { className: 'cfdwb-live-col-title' }, T.liveTrendTitle),
          hasTrendData ? h(React.Fragment, null, h('div', { className: 'cfdwb-trend-grid' }, trendCards), h('div', { className: 'cfdwb-live-trend-note' }, T.liveTrendNote)) : h('div', { className: 'cfdwb-live-empty' }, T.liveTrendEmpty));
      } else if (hasTrendData) {
        trendCol = h('div', { className: 'cfdwb-live-col' },
          h('h4', { className: 'cfdwb-live-col-title' }, T.liveTrendTitle, h('span', { className: 'frozen-tag' }, T.liveFrozenNote)),
          h('div', { className: 'cfdwb-trend-grid' }, trendCards),
          h('div', { className: 'cfdwb-live-trend-note' }, T.liveTrendNote));
      }
      let residualBlock;
      if (recon) {
        residualBlock = h('div', { className: 'cfdwb-live-empty', role: 'status' }, T.detailResidualsFinalOnly);
      } else if (!residuals.available) {
        residualBlock = h('div', { className: 'cfdwb-live-empty', role: 'status' }, runningLive ? T.liveNoStepData : (T.detailResidualsUnavailable + ' ' + T.detailResidualsWaiting.replace('{n}', '0')));
      } else if (maxPts >= 2) {
        residualBlock = h(ResidualChartV2, { T, residuals, progress: prog, running: runningLive });
      } else {
        residualBlock = h('div', { className: 'cfdwb-live-empty', role: 'status' }, T.detailResidualsWaiting.replace('{n}', String(maxPts)));
      }
      const residualMeta = (!recon && residuals.available) ? (T.detailResidualsSource + ': ' + (residuals.source || '—') + ' · ' + T.detailResidualsSamples + ': ' + maxPts + ' · ' + T.detailResidualsNote) : '';
      const fmtVec = (v) => {
        if (v == null) return ''; if (typeof v !== 'object') return String(v);
        const entries = Object.entries(v).filter(([k, val]) => val != null && typeof val !== 'object');
        return entries.slice(0, 3).map(([k, val]) => k + '=' + (typeof val === 'number' && isFinite(val) ? Number(val).toPrecision(4) : String(val))).join(', ') || '—';
      };
      const forceNode = (forces.net && typeof forces.net === 'object') ? forces.net : {};
      const momentNode = (moments.net && typeof moments.net === 'object') ? moments.net : {};
      const fvRaw = forceNode.net_total != null ? forceNode.net_total : (forceNode.vector != null ? forceNode.vector : ((forceNode.x != null || forceNode.X != null) ? forceNode : null));
      const mvRaw = momentNode.net_total_moment != null ? momentNode.net_total_moment : (momentNode.net_moment != null ? momentNode.net_moment : (momentNode.vector != null ? momentNode.vector : ((momentNode.x != null || momentNode.X != null) ? momentNode : null)));
      const fv = Array.isArray(fvRaw) ? { x: fvRaw[0], y: fvRaw[1], z: fvRaw[2] } : fvRaw;
      const mv = Array.isArray(mvRaw) ? { x: mvRaw[0], y: mvRaw[1], z: mvRaw[2] } : mvRaw;
      const forceParts = [];
      if (forces.available) {
        const clv = forces.cl != null ? forces.cl : forceNode.CL;
        const cdv = forces.cd != null ? forces.cd : forceNode.CD;
        if (clv != null) forceParts.push(T.detailForcesCL + '=' + Number(clv).toPrecision(4));
        if (cdv != null) forceParts.push(T.detailForcesCD + '=' + Number(cdv).toPrecision(4));
        if (fv && typeof fv === 'object') forceParts.push((zh ? '合力向量 (Fx, Fy, Fz) = ' : 'Net force (Fx,Fy,Fz) = ') + fmtVec(fv));
        if (moments.available && mv && typeof mv === 'object') forceParts.push((zh ? '力矩向量 (Mx, My, Mz) = ' : 'Net moment (Mx,My,Mz) = ') + fmtVec(mv));
      }
      const forcesComplete = !!(forces.forces_complete || moments.moments_complete || forceNode.forces_complete || momentNode.moments_complete || (fv && mv));
      const forcesBlock = forces.available || moments.available
        ? h('div', null,
          recon ? h('div', { className: 'cfdwb-jobs-muted', style: { marginBottom: '5px' } }, T.detailForcesFinalOnly) : null,
          h('div', { className: 'cfdwb-chipset' }, forceParts.length ? forceParts.map((x, i) => h('span', { key: i, className: 'cfdwb-jobs-opchip' }, x)) : h('span', { className: 'cfdwb-jobs-muted' }, T.detailNoData)),
          h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '6px' }, 'data-reason': forceReasonRaw || momentReasonRaw || undefined },
            (forcesComplete ? T.detailForcesComplete : T.detailForcesIncomplete) +
            (!forcesComplete && forces.available && !moments.available ? ' · ' + (T.detailMomentsMissing || friendlyReasonText(momentReasonRaw, T)) : '')))
        : h('div', { className: 'cfdwb-live-empty', role: 'status', 'data-reason': forceReasonRaw || undefined },
            T.detailForcesUnavailable + ' ' + T.detailForcesNotExtracted + (forceReasonRaw ? ' (' + friendlyReasonText(forceReasonRaw, T) + ')' : ''));
      const liveIntro = runningLive
        ? (stepTotal ? T.liveFrameIntro.replace('{done}', String(stepCur != null ? stepCur : '—')).replace('{total}', String(stepTotal)) : T.liveFrameIntroNoTotal.replace('{done}', String(stepCur != null ? stepCur : '—')))
        : '';
      const liveNotice = runningLive
        ? (stepTotal ? T.liveNoticeSteps.replace('{done}', String(stepCur != null ? stepCur : '—')).replace('{total}', String(stepTotal)) : T.liveNotice)
        : '';
      const fieldsBlock = showFieldsBlock ? h('div', { className: 'cfdwb-field-watch-block', 'data-help': 'fieldWatch' },
        h('h4', { className: 'cfdwb-live-col-title' }, T.detailFieldsTitle,
          (!runningLive && fieldHistPts >= 1) ? h('span', { className: 'frozen-tag' }, T.liveFrozenNote) : null),
        h(FieldWatchPanel, { T, fields, running: runningLive }),
        fieldHistPts >= 2 ? h('div', { className: 'cfdwb-chart-caption' },
          T.detailFieldsSource + ': ' + (fields.source || '—') + ' · ' + T.detailFieldsSamples + ': ' + fieldHistPts +
          ' · ' + T.detailFieldsNote +
          (fields.sampling_source ? ' · ' + T.detailFieldsSamplingSource + ': ' + fields.sampling_source : '')) : null) : null;
      const metricsCard = h('section', { className: 'cfdwb-card cfdwb-live-panel' + (runningLive ? ' is-live' : ''), 'data-help': 'convergence' },
        h('div', { className: 'cfdwb-live-head' },
          h('h3', { className: 'cfdwb-live-title' }, h('span', { className: 'lt-ico', 'aria-hidden': true }, h(Icon, { name: 'activity', size: 16 })), h('span', null, runningLive ? T.liveResultsTitle : T.detailMetricsTitle)),
          h('div', { className: 'cfdwb-live-badges' },
            runningLive ? h('span', { className: 'cfdwb-jobs-pill warn' }, h('span', { className: 'ico', 'aria-hidden': true }, '▲'), T.liveBadgeUnconverged) : null,
            runningLive ? h('span', { className: 'cfdwb-jobs-pill violet' }, T.liveBadgeInstant) : null,
            runningLive && hb.state === 'fresh' ? h('span', { className: 'cfdwb-jobs-pill pass' }, h('span', { className: 'ico', 'aria-hidden': true }, '●'), T.liveBadgeLive) : null,
            !runningLive && !recon ? h('span', { className: 'cfdwb-jobs-pill neutral' }, T.liveFrozenNote) : null)),
        runningLive ? h('p', { className: 'cfdwb-live-intro' }, liveIntro) : null,
        detailFocus ? h('div', { className: 'cfdwb-detail-focus', 'data-detail-focus': 'true' },
          h(FocusArea, { focus: detailFocus, jobId: job.job_id || jobId, T, onFocusChanged })) : null,
        h('div', { className: 'cfdwb-live-grid' + (trendCol ? '' : ' single') },
          h('div', { className: 'cfdwb-live-col' },
            h('h4', { className: 'cfdwb-live-col-title' }, runningLive ? T.liveResidualTitle : T.detailResidualsTitle,
              (!runningLive && !recon && maxPts >= 2) ? h('span', { className: 'frozen-tag' }, T.liveFrozenNote) : null),
            residualBlock,
            residualMeta ? h('div', { className: 'cfdwb-chart-caption' }, residualMeta) : null,
            residualChips(T, residuals),
            recon ? null : h('div', { className: 'cfdwb-force-history-block' },
              h('h4', { className: 'cfdwb-live-col-title' }, T.detailForceHistoryTitle,
                (!runningLive && forceHistPts >= 2) ? h('span', { className: 'frozen-tag' }, T.liveFrozenNote) : null),
              h(ForceHistoryChart, { T, forces, running: runningLive }),
              forceHistPts >= 2 ? h('div', { className: 'cfdwb-chart-caption' },
                T.detailResidualsSource + ': ' + (forces.source || '—') + ' · ' + T.detailResidualsSamples + ': ' + forceHistPts + ' · ' + T.detailForceHistoryNote
                + (forceHist.panels.length && forceHist.panels[0].key !== 'CD' ? ' · ' + T.detailForceHistoryFallbackNote : '')) : null)),
          trendCol),
        fieldsBlock,
        h('div', { className: 'cfdwb-field-slices-block', 'data-field-slices-block': 'true' },
          h(FieldSlicesPanel, { fieldSlices, jobId: job.job_id || jobId, T, solver: jobSolverOf(job) })),
        h('div', { className: 'cfdwb-force-block' }, h('h4', { className: 'cfdwb-jobs-h4' }, T.detailForcesTitle), forcesBlock),
        runningLive ? h('div', { className: 'cfdwb-live-notice', role: 'status' }, h('span', { className: 'ln-ico', 'aria-hidden': true }, '▲'), h('span', null, liveNotice)) : null);

      /* Side cards */
      const planLimits = Array.isArray(plan.limitations) ? plan.limitations : [];
      const fmtPlanBudget = (b) => {
        if (!b || typeof b !== 'object') return '—';
        const parts = [];
        if (b.iterations_per_case != null) parts.push((zh ? '每工况迭代上限 ' : 'Iterations/case ') + b.iterations_per_case);
        if (b.processor_count != null) parts.push((zh ? '处理器 ' : 'Processors ') + b.processor_count);
        if (b.wall_clock_limit_s != null) parts.push((zh ? '耗时上限 ' : 'Wall-clock cap ') + b.wall_clock_limit_s + ' s');
        if (b.stop_on_convergence != null) parts.push(zh ? (b.stop_on_convergence ? '达标提前停止' : '不因达标提前停止') : (b.stop_on_convergence ? 'stop on convergence' : 'no early stop'));
        return parts.length ? parts.join(' · ') : '—';
      };
      const planCard = h('details', { className: 'cfdwb-card cfdwb-onb-fold-card', 'data-help': 'mesh', 'data-onb-fold': 'plan' },
        h('summary', { className: 'cfdwb-onb-fold-summary' },
          h('span', { className: 'cfdwb-onb-fold-title' }, h(Icon, { name: 'book', size: 16 }), ' ', T.detailPlanTitle),
          h('span', { className: 'cfdwb-onb-fold-line' }, routeShort(T, job) + ' · ' + onbClip(goalForDisplay.plain, 52)),
          h('span', { className: 'cfdwb-onb-fold-hint' }, h('span', { className: 'cfdwb-onb-hint-open' }, T.onbDetailsOpen), h('span', { className: 'cfdwb-onb-hint-close' }, T.onbDetailsClose))),
        h('div', { className: 'cfdwb-onb-fold-body' },
          h('dl', { className: 'cfdwb-jobs-kv' },
            h('dt', null, T.detailPlanGoal), h('dd', null, publicScrubText(scrubGoalTestTerms(plan.goal || job.goal_summary || '—', zh))),
            h('dt', null, T.detailPlanRoute), h('dd', null, routeShort(T, job)),
            h('dt', null, T.detailPlanMesh), h('dd', null, (publicScrubText((plan.mesh && plan.mesh.label) || (job.mesh && job.mesh.label)) || '—') + ((plan.mesh && plan.mesh.cells != null) ? ' · ' + plan.mesh.cells + ' cells' : '')),
            (plan.mesh && plan.mesh.sha256) ? h(React.Fragment, null, h('dt', null, T.detailPlanMeshSha), h('dd', null, h('span', { className: 'cfdwb-jobs-mono' }, shortHash(plan.mesh.sha256, 18)), ' ', h(CopyButton, { text: plan.mesh.sha256, label: T.copySha, T, small: true }))) : null,
            h('dt', null, T.detailPlanCases), h('dd', null, ((plan.cases && plan.cases.count) || cp.total || '—') + (plan.cases && Array.isArray(plan.cases.vary) && plan.cases.vary.length ? ' · ' + plan.cases.vary.map(publicScrubText).join(', ') : '')),
            h('dt', null, T.detailPlanBudget), h('dd', null, fmtPlanBudget(plan.budget)),
            h('dt', null, T.detailPlanApproval), h('dd', null, plan.approved && plan.approved.approved_at ? T.detailPlanApprovedAt.replace('{at}', fmtClock(plan.approved.approved_at)) : T.detailPlanApprovalUnknown)),
          planLimits.length ? h('details', { className: 'cfdwb-jobs-details' },
            h('summary', null, T.detailPlanLimitations + ' (' + planLimits.length + ')'),
            h('ul', { className: 'cfdwb-jobs-caveatlist' }, planLimits.slice(0, 40).map((lim, i) => h('li', { key: i }, publicScrubText(lim))))) : null));

      const outcomeCard = h('section', { className: 'cfdwb-card', 'data-help': 'usability' },
        h('h3', { className: 'cfdwb-card-title', style: { marginBottom: '9px' } }, h(Icon, { name: 'shield', size: 16 }), h('span', null, T.detailOutcomeTitle)),
        h('div', { className: 'cfdwb-jobs-row', style: { marginBottom: '8px' } }, h(StatusPill, { job, T })),
        h('div', { className: 'cfdwb-use', style: { marginBottom: '8px' } }, h('div', { className: 'cfdwb-use-label' }, h('span', { 'aria-hidden': true }, '✓'), h('span', null, T.detailOutcomeCanUse)), h('div', { className: 'cfdwb-use-text' }, outcomeCan)),
        h('div', { className: 'cfdwb-use bad', style: { marginBottom: '8px' } }, h('div', { className: 'cfdwb-use-label' }, h('span', { 'aria-hidden': true }, '✕'), h('span', null, T.detailOutcomeCannotUse)), h('div', { className: 'cfdwb-use-text' }, outcomeCannot)),
        h('div', { className: 'cfdwb-jobs-muted' }, outcomeDesc));

      const artifactStatusMap = { ready: T.detailArtifactsReady, pending: T.detailArtifactsPending, failed: T.detailArtifactsFailed };
      const artifactRows = artifacts.map((a, i) => {
        const stat = artifactStatusMap[a.status] || T.detailUnknownValue;
        const statTone = a.status === 'ready' ? 'pass' : (a.status === 'failed' ? 'danger' : 'neutral');
        return h('div', { key: (a.id || i) + '_' + i, className: 'cfdwb-jobs-artrow' },
          h('div', { className: 'cfdwb-jobs-artmeta' },
            h('div', { className: 'cfdwb-jobs-row' },
              h('span', { className: 'cfdwb-jobs-pill ' + statTone, style: { padding: '2px 8px', fontSize: '11.5px' } }, stat),
              h('strong', { style: { fontSize: '12.5px' } }, publicScrubText(a.label || a.id) || '—'),
              h('span', { className: 'cfdwb-jobs-muted' }, publicScrubText(a.kind) || 'other')),
            h('div', { className: 'cfdwb-jobs-muted cfdwb-jobs-mono' },
              (a.status === 'ready' ? T.detailBytes + ': ' + fmtBytes(a.bytes) : T.detailBytes + ': —') + ' · ' + T.detailSha + ': ' + shortHash(a.sha256, 16))),
          (a.status === 'ready' && a.sha256) ? h(CopyButton, { text: a.sha256, label: T.copySha, T, small: true }) : null);
      });
      const artifactsReadyCount = job.artifacts_summary && job.artifacts_summary.ready != null ? job.artifacts_summary.ready : 0;
      const artifactsPendingCount = job.artifacts_summary && job.artifacts_summary.pending != null ? job.artifacts_summary.pending : 0;
      const artifactsFailedCount = (job.artifacts_summary && job.artifacts_summary.failed) ? job.artifacts_summary.failed : 0;
      const artifactsCard = h('details', { className: 'cfdwb-card cfdwb-onb-fold-card', 'data-help': 'artifacts', 'data-onb-fold': 'artifacts' },
        h('summary', { className: 'cfdwb-onb-fold-summary' },
          h('span', { className: 'cfdwb-onb-fold-title' }, h(Icon, { name: 'cubebox', size: 16 }), ' ', T.detailArtifactsTitle),
          h('span', { className: 'cfdwb-onb-fold-line' }, artifactsReadyCount + ' ' + T.detailArtifactsReady + ' · ' + artifactsPendingCount + ' ' + T.detailArtifactsPending + (artifactsFailedCount ? ' · ' + artifactsFailedCount + ' ' + T.detailArtifactsFailed : '')),
          h('span', { className: 'cfdwb-onb-fold-hint' }, h('span', { className: 'cfdwb-onb-hint-open' }, T.onbDetailsOpen), h('span', { className: 'cfdwb-onb-hint-close' }, T.onbDetailsClose))),
        h('div', { className: 'cfdwb-onb-fold-body' },
          artifactRows.length ? artifactRows : h('div', { className: 'cfdwb-jobs-muted' }, T.detailArtifactsNone),
          h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '8px' } }, T.detailArtifactsNote)));

      const cleanupPass = cleanup.status === 'done' || cleanup.cleanup_ok === true;
      const cleanupTone = cleanupPass ? 'ok' : ((cleanup.cleanup_ok === false || cleanup.status === 'failed') ? 'danger' : 'neutral');
      const cleanupLabel = cleanupTone === 'ok' ? T.detailCleanupDone : (cleanupTone === 'danger' ? T.detailCleanupNeed : T.detailCleanupPending);
      const cleanupCard = h('details', { className: 'cfdwb-card cfdwb-onb-fold-card', 'data-help': 'archive', 'data-onb-fold': 'cleanup', open: cleanupTone === 'danger' ? true : undefined },
        h('summary', { className: 'cfdwb-onb-fold-summary' },
          h('span', { className: 'cfdwb-onb-fold-title' }, h(Icon, { name: 'check', size: 16 }), ' ', T.detailCleanupTitle),
          h('span', { className: 'cfdwb-onb-fold-line' }, cleanupLabel),
          h('span', { className: 'cfdwb-onb-fold-hint' }, h('span', { className: 'cfdwb-onb-hint-open' }, T.onbDetailsOpen), h('span', { className: 'cfdwb-onb-hint-close' }, T.onbDetailsClose))),
        h('div', { className: 'cfdwb-onb-fold-body' },
          h('dl', { className: 'cfdwb-jobs-kv' },
            h('dt', null, T.detailCleanupOk), h('dd', null, cleanup.cleanup_ok === true ? 'true' : (cleanup.cleanup_ok === false ? T.detailCleanupNotOk : '—')),
            h('dt', null, zh ? '残留条目' : 'Residue items'), h('dd', null, T.detailCleanupResidue.replace('{n}', String(cleanup.residue_count != null ? cleanup.residue_count : '—'))),
            cleanup.note ? h(React.Fragment, null, h('dt', null, 'note'), h('dd', null, publicScrubText(cleanup.note))) : null)));

      const reportMap = { not_requested: T.detailReportNotRequested, queued: T.detailReportQueued, running: T.detailReportRunning, completed: T.detailReportCompleted, failed: T.detailReportFailed };
      const reportStatus = reportMap[report.status] || T.detailReportNotRequested;
      const reportCard = h('details', { className: 'cfdwb-card cfdwb-onb-fold-card', 'data-help': 'reportExport', 'data-onb-fold': 'report', open: (report.status === 'failed' || !!report.error) ? true : undefined },
        h('summary', { className: 'cfdwb-onb-fold-summary' },
          h('span', { className: 'cfdwb-onb-fold-title' }, h(Icon, { name: 'file', size: 16 }), ' ', T.detailReportTitle),
          h('span', { className: 'cfdwb-onb-fold-line' }, reportStatus),
          h('span', { className: 'cfdwb-onb-fold-hint' }, h('span', { className: 'cfdwb-onb-hint-open' }, T.onbDetailsOpen), h('span', { className: 'cfdwb-onb-hint-close' }, T.onbDetailsClose))),
        h('div', { className: 'cfdwb-onb-fold-body' },
          report.error ? h('div', { className: 'cfdwb-jobs-warnbox' }, publicScrubText(report.error)) : null,
          h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: report.error ? '6px' : 0 } }, T.detailReportIndependent)));

      const heartbeatCard = runningLive ? h('section', { className: 'cfdwb-card' },
        h('h3', { className: 'cfdwb-card-title', style: { marginBottom: '9px' } }, h(Icon, { name: 'pulse', size: 16 }), h('span', null, T.hbTitle)),
        h('div', { className: 'cfdwb-jobs-row', style: { marginBottom: '7px' } },
          h('span', { className: 'cfdwb-jobs-pill ' + (hb.state === 'fresh' ? 'pass' : (hb.state === 'stale' ? 'warn' : 'neutral')) },
            h('span', { className: 'ico', 'aria-hidden': true }, hb.state === 'fresh' ? '●' : (hb.state === 'stale' ? '?' : '○')),
            hb.state === 'fresh' ? T.detailHeartbeatFresh.replace('{age}', fmtAge(hb.age_s, T)) : (hb.state === 'stale' ? T.detailHeartbeatStale.replace('{age}', fmtAge(hb.age_s, T)) : T.detailHeartbeatMissing))),
        h('dl', { className: 'cfdwb-jobs-kv' },
          h('dt', null, T.detailHeartbeatNoAt), h('dd', null, fmtClock(hb.at)),
          h('dt', null, T.detailKpiStage), h('dd', null, stageName),
          h('dt', null, T.detailKpiHeartbeat), h('dd', null, stepTotal ? T.detailStageProgressIters.replace('{cur}', String(stepCur != null ? stepCur : '—')).replace('{target}', String(stepTotal)) : (stepCur != null ? T.jobIterations + ': ' + stepCur : T.jobProgressUnreported))),
        h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '7px' } },
          hb.state === 'fresh' ? T.hbFreshHint : (hb.state === 'stale' ? T.hbStaleHint : T.hbMissingHint))) : null;

      /* Timeline */
      const timelineItems = stages.map((sg) => {
        const sid = sg.id || '';
        const isCur = stage && stage.id === sid;
        const sst = sg.status || 'not_run';
        const label = jobStageLabel(T, sg);
        const defaultDesc = T['stageDesc_' + sid] || (sst === 'not_run' ? T.detailNotRunStage : T.stageDesc_unknown);
        let desc = defaultDesc;
        if (sg.progress && sg.progress.kind === 'determinate' && sg.progress.target > 0) desc = T.detailStageProgressIters.replace('{cur}', String(sg.progress.current)).replace('{target}', String(sg.progress.target)) + ' · ' + T.detailStageProgressBudget;
        else if (sg.progress && sg.progress.kind === 'indeterminate') desc = T.stRunningStage;
        if (sg.plain_note && recon) desc = defaultDesc + ' · ' + T.detailReconstructedStageNote;
        const timeBits = [];
        if (sg.started_at) timeBits.push(fmtClock(sg.started_at));
        if (sg.duration_s != null) timeBits.push(fmtDuration(sg.duration_s));
        if (!sg.started_at && sg.duration_s == null) timeBits.push(jobStageStatus(T, sst));
        const inlineError = sst === 'failed' && err ? h('div', { className: 'st-error' }, errorText) : null;
        return h('li', { key: sid, className: 'cfdwb-jobs-stage st-' + sst + (isCur ? ' is-current' : '') + (sst === 'failed' ? ' is-failed' : '') },
          h('span', { className: 'st-ico' + (sst === 'running' ? ' cfdwb-jobs-pulse' : ''), 'aria-hidden': true }, stageIcon(sst)),
          h('div', { style: { minWidth: 0 } },
            h('div', { className: 'cfdwb-jobs-row' },
              h('span', { className: 'st-title' }, label),
              isCur ? h('span', { className: 'cfdwb-jobs-badge' }, T.detailTimelineCurrent) : null,
              sst !== 'done' && sst !== 'not_run' ? h('span', { className: 'cfdwb-jobs-badge' }, jobStageStatus(T, sst)) : null),
            h('div', { className: 'st-desc' }, desc),
            inlineError),
          h('div', { className: 'st-side' }, timeBits.filter(Boolean).join(' · ')));
      });
      const timelineCard = h('section', { className: 'cfdwb-card', 'data-help': 'progress' },
        h('div', { className: 'cfdwb-card-head' },
          h('h3', { className: 'cfdwb-card-title' }, h(Icon, { name: 'clock', size: 16 }), h('span', null, T.detailTimelineTitle)),
          recon ? h('span', { className: 'cfdwb-jobs-badge final' }, T.jobFinalOnlyShort) : null),
        timelineItems.length ? h('ol', { className: 'cfdwb-jobs-timeline' }, timelineItems) : h('div', { className: 'cfdwb-jobs-muted', role: 'status' }, T.detailNoStages));

      const studyProgressCard = (cp.total != null) ? h('section', { className: 'cfdwb-card', 'data-help': 'progress' },
        h('div', { className: 'cfdwb-card-head' },
          h('h3', { className: 'cfdwb-card-title' }, h(Icon, { name: 'cubebox', size: 16 }), h('span', null, T.detailStudyProgress.replace('{total}', String(cp.total != null ? cp.total : '—')))),
          h('span', { className: 'cfdwb-jobs-muted' }, T.detailCurrentCase + ': ' + (publicScrubText(job.case_label || job.case_id) || '—'))),
        h(SegmentBar, { cp, T }),
        h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '8px' } },
          T.detailCurrentCase + ': ' + (publicScrubText(job.case_label || job.case_id) || '—') + (stage.id ? ' · ' + stageName : '') + (recon ? ' · ' + T.jobFinalOnlyShort : ''))) : null;

      const helpCard = h('details', { className: 'cfdwb-card cfdwb-onb-fold-card', 'data-help': 'helpPanel', 'data-onb-fold': 'help' },
        h('summary', { className: 'cfdwb-onb-fold-summary' },
          h('span', { className: 'cfdwb-onb-fold-title' }, h(Icon, { name: 'info', size: 16 }), ' ', T.detailHelpTitle),
          h('span', { className: 'cfdwb-onb-fold-hint' }, h('span', { className: 'cfdwb-onb-hint-open' }, T.onbDetailsOpen), h('span', { className: 'cfdwb-onb-hint-close' }, T.onbDetailsClose))),
        h('div', { className: 'cfdwb-onb-fold-body' },
          h('ul', { className: 'cfdwb-jobs-caveatlist' },
            h('li', null, T.detailHelp1), h('li', null, T.detailHelp2), h('li', null, T.detailHelp3), h('li', null, T.detailHelp4))));

      const detailTier = jobPlainUseTier(job);
      const detailFaqA = detailTier === 'quant' ? T.onbDetailFaqAQuant : (detailTier === 'running' ? T.onbDetailFaqRun : (detailTier === 'trend' ? T.onbDetailFaqATrend : T.onbDetailFaqANone));
      const detailFaq = h('details', { className: 'cfdwb-onb-faq cfdwb-onb-faq-card', 'data-onb-faq': 'detail' },
        h('summary', null, T.onbDetailFaqQ),
        h('div', { className: 'cfdwb-onb-faq-a' }, detailFaqA));
      const headerBlock = h('div', { className: 'cfdwb-detail-head' },
        h('div', { className: 'cfdwb-detail-badges' },
          h(StatusPill, { job, T }),
          h('span', { className: 'cfdwb-jobs-badge route-b' }, routeShort(T, job)),
          recon ? h('span', { className: 'cfdwb-jobs-badge final' }, T.jobFinalOnly) : null,
          h('span', { className: 'cfdwb-jobs-muted cfdwb-jobs-mono' }, publicScrubText(job.job_id || jobId)),
          job.job_id ? h(CopyButton, { text: publicScrubText(job.job_id), label: T.copyJobId, T, small: true }) : null),
        h('h2', { className: 'cfdwb-detail-title' }, publicText(jobDisplayTitle(job, T))),
        h('p', { className: 'cfdwb-detail-goal' }, T.detailGoalPrefix + goalForDisplay.plain),
        goalForDisplay.changed ? h('details', { className: 'cfdwb-detail-goal-orig', 'data-goal-orig': 'true' },
          h('summary', null, T.goalOriginal || (zh ? '查看原文' : 'Show original')),
          h('p', null, goalForDisplay.original)) : null,
        h('p', { className: 'cfdwb-onb-plain', 'data-onb-plain': 'detail' }, jobPlainSummary(job, T)));

      return h('div', { className: 'cfdwb-jobs-shell', 'data-help': 'jobCard' },
        top,
        detailError && job ? h(Banner, { tone: 'stale', icon: '!', role: 'alert', title: T.tasksLoadErrorTitle },
          T.detailPollDisconnected.replace('{at}', lastDetailAt ? fmtClock(lastDetailAt.toISOString()) : fmtClock(job.updated_at)) + ' · ' + detailError) : null,
        headerBlock,
        hero,
        detailFaq,
        recon ? h(Banner, { tone: 'neutral', icon: 'i', title: T.detailFinalOnlyBanner }, T.detailFinalOnlyNote) : null,
        errorPanel,
        nextBand,
        kpiStrip,
        h('div', { className: 'cfdwb-detail-grid' },
          h('div', { className: 'cfdwb-detail-main' },
            metricsCard,
            studyProgressCard,
            timelineCard),
          h('aside', { className: 'cfdwb-detail-side' },
            heartbeatCard,
            planCard, outcomeCard, artifactsCard, cleanupCard, reportCard,
            postprocess && postprocess.status && postprocess.status !== 'not_run' ? h('section', { className: 'cfdwb-card', 'data-help': 'csvOffline' },
              h('h3', { className: 'cfdwb-card-title' }, h(Icon, { name: 'flask', size: 16 }), h('span', null, T.detailPostprocessTitle)),
              h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '6px' } }, T.detailPostprocessOther.replace('{s}', publicScrubText(postprocess.status)))) : null,
            helpCard)));
    }

    /* ---------- Knowledge maps: read-only UI adapters (consume /api/knowledge/maps) ---------- */
    const KM_EMPTY_UI = { query: '', kind: 'all', theme: 'all', status: 'all', routeId: '', step: 0, nodeId: '', edgeId: '', sub: 'network' };
    const KM_TONES = ['indigo', 'blue', 'slate', 'amber', 'sky', 'violet', 'cyan', 'sand', 'magenta', 'rose', 'teal', 'navy'];
    const KM_NODE_W = 150, KM_NODE_H = 88, KM_GAP_X = 34, KM_GAP_Y = 10, KM_HEAD_H = 42;
    function kmMapLabel(T, id, fallback) {
      return fallback ? publicScrubText(fallback) : T.kmMapGeneric;
    }
    function kmToneClass(tone) {
      const t = String(tone || 'slate');
      return 'cfdwb-km-tone-' + (KM_TONES.indexOf(t) >= 0 ? t : 'slate');
    }
    function kmShapeName(shape) {
      const s = String(shape || 'circle').replace(/[^A-Za-z0-9_-]/g, '');
      return s || 'circle';
    }
    function kmErrText(e, T) {
      const raw = e && e.message ? String(e.message) : String(e || '');
      if (!raw) return T.kmLoadError;
      if (/Failed to fetch|NetworkError|Load failed|fetch failed|TypeError|^HTTP \d{3}/i.test(raw)) return T.kmLoadError;
      const safe = publicScrubText(raw);
      return safe.length > 200 ? safe.slice(0, 199) + '…' : safe;
    }
    function KmSymbol({ symbol, shape, tone, small }) {
      return h('span', { className: 'cfdwb-km-symbol' + (small ? ' sm' : '') + ' ' + kmToneClass(tone) + ' shape-' + kmShapeName(shape), 'aria-hidden': true }, String(symbol || '·'));
    }
    function KmChipBadge({ symbol, shape, tone, children, title, amber }) {
      return h('span', { className: 'cfdwb-km-chip ' + (amber ? 'amber' : 'soft') + ' ' + kmToneClass(tone), title: title || undefined },
        symbol ? h(KmSymbol, { symbol, shape, tone, small: true }) : null,
        h('span', null, children));
    }
    function KmInlineSources({ T, paths }) {
      if (!Array.isArray(paths) || !paths.length) return null;
      return h('details', { className: 'cfdwb-jobs-details' },
        h('summary', null, T.kmSourcePaths + ' (' + paths.length + ')'),
        h('ul', { className: 'cfdwb-km-src-list' }, paths.map((p, i) => h('li', { key: i, className: 'cfdwb-km-src' }, String(p)))),
        h('div', { className: 'cfdwb-km-src-actions' },
          h(CopyButton, { text: paths.join('\n'), label: T.kmCopySources, T, small: true })));
    }
    function KmSourcePaths({ T, paths }) {
      const list = Array.isArray(paths) ? paths : [];
      return h('div', { className: 'cfdwb-km-section' },
        h('h4', { className: 'cfdwb-km-section-title' }, h(Icon, { name: 'file', size: 13 }), h('span', null, T.kmSourcePaths)),
        list.length
          ? h(React.Fragment, null,
              h('ul', { className: 'cfdwb-km-src-list' }, list.map((p, i) => h('li', { key: i, className: 'cfdwb-km-src' }, String(p)))),
              h('div', { className: 'cfdwb-km-src-actions' }, h(CopyButton, { text: list.join('\n'), label: T.kmCopySources, T, small: true })))
          : h('p', { className: 'cfdwb-km-note' }, T.kmNoSourcePaths));
    }
    function KmNodeLinks({ T, ids, nodeById, onSelectNode }) {
      const list = Array.isArray(ids) ? ids.filter(id => nodeById && nodeById[id]) : [];
      if (!list.length) return null;
      return h('div', { className: 'cfdwb-km-section' },
        h('h4', { className: 'cfdwb-km-section-title' }, T.kmTimelineNode),
        h('div', { className: 'cfdwb-km-node-links' }, list.map(id => h('button', {
          key: id, type: 'button', className: 'cfdwb-km-node-link', onClick: () => onSelectNode(id),
          title: T.kmRouteStepLocate,
        }, nodeById[id].label))));
    }
    function KmEdgeDetail({ T, edge, onClose }) {
      if (!edge) return null;
      const pending = edge.pending === true || edge.evidence_class === 'suggested';
      return h('section', { className: 'cfdwb-km-card cfdwb-km-detail-card', 'aria-label': T.kmDetailEdge },
        h('div', { className: 'cfdwb-km-detail-head' },
          h('div', { style: { minWidth: 0 } },
            h('div', { className: 'cfdwb-km-detail-label' }, T.kmDetailEdge),
            h('h3', { className: 'cfdwb-km-detail-title', style: { marginTop: '3px' } }, h(Icon, { name: 'activity', size: 17 }), h('span', null, edge.relation_label || edge.relation))),
          h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', onClick: onClose }, T.kmClearEdge)),
        h('div', { className: 'cfdwb-km-edge-card' + (pending ? ' pending' : '') },
          h('div', { className: 'cfdwb-km-edge-path' },
            h('span', { className: 'ep-node' }, edge.source_label || edge.source),
            h('span', { className: 'ep-arrow', 'aria-hidden': true }, '→'),
            h('span', { className: 'ep-node' }, edge.target_label || edge.target)),
          h('div', { className: 'cfdwb-km-chiprow' },
            h('span', { className: 'cfdwb-km-chip' }, (edge.relation_label || edge.relation) + ' · ' + edge.relation),
            h('span', { className: 'cfdwb-km-chip ' + (pending ? 'amber' : '') }, (pending ? '▲ ' : '✓ ') + (edge.evidence_label || edge.evidence_status)),
            pending ? h('span', { className: 'cfdwb-km-chip amber' }, T.kmPending) : null,
            h('span', { className: 'cfdwb-km-chip mono' }, 'edge: ' + edge.id)),
          pending ? h('div', { className: 'cfdwb-km-callout amber' }, edge.evidence_description || T.kmLegendDashed) : null,
          edge.relation_semantics ? h('p', { className: 'cfdwb-km-text' }, h('strong', null, T.kmRelationSemantics + '：'), edge.relation_semantics) : null),
        h('div', { className: 'cfdwb-km-section' },
          h('h4', { className: 'cfdwb-km-section-title' }, T.kmRationale),
          h('p', { className: 'cfdwb-km-text' }, edge.rationale ? edge.rationale : T.kmNoRationale)),
        h(KmSourcePaths, { T, paths: edge.source_paths }));
    }
    function KmNodeDetail({ T, node, data, nodeById, edgeSelId, onSelectEdge, onClearNode }) {
      if (!node) return null;
      const edges = Array.isArray(data.edges) ? data.edges : [];
      const incident = edges.filter(e => e.source === node.id || e.target === node.id);
      const pendingNode = node.status === 'suggested_unverified' || node.evidence_class === 'suggested';
      const zh = isZhDict(T);
      const idsText = ids => (Array.isArray(ids) ? ids : []).map(id => (nodeById[id] ? nodeById[id].label + ' (' + id + ')' : id)).join('；');
      const kvRows = [];
      if (node.period) kvRows.push([T.kmPeriod, node.period]);
      if (node.locator) kvRows.push([T.kmLocator, node.locator]);
      if (Array.isArray(node.pdf_pages) && node.pdf_pages.length) kvRows.push([T.kmPdfPages, node.pdf_pages.join('、')]);
      if (node.project_link) kvRows.push([T.kmProjectLink, node.project_link]);
      if (Array.isArray(node.project_anchor_ids) && node.project_anchor_ids.length) kvRows.push([T.kmAnchorIds, idsText(node.project_anchor_ids) || node.project_anchor_ids.join('、')]);
      if (Array.isArray(node.basis_node_ids) && node.basis_node_ids.length) kvRows.push([T.kmBasisIds, idsText(node.basis_node_ids) || node.basis_node_ids.join('、')]);
      if (Array.isArray(node.related_decisions) && node.related_decisions.length) kvRows.push([T.kmRelatedDecisions, node.related_decisions.join('、')]);
      if (Array.isArray(node.lessons) && node.lessons.length) kvRows.push([T.kmLessonsRefs, node.lessons.join('、')]);
      return h('section', { className: 'cfdwb-km-card cfdwb-km-detail-card', 'aria-label': T.kmDetailNode },
        h('div', { className: 'cfdwb-km-detail-head' },
          h('div', { style: { minWidth: 0 } },
            h('div', { className: 'cfdwb-km-detail-label' }, T.kmDetailNode),
            h('h3', { className: 'cfdwb-km-detail-title', style: { marginTop: '4px' } },
              h(KmSymbol, { symbol: node.symbol || node.status_symbol, shape: node.status_shape, tone: node.status_tone }), h('span', null, node.label))),
          h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', onClick: onClearNode }, T.kmClearNode)),
        h('div', { className: 'cfdwb-km-chiprow', style: { marginBottom: '9px' } },
          h(KmChipBadge, { tone: node.status_tone, symbol: node.status_symbol || node.symbol, shape: node.status_shape, amber: pendingNode }, node.status_label || node.status || '—'),
          h(KmChipBadge, { tone: 'slate' }, T.kmKind + ' · ' + (node.kind_label || node.kind || '—')),
          node.theme_label ? h(KmChipBadge, { tone: 'slate' }, T.kmTheme + ' · ' + node.theme_label) : null,
          h('span', { className: 'cfdwb-km-chip mono' }, node.id)),
        pendingNode ? h('div', { className: 'cfdwb-km-callout amber', style: { marginBottom: '9px' } }, h('span', { 'aria-hidden': true }, '▲ '), T.kmSuggestedNodeCallout) : null,
        node.status_description ? h('p', { className: 'cfdwb-km-note', style: { marginBottom: '8px' } }, (T.kmStatus + ' · ' + (node.status_label || node.status) + '：') + node.status_description) : null,
        h('div', { className: 'cfdwb-km-section' },
          h('h4', { className: 'cfdwb-km-section-title' }, T.kmSummary),
          h('p', { className: 'cfdwb-km-text' + (node.summary ? '' : ' strong') }, node.summary || T.fieldNotRecorded)),
        node.caveat ? h('div', { className: 'cfdwb-km-callout amber', style: { marginTop: '9px' } },
          h('div', { className: 'km-callout-title' }, '▲ ' + T.kmCaveat), h('div', null, node.caveat)) : null,
        node.notes ? h('div', { className: 'cfdwb-km-callout', style: { marginTop: '9px' } },
          h('div', { className: 'km-callout-title' }, T.kmNotes), h('div', null, node.notes)) : null,
        node.evidence_quote ? h('div', { className: 'cfdwb-km-section' },
          h('h4', { className: 'cfdwb-km-section-title' }, h(Icon, { name: 'book', size: 13 }), h('span', null, T.kmEvidenceQuote)),
          h('blockquote', { className: 'cfdwb-km-cite' }, node.evidence_quote)) : null,
        kvRows.length ? h('dl', { className: 'cfdwb-km-kv', style: { marginTop: '10px' } },
          kvRows.map(([k, v], i) => h(React.Fragment, { key: i }, h('dt', null, k), h('dd', null, String(v))))) : null,
        h(KmSourcePaths, { T, paths: node.source_paths }),
        h('div', { className: 'cfdwb-km-section' },
          h('h4', { className: 'cfdwb-km-section-title' }, T.kmRelations + ' (' + incident.length + ')'),
          incident.length ? h('ul', { className: 'cfdwb-km-relation-list' }, incident.map(e => {
            const pending = e.pending === true || e.evidence_class === 'suggested';
            return h('li', { key: e.id },
              h('button', {
                type: 'button', className: 'cfdwb-km-relation-btn' + (pending ? ' pending' : '') + (edgeSelId === e.id ? ' selected' : ''),
                'aria-pressed': edgeSelId === e.id, onClick: () => onSelectEdge(e.id),
                'aria-label': T.kmEdgeAria.replace('{s}', e.source_label || e.source).replace('{t}', e.target_label || e.target).replace('{rel}', (e.relation_label || e.relation) + ' ' + e.relation).replace('{status}', (pending ? T.kmPending + ' · ' : '') + (e.evidence_label || e.evidence_status)),
              },
                h('span', { className: 'cfdwb-km-rel-top' },
                  h('span', { className: 'cfdwb-km-rel-dir' }, (e.source_label || e.source) + ' '),
                  h('span', { className: 'cfdwb-km-rel-arrow', 'aria-hidden': true }, '→ ' + (e.target_label || e.target)),
                  h('span', { className: 'cfdwb-km-rel-rel' }, '· ' + (e.relation_label || e.relation))),
                h('span', { className: 'cfdwb-km-chiprow' },
                  h('span', { className: 'cfdwb-km-chip ' + (pending ? 'amber' : '') }, (pending ? '▲ ' : '✓ ') + (pending ? T.kmPending + ' · ' : '') + (e.evidence_label || e.evidence_status)),
                  h('span', { className: 'cfdwb-km-chip mono' }, e.id))));
          })) : h('p', { className: 'cfdwb-km-note' }, T.kmNoRelations)));
    }
    function KmRoutes({ T, data, route, stepIdx, onSelectRoute, onStep }) {
      const routes = Array.isArray(data.reading_paths) ? data.reading_paths : [];
      if (!routes.length) return null;
      const zh = isZhDict(T);
      const steps = route && Array.isArray(route.steps) ? route.steps : [];
      const minutesText = route && route.minutes != null ? T.kmRouteMinutes.replace('{n}', String(route.minutes)) : '';
      return h('section', { className: 'cfdwb-km-card cfdwb-km-routes-card', 'aria-label': T.kmRoutes },
        h('div', { className: 'cfdwb-km-detail-head' },
          h('div', null,
            h('div', { className: 'cfdwb-km-detail-label' }, T.kmRoutes),
            h('h3', { className: 'cfdwb-km-route-title', style: { marginTop: '3px', marginBottom: 0 } }, h(Icon, { name: 'book', size: 16 }), ' ', T.kmRoutes + ' · ' + routes.length)),
          h('span', { className: 'cfdwb-km-chip' }, minutesText || (steps.length + ' ' + (zh ? '步' : 'steps')))),
        h('div', { className: 'cfdwb-km-route-list', role: 'group', 'aria-label': T.kmRouteListLabel }, routes.map(r => h('button', {
          key: r.id, type: 'button', className: 'cfdwb-km-route-btn', 'aria-pressed': route && r.id === route.id,
          onClick: () => onSelectRoute(r.id), 'aria-label': r.title + ' · ' + T.kmRouteStep.replace('{cur}', '1').replace('{total}', String(r.steps ? r.steps.length : 0)),
        }, h('span', { style: { minWidth: 0 } }, r.title), h('span', { className: 'cfdwb-km-route-meta' }, (r.steps ? r.steps.length : 0) + ' ' + (zh ? '步' : 'steps'))))),
        route ? h('div', { className: 'cfdwb-km-route-detail' },
          h('h4', { className: 'cfdwb-km-route-title' }, route.title),
          route.description ? h('p', { className: 'cfdwb-km-route-desc' }, route.description) : null,
          route.audience ? h('p', { className: 'cfdwb-km-note' }, T.kmRouteAudience + '：' + route.audience) : null,
          h('ol', { className: 'cfdwb-km-step-list', style: { marginTop: '8px' } }, steps.map((s, i) => h('li', { key: s.node + '_' + i },
            h('button', {
              type: 'button', className: 'cfdwb-km-step-btn' + (i === stepIdx ? ' is-current' : ''), 'aria-current': i === stepIdx ? 'step' : undefined,
              onClick: () => onStep(i), title: T.kmRouteStepLocate,
            },
              h('span', { className: 'cfdwb-km-step-num' }, String(i + 1)),
              h('span', { className: 'cfdwb-km-step-name' }, s.label || s.node),
              s.note ? h('span', { className: 'cfdwb-km-step-note' }, s.note) : null)))),
          h('div', { className: 'cfdwb-km-route-nav' },
            h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', disabled: stepIdx <= 0, onClick: () => onStep(stepIdx - 1) }, '← ' + T.kmPrevStep),
            h('span', { className: 'cfdwb-km-step-indicator', role: 'status', 'aria-live': 'polite' }, T.kmRouteStep.replace('{cur}', String(stepIdx + 1)).replace('{total}', String(steps.length))),
            h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small', disabled: stepIdx >= steps.length - 1, onClick: () => onStep(stepIdx + 1) }, T.kmNextStep + ' →'))) : null);
    }
    function KmTimelineView({ T, data, nodeById, onSelectNode }) {
      const items = Array.isArray(data.timeline) ? data.timeline : [];
      if (!items.length) return h('div', { className: 'cfdwb-km-empty' }, h('div', null, T.kmTimelineEmpty));
      return h('div', { className: 'cfdwb-km-hlist' }, items.map(it => h('article', { key: it.id, className: 'cfdwb-km-tl-item' },
        h('div', { className: 'cfdwb-km-tl-head' },
          h('span', { className: 'cfdwb-km-tl-date' }, it.at || '—'),
          h(KmChipBadge, { symbol: it.status_symbol, shape: 'circle', tone: it.status_tone, amber: it.status_tone === 'amber' }, it.status_label || it.status)),
        h('h4', { className: 'cfdwb-km-tl-title' }, it.title || '—'),
        it.summary ? h('p', { className: 'cfdwb-km-tl-summary' }, it.summary) : null,
        h(KmNodeLinks, { T, ids: it.node_ids, nodeById, onSelectNode }),
        h(KmInlineSources, { T, paths: it.source_paths }))));
    }
    function KmLessonsView({ T, data, nodeById, onSelectNode }) {
      const items = Array.isArray(data.lessons) ? data.lessons : [];
      if (!items.length) return h('div', { className: 'cfdwb-km-empty' }, h('div', null, T.kmLessonsEmpty));
      return h('div', { className: 'cfdwb-km-hlist' }, items.map(it => h('article', { key: it.id, className: 'cfdwb-km-lesson-item' },
        h('div', { className: 'cfdwb-km-item-head' },
          h('div', { className: 'cfdwb-km-chiprow' }, h('span', { className: 'cfdwb-km-chip mono' }, it.id), it.period ? h('span', { className: 'cfdwb-km-chip' }, it.period) : null),
          it.source_paths && it.source_paths.length ? h(KmInlineSources, { T, paths: it.source_paths }) : null),
        h('h4', { className: 'cfdwb-km-lesson-title' }, it.title || '—'),
        it.what_happened ? h('div', { className: 'cfdwb-km-item-grid' }, h('div', null, h('span', { className: 'cfdwb-km-item-label' }, T.kmLessonWhat), h('p', { className: 'cfdwb-km-item-text' }, it.what_happened))) : null,
        it.lesson ? h('div', { className: 'cfdwb-km-item-grid' }, h('div', null, h('span', { className: 'cfdwb-km-item-label' }, T.kmLessonLesson), h('p', { className: 'cfdwb-km-item-text' }, it.lesson))) : null,
        it.guard_now ? h('div', { className: 'cfdwb-km-item-guard' }, h('span', { className: 'cfdwb-km-item-label' }, T.kmLessonGuard), it.guard_now) : null,
        h(KmNodeLinks, { T, ids: it.node_ids, nodeById, onSelectNode }))));
    }
    function KmQuestionsView({ T, data, nodeById, onSelectNode }) {
      const items = Array.isArray(data.open_questions) ? data.open_questions : [];
      if (!items.length) return h('div', { className: 'cfdwb-km-empty' }, h('div', null, T.kmQuestionsEmpty));
      return h('div', { className: 'cfdwb-km-hlist' }, items.map(it => h('article', { key: it.id, className: 'cfdwb-km-question-item' },
        h('div', { className: 'cfdwb-km-item-head' },
          h('div', { className: 'cfdwb-km-chiprow' },
            h('span', { className: 'cfdwb-km-chip mono' }, it.id),
            h(KmChipBadge, { symbol: it.status_symbol, shape: 'circle', tone: it.status_tone, amber: it.status_tone === 'amber' }, it.status_label || it.status))),
        h('h4', { className: 'cfdwb-km-question-title' }, it.question || '—'),
        it.detail ? h('p', { className: 'cfdwb-km-item-text' }, it.detail) : null,
        h(KmNodeLinks, { T, ids: it.node_ids, nodeById, onSelectNode }),
        h(KmInlineSources, { T, paths: it.source_paths }))));
    }
    function KmChangeLog({ T, data }) {
      const items = Array.isArray(data.change_log) ? data.change_log : [];
      if (!items.length) return null;
      return h('div', { className: 'cfdwb-km-changelog' },
        h('div', { className: 'cfdwb-km-section-title', style: { margin: 0 } }, h(Icon, { name: 'clock', size: 13 }), T.kmChangeLog),
        items.map((it, i) => h('div', { key: i, className: 'cfdwb-km-note' },
          [it.version, it.date, it.data_cut, it.summary, it.notes].filter(Boolean).join(' · '))));
    }

    function KnowledgeMapPanel({ T, active }) {
      const [list, setList] = React.useState(null);
      const [listLoading, setListLoading] = React.useState(false);
      const [listError, setListError] = React.useState('');
      const [mapId, setMapId] = React.useState('');
      const [maps, setMaps] = React.useState({});
      const [mapErrors, setMapErrors] = React.useState({});
      const [mapLoadingId, setMapLoadingId] = React.useState('');
      const [uiByMap, setUiByMap] = React.useState({});
      const listTriedRef = React.useRef(false);
      const mapLoadedRef = React.useRef({});
      const listSeq = React.useRef(0);
      const mapSeq = React.useRef(0);
      const publicMaps = publicMapSummaries(list);
      const publicIds = publicMaps.map(m => m.id);

      const loadList = async () => {
        const seq = ++listSeq.current;
        setListLoading(true); setListError('');
        try {
          const data = await getJson('/api/knowledge/maps');
          if (seq !== listSeq.current) return;
          if (!data || data.ok !== true || !Array.isArray(data.maps)) throw new Error((data && data.message) || T.kmLoadError);
          const safeMaps = publicMapSummaries(data);
          setList({ ok: true, maps: safeMaps });
          const ids = safeMaps.map(m => m.id);
          setMapId(prev => (ids.indexOf(prev) >= 0 ? prev : (ids[0] || '')));
        } catch (e) {
          if (seq !== listSeq.current) return;
          setListError(kmErrText(e, T));
        } finally {
          if (seq === listSeq.current) setListLoading(false);
        }
      };
      const loadMap = async (id, force) => {
        if (!id || (!force && mapLoadedRef.current[id])) return;
        if (publicIds.indexOf(id) < 0) return;
        if (force) {
          mapLoadedRef.current[id] = false;
          setMaps(prev => { const next = Object.assign({}, prev); delete next[id]; return next; });
        }
        const seq = ++mapSeq.current;
        setMapLoadingId(id);
        setMapErrors(prev => { const next = Object.assign({}, prev); delete next[id]; return next; });
        try {
          const data = await getJson('/api/knowledge/maps/' + encodeURIComponent(id));
          if (seq !== mapSeq.current) return;
          if (!data || data.ok !== true || !Array.isArray(data.nodes) || !Array.isArray(data.edges)) throw new Error((data && data.message) || T.kmLoadError);
          const safeData = publicMapData(data);
          mapLoadedRef.current[id] = true;
          setMaps(prev => Object.assign({}, prev, { [id]: safeData }));
        } catch (e) {
          if (seq !== mapSeq.current) return;
          mapLoadedRef.current[id] = false;
          setMapErrors(prev => Object.assign({}, prev, { [id]: kmErrText(e, T) }));
        } finally {
          if (seq === mapSeq.current) setMapLoadingId(cur => (cur === id ? '' : cur));
        }
      };
      React.useEffect(() => {
        if (!active || listTriedRef.current) return;
        listTriedRef.current = true;
        loadList();
      }, [active]);
      React.useEffect(() => {
        if (!active) return;
        if (!mapId || publicIds.indexOf(mapId) < 0) return;
        if (!mapLoadedRef.current[mapId]) loadMap(mapId);
      }, [active, mapId, list]);

      const pickMap = (id) => {
        if (!id || id === mapId || publicIds.indexOf(id) < 0) return;
        setMapId(id);
      };
      const onTabKeyDown = (e, idx) => {
        let next = idx;
        if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (idx + 1) % publicMaps.length;
        else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (idx - 1 + publicMaps.length) % publicMaps.length;
        else if (e.key === 'Home') next = 0;
        else if (e.key === 'End') next = publicMaps.length - 1;
        else return;
        e.preventDefault();
        const targetId = publicMaps[next] && publicMaps[next].id;
        pickMap(targetId);
        try { requestAnimationFrame(() => { const el = document.getElementById('cfdwb-km-tab-' + targetId); if (el) el.focus(); }); } catch (err) { /* ignore */ }
      };
      const buildTabBar = (disabled) => h('div', { className: 'cfdwb-km-switch', role: 'tablist', 'aria-label': T.kmSwitchLabel }, publicMaps.map((summary, idx) => {
        const id = summary.id;
        const selected = mapId === id;
        return h('button', {
          key: id, id: 'cfdwb-km-tab-' + id, type: 'button', role: 'tab', className: 'cfdwb-km-switch-btn', disabled: !!disabled,
          'aria-selected': disabled ? false : selected, 'aria-controls': disabled ? undefined : 'cfdwb-km-panel', tabIndex: disabled ? -1 : (selected ? 0 : -1),
          onClick: () => pickMap(id), onKeyDown: e => onTabKeyDown(e, idx),
        },
          h('span', { className: 'cfdwb-km-switch-name' }, h(Icon, { name: 'cubebox', size: 15 }), h('span', null, kmMapLabel(T, id, summary.short_title))),
          h('span', { className: 'cfdwb-km-switch-meta' },
            T.kmNodes + ' ' + summary.node_count + ' · ' + T.kmEdges + ' ' + summary.edge_count + ' · ' + (summary.version || T.kmOfflineBadge)));
      }));

      if (!list) {
        return h('div', { className: 'cfdwb-km-stack' },
          h('section', { className: 'cfdwb-km-card' }, buildTabBar(true)),
          h('section', { className: 'cfdwb-km-card', role: listError ? 'alert' : 'status', 'aria-busy': listLoading ? 'true' : undefined, 'aria-live': 'polite' },
            (listLoading || !listError)
              ? h('div', { className: 'cfdwb-km-loading' },
                  h('p', { className: 'cfdwb-km-note' }, T.kmLoadIndexing),
                  h('div', { className: 'cfdwb-km-skel' }), h('div', { className: 'cfdwb-km-skel', style: { height: '120px' } }))
              : h('div', { className: 'cfdwb-km-error' },
                  h('div', { className: 'err-title' }, h(Icon, { name: 'alert', size: 17 }), h('span', null, T.kmLoadIndexError)),
                  h('p', { className: 'cfdwb-km-text' }, listError),
                  h('div', null, h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary', onClick: () => { listTriedRef.current = true; loadList(); } }, T.kmRetry)))));
      }

      if (publicMaps.length === 0) {
        return h('div', { className: 'cfdwb-km-stack' },
          h('section', { className: 'cfdwb-km-card', role: 'status', 'aria-live': 'polite' },
            h('div', { className: 'cfdwb-km-empty' }, h('div', null, T.kmNoMaps))));
      }

      const data = maps[mapId] || null;
      const mapErr = mapErrors[mapId] || '';
      if (!data) {
        return h('div', { className: 'cfdwb-km-stack' },
          h('section', { className: 'cfdwb-km-card' }, buildTabBar(false)),
          h('div', { id: 'cfdwb-km-panel', role: 'tabpanel', 'aria-labelledby': 'cfdwb-km-tab-' + mapId, className: 'cfdwb-km-stack', tabIndex: 0 },
            h('section', { className: 'cfdwb-km-card', role: mapErr ? 'alert' : 'status', 'aria-busy': mapLoadingId === mapId ? 'true' : undefined, 'aria-live': 'polite' },
              mapErr
                ? h('div', { className: 'cfdwb-km-error' },
                    h('div', { className: 'err-title' }, h(Icon, { name: 'alert', size: 17 }), h('span', null, T.kmLoadError)),
                    h('p', { className: 'cfdwb-km-text' }, mapErr),
                    h('div', null, h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary', onClick: () => loadMap(mapId, true) }, T.kmRetry)))
                : h('div', { className: 'cfdwb-km-loading' },
                    h('p', { className: 'cfdwb-km-note' }, T.kmLoading),
                    h('div', { className: 'cfdwb-km-skel' }), h('div', { className: 'cfdwb-km-skel', style: { height: '160px' } })))));
      }

      const zh = isZhDict(T);
      const definitions = data.definitions || {};
      const nodes = Array.isArray(data.nodes) ? data.nodes : [];
      const edges = Array.isArray(data.edges) ? data.edges : [];
      const routes = Array.isArray(data.reading_paths) ? data.reading_paths : [];
      const isFull = true;
      const nodeById = {};
      nodes.forEach(n => { nodeById[n.id] = n; });
      const ui = uiByMap[mapId] || KM_EMPTY_UI;
      const setUi = (patch) => setUiByMap(prev => {
        const cur = prev[mapId] || KM_EMPTY_UI;
        const next = typeof patch === 'function' ? patch(cur) : Object.assign({}, cur, patch);
        return Object.assign({}, prev, { [mapId]: next });
      });
      const sub = isFull ? (['network', 'timeline', 'lessons', 'questions'].indexOf(ui.sub) >= 0 ? ui.sub : 'network') : 'network';
      const route = routes.find(r => r.id === ui.routeId) || routes[0] || null;
      const stepIdx = route && route.steps && route.steps.length ? Math.max(0, Math.min(Number(ui.step) || 0, route.steps.length - 1)) : 0;
      const q = String(ui.query || '').trim().toLowerCase();
      const kindsMap = new Map();
      nodes.forEach(n => { if (!kindsMap.has(n.kind)) kindsMap.set(n.kind, n.kind_label || n.kind); });
      const kindOpts = Array.from(kindsMap.entries());
      const statusOrder = Object.keys(definitions.statuses || {});
      const statusMap = new Map();
      nodes.forEach(n => { if (!statusMap.has(n.status)) statusMap.set(n.status, n.status_label || n.status); });
      const statusOpts = Array.from(statusMap.keys()).sort((a, b) => {
        const ia = statusOrder.indexOf(a), ib = statusOrder.indexOf(b);
        return (ia < 0 ? 999 : ia) - (ib < 0 ? 999 : ib);
      }).map(v => [v, statusMap.get(v)]);
      const themeMap = new Map();
      nodes.forEach(n => { if (n.theme && !themeMap.has(n.theme)) themeMap.set(n.theme, { label: n.theme_label || n.group_label || n.theme, order: Number(n.group_order) || 99 }); });
      const themeOpts = Array.from(themeMap.entries()).sort((a, b) => a[1].order - b[1].order).map(([v, o]) => [v, o.label]);
      const visibleNodes = nodes.filter(n => {
        if (ui.kind !== 'all' && n.kind !== ui.kind) return false;
        if (isFull && ui.theme !== 'all' && n.theme !== ui.theme) return false;
        if (ui.status !== 'all' && n.status !== ui.status) return false;
        if (q) {
          const hay = [n.label, n.id, n.summary, n.caveat, n.notes, n.kind_label, n.status_label, n.theme_label, n.group_label, n.period].join(' ').toLowerCase();
          if (hay.indexOf(q) < 0) return false;
        }
        return true;
      });
      const groupMap = new Map();
      visibleNodes.forEach(n => {
        const key = n.group_key || 'other';
        if (!groupMap.has(key)) groupMap.set(key, { key, label: n.group_label || n.theme_label || key, order: Number(n.group_order) || 99, nodes: [] });
        groupMap.get(key).nodes.push(n);
      });
      const cols = Array.from(groupMap.values()).sort((a, b) => a.order - b.order || String(a.label).localeCompare(String(b.label)));
      const pos = {};
      let maxRows = 0;
      cols.forEach((g, ci) => {
        g.nodes.forEach((n, ri) => { pos[n.id] = { x: ci * (KM_NODE_W + KM_GAP_X), y: KM_HEAD_H + ri * (KM_NODE_H + KM_GAP_Y), col: ci, row: ri }; });
        maxRows = Math.max(maxRows, g.nodes.length);
      });
      const boardW = Math.max(cols.length * (KM_NODE_W + KM_GAP_X) - KM_GAP_X, KM_NODE_W);
      const boardH = KM_HEAD_H + Math.max(1, maxRows) * (KM_NODE_H + KM_GAP_Y);
      const visibleIdSet = new Set(visibleNodes.map(n => n.id));
      const visibleEdges = edges.filter(e => visibleIdSet.has(e.source) && visibleIdSet.has(e.target) && pos[e.source] && pos[e.target]);
      const selEdge = ui.edgeId ? (edges.find(e => e.id === ui.edgeId) || null) : null;
      const selNode = ui.nodeId && nodeById[ui.nodeId] ? nodeById[ui.nodeId] : null;
      const filtersActive = !!(q || ui.kind !== 'all' || ui.status !== 'all' || (isFull && ui.theme !== 'all'));
      const resetFilters = () => setUi({ query: '', kind: 'all', theme: 'all', status: 'all' });
      const revealDetailOnSmall = () => {
        try {
          if (typeof window !== 'undefined' && window.innerWidth <= 720) {
            requestAnimationFrame(() => { const el = document.getElementById('cfdwb-km-detail-col'); if (el && typeof el.scrollIntoView === 'function') el.scrollIntoView({ behavior: 'smooth', block: 'start' }); });
          }
        } catch (e) { /* scrolling is optional */ }
      };
      const selectNode = (id) => { setUi({ nodeId: id, edgeId: '' }); revealDetailOnSmall(); };
      const selectEdge = (id, keepNode) => { setUi(keepNode ? { edgeId: id } : { edgeId: id, nodeId: '' }); if (!keepNode) revealDetailOnSmall(); };
      const selectRoute = (rid) => {
        const r = routes.find(x => x.id === rid);
        if (!r) return;
        const first = r.steps && r.steps[0] ? r.steps[0].node : '';
        setUi({ routeId: rid, step: 0, nodeId: first, edgeId: '' });
      };
      const goStep = (idx) => {
        if (!route || !route.steps || !route.steps.length) return;
        const i = Math.max(0, Math.min(idx, route.steps.length - 1));
        const s = route.steps[i];
        setUi({ routeId: route.id, step: i, nodeId: s.node, edgeId: '' });
      };
      const gotoNode = (nid) => setUi({ sub: 'network', nodeId: nid, edgeId: '' });

      const edgePathFor = (s, t) => {
        const sy = s.y + KM_NODE_H / 2, ty = t.y + KM_NODE_H / 2;
        if (s.col !== t.col) {
          const fwd = t.col > s.col;
          const sx = fwd ? s.x + KM_NODE_W : s.x;
          const tx = fwd ? t.x : t.x + KM_NODE_W;
          const dx = Math.max(38, Math.abs(tx - sx) * 0.42);
          const c1 = fwd ? sx + dx : sx - dx, c2 = fwd ? tx - dx : tx + dx;
          return 'M ' + sx + ' ' + sy + ' C ' + c1 + ' ' + sy + ', ' + c2 + ' ' + ty + ', ' + tx + ' ' + ty;
        }
        const right = s.x + KM_NODE_W;
        return 'M ' + right + ' ' + sy + ' C ' + (right + 28) + ' ' + sy + ', ' + (right + 28) + ' ' + ty + ', ' + right + ' ' + ty;
      };
      const counts = data.counts || {};
      const countsLine = T.kmCountsLine
        .replace('{n}', String(counts.nodes != null ? counts.nodes : nodes.length))
        .replace('{e}', String(counts.edges != null ? counts.edges : edges.length))
        .replace('{ev}', String(counts.evidenced_edges != null ? counts.evidenced_edges : 0))
        .replace('{su}', String(counts.suggested_edges != null ? counts.suggested_edges : 0))
        .replace('{p}', String(counts.reading_paths != null ? counts.reading_paths : routes.length));
      const usedStatuses = new Set(nodes.map(n => n.status));
      let legendStatuses = Object.keys(definitions.statuses || {}).filter(k => usedStatuses.has(k)).map(k => Object.assign({ key: k }, definitions.statuses[k]));
      if (!legendStatuses.length) {
        const seen = new Set();
        legendStatuses = [];
        nodes.forEach(n => { if (!seen.has(n.status)) { seen.add(n.status); legendStatuses.push({ key: n.status, label: n.status_label, symbol: n.status_symbol, shape: n.status_shape, tone: n.status_tone }); } });
      }
      const cutRaw = String(data.data_cut || '');
      const cutDisplay = cutRaw ? (/^(数据截止|Data as of)/i.test(cutRaw) ? cutRaw : T.kmDataCut + ' ' + cutRaw) : '';
      const headerCard = h('section', { className: 'cfdwb-km-card', 'data-help': 'knowledgeMap' },
        h('div', { className: 'cfdwb-km-head' },
          h('div', { className: 'cfdwb-km-title-row' },
            h('div', { style: { minWidth: 0 } },
              h('div', { className: 'cfdwb-km-badges', style: { marginBottom: '6px' } },
                h('span', { className: 'cfdwb-km-offline' }, h(Icon, { name: 'clock', size: 13 }), h('span', null, T.kmOfflineBadge)),
                h('span', { className: 'cfdwb-km-offline amber' }, h('span', null, T.kmNoAutoUpdate)),
                h('span', { className: 'cfdwb-km-offline readonly' }, h(Icon, { name: 'shield', size: 13 }), h('span', null, T.kmReadOnlyBadge)),
                h('span', { className: 'cfdwb-km-offline' }, h('span', null, zh ? '知识地图快照 · 只读' : 'Knowledge-map snapshot · read-only'))),
              h('h2', { className: 'cfdwb-km-title' }, data.title || kmMapLabel(T, mapId))),
            h('div', { className: 'cfdwb-km-badges' },
              h('span', { className: 'cfdwb-km-chip' }, T.kmVersion + ' ' + (data.version || '—')),
              cutDisplay ? h('span', { className: 'cfdwb-km-chip' }, cutDisplay) : null)),
          data.subtitle ? h('p', { className: 'cfdwb-km-subtitle' }, data.subtitle) : null,
          h('div', { className: 'cfdwb-km-meta-line' },
            h('span', null, h('strong', null, data.sampled_window || (data.data_cut_iso || ''))),
            h('span', { className: 'km-sep', 'aria-hidden': true }, '·'),
            h('span', null, countsLine)),
          h('div', { className: 'cfdwb-km-callout' },
            h('div', { className: 'km-callout-title' }, h(Icon, { name: 'shield', size: 13 }), ' ', T.kmAuthority),
            data.authority ? h('div', { className: 'cfdwb-km-text' }, data.authority) : null,
            data.boundary_statement ? h('div', { className: 'cfdwb-km-note', style: { marginTop: '4px' } }, (zh ? '边界 / 未覆盖：' : 'Boundary / not covered: ') + data.boundary_statement) : null),
          Array.isArray(data.warnings) && data.warnings.length ? h('div', { className: 'cfdwb-km-callout amber' },
            h('div', { className: 'km-callout-title' }, '▲ ' + T.kmMapWarning),
            h('div', { className: 'cfdwb-km-warn-list' }, T.kmWarningsNote.replace('{list}', data.warnings.join(', ')))) : null,
          h('p', { className: 'cfdwb-km-note', 'data-km-snapshot-note': 'true' }, T.kmSnapshotVsCurrent),
          h('p', { className: 'cfdwb-km-note' }, T.onbMapsPilotNote),
          h('details', { className: 'cfdwb-onb-faq', 'data-onb-faq': 'map' },
            h('summary', null, T.onbFaqFoldQ + ' · ' + T.onbLegendFold),
            h('div', { className: 'cfdwb-onb-faq-a' }, T.onbFaqFoldA),
            h('p', { className: 'cfdwb-km-note', style: { marginTop: '6px' } }, T.kmSourceNote + (data.integration_note ? ' ' + data.integration_note : '')),
            h('div', { className: 'cfdwb-km-legend' },
              h('div', { className: 'cfdwb-km-legend-block' },
                h('span', { className: 'cfdwb-km-legend-title' }, T.kmLegendEdges),
                h('div', { className: 'cfdwb-km-legend-items' },
                  h('span', { className: 'cfdwb-km-line-item' }, h('span', { className: 'cfdwb-km-line-sample solid', 'aria-hidden': true }), h('span', null, T.kmLegendSolid)),
                  h('span', { className: 'cfdwb-km-line-item' }, h('span', { className: 'cfdwb-km-line-sample dashed', 'aria-hidden': true }), h('span', null, T.kmLegendDashed)))),
              h('div', { className: 'cfdwb-km-legend-block' },
                h('span', { className: 'cfdwb-km-legend-title' }, T.kmLegendStatuses),
                h('div', { className: 'cfdwb-km-legend-grid' }, legendStatuses.map(s => h('span', { key: s.key, className: 'cfdwb-km-status-chip' },
                  h(KmSymbol, { symbol: s.symbol, shape: s.shape, tone: s.tone, small: true }), h('span', null, s.label || s.key))))),
              h('div', { className: 'cfdwb-km-legend-block' },
                h('span', { className: 'cfdwb-km-legend-title' }, T.kmKind),
                h('div', { className: 'cfdwb-km-legend-items' }, kindOpts.map(([v, l]) => h('span', { key: v, className: 'cfdwb-km-chip' }, l)))),
              h('p', { className: 'cfdwb-km-note' }, T.kmLegendNote)))));

      const subItems = [['network', T.kmNavNetwork, 'activity', nodes.length], ['timeline', T.kmNavTimeline, 'clock', (data.timeline || []).length], ['lessons', T.kmNavLessons, 'book', (data.lessons || []).length], ['questions', T.kmNavQuestions, 'info', (data.open_questions || []).length]];
      const subNavCard = h('section', { className: 'cfdwb-km-card', style: { padding: '10px 12px' } },
        h('div', { className: 'cfdwb-km-subnav', role: 'group', 'aria-label': T.kmNavLabel }, subItems.map(([k, label, icon, n]) => h('button', {
          key: k, type: 'button', className: 'cfdwb-km-subbtn', 'aria-pressed': sub === k, onClick: () => setUi({ sub: k }),
        }, h(Icon, { name: icon, size: 14 }), h('span', null, label), h('span', { className: 'cfdwb-km-subcount' }, String(n))))));

      let body = null;
      if (sub === 'network') {
        const controlsCard = h('section', { className: 'cfdwb-km-card cfdwb-km-controls' },
          h('div', { className: 'cfdwb-km-toolbar', role: 'search' },
            h('div', { className: 'cfdwb-km-searchbox' },
              h(Icon, { name: 'search', size: 16 }),
              h('input', {
                type: 'search', value: ui.query || '', placeholder: T.kmSearchPlaceholder, 'aria-label': T.kmSearchLabel,
                onChange: e => setUi({ query: e.target.value }),
              }),
              (ui.query || '') ? h('button', { type: 'button', className: 'cfdwb-km-searchclear', 'aria-label': T.kbClear, title: T.kbClear, onClick: () => setUi({ query: '' }) }, '✕') : null),
            h('div', { className: 'cfdwb-km-selects' },
              h('select', { className: 'cfdwb-select', 'aria-label': T.kmFilterKind, value: ui.kind, onChange: e => setUi({ kind: e.target.value }) },
                h('option', { value: 'all' }, T.kmFilterAllKind),
                kindOpts.map(([v, l]) => h('option', { key: v, value: v }, l))),
              h('select', { className: 'cfdwb-select', 'aria-label': T.kmFilterTheme, value: ui.theme, onChange: e => setUi({ theme: e.target.value }) },
                h('option', { value: 'all' }, T.kmFilterAllTheme),
                themeOpts.map(([v, l]) => h('option', { key: v, value: v }, l))),
              h('select', { className: 'cfdwb-select', 'aria-label': T.kmFilterStatus, value: ui.status, onChange: e => setUi({ status: e.target.value }) },
                h('option', { value: 'all' }, T.kmFilterAllStatus),
                statusOpts.map(([v, l]) => h('option', { key: v, value: v }, l))),
              h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-km-reset', disabled: !filtersActive, onClick: resetFilters }, h(Icon, { name: 'refresh', size: 13 }), h('span', null, T.kmReset)))),
          h('p', { className: 'cfdwb-km-match', role: 'status', 'aria-live': 'polite' },
            T.kmMatch.replace('{n}', String(visibleNodes.length)).replace('{total}', String(nodes.length)).replace('{e}', String(visibleEdges.length)).replace('{edges}', String(edges.length))),
          h('div', { className: 'cfdwb-km-board-title-row' },
            h('h3', { className: 'cfdwb-km-board-title' }, h(Icon, { name: 'cubebox', size: 16 }), h('span', null, T.kmBoardTitle.replace('{groups}', String(cols.length)))),
            h('span', { className: 'cfdwb-km-board-hint' }, T.kmBoardHint)),
          visibleNodes.length === 0
            ? h('div', { className: 'cfdwb-km-empty', role: 'status' },
                h('strong', null, T.kmNoMatch),
                h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary', onClick: resetFilters }, T.kmReset))
            : h('div', { className: 'cfdwb-km-board-scroll', tabIndex: 0, role: 'group', 'aria-label': T.kmBoardScroll, 'data-km-board': mapId },
                h('div', { className: 'cfdwb-km-board', style: { width: boardW + 'px', height: boardH + 'px' } },
                  cols.map((g, ci) => h('div', { key: g.key, className: 'cfdwb-km-colhead', style: { left: (ci * (KM_NODE_W + KM_GAP_X)) + 'px', top: '10px', width: KM_NODE_W + 'px' } },
                    h('span', { className: 'cfdwb-km-colhead-label' }, g.label), h('span', { className: 'cfdwb-km-colhead-count' }, String(g.nodes.length)))),
                  h('svg', { className: 'cfdwb-km-edges', width: boardW, height: boardH, viewBox: '0 0 ' + boardW + ' ' + boardH, 'aria-hidden': 'true', focusable: 'false' },
                    h('defs', null,
                      h('marker', { id: 'cfdwb-km-arrow-solid', viewBox: '0 0 10 10', refX: '8.5', refY: '5', markerWidth: '7', markerHeight: '7', orient: 'auto-start-reverse' },
                        h('path', { d: 'M0 0 L10 5 L0 10 z', className: 'cfdwb-km-arrow-solid' })),
                      h('marker', { id: 'cfdwb-km-arrow-suggest', viewBox: '0 0 10 10', refX: '8.5', refY: '5', markerWidth: '7', markerHeight: '7', orient: 'auto-start-reverse' },
                        h('path', { d: 'M0 0 L10 5 L0 10 z', className: 'cfdwb-km-arrow-suggest' }))),
                    visibleEdges.map(e => {
                      const d = edgePathFor(pos[e.source], pos[e.target]);
                      const isSel = ui.edgeId === e.id;
                      const isInc = !!(ui.nodeId && (e.source === ui.nodeId || e.target === ui.nodeId));
                      const dim = !!((ui.nodeId || ui.edgeId) && !isSel && !isInc);
                      const cls = (e.line === 'dashed' ? 'dashed' : 'solid') + (isSel ? ' is-selected' : (isInc ? ' is-incident' : '')) + (dim ? ' is-dim' : '');
                      return h('g', { key: e.id },
                        h('path', { d, className: 'cfdwb-km-edge ' + cls, markerEnd: 'url(#cfdwb-km-arrow-' + (e.line === 'dashed' ? 'suggest' : 'solid') + ')' }),
                        h('path', { d, className: 'cfdwb-km-edge-hit', onClick: () => selectEdge(e.id, false) },
                          h('title', null, (e.source_label || e.source) + ' → ' + (e.target_label || e.target) + ' · ' + (e.relation_label || e.relation) + ' · ' + (e.evidence_label || e.evidence_status) + (e.pending ? ' · ' + T.kmPending : ''))));
                    })),
                  visibleNodes.map(n => {
                    const p = pos[n.id];
                    const selected = ui.nodeId === n.id;
                    const pending = n.status === 'suggested_unverified' || n.evidence_class === 'suggested';
                    const aria = T.kmNodeAria.replace('{label}', n.label || n.id).replace('{kind}', n.kind_label || n.kind || '').replace('{status}', n.status_label || n.status || '').replace('{pending}', pending ? T.kmPending : (zh ? '非待确认' : 'not pending'));
                    return h('button', {
                      key: n.id, type: 'button', className: 'cfdwb-km-node ' + kmToneClass(n.status_tone) + (pending ? ' is-pending' : '') + (selected ? ' is-selected' : ''),
                      style: { left: p.x + 'px', top: p.y + 'px', width: KM_NODE_W + 'px', height: KM_NODE_H + 'px' },
                      'aria-pressed': selected, 'aria-label': aria, 'data-node-id': n.id, title: (n.label || n.id) + ' · ' + (n.status_label || ''),
                      onClick: () => selectNode(n.id),
                    },
                      h('span', { className: 'node-top' },
                        h('span', { className: 'node-kind' }, n.kind_label || n.kind || '—'),
                        h(KmSymbol, { symbol: n.symbol || n.status_symbol, shape: n.status_shape, tone: n.status_tone, small: true })),
                      h('span', { className: 'node-label' }, n.label || n.id),
                      h('span', { className: 'node-status' }, n.status_label || n.status || '—'));
                  }))));
        const detailCol = h('div', { className: 'cfdwb-km-detail-col', id: 'cfdwb-km-detail-col' },
          selEdge ? h(KmEdgeDetail, { T, edge: selEdge, onClose: () => setUi({ edgeId: '' }) }) : null,
          selNode ? h(KmNodeDetail, { T, node: selNode, data, nodeById, edgeSelId: ui.edgeId, onSelectEdge: id => selectEdge(id, true), onClearNode: () => setUi({ nodeId: '', edgeId: '' }) }) : null,
          (!selEdge && !selNode) ? h('section', { className: 'cfdwb-km-card cfdwb-km-detail-card' },
            h('div', { className: 'cfdwb-km-callout' }, h('span', { 'aria-hidden': true }, 'ⓘ '), T.kmDetailPrompt),
            h('p', { className: 'cfdwb-km-note', style: { marginTop: '8px' } }, T.kmBoardHint)) : null);
        const lowerGrid = h('div', { className: 'cfdwb-km-lower-grid' },
          detailCol,
          h('div', { className: 'cfdwb-km-routes-col' },
            h(KmRoutes, { T, data, route, stepIdx, onSelectRoute: selectRoute, onStep: goStep })));
        body = h(React.Fragment, null, controlsCard, lowerGrid);
      } else if (sub === 'timeline') {
        body = h('section', { className: 'cfdwb-km-card' },
          h('div', { className: 'cfdwb-km-detail-head' },
            h('h3', { className: 'cfdwb-km-title', style: { fontSize: '18px' } }, h(Icon, { name: 'clock', size: 17 }), ' ', T.kmTimelineTitle),
            h('span', { className: 'cfdwb-km-chip' }, T.kmTimelineCount.replace('{n}', String((data.timeline || []).length)))),
          h('div', { className: 'cfdwb-km-callout', style: { marginBottom: '10px' } }, T.kmTimelineLoaded),
          h(KmTimelineView, { T, data, nodeById, onSelectNode: gotoNode }),
          h('div', { style: { marginTop: '12px' } }, h(KmChangeLog, { T, data })));
      } else if (sub === 'lessons') {
        body = h('section', { className: 'cfdwb-km-card' },
          h('div', { className: 'cfdwb-km-detail-head' },
            h('h3', { className: 'cfdwb-km-title', style: { fontSize: '18px' } }, h(Icon, { name: 'book', size: 17 }), ' ', T.kmLessonsTitle),
            h('span', { className: 'cfdwb-km-chip' }, T.kmLessonCount.replace('{n}', String((data.lessons || []).length)))),
          h(KmLessonsView, { T, data, nodeById, onSelectNode: gotoNode }));
      } else if (sub === 'questions') {
        body = h('section', { className: 'cfdwb-km-card' },
          h('div', { className: 'cfdwb-km-detail-head' },
            h('h3', { className: 'cfdwb-km-title', style: { fontSize: '18px' } }, h(Icon, { name: 'info', size: 17 }), ' ', T.kmQuestionsTitle),
            h('span', { className: 'cfdwb-km-chip' }, T.kmQuestionsCount.replace('{n}', String((data.open_questions || []).length)))),
          h(KmQuestionsView, { T, data, nodeById, onSelectNode: gotoNode }));
      }

      return h('div', { className: 'cfdwb-km-stack', 'data-km-map': mapId, 'data-help': 'knowledgeMap' },
        h('section', { className: 'cfdwb-km-card' }, buildTabBar(false)),
        h('div', { id: 'cfdwb-km-panel', role: 'tabpanel', 'aria-labelledby': 'cfdwb-km-tab-' + mapId, className: 'cfdwb-km-stack', tabIndex: 0 },
          headerCard, subNavCard, body));
    }

    /* ---------- Research / validation assets (read-only /api/research) ---------- */
    function researchPick(value, zh) {
      if (value && typeof value === 'object' && !Array.isArray(value)) {
        const preferred = zh ? (value.zh != null ? value.zh : value['zh-CN']) : (value.en != null ? value.en : value['en-US']);
        const fallback = zh ? value.en : value.zh;
        return String(preferred != null ? preferred : (fallback != null ? fallback : ''));
      }
      return value == null ? '' : String(value);
    }
    function researchKindLabel(kind, T) {
      const map = {
        report: T.researchAssetKindReport, figure: T.researchAssetKindFigure, data: T.researchAssetKindData,
        script: T.researchAssetKindScript, summary: T.researchAssetKindSummary, case: T.researchAssetKindCase,
      };
      return map[kind] || T.researchAssetKindOther;
    }
    function researchGradeStyle(grade) {
      const danger = grade === 'not_signoff_gci';
      return {
        display: 'inline-flex', alignItems: 'center', gap: '5px', padding: '3px 9px', borderRadius: '999px',
        border: '1px solid ' + (danger ? 'var(--dsw-alias-state-error-primary)' : 'var(--cfd-amber-line)'),
        background: danger ? 'var(--cfd-surface-2)' : 'var(--cfd-amber-soft)',
        color: danger ? 'var(--dsw-alias-state-error-primary)' : 'var(--cfd-amber-ink)',
        fontSize: '11.5px', fontWeight: 650, lineHeight: 1.45, whiteSpace: 'normal',
      };
    }
    function ResearchGradeBadge({ entry, zh }) {
      const grade = String((entry && entry.validation_grade) || '');
      const label = researchPick(entry && entry.grade_label, zh) || grade || '\u2014';
      return h('span', {
        className: 'cfdwb-research-grade tone-' + (grade === 'not_signoff_gci' ? 'danger' : 'warn'),
        'data-research-grade': grade, style: researchGradeStyle(grade), title: label,
      }, h('span', { 'aria-hidden': true }, grade === 'not_signoff_gci' ? '!' : '\u25b2'), h('span', null, label));
    }
    function ResearchCard({ entry, T, zh, onOpenJob }) {
      const limits = Array.isArray(entry.limitations) ? entry.limitations : [];
      const jobs = Array.isArray(entry.linked_jobs) ? entry.linked_jobs : [];
      const reports = Array.isArray(entry.report_links) ? entry.report_links : [];
      const artifacts = Array.isArray(entry.artifacts) ? entry.artifacts : [];
      const fc = entry.field_slice_coverage && typeof entry.field_slice_coverage === 'object' ? entry.field_slice_coverage : {};
      const fcLabel = researchPick(fc.status_label, zh) || String(fc.status || '') || '\u2014';
      const fcNote = researchPick(fc.note, zh);
      const dates = Array.isArray(entry.evidence_dates) ? entry.evidence_dates : [];
      const meta = [String(entry.study_id || ''), researchPick(entry.category_label, zh) || String(entry.category || ''), String(entry.solver || '')].filter(Boolean).join(' \u00b7 ');
      const fileItems = reports.concat(artifacts);
      return h('article', {
        className: 'cfdwb-research-card', 'data-research-entry': entry.id,
        style: { background: 'var(--cfd-surface-2)', border: '1px solid var(--cfd-line)', borderRadius: '14px', padding: '12px 13px', minWidth: 0, boxSizing: 'border-box', display: 'grid', gap: '7px' },
      },
        h('div', { style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '7px' } },
          h('h4', { style: { margin: 0, fontSize: '14px', fontWeight: 650, color: 'var(--cfd-ink)', lineHeight: 1.4, overflowWrap: 'anywhere' } }, researchPick(entry.title, zh) || entry.id),
          h(ResearchGradeBadge, { entry, zh })),
        h('div', { style: { ...muted, fontSize: '12px', overflowWrap: 'anywhere' } }, meta),
        h('div', { className: 'cfdwb-jobs-pill', style: { justifySelf: 'start', maxWidth: '100%', whiteSpace: 'normal' }, title: T.researchStatusLabel }, researchPick(entry.status_label, zh) || String(entry.status || '')),
        researchPick(entry.summary, zh) ? h('p', { style: { margin: 0, fontSize: '12.5px', lineHeight: 1.6, color: 'var(--cfd-ink-2)', overflowWrap: 'anywhere' } }, researchPick(entry.summary, zh)) : null,
        limits.length ? h('div', null,
          h('div', { style: { ...muted, fontWeight: 650, marginBottom: '2px' } }, T.researchLimitsLabel),
          h('ul', { style: { margin: 0, paddingLeft: '18px', fontSize: '12.5px', lineHeight: 1.55, color: 'var(--cfd-amber-ink)', overflowWrap: 'anywhere' } },
            limits.map((x, i) => h('li', { key: i }, researchPick(x, zh))))) : null,
        h('div', { style: { ...muted, overflowWrap: 'anywhere' } },
          h('strong', null, T.researchFieldSlices + ': '), fcLabel + (fcNote ? ' \u00b7 ' + fcNote : '')),
        dates.length ? h('div', { style: { ...muted, overflowWrap: 'anywhere' } }, T.researchEvidenceDates + ': ' + dates.join(' \u00b7 ')) : null,
        h('div', { style: { display: 'grid', gap: '4px' } },
          h('div', { style: { ...muted, fontWeight: 650 } }, T.researchLinkedJobs),
          jobs.length ? h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '6px' } }, jobs.map(j => {
            const jid = String((j && j.job_id) || '');
            if (!jid) return null;
            if (j.available === true) {
              return h('button', {
                key: jid, type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-small cfdwb-research-job', 'data-research-job': jid,
                style: { ...btn, padding: '4px 8px', fontSize: '12px', whiteSpace: 'normal' },
                onClick: () => { if (typeof onOpenJob === 'function') onOpenJob(jid); },
              }, T.researchOpenJob.replace('{job}', jid));
            }
            return h('span', { key: jid, 'data-research-job-missing': jid, style: { ...muted, fontSize: '12px', overflowWrap: 'anywhere' } },
              jid + ' \u00b7 ' + T.researchLinkedJobMissing);
          })) : h('div', { style: { ...muted, fontSize: '12px' } }, T.researchNoLinkedJobs)),
        fileItems.length ? h('div', { style: { display: 'grid', gap: '4px' } },
          h('div', { style: { ...muted, fontWeight: 650 } }, T.researchReportsTitle),
          h('div', { style: { ...muted, fontSize: '11.5px' } }, T.researchReportIndexOnly),
          fileItems.map((f, i) => {
            const name = String((f && f.name) || '');
            if (!name) return null;
            const label = researchPick(f && f.label, zh) || researchPick(f && f.description, zh) || name;
            return h('div', { key: i, 'data-research-file': name, style: { fontSize: '12px', lineHeight: 1.5, overflowWrap: 'anywhere', color: 'var(--cfd-ink-2)' } },
              h('span', { style: { ...muted, fontSize: '11px', marginRight: '4px' } }, researchKindLabel(f && f.kind, T)),
              h('span', null, label + ' \u00b7 ' + name),
              f && f.available === false ? h('div', { style: { ...muted, fontSize: '11px', color: 'var(--cfd-amber-ink)' } }, T.researchFileMissing) : null);
          })) : h('div', { style: { ...muted, fontSize: '12px' } }, T.researchNoReports)
      );
    }
    function ResearchPanel({ T, data, loading, error, onOpenJob }) {
      const zh = isZhDict(T);
      const entries = data && Array.isArray(data.entries) ? data.entries : [];
      const loaded = !!data;
      return h('section', { className: 'cfdwb-card cfdwb-research-panel', 'data-research-panel': 'true', 'data-help': 'archive', style: { ...card } },
        h('div', { className: 'cfdwb-card-head' },
          h('h3', { className: 'cfdwb-card-title' }, h(Icon, { name: 'book', size: 16 }), h('span', null, T.researchTitle)),
          h('span', { className: 'cfdwb-card-sub' }, T.researchSubtitle)),
        (loading && !loaded) ? h('div', { className: 'cfdwb-jobs-muted', role: 'status' }, T.loading) :
          (error && !loaded) ? h('div', { className: 'cfdwb-jobs-warnbox', role: 'alert', 'data-research-empty': 'error' }, T.researchUnavailable + (error ? ' \u00b7 ' + error : '')) :
            !entries.length ? h('div', { className: 'cfdwb-jobs-empty', role: 'status', 'data-research-empty': 'empty' },
              h('div', { className: 'empty-ico', 'aria-hidden': true }, '\u25cc'), h('div', null, T.researchEmpty)) :
              h(React.Fragment, null,
                error ? h('div', { className: 'cfdwb-jobs-warnbox', role: 'alert', style: { marginBottom: '8px' } }, T.tasksCachedNotice + ' ' + error) : null,
                h('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '12px', alignItems: 'start' } },
                  entries.map(e => h(ResearchCard, { key: e.id, entry: e, T, zh, onOpenJob })))));
    }
    function ResearchAssetsPanel({ T, data, loading, error }) {
      const zh = isZhDict(T);
      const assets = data && Array.isArray(data.assets) ? data.assets : [];
      const loaded = !!data;
      return h('section', { className: 'cfdwb-card cfdwb-research-assets', 'data-research-assets': 'true', 'data-help': 'artifacts', style: { ...card } },
        h('div', { className: 'cfdwb-card-head' },
          h('h3', { className: 'cfdwb-card-title' }, h(Icon, { name: 'cubebox', size: 16 }), h('span', null, T.researchAssetsTitle)),
          h('span', { className: 'cfdwb-card-sub' }, T.researchAssetsNote)),
        (loading && !loaded) ? h('div', { className: 'cfdwb-jobs-muted', role: 'status' }, T.loading) :
          (error && !loaded) ? h('div', { className: 'cfdwb-jobs-errorbox', role: 'alert', 'data-research-assets-empty': 'error' }, T.researchAssetsUnavailable + (error ? ' \u00b7 ' + error : '')) :
            !assets.length ? h('div', { className: 'cfdwb-jobs-empty', role: 'status', 'data-research-assets-empty': 'empty' },
              h('div', { className: 'empty-ico', 'aria-hidden': true }, '\u25cc'), h('div', null, T.researchAssetsEmpty)) :
              h('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '8px', alignItems: 'start' } },
                assets.map((a, i) => {
                  const name = String(a.name || '');
                  if (!name) return null;
                  const desc = researchPick(a.description, zh);
                  return h('article', {
                    key: String(a.entry_id || '') + ':' + name + ':' + i, className: 'cfdwb-research-asset', 'data-research-asset': name,
                    style: { background: 'var(--cfd-surface-2)', border: '1px solid var(--cfd-line)', borderRadius: '12px', padding: '9px 10px', minWidth: 0, boxSizing: 'border-box', display: 'grid', gap: '3px' },
                  },
                    h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '6px', alignItems: 'center' } },
                      h('span', { className: 'cfdwb-jobs-pill', style: { fontSize: '11px' } }, researchKindLabel(a.kind, T)),
                      a.date ? h('span', { style: { ...muted, fontSize: '11px' } }, String(a.date)) : null,
                      a.study_id ? h('span', { style: { ...muted, fontSize: '11px' } }, T.researchStudyLabel + ': ' + String(a.study_id)) : null),
                    h('div', { style: { fontSize: '12px', lineHeight: 1.5, color: 'var(--cfd-ink)', overflowWrap: 'anywhere' } }, name),
                    desc ? h('div', { style: { ...muted, fontSize: '12px', overflowWrap: 'anywhere' } }, desc) : null,
                    a.available === false ? h('div', { style: { ...muted, fontSize: '11px', color: 'var(--cfd-amber-ink)' } }, T.researchFileMissing) : null);
                })));
    }

    function CfdWorkbench({ lang, onLangChange }) {
      const T = dictFor(lang);
      const zhUi = isZhDict(T);
      const [appearance, setAppearance] = React.useState(readAppearance);
      const [systemDark, setSystemDark] = React.useState(systemPrefersDark);
      React.useEffect(() => {
        if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return undefined;
        let mq;
        try { mq = window.matchMedia('(prefers-color-scheme: dark)'); } catch (e) { return undefined; }
        if (!mq) return undefined;
        const onChange = (ev) => { try { setSystemDark(!!(ev && ev.matches)); } catch (e) { /* ignore */ } };
        setSystemDark(!!mq.matches);
        try {
          if (typeof mq.addEventListener === 'function') { mq.addEventListener('change', onChange); return () => mq.removeEventListener('change', onChange); }
          if (typeof mq.addListener === 'function') { mq.addListener(onChange); return () => mq.removeListener(onChange); }
        } catch (e) { /* matchMedia listener optional */ }
        return undefined;
      }, []);
      const theme = resolveTheme(appearance, systemDark);
      const changeAppearance = (v) => {
        const next = APPEARANCE_VALUES.indexOf(v) >= 0 ? v : 'auto';
        setAppearance(next);
        storageStoreAppearance(next);
      };
      const [overview, setOverview] = React.useState(null);
      const [examples, setExamples] = React.useState([]);
      const [loadError, setLoadError] = React.useState('');
      const [examplesError, setExamplesError] = React.useState('');
      const [artifacts, setArtifacts] = React.useState(null);
      const [artifactsError, setArtifactsError] = React.useState('');
      const [research, setResearch] = React.useState(null);
      const [researchError, setResearchError] = React.useState('');
      const [researchLoaded, setResearchLoaded] = React.useState(false);
      const [openJobRequest, setOpenJobRequest] = React.useState(null);
      const [loading, setLoading] = React.useState(true);
      const [query, setQuery] = React.useState('');
      const [kb, setKb] = React.useState(null);
      const [kbBusy, setKbBusy] = React.useState(false);
      const [kbError, setKbError] = React.useState('');
      const [pfPath, setPfPath] = React.useState('');
      const [pf, setPf] = React.useState(null);
      const [pfBusy, setPfBusy] = React.useState(false);
      const [pfError, setPfError] = React.useState('');
      const TAB_IDS = ['tasks', 'archive', 'knowledge', 'maps', 'assets'];
      const [activeTab, setActiveTab] = React.useState(() => {
        const hs = readHashState();
        const wanted = hs.tab || storageGet('cfdwb_active_tab') || 'tasks';
        return TAB_IDS.includes(wanted) ? wanted : 'tasks';
      });
      const [overviewLoaded, setOverviewLoaded] = React.useState(false);
      const [examplesLoaded, setExamplesLoaded] = React.useState(false);
      const [artifactsLoaded, setArtifactsLoaded] = React.useState(false);
      const [lastOverviewAt, setLastOverviewAt] = React.useState(null);
      const [jobsHealth, setJobsHealth] = React.useState({ loading: true, error: '', hasData: false, reporting: null });
      const [artifactsLimit, setArtifactsLimit] = React.useState(12);
      const [artVisible, setArtVisible] = React.useState(4);
      const [artifactFilter, setArtifactFilter] = React.useState('');
      const kbSeq = React.useRef(0);
      const pfSeq = React.useRef(0);
      const [startState, setStartState] = React.useState('idle');
      const [startBusy, setStartBusy] = React.useState(false);
      const startMountedRef = React.useRef(true);
      const startAttemptRef = React.useRef(0);
      const startLockRef = React.useRef(false);
      const [helpRef, setHelpRef] = React.useState(null);
      const [helpLocked, setHelpLocked] = React.useState(false);
      const [helpCollapsed, setHelpCollapsed] = React.useState(false);
      const [rootWidth, setRootWidth] = React.useState(() => (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1440);
      const [helpDrawerOpen, setHelpDrawerOpen] = React.useState(false);
      const [jobsRefreshTick, setJobsRefreshTick] = React.useState(0);
      const rootRef = React.useRef(null);
      const helpPanelRef = React.useRef(null);
      const helpTitleRef = React.useRef(null);
      const helpDrawerOpeningRef = React.useRef(false);
      const helpLockedRef = React.useRef(false);
      const helpRefRef = React.useRef(null);
      helpRefRef.current = helpRef;
      const helpRailHidden = rootWidth > 0 && rootWidth < 1280;
      const detailNarrow = rootWidth > 0 && rootWidth < 1500;
      React.useEffect(() => {
        const el = rootRef.current;
        if (!el) return undefined;
        const readWidth = () => {
          let w = 0;
          try { w = el.getBoundingClientRect ? el.getBoundingClientRect().width : 0; } catch (e) { w = 0; }
          if (!w) w = el.clientWidth || 0;
          if (w > 0) setRootWidth(prev => Math.abs(prev - w) > 0.5 ? w : prev);
        };
        readWidth();
        let ro = null;
        try {
          if (typeof ResizeObserver !== 'undefined') {
            ro = new ResizeObserver(readWidth);
            ro.observe(el);
          }
        } catch (e) { ro = null; }
        if (typeof window !== 'undefined') window.addEventListener('resize', readWidth);
        return () => {
          if (ro) { try { ro.disconnect(); } catch (e) { /* ignore */ } }
          if (typeof window !== 'undefined') window.removeEventListener('resize', readWidth);
        };
      }, []);
      React.useEffect(() => {
        if (helpRailHidden) return undefined;
        if (helpDrawerOpen) { helpDrawerOpeningRef.current = false; setHelpDrawerOpen(false); }
        return undefined;
      }, [helpRailHidden, helpDrawerOpen]);
      React.useEffect(() => {
        if (!helpDrawerOpen) return undefined;
        let raf = null, guardTimer = null;
        const focusTitle = () => {
          const panelEl = helpPanelRef.current;
          const titleEl = helpTitleRef.current || (panelEl && panelEl.querySelector ? panelEl.querySelector('.cfdwb-help-title') : null);
          try { if (titleEl && typeof titleEl.focus === 'function') titleEl.focus(); } catch (e) { /* focus best-effort */ }
        };
        focusTitle();
        try { if (typeof requestAnimationFrame === 'function') raf = requestAnimationFrame(() => { focusTitle(); }); } catch (e) { raf = null; }
        try { if (typeof setTimeout === 'function') guardTimer = setTimeout(() => { helpDrawerOpeningRef.current = false; }, 90); } catch (e) { guardTimer = null; }
        const onEsc = (e) => {
          if (e && e.key === 'Escape') {
            try { e.preventDefault(); } catch (err) { /* ignore */ }
            closeHelpDrawer();
          }
        };
        if (typeof window !== 'undefined') window.addEventListener('keydown', onEsc);
        return () => {
          if (typeof window !== 'undefined') window.removeEventListener('keydown', onEsc);
          if (raf != null && typeof cancelAnimationFrame === 'function') { try { cancelAnimationFrame(raf); } catch (e) { /* ignore */ } }
          if (guardTimer != null && typeof clearTimeout === 'function') { try { clearTimeout(guardTimer); } catch (e) { /* ignore */ } }
          helpDrawerOpeningRef.current = false;
        };
      }, [helpDrawerOpen]);
      React.useEffect(() => {
        startMountedRef.current = true;
        return () => {
          startMountedRef.current = false;
          startAttemptRef.current += 1;
          startLockRef.current = false;
        };
      }, []);
      React.useEffect(() => {
        const rootEl = rootRef.current;
        if (!rootEl || typeof window === 'undefined' || typeof rootEl.addEventListener !== 'function') return undefined;
        const updateFrom = (target) => {
          if (helpLockedRef.current) return;
          // Opening the drawer resets to the workbench overview; ignore
          // focusin/pointerover from that same transition (e.g. the browser
          // focusing the first close button) until the overview focus settles.
          if (helpDrawerOpeningRef.current) return;
          const el = helpElementFrom(target);
          if (!el || !rootEl.contains(el)) return;
          const panelEl = helpPanelRef.current;
          if (panelEl && panelEl.contains(el)) {
            // Inside the help panel: only explicit data-help entries update, so the
            // text or scrollbar of the panel never replaces the explanation or flickers.
            const ownKey = helpDataKey(el, rootEl);
            if (ownKey) setHelpRef(prev => (prev && prev.id === ownKey ? prev : { id: ownKey }));
            return;
          }
          const next = helpResolveTarget(el, rootEl, T);
          if (!next) return;
          setHelpRef(prev => (helpRefSame(prev, next) ? prev : next));
        };
        let lastPointerAt = '';
        const onPointer = (e) => {
          const px = e && e.clientX, py = e && e.clientY;
          const at = (typeof px === 'number' && typeof py === 'number') ? (px + ',' + py) : '';
          // Layout shifts or keyboard-triggered scrolling can synthesize mouseover under a stationary pointer;
          // keep keyboard-focus help unless the pointer has actually moved.
          if (at && at === lastPointerAt) return;
          if (at) lastPointerAt = at;
          updateFrom(e && e.target);
        };
        const onFocusIn = (e) => { updateFrom(e && e.target); };
        const isAltKey = (e) => !!e && (e.code === 'AltLeft' || e.code === 'AltRight' || e.code === 'AltGraph' || (e.code == null && typeof e.getModifierState === 'function' && e.getModifierState('AltGraph')) || e.key === 'Alt');
        const lockNow = () => {
          if (helpLockedRef.current) return;
          helpLockedRef.current = true;
          setHelpLocked(true);
        };
        const unlockNow = () => {
          if (!helpLockedRef.current) return;
          helpLockedRef.current = false;
          setHelpLocked(false);
        };
        const onKeyDown = (e) => {
          if (!isAltKey(e)) return;
          try { e.preventDefault(); } catch (err) { /* ignore */ }
          lockNow();
        };
        const onKeyUp = (e) => {
          if (!isAltKey(e)) return;
          try { e.preventDefault(); } catch (err) { /* ignore */ }
          unlockNow();
        };
        const onBlur = () => { unlockNow(); };
        const onVisibility = () => {
          try { if (document.visibilityState === 'hidden') unlockNow(); } catch (err) { /* ignore */ }
        };
        rootEl.addEventListener('pointerover', onPointer, true);
        rootEl.addEventListener('mouseover', onPointer, true);
        rootEl.addEventListener('focusin', onFocusIn, true);
        window.addEventListener('keydown', onKeyDown, true);
        window.addEventListener('keyup', onKeyUp, true);
        window.addEventListener('blur', onBlur);
        try { document.addEventListener('visibilitychange', onVisibility); } catch (err) { /* ignore */ }
        return () => {
          rootEl.removeEventListener('pointerover', onPointer, true);
          rootEl.removeEventListener('mouseover', onPointer, true);
          rootEl.removeEventListener('focusin', onFocusIn, true);
          window.removeEventListener('keydown', onKeyDown, true);
          window.removeEventListener('keyup', onKeyUp, true);
          window.removeEventListener('blur', onBlur);
          try { document.removeEventListener('visibilitychange', onVisibility); } catch (err) { /* ignore */ }
          helpLockedRef.current = false;
        };
      }, [T]);

      const refresh = React.useCallback(async (fromTopbar) => {
        if (fromTopbar === true) setJobsRefreshTick(v => v + 1);
        setLoading(true); setLoadError(''); setExamplesError(''); setArtifactsError('');
        const [ovRes, exRes, artRes, resRes] = await Promise.allSettled([
          getJson('/api/overview'), getJson('/api/examples'),
          getJson('/api/artifacts?limit=' + artifactsLimit), getJson('/api/research'),
        ]);
        if (ovRes.status === 'fulfilled' && ovRes.value && ovRes.value.ok !== false) {
          setOverview(ovRes.value); setOverviewLoaded(true); setLastOverviewAt(new Date());
        } else {
          const msg = ovRes.status === 'rejected'
            ? friendlyErr(ovRes.reason, T)
            : ((ovRes.value && ovRes.value.message) || T.error);
          setLoadError(publicScrubText(msg) || T.error);
        }
        if (exRes.status === 'fulfilled' && exRes.value && Array.isArray(exRes.value.examples)) {
          const list = exRes.value.examples
            .filter(x => x && typeof x.path === 'string')
            .map(x => { const safePath = publicRelativePath(x.path); return safePath ? Object.assign({}, x, { path: safePath }) : null; })
            .filter(Boolean);
          setExamples(list);
          setExamplesLoaded(true);
          const preferred = list.find(x => x.preflight_ok) || list[0];
          setPfPath(prev => prev || (preferred && preferred.path) || '');
        } else {
          setExamplesError(publicScrubText(exRes.status === 'rejected' ? friendlyErr(exRes.reason, T) : ((exRes.value && exRes.value.message) || T.examplesError)) || T.examplesError);
        }
        if (artRes.status === 'fulfilled' && artRes.value && artRes.value.ok !== false) {
          setArtifacts(artRes.value); setArtifactsLoaded(true);
        } else {
          const msg = artRes.status === 'rejected'
            ? friendlyErr(artRes.reason, T)
            : ((artRes.value && (artRes.value.error || artRes.value.message)) || T.artsError);
          setArtifactsError(publicScrubText(msg) || T.artsError);
        }
        if (resRes.status === 'fulfilled' && resRes.value && resRes.value.ok !== false) {
          setResearch(resRes.value); setResearchLoaded(true); setResearchError('');
        } else {
          const msg = resRes.status === 'rejected'
            ? friendlyErr(resRes.reason, T)
            : ((resRes.value && (resRes.value.error || resRes.value.message)) || T.researchUnavailable);
          setResearchError(publicScrubText(msg) || T.researchUnavailable);
        }
        setLoading(false);
      }, [T.examplesError, T.error, T.researchUnavailable, artifactsLimit]);
      React.useEffect(() => { refresh(); }, [refresh]);

      const selectTab = (id, focus) => {
        if (!TAB_IDS.includes(id)) return;
        setActiveTab(id); storageSet('cfdwb_active_tab', id); writeHashState({ tab: id });
        if (focus && typeof document !== 'undefined') {
          try { requestAnimationFrame(() => { const el = document.getElementById('cfdwb-tab-' + id); if (el) el.focus(); }); } catch (e) { /* ignore */ }
        }
      };
      const openResearchJob = (jobId) => {
        if (!jobId) return;
        const wanted = String(jobId);
        setOpenJobRequest(prev => ({ jobId: wanted, tick: (prev && prev.tick ? prev.tick : 0) + 1 }));
        selectTab('tasks');
      };
      const onTabKeyDown = (e, idx) => {
        let next = idx;
        if (e.key === 'ArrowRight') next = (idx + 1) % TAB_IDS.length;
        else if (e.key === 'ArrowLeft') next = (idx - 1 + TAB_IDS.length) % TAB_IDS.length;
        else if (e.key === 'Home') next = 0;
        else if (e.key === 'End') next = TAB_IDS.length - 1;
        else return;
        e.preventDefault(); selectTab(TAB_IDS[next], true);
      };

      async function searchKb() {
        if (kbBusy) return;
        const q = query.trim();
        if (!q) { setKbError(T.askEmpty); return; }
        const seq = ++kbSeq.current;
        setKbBusy(true); setKbError('');
        try {
          const data = await getJson('/api/knowledge?limit=5&q=' + encodeURIComponent(q));
          if (seq !== kbSeq.current) return;
          if (!data || data.ok !== true) {
            setKb(null); setKbError(publicScrubText((data && data.message) || T.error));
          } else { setKb(data); }
        } catch (e) {
          if (seq === kbSeq.current) { setKb(null); setKbError(publicScrubText(e && e.message ? e.message : String(e)) || T.error); }
        } finally {
          if (seq === kbSeq.current) setKbBusy(false);
        }
      }

      async function preflight() {
        if (pfBusy) return;
        const path = pfPath.trim();
        if (!path) { setPfError(T.pfPathLabel); return; }
        const seq = ++pfSeq.current;
        setPfBusy(true); setPfError(''); setPf(null);
        try {
          const data = await postJson('/api/preflight', { yaml_path: path });
          if (seq === pfSeq.current) setPf(data);
        } catch (e) {
          if (seq === pfSeq.current) setPfError(publicScrubText(e && e.message ? e.message : String(e)) || T.error);
        } finally {
          if (seq === pfSeq.current) setPfBusy(false);
        }
      }

      const online = !!overview && !loadError;
      const kbInfo = (overview && overview.knowledge && typeof overview.knowledge === 'object') ? overview.knowledge : {};
      const envs = (overview && Array.isArray(overview.environment)) ? overview.environment : [];
      const storage = (overview && Array.isArray(overview.storage)) ? overview.storage.filter(x => x && typeof x === 'object') : [];
      const asObj = (v) => (v && typeof v === 'object' && !Array.isArray(v)) ? v : {};
      const artRecent = (artifacts && Array.isArray(artifacts.recent)) ? artifacts.recent.filter(x => x && typeof x === 'object') : [];
      const artTotals = (artifacts && artifacts.totals && typeof artifacts.totals === 'object') ? artifacts.totals : {};
      const artGroupsTotal = artifacts && artifacts.total_groups != null ? artifacts.total_groups : 0;
      const topics = Array.isArray(kbInfo.topics) ? kbInfo.topics.filter(x => typeof x === 'string') : [];
      const evidence = (kb && Array.isArray(kb.results)) ? kb.results.filter(x => x && typeof x === 'object') : [];
      const aliases = (kb && Array.isArray(kb.aliases_applied)) ? kb.aliases_applied.filter(x => typeof x === 'string') : [];
      const exampleList = Array.isArray(examples) ? examples : [];
      const pfErrors = (pf && Array.isArray(pf.errors)) ? pf.errors : [];
      const pfWarnings = (pf && Array.isArray(pf.warnings)) ? pf.warnings : [];
      const jobsFailed = !!(jobsHealth && jobsHealth.error && !jobsHealth.loading);
      const partialMessages = [];
      if (loadError && overview) partialMessages.push({ label: T.partialHealth, msg: loadError });
      if (examplesError && examplesLoaded) partialMessages.push({ label: T.examplesError, msg: examplesError });
      else if (examplesError && !examplesLoaded && overview) partialMessages.push({ label: T.examplesError, msg: examplesError });
      if (artifactsError && artifactsLoaded) partialMessages.push({ label: T.artsTitle, msg: artifactsError });
      else if (artifactsError && !artifactsLoaded && overview) partialMessages.push({ label: T.artsTitle, msg: artifactsError });
      if (jobsFailed) partialMessages.push({ label: T.tasksTitle, msg: jobsHealth.error });
      const initialLoading = loading && !overview && !overviewLoaded;
      const offlineNow = !loading && !overview && (!!loadError || !overviewLoaded);
      let healthTone = 'ok';
      if (initialLoading) healthTone = 'idle';
      else if (offlineNow) healthTone = 'error';
      else if (loading) healthTone = 'idle';
      else if (partialMessages.length || loadError) healthTone = 'warn';
      const statusText = healthTone === 'idle' ? (overview ? T.loading : T.checkingHealth) :
        (healthTone === 'warn' ? T.partialHealth : (healthTone === 'error' ? T.offline : T.online));
      const statusToneCls = healthTone === 'ok' ? 'ok' : (healthTone === 'warn' ? 'warn' : (healthTone === 'error' ? 'danger' : 'idle'));
      const grid3 = { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: '12px', alignItems: 'start' };
      const grid2 = { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: '12px', alignItems: 'start' };
      const startPrompt = String(T.startPrompt || '').trim();
      const getStartWorkspace = () => {
        try { return typeof cfdWorkspaceBridge === 'function' ? cfdWorkspaceBridge() : null; } catch (e) { return null; }
      };
      const startWorkspace = getStartWorkspace();
      const startCapable = !!(startWorkspace && typeof startWorkspace.startSession === 'function');
      const beginCfdAnalysis = () => {
        if (startBusy || startLockRef.current) return;
        const attempt = ++startAttemptRef.current;
        startLockRef.current = true;
        const isCurrent = () => startMountedRef.current && startAttemptRef.current === attempt;
        const fail = () => {
          if (!isCurrent()) return;
          startLockRef.current = false;
          setStartState('failed');
          setStartBusy(false);
        };
        setStartBusy(true);
        let result;
        try {
          const workspace = getStartWorkspace();
          if (!workspace || typeof workspace.startSession !== 'function') {
            if (isCurrent()) { startLockRef.current = false; setStartState('unavailable'); setStartBusy(false); }
            return;
          }
          result = workspace.startSession(undefined, { prompt: startPrompt, whenDraftExists: 'keep' });
        } catch (e) {
          fail();
          return;
        }
        let thenable = false;
        try { thenable = !!(result && typeof result.then === 'function'); } catch (e) { fail(); return; }
        if (thenable) {
          try {
            Promise.resolve(result).then(
              () => {
                if (!isCurrent()) return;
                setStartState('started');
                setStartBusy(false);
              },
              () => { fail(); }
            );
          } catch (e) { fail(); }
          return;
        }
        if (isCurrent()) {
          setStartState('started');
          setStartBusy(false);
        }
      };
      const startFallback = !startCapable || startState !== 'idle';
      const startFallbackMsg = (!startCapable || startState === 'unavailable') ? T.startFallbackUnavailable :
        (startState === 'failed' ? T.startFallbackFailed : T.startFallbackStarted);
      const startCard = h('section', {
        className: 'cfdwb-start', role: 'region', 'aria-labelledby': 'cfdwb-start-title',
        'data-cfd-start': startCapable ? 'ready' : 'fallback',
        'data-help': 'routeB',
      },
        h('div', { className: 'cfdwb-start-main' },
          h('div', { className: 'cfdwb-start-copy' },
            h('span', { className: 'cfdwb-start-ico', 'aria-hidden': true }, h(Icon, { name: 'activity', size: 19 })),
            h('div', { style: { minWidth: 0 } },
              h('div', { className: 'cfdwb-start-kicker' }, T.startRole),
              h('h2', { id: 'cfdwb-start-title', className: 'cfdwb-start-title' }, T.startTitle),
              h('p', { className: 'cfdwb-start-lead' }, T.startLead))),
          startCapable ? h('div', { className: 'cfdwb-start-actions' },
            h('button', {
              type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary cfdwb-start-btn', onClick: beginCfdAnalysis,
              disabled: startBusy || startState === 'started', 'aria-busy': startBusy ? 'true' : undefined,
            }, h(Icon, { name: 'activity', size: 15 }), h('span', null, startBusy ? T.startBusy : T.startButton)),
            h('p', { className: 'cfdwb-start-hint' }, T.startHint)) : null),
        startFallback ? h('div', { className: 'cfdwb-start-fallback' },
          h('div', { className: 'cfdwb-start-fallback-title' }, T.startFallbackTitle + ' · ' + startFallbackMsg),
          h('ol', { className: 'cfdwb-start-steps' }, h('li', null, T.startStep1), h('li', null, T.startStep2)),
          h('div', { className: 'cfdwb-start-prompt' },
            h('code', null, startPrompt),
            h(CopyButton, { text: startPrompt, label: T.startCopy, T, small: true }))) : null);
      const closeHelpDrawer = () => {
        helpDrawerOpeningRef.current = false;
        setHelpDrawerOpen(false);
        try {
          if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => {
            const b = typeof document !== 'undefined' ? document.querySelector('[data-help-open]') : null;
            if (b && typeof b.focus === 'function') b.focus();
          });
        } catch (e) { /* focus restore best-effort */ }
      };
      const toggleHelpDrawer = () => {
        if (helpDrawerOpen) { closeHelpDrawer(); return; }
        if (!helpLockedRef.current) {
          helpDrawerOpeningRef.current = true;
          setHelpRef({ id: 'about' });
        }
        setHelpDrawerOpen(true);
      };
      const topbar = h('header', { className: 'cfdwb-topbar' },
        h('div', { className: 'cfdwb-topbar-in' },
          h('div', { className: 'cfdwb-brand' },
            h('span', { className: 'cfdwb-brand-mark', 'aria-hidden': true },
              h('svg', { viewBox: '0 0 24 24', width: 20, height: 20, fill: 'none', stroke: '#fff', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round' },
                h('path', { d: 'M4 9h11a3 3 0 0 1 3 3a3 3 0 0 1-3 3H4' }),
                h('path', { d: 'M4 12h10' }),
                h('circle', { cx: 19.5, cy: 17.5, r: 1.6, fill: '#67E8F9', stroke: 'none' }))),
            h('span', { className: 'cfdwb-brand-name' }, 'CFDAutoPipe'),
            h('span', { className: 'cfdwb-brand-sep', 'aria-hidden': true }),
            h('span', { className: 'cfdwb-brand-sub' }, T.footerTitle)),
          h('div', { className: 'cfdwb-top-right' },
            h('span', { className: 'cfdwb-status tone-' + statusToneCls, role: 'status', 'aria-live': 'polite', 'data-help': 'status' },
              h('span', { className: 'cfdwb-status-dot', 'aria-hidden': true }),
              h('span', null, statusText),
              (healthTone === 'ok' && lastOverviewAt) ? h('span', { className: 'cfdwb-status-time' }, '· ' + fmtClock(lastOverviewAt.toISOString())) : null),
            h(LanguageControl, { lang, onChange: (next) => { if (typeof onLangChange === 'function') onLangChange(next); }, T }),
            helpRailHidden ? h('button', {
              type: 'button', className: 'cfdwb-btn cfdwb-help-open', 'data-help-open': 'true',
              'aria-expanded': helpDrawerOpen ? 'true' : 'false', 'aria-controls': 'cfdwb-help-body',
              'aria-label': T.helpDrawerLabel || T.helpButton || 'Help', title: T.helpDrawerLabel || T.helpButton || 'Help',
              onClick: toggleHelpDrawer,
            }, h('span', { className: 'help-q', 'aria-hidden': true }, '?'), h('span', null, T.helpButton || '帮助 / ?')) : null,
            h(AppearanceControl, { appearance, onChange: changeAppearance, T }),
            h('button', { type: 'button', className: 'cfdwb-btn cfdwb-top-refresh', onClick: () => refresh(true), disabled: loading, 'aria-busy': loading, title: T.refreshAllTitle || T.refresh }, h(Icon, { name: 'refresh', size: 14 }), h('span', null, loading ? T.loading : T.refresh)))));

      const offlineBox = offlineNow
        ? h('div', { className: 'cfdwb-offline', role: 'alert', 'data-help': 'artifacts' },
          h('div', { className: 'cfdwb-offline-head' }, h(Icon, { name: 'alert', size: 18 }), h('span', null, T.tasksLoadErrorTitle)),
          h('div', { className: 'cfdwb-jobs-errorbox' },
            h('div', { style: { marginBottom: '5px', fontWeight: 600 } }, loadError || T.offline),
            h('div', { className: 'cfdwb-jobs-muted' }, T.offlineHint),
            h('div', { style: { marginTop: '8px' } }, h('button', { type: 'button', className: 'cfdwb-btn', style: btn, onClick: () => refresh(true), disabled: loading }, T.tasksRetry))))
        : null;

      const partialBanner = (!loading && overview && partialMessages.length)
        ? h('div', { className: 'cfdwb-jobs-banner warn', role: 'alert', style: { margin: 0 } },
          h('span', { className: 'bar-icon', 'aria-hidden': true }, '!'),
          h('div', { className: 'bar-body' },
            h('div', { className: 'bar-title' }, T.partialHealth),
            h('div', { className: 'bar-desc' },
              partialMessages.slice(0, 4).map((p, i) => h('div', { key: i }, p.label + ': ' + p.msg)),
              h('div', { style: { marginTop: '6px' } }, h('button', { type: 'button', className: 'cfdwb-btn', style: { ...btn, minHeight: '40px', padding: '6px 10px' }, onClick: () => refresh(true) }, T.tasksRefresh)))))
        : null;

      const envErrors = envs.filter(e => e && e.error);
      const envFold = envs.length === 0 ? h('div', { style: muted }, T.envNone) : h('details', { className: 'cfdwb-onb-fold', 'data-onb-fold': 'env' },
        h('summary', null, T.onbEnvFold + ' (' + envs.length + ')'),
        h('div', { style: { marginTop: '6px' } }, envs.map((e, i) =>
          h('div', { key: i, style: { marginBottom: i < envs.length - 1 ? '10px' : 0 } },
            e && e.error ? h('div', { style: errText }, publicText(e.error)) : h('div', null,
              h(KV, { label: T.version, value: publicText(e.version) }))))));
      const envCard = h('section', { style: card, 'aria-busy': loading, 'data-help': 'artifacts' },
        h(CardTitle, null, T.envTitle),
        (loading && !overviewLoaded) ? h('div', { style: muted, role: 'status' }, T.loading) :
          !overviewLoaded ? h('div', { className: 'cfdwb-jobs-errorbox', role: 'alert' }, T.envUnavailable + ': ' + (loadError || T.offline)) :
          h(React.Fragment, null,
          loadError ? h('div', { className: 'cfdwb-jobs-warnbox', role: 'alert', style: { marginBottom: '8px' } }, T.tasksCachedNotice) : null,
          envErrors.length ? h('div', { style: { ...errText, marginBottom: '8px' }, role: 'alert' }, envErrors.map(e => publicText(e.error)).join(' · ')) : null,
          h('p', { className: 'cfdwb-onb-summary' }, envs.length ? T.onbEnvSummary.replace('{n}', String(envs.length)) : T.onbEnvNone),
          envFold));

      const kbSummaryText = T.onbKbSummary.replace('{v}', String(kbInfo.verified_evidence ?? '—')).replace('{t}', String(kbInfo.evidence ?? '—')).replace('{n}', String(topics.length));
      const kbFold = h('details', { className: 'cfdwb-onb-fold', 'data-onb-fold': 'kb' },
        h('summary', null, T.onbKbFold),
        h('div', { style: { marginTop: '6px' } },
          h(KV, { label: T.sources, value: (kbInfo.verified_sources ?? '—') + ' / ' + (kbInfo.sources ?? '—') }),
          h(KV, { label: T.evidence, value: (kbInfo.verified_evidence ?? '—') + ' / ' + (kbInfo.evidence ?? '—') }),
          h(KV, { label: T.topics, value: topics.length })));
      const kbCard = h('section', { style: card, 'aria-busy': loading, 'data-help': 'evidence' },
        h(CardTitle, null, T.kbTitle),
        (loading && !overviewLoaded) ? h('div', { style: muted, role: 'status' }, T.loading) :
          !overviewLoaded ? h('div', { className: 'cfdwb-jobs-errorbox', role: 'alert' }, T.kbUnavailable + ': ' + (loadError || T.offline)) :
          h(React.Fragment, null,
          loadError ? h('div', { className: 'cfdwb-jobs-warnbox', role: 'alert', style: { marginBottom: '8px' } }, T.tasksCachedNotice) : null,
          kbInfo.error ? h('div', { style: errText, role: 'alert' }, publicText(kbInfo.error)) : h(React.Fragment, null,
            h('p', { className: 'cfdwb-onb-summary' }, kbSummaryText),
            kbFold)));

      const policyCard = h('section', { style: card, 'data-help': 'routeB' },
        h(CardTitle, null, T.policyTitle),
        h('p', { className: 'cfdwb-onb-summary', style: { margin: 0 } }, T.onbPolicySummary),
        h('details', { className: 'cfdwb-onb-fold', 'data-onb-fold': 'policy' },
          h('summary', null, T.onbPolicyFold),
          h('div', { style: { marginTop: '6px' } },
            h('p', { style: { ...muted, margin: 0 } }, T.policy),
            storage.length > 0 ? h('div', { style: { marginTop: '12px', paddingTop: '10px', borderTop: '1px solid var(--dsw-alias-border-l1)' } },
              h('div', { style: { ...muted, fontWeight: 600, marginBottom: '4px' } }, T.storageTitle),
              storage.map((s, i) => h('div', { key: i, style: { ...muted, display: 'flex', justifyContent: 'space-between', gap: '8px', padding: '2px 0' } },
                h('span', null, String(s.drive || '?')),
                h('span', { style: { color: Number(s.free_gb) < 5 ? 'var(--dsw-alias-state-error-primary)' : 'var(--dsw-alias-label-primary)' } },
                  String(s.free_gb ?? '—') + ' GB ' + T.storageFree + ' / ' + String(s.total_gb ?? '—') + ' GB')))) : null)));

      const trustMap = { external_primary: T.kbTrustExternal, vendor_primary: T.kbTrustVendor, internal: T.kbTrustInternal, secondary: T.kbTrustSecondary };
      const trustCls = { external_primary: '', vendor_primary: ' vendor', internal: ' internal', secondary: ' secondary' };
      const evidenceRows = evidence.map((x, i) => {
        const tierKey = String(x.trust_tier || '');
        const tierLabel = trustMap[tierKey] || '';
        const quote = publicScrubText(x.quote || '');
        const locator = publicScrubText(x.locator || '');
        const evId = publicScrubText(x.id || '');
        const citation = publicScrubText(x.citation || '');
        const sourceId = publicScrubText(x.source_id || '');
        const hasDetails = !!(quote || locator || x.source_id);
        return h('article', { key: x.id || i, className: 'cfdwb-evidence-card' + (i === 0 ? ' lead' : '') },
          h('div', { className: 'cfdwb-ev-head' },
            h('span', { className: 'cfdwb-ev-id' }, evId || '—'),
            tierLabel ? h('span', { className: 'cfdwb-ev-tier' + (trustCls[tierKey] || '') }, tierLabel) : null,
            h('div', { className: 'cfdwb-ev-meta' },
              x.confidence != null ? h('span', { className: 'conf' }, T.kbConfidence + ': ' + String(x.confidence)) : null,
              x.score !== undefined ? h('span', null, T.score + ': ' + String(x.score)) : null)),
          h('div', null,
            h('span', { className: 'cfdwb-ev-readtag' }, zhUi ? '已核验结论摘要' : 'Verified claim summary'),
            h('p', { className: 'cfdwb-ev-claim' }, x.claim ? publicScrubText(x.claim) : T.kbClaimFallback)),
          (x.scope || x.caveats) ? h('div', { className: 'cfdwb-ev-boxes' },
            x.scope ? h('div', { className: 'cfdwb-ev-box' },
              h('div', { className: 'cfdwb-ev-box-title' }, h(Icon, { name: 'shield', size: 13 }), h('span', null, T.kbScope)),
              h('div', { className: 'cfdwb-ev-box-text' }, publicScrubText(x.scope))) : null,
            x.caveats ? h('div', { className: 'cfdwb-ev-box caveat' },
              h('div', { className: 'cfdwb-ev-box-title' }, h(Icon, { name: 'alert', size: 13 }), h('span', null, T.kbCaveatTitle)),
              h('div', { className: 'cfdwb-ev-box-text' }, publicScrubText(x.caveats))) : null) : null,
          h('div', { className: 'cfdwb-ev-source' },
            h('div', { className: 'cfdwb-ev-cite' },
              h('span', { className: 'cite-ico', 'aria-hidden': true }, h(Icon, { name: 'book', size: 14 })),
              h('span', null, citation || T.kbNoCitation)),
            h('div', { className: 'cfdwb-ev-actions' },
              h(CopyButton, { text: citation || evId || '', label: T.kbCopyCitation, T, small: true }),
              evId ? h(CopyButton, { text: evId, label: T.kbCopyId, T, small: true }) : null)),
          hasDetails ? h('details', { className: 'cfdwb-ev-details' },
            h('summary', null, T.kbExcerpt),
            h('div', { className: 'cfdwb-ev-quote' },
              quote ? h(React.Fragment, null, h('div', { className: 'q-label' }, 'QUOTE'), h('div', { className: 'q-text' }, quote)) : null,
              locator ? h(React.Fragment, null, h('div', { className: 'q-label' }, 'LOCATOR'), h('div', { className: 'q-text cfdwb-jobs-mono' }, locator)) : null,
              sourceId ? h('div', { className: 'cfdwb-jobs-muted' }, 'source_id: ' + sourceId) : null)) : null);
      });

      const kbSection = h('section', { className: 'cfdwb-card cfdwb-search-card', 'data-help': 'evidence' },
        h('div', { className: 'cfdwb-search-head' },
          h('div', { className: 'sh-main' },
            h('span', { className: 'cfdwb-search-ico', 'aria-hidden': true }, h(Icon, { name: 'search', size: 18 })),
            h('div', null,
              h('h2', { className: 'cfdwb-search-title' }, T.askTitle))),
          h('div', { className: 'cfdwb-jobs-row', style: { justifyContent: 'flex-end' } },
            h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary cfdwb-jobs-btn-small', title: T.kmOpenHint, onClick: () => selectTab('maps', false) }, h(Icon, { name: 'cubebox', size: 14 }), h('span', null, T.kmOpenFromKnowledge)),
            h('span', { className: 'cfdwb-jobs-badge route-b' }, T.kbSortNote))),
        h('div', { className: 'cfdwb-searchbar', role: 'search' },
          h('input', { className: 'cfdwb-input cfdwb-search-input', type: 'search', value: query,
            placeholder: T.askPlaceholder, 'aria-label': T.askTitle,
            onChange: e => { setQuery(e.target.value); setKb(null); setKbError(''); },
            onKeyDown: e => { if (e.key === 'Enter') searchKb(); } }),
          query ? h('button', { type: 'button', className: 'cfdwb-search-clear', 'aria-label': T.kbClear, title: T.kbClear, onClick: () => { setQuery(''); setKb(null); setKbError(''); } }, '✕') : null,
          h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary cfdwb-search-btn', onClick: searchKb, disabled: kbBusy, 'aria-busy': kbBusy }, kbBusy ? T.loading : T.ask)),
        h('div', { className: 'cfdwb-search-scope' }, h('span', null, T.kbScopeNote), h('span', null, T.kmOpenHint)),
        h('details', { className: 'cfdwb-onb-faq', 'data-onb-faq': 'knowledge' },
          h('summary', null, T.onbKbFaqQ),
          h('div', { className: 'cfdwb-onb-faq-a' }, T.onbKbFaqA)),
        kbError ? h('div', { className: 'cfdwb-callout warn', role: 'alert', style: { marginTop: '10px' } }, h('span', { className: 'callout-ico', 'aria-hidden': true }, '!'), h('span', null, kbError)) : null,
        aliases.length > 0 ? h('div', { className: 'cfdwb-kb-status', style: { marginTop: '10px' } }, T.aliases + ': ' + aliases.map(publicScrubText).join(' / ')) : null,
        (!kb && !kbError) ? h('div', { className: 'cfdwb-live-empty', style: { marginTop: '12px' } }, T.askEmpty) : null,
        (kb && evidence.length === 0) ? h('div', { className: 'cfdwb-live-empty', style: { marginTop: '12px' }, role: 'status', 'aria-live': 'polite' }, T.askNone) : null,
        evidence.length ? h('div', { className: 'cfdwb-search-results-head', role: 'status', 'aria-live': 'polite' },
          h('span', null, h('strong', null, T.kbHits.replace('{n}', String(evidence.length)))),
          h('span', null, T.kbScrollNote)) : null,
        evidenceRows.length ? h('div', { className: 'cfdwb-jobs-kbresults', style: { borderTop: 0, marginTop: '0' } },
          h('div', { className: 'cfdwb-evidence-list' }, evidenceRows)) : null);

      const pfResult = pf ? h('div', { className: 'cfdwb-pf-result ' + (pf.ok ? 'ok' : 'fail'), role: 'status', 'aria-live': 'polite' },
        h('div', { className: 'cfdwb-pf-result-title' }, h(Icon, { name: pf.ok ? 'shield' : 'alert', size: 16 }), h('span', null, pf.ok ? T.pfOk : T.pfFail)),
        (pfErrors.length > 0) ? h('div', { style: { marginBottom: '7px' } },
          h('div', { className: 'cfdwb-section-label' }, T.errors),
          h('div', { className: 'err-list' }, pfErrors.map((e, i) => h('div', { key: i, style: errText }, '• ' + publicScrubText(e))))) : null,
        (pfWarnings.length > 0) ? h('div', null,
          h('div', { className: 'cfdwb-section-label' }, T.warnings),
          h('div', { className: 'err-list' }, pfWarnings.map((w, i) => h('div', { key: i, className: 'cfdwb-warnline' }, '• ' + publicScrubText(w))))) : null,
        pf.ok && String(pf.path || '').includes('workbench_preflight_demo') ? h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '6px' } }, T.pfBlockedNote) : null) : null;

      const selectValue = exampleList.some(ex => ex.path === pfPath) ? pfPath : '';
      const pfSection = h('section', { className: 'cfdwb-card cfdwb-pf-card', 'data-help': 'preflight' },
        h('div', { className: 'cfdwb-pf-head' },
          h('span', { className: 'pf-ico', 'aria-hidden': true }, h(Icon, { name: 'flask', size: 18 })),
          h('div', { style: { minWidth: 0 } },
            h('h3', { className: 'cfdwb-card-title' }, T.pfTitle),
            h('p', { className: 'cfdwb-pf-intro' }, T.pfIntro))),
        (loading && !examplesLoaded) ? h('div', { className: 'cfdwb-jobs-muted', role: 'status' }, T.loading) : h('div', { className: 'cfdwb-pf-form' },
          examplesError ? h('div', { className: 'cfdwb-callout warn', role: 'alert' }, h('span', { className: 'callout-ico', 'aria-hidden': true }, '!'), h('span', null, examplesError)) : null,
          h('select', { className: 'cfdwb-select', style: { width: '100%' },
            'aria-label': T.pfChoose, value: selectValue,
            onChange: e => { setPfPath(e.target.value); setPf(null); setPfError(''); } },
            h('option', { value: '' }, T.pfPick),
            exampleList.length === 0 ? h('option', { value: '__none__', disabled: true }, T.pfNone) :
              exampleList.map(ex => h('option', { key: ex.path, value: ex.path },
                ex.path + (ex.preflight_ok ? ' · ' + T.pfReady : '')))),
          h('div', { className: 'cfdwb-pf-row' },
            h('input', { className: 'cfdwb-input', value: pfPath,
              'aria-label': T.pfPathLabel, placeholder: T.pfPathPlaceholder,
              onChange: e => { setPfPath(e.target.value); setPf(null); setPfError(''); },
              onKeyDown: e => { if (e.key === 'Enter') preflight(); } }),
            h('button', { type: 'button', className: 'cfdwb-jobs-btn cfdwb-jobs-btn-primary', onClick: preflight,
              disabled: pfBusy || !pfPath.trim(), 'aria-busy': pfBusy }, pfBusy ? T.loading : T.pfRun))),
        pfError ? h('div', { className: 'cfdwb-callout danger', role: 'alert', style: { marginTop: '9px' } }, h('span', { className: 'callout-ico', 'aria-hidden': true }, '×'), h('span', null, T.error + ': ' + pfError)) : null,
        h('div', { style: { marginTop: '10px' } }, pfResult),
        !loading && !pf && !pfError ? h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '8px' } }, T.pfChoose + ': ' + (pfPath || '—')) : null);

      const artQuery = artifactFilter.trim().toLowerCase();
      const artFiltered = artRecent.filter(g => {
        if (!artQuery) return true;
        try { return JSON.stringify(g).toLowerCase().indexOf(artQuery) >= 0; } catch (e) { return true; }
      });
      const artifactRows = artFiltered.map((g, i) => {
        const m = (g.metrics && typeof g.metrics === 'object') ? g.metrics : {};
        const counts = Object.entries(g.file_counts && typeof g.file_counts === 'object' ? g.file_counts : {})
          .map(([k, v]) => k + '×' + v).join(' · ');
        const metricParts = [];
        if (m.CL != null) metricParts.push('CL=' + m.CL);
        if (m.CD != null) metricParts.push('CD=' + m.CD);
        if (m.CM != null) metricParts.push('CM=' + m.CM);
        if (m.iterations != null) metricParts.push('iterations=' + m.iterations);
        if (m.units != null) metricParts.push('units=' + m.units);
        if (m.node_count != null && m.face_count != null && m.cell_count != null) metricParts.push('nodes/faces/cells=' + m.node_count + '/' + m.face_count + '/' + m.cell_count);
        const statusMap = {
          done: T.artsDone, failed: T.artsFailed, validated: T.artsValidated, invalid: T.artsInvalid,
        };
        const statusLabel = statusMap[g.status] || T.artsRecorded;
        const statusFailed = g.status === 'failed' || g.status === 'invalid';
        const statusPass = g.status === 'done' || g.status === 'validated';
        const fileList = Array.isArray(g.files) ? g.files.filter(f => f && typeof f === 'object') : [];
        const keyFiles = fileList.filter(f => f.kind === 'validation' || f.kind === 'postprocess' || f.kind === 'mesh_or_solution');
        const keyFilesText = keyFiles.map(f => publicFileLabel(f.name) + ' (' + String(f.size_bytes) + ' B)').join(' · ');
        const pillTone = statusFailed ? 'danger' : (statusPass ? 'pass' : 'neutral');
        const pillIcon = statusFailed ? '×' : (statusPass ? '✓' : '•');
        const artifactPath = g.path != null && String(g.path).trim()
          ? (publicRelativePath(g.path) || T.artsPathHidden)
          : (publicRelativePath(g.id) || T.artsPathHidden);
        const artDetailCount = metricParts.length + fileList.length;
        return h('article', { key: g.id || i, className: 'cfdwb-artifact' },
          h('div', { className: 'cfdwb-artifact-head' },
            statusLabel ? h('span', { className: 'cfdwb-jobs-pill ' + pillTone }, h('span', { className: 'ico', 'aria-hidden': true }, pillIcon), h('span', null, String(statusLabel))) : null,
            h('span', { className: 'cfdwb-artifact-modified' }, publicText(g.modified, ''))),
          h('div', { className: 'cfdwb-artifact-path' }, artifactPath),
          h('p', { className: 'cfdwb-onb-plain cfdwb-artifact-plain', 'data-onb-plain': 'artifact' }, artifactPlainSummary(g, T)),
          artDetailCount ? h('details', { className: 'cfdwb-ev-details cfdwb-onb-artifact-detail', 'data-onb-fold': 'artifact' },
            h('summary', null, T.onbArtFold.replace('{n}', String(artDetailCount))),
            metricParts.length ? h('div', { className: 'cfdwb-artifact-metrics' }, metricParts.map((p, idx) => h('span', { key: idx, className: 'cfdwb-jobs-opchip' }, p))) : null,
            keyFilesText ? h('div', { className: 'cfdwb-artifact-meta' }, T.artsFiles + ': ' + keyFilesText) : null,
            counts ? h('div', { className: 'cfdwb-artifact-meta' }, (keyFilesText ? '' : T.artsFiles + ': ') + counts) : null) : null);
      });
      const artifactsSection = h('section', { className: 'cfdwb-card', 'aria-busy': loading, 'data-help': 'artifacts' },
        h('div', { className: 'cfdwb-card-head' },
          h('h3', { className: 'cfdwb-card-title' }, h(Icon, { name: 'cubebox', size: 16 }), h('span', null, T.artsTitle)),
          h('span', { className: 'cfdwb-card-sub' }, T.artsGroups + ': ' + String(artGroupsTotal) + ' · ' + T.artsTotals + ': ' + String(artTotals.project_runs ?? '—') +
            ' · ' + T.artsOutput + ': ' + String(artTotals.output_dirs ?? '—'))),
        (loading && !artifactsLoaded) ? h('div', { className: 'cfdwb-jobs-muted', role: 'status' }, T.loading) :
          (artifactsError && !artifactsLoaded) ? h('div', { className: 'cfdwb-jobs-errorbox', role: 'alert' }, T.artifactsUnavailable + ': ' + artifactsError) :
            h(React.Fragment, null,
              artifactsError ? h('div', { className: 'cfdwb-jobs-warnbox', role: 'alert', style: { marginBottom: '8px' } }, T.tasksCachedNotice + ' ' + artifactsError) : null,
              (artifacts && artRecent.length === 0) ? h('div', { className: 'cfdwb-jobs-empty', role: 'status' }, h('div', { className: 'empty-ico', 'aria-hidden': true }, '◌'), h('div', null, T.artsNone)) :
                h('div', null,
                  h('div', { className: 'cfdwb-jobs-row', style: { marginBottom: '10px' } },
                    h('input', { className: 'cfdwb-input', type: 'search', value: artifactFilter, placeholder: T.artsFilterPlaceholder, 'aria-label': T.artsFilterPlaceholder, style: { ...input, flex: '1 1 200px', minWidth: 0 }, onChange: e => setArtifactFilter(e.target.value) }),
                    h('span', { style: muted }, T.artsShowing.replace('{shown}', String(artRecent.length)).replace('{total}', String(artGroupsTotal || artRecent.length)))),
                  artFiltered.length === 0 ? h('div', { className: 'cfdwb-jobs-muted', role: 'status' }, T.artsNoMatch) :
                    h('div', { role: 'status', 'aria-live': 'polite' },
                      h('div', { className: 'cfdwb-artifacts' }, artifactRows.slice(0, artVisible)),
                      artFiltered.length > artVisible ? h('div', { style: { marginTop: '9px' } },
                        h('button', { type: 'button', className: 'cfdwb-btn', style: btn, 'aria-expanded': 'false', onClick: () => setArtVisible(n => n + 4) }, T.onbArtShowMore.replace('{n}', String(Math.min(4, artFiltered.length - artVisible))))) : null,
                      artRecent.length < (Number(artGroupsTotal) || 0) && artifactsLimit < 60 ? h('div', { style: { marginTop: '9px' } },
                        h('button', { type: 'button', className: 'cfdwb-btn', style: btn, disabled: loading, onClick: () => setArtifactsLimit(n => Math.min(60, n + 18)) }, T.artsLoadMore.replace('{shown}', String(artRecent.length)).replace('{total}', String(artGroupsTotal)))) : null),
                  h('div', { className: 'cfdwb-jobs-muted', style: { marginTop: '8px' } }, T.artsNote))));

      const tabsBar = h('div', { className: 'cfdwb-tabs', role: 'tablist', 'aria-label': T.tabsLabel },
        TAB_IDS.map((id, idx) => {
          const keyMap = { tasks: 'tabTasks', archive: 'tabArchive', knowledge: 'tabKnowledge', maps: 'tabMaps', assets: 'tabAssets' };
          return h('button', {
            key: id, id: 'cfdwb-tab-' + id, type: 'button', role: 'tab', className: 'cfdwb-tab',
            'aria-selected': activeTab === id, 'aria-controls': 'cfdwb-panel-' + id,
            'aria-current': activeTab === id ? 'page' : undefined,
            tabIndex: activeTab === id ? 0 : -1,
            onClick: () => selectTab(id, false), onKeyDown: e => onTabKeyDown(e, idx),
            title: T[keyMap[id]],
            'data-help': ({ tasks: 'progress', archive: 'archive', knowledge: 'evidence', maps: 'knowledgeMap', assets: 'artifacts' })[id],
          }, T[keyMap[id]], id === 'tasks' && jobsHealth && jobsHealth.activeCount > 0 ? h('span', { className: 'cfdwb-tab-extra' }, ' · ' + T.tasksActiveCount.replace('{n}', String(jobsHealth.activeCount))) : null);
        }));
      const panel = (id, child) => h('div', {
        id: 'cfdwb-panel-' + id, role: 'tabpanel', 'aria-labelledby': 'cfdwb-tab-' + id,
        hidden: activeTab !== id, tabIndex: 0, className: 'cfdwb-panel-wrap',
      }, child);
      const researchSection = h(ResearchPanel, { T, data: research, loading: loading && !researchLoaded, error: researchError, onOpenJob: openResearchJob });
      const researchLegacyArchive = h('div', { className: 'cfdwb-research-legacy', 'data-research-legacy': 'true', style: { display: 'grid', gap: '12px' } },
        h('div', { style: { ...card, borderColor: 'var(--cfd-line-2)' } },
          h('h3', { style: { ...h3, marginBottom: '4px' } }, T.researchLegacyTitle),
          h('p', { style: { ...muted, margin: 0 } }, T.publicArchiveGeneralTitle)),
        h('section', { className: 'cfdwb-verdict cfdwb-archive-verdict tone-neutral', 'aria-labelledby': 'cfdwb-archive-title', 'data-help': 'archive' },
          h('div', { className: 'cfdwb-verdict-main' },
            h('div', { className: 'cfdwb-verdict-kicker' }, h('span', { className: 'k-ico', 'aria-hidden': true }, '○'), h('span', null, T.archiveEntryKicker)),
            h('h2', { id: 'cfdwb-archive-title', className: 'cfdwb-verdict-title' }, T.archiveEntryTitle),
            h('p', { className: 'cfdwb-verdict-desc' }, T.archiveEntryDesc),
            h('div', { className: 'cfdwb-use-grid' },
              h('div', { className: 'cfdwb-use' },
                h('div', { className: 'cfdwb-use-label' }, h('span', { 'aria-hidden': true }, '✓'), h('span', null, T.archiveEntryScope)),
                h('div', { className: 'cfdwb-use-text' }, T.archiveEntryScopeText)),
              h('div', { className: 'cfdwb-use bad' },
                h('div', { className: 'cfdwb-use-label' }, h('span', { 'aria-hidden': true }, '✕'), h('span', null, T.archiveEntryLimits)),
                h('div', { className: 'cfdwb-use-text' }, T.archiveEntryLimitsText)),
              h('div', { className: 'cfdwb-use neutral', style: { gridColumn: '1/-1' } },
                h('div', { className: 'cfdwb-use-label' }, h('span', { 'aria-hidden': true }, '•'), h('span', null, T.archiveEntryNext)),
                h('div', { className: 'cfdwb-use-text' }, T.archiveEntryNextText)))),
          h('aside', { className: 'cfdwb-gradepanel', 'aria-label': T.archiveEntryKicker },
            h('div', { className: 'cfdwb-grade-kicker' }, T.archiveEntryKicker),
            h('div', { className: 'cfdwb-grade-title' }, T.archiveEntryTitle),
            h('div', { className: 'cfdwb-grade-foot' }, T.archiveEntryNextText))));
      const archivePanel = h('div', { className: 'cfdwb-panel-stack' }, researchSection, researchLegacyArchive);
      const kbCurrentLine = T.kbCurrentCounts
        .replace('{vs}', String(kbInfo.verified_sources ?? '—')).replace('{s}', String(kbInfo.sources ?? '—'))
        .replace('{ve}', String(kbInfo.verified_evidence ?? '—')).replace('{e}', String(kbInfo.evidence ?? '—'))
        .replace('{t}', String(topics.length));
      const kbHistoricalNotice = h('section', {
        className: 'cfdwb-card cfdwb-kb-history-note', 'data-kb-historical': 'v0.1.3', 'aria-label': T.kbCurrentVsHistoryTitle,
        style: { ...card, borderColor: 'var(--cfd-amber-line)' },
      },
        h('div', { className: 'cfdwb-card-head' },
          h('h3', { className: 'cfdwb-card-title' }, h(Icon, { name: 'clock', size: 16 }), h('span', null, T.kbCurrentVsHistoryTitle))),
        h('p', { className: 'cfdwb-onb-summary', style: { margin: '0 0 6px' } }, kbCurrentLine),
        h('p', { style: { ...muted, margin: '0 0 8px', color: 'var(--cfd-amber-ink)' } }, T.kbHistoricalNotice),
        h('button', { type: 'button', className: 'cfdwb-btn', style: { ...btn, padding: '5px 10px' }, onClick: () => selectTab('maps') }, T.kbOpenHistoricalMap));
      const knowledgePanel = h('div', { className: 'cfdwb-panel-stack' }, kbHistoricalNotice, kbSection, pfSection);
      const researchAssetsSection = h(ResearchAssetsPanel, { T, data: research, loading: loading && !researchLoaded, error: researchError });
      const assetsPanel = h('div', { className: 'cfdwb-panel-stack' },
        researchAssetsSection,
        artifactsSection,
        h('div', { style: grid3 }, envCard, kbCard, policyCard));
      const pageTitle = activeTab === 'archive' ? T.tabArchive : (activeTab === 'knowledge' ? T.tabKnowledge : (activeTab === 'maps' ? T.tabMaps : (activeTab === 'assets' ? T.tabAssets : T.tabTasks)));
      const pageLead = activeTab === 'archive' ? T.archiveSubtitle : (activeTab === 'knowledge' ? T.knowledgeSubtitle : (activeTab === 'maps' ? T.mapsSubtitle : (activeTab === 'assets' ? T.assetsSubtitle : T.subtitle)));
      return h('div', {
        className: 'cfdwb-root' + (helpRailHidden ? ' is-help-rail-hidden' : '') + (detailNarrow ? ' is-detail-narrow' : ''),
        'data-cfd-theme': theme, 'data-cfd-appearance': appearance, ref: rootRef,
        'data-container-width': String(Math.round(rootWidth)), 'data-help-rail': helpRailHidden ? 'hidden' : 'docked',
        'data-help-drawer': helpDrawerOpen && helpRailHidden ? 'open' : 'closed',
      },
        h('style', null, CSS + V2_CSS_A + V2_CSS_B + V2_CSS_C + V2_CSS_KM + V2_CSS_START + V2_CSS_FEEDBACK),
        h('a', { className: 'cfdwb-skip', href: '#cfdwb-main' }, T.skipToContent),
        topbar,
        helpRailHidden && helpDrawerOpen ? h('button', {
          type: 'button', className: 'cfdwb-help-backdrop', 'aria-label': T.helpClose || 'Close help', tabIndex: -1,
          onClick: closeHelpDrawer,
        }) : null,
        h('div', { className: 'cfdwb-layout' },
          h('main', { id: 'cfdwb-main', className: 'cfdwb-shell' },
            h('div', { className: 'cfdwb-pagehead' },
              h('div', { className: 'cfdwb-pagehead-text', 'data-help': 'about' },
                h('div', { className: 'cfdwb-eyebrow' }, T.eyebrow),
                h('h1', { className: 'cfdwb-h1' }, pageTitle),
                h('p', { className: 'cfdwb-lead' }, pageLead))),
            h(OnbGuide, { T, tab: activeTab }),
            startCard, offlineBox, partialBanner, tabsBar,
            h('div', { className: 'cfdwb-panels' },
              panel('tasks', h('div', { className: 'cfdwb-panel-stack' },
                h(JobsPanel, { T, active: activeTab === 'tasks', onHealth: setJobsHealth, refreshTick: jobsRefreshTick, openJobRequest }))),
              panel('archive', archivePanel),
              panel('knowledge', knowledgePanel),
              panel('maps', h(KnowledgeMapPanel, { T, active: activeTab === 'maps' })),
              panel('assets', assetsPanel)),
            h('footer', { className: 'cfdwb-footer' },
              h('div', { className: 'cfdwb-footer-col', 'data-help': 'about' },
                h('div', { className: 'cfdwb-footer-title' }, T.footerTitle),
                h('p', { className: 'cfdwb-footer-text' }, T.footerReadOnly)),
              h('div', { className: 'cfdwb-footer-col', 'data-help': 'dataProvenance' },
                h('div', { className: 'cfdwb-footer-title' }, T.footerAboutTitle),
                h('p', { className: 'cfdwb-footer-text' }, T.footerAboutText)))),
          h(HelpPanel, {
            T, helpRef, locked: helpLocked, collapsed: helpCollapsed,
            onToggle: () => setHelpCollapsed(v => !v), panelRef: helpPanelRef, titleRef: helpTitleRef,
            isDrawer: helpRailHidden && helpDrawerOpen, onCloseDrawer: closeHelpDrawer,
          })));
    }

    return {
      inject: ['slots'],
      apply(ctx) {
        cfdWorkspaceBridge = () => {
          try {
            if (ctx && typeof ctx.get === 'function') return ctx.get('uiWorkspace') || null;
            return (ctx && ctx.uiWorkspace) || null;
          } catch (e) { return null; }
        };
        const locale = (ctx && typeof ctx.get === 'function' && ctx.get('locale')) || (ctx && ctx.locale) || null;
        const getHostLang = () => activeLocaleId(locale);
        const readManualLang = () => readLangQuery() || readStoredLang();
        function CfdWorkbenchBound() {
          const [hostLang, setHostLang] = React.useState(getHostLang);
          const [manualLang, setManualLang] = React.useState(readManualLang);
          React.useEffect(() => {
            let unsubscribe = null;
            let observer = null;
            const onHistory = () => { setManualLang(readManualLang()); setHostLang(getHostLang()); };
            try {
              if (locale && typeof locale.subscribe === 'function') {
                unsubscribe = locale.subscribe(() => setHostLang(getHostLang()));
              }
            } catch (e) { /* optional locale service */ }
            try {
              if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') window.addEventListener('popstate', onHistory);
              if (typeof MutationObserver !== 'undefined' && typeof document !== 'undefined') {
                observer = new MutationObserver(() => setHostLang(getHostLang()));
                observer.observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] });
              }
            } catch (e2) { /* optional observers */ }
            return () => {
              try { if (typeof unsubscribe === 'function') unsubscribe(); } catch (e3) { /* ignore */ }
              try { if (observer) observer.disconnect(); } catch (e4) { /* ignore */ }
              try { if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') window.removeEventListener('popstate', onHistory); } catch (e5) { /* ignore */ }
            };
          }, []);
          const lang = resolveUiLang(locale, hostLang, manualLang);
          const selectLang = (next) => {
            const v = normalizeLang(next);
            if (!v) return;
            storeLang(v);
            syncLangQuery(v);
            setManualLang(v);
          };
          return h(CfdWorkbench, { lang, onLangChange: selectLang });
        }
        ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
          name: 'sidebar.panellist', id: PANEL_ID, order: 30,
          label: () => dictFor(resolveUiLang(locale, getHostLang(), readManualLang())).title,
        }, CfdPanelIcon));
        ctx.slots.inject('main', () => ctx.slots.register({
          name: 'main', key: PANEL_ID,
        }, CfdWorkbenchBound));
      },
    };
  },
});
