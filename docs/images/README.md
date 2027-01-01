# Example run figures / 运行结果示例图

This directory contains four diagnostic figures copied **byte-for-byte** from
actual recorded runs. Only the filenames were changed to descriptive,
public-facing names; the image data and embedded metadata were not edited,
re-plotted or simulated.

It also contains two lightweight GIFs used in the README and tutorial
(`cylinder_re100_evidence.gif` and `workbench_public_ui_qa.gif`). They are
presentation derivatives: each is built from already-published real figures or
clean public-UI browser-QA screenshots by scaling, adding caption bars and, for
the cylinder animation, a text-only limits card. They are not new runs, new data
or validation evidence; frame-by-frame details are in section 5 below.

One social-preview card, `social_preview.png` (1280 x 640 RGB PNG), is a
derived presentation asset built from the published real force-history figure
with a dark background, title, captions and a limits strip. It is not a new
run, new data or validation evidence; see section 6 below.

It also contains three byte-identical PNG copies of clean screenshots from the
isolated headless-Edge browser QA of the public read-only workbench UI
(`public_workbench_overview.png`, `public_workbench_help.png` and
`public_workbench_batch_progress.png`). They show QA fixture sample data, not
solver results; provenance, hashes and limits are in section 7 below.

本目录收录 4 张来自已有真实运行记录的诊断图，仅重命名为公开的描述性文件名；
图像字节与内嵌元数据均未改动，未重绘、未修饰、未伪造数据。这些图用于说明
CFDAutoPipe 工作流如何保留残差、力历史与统计窗口证据，**不是验证级
（validation-grade）结果**，也不构成设计、验收或认证依据。

目录另含 2 个用于 README 与教程的轻量 GIF（`cylinder_re100_evidence.gif`、
`workbench_public_ui_qa.gif`）。它们是展示用派生素材：由已公开的真实图或
干净的公开 UI 浏览器 QA 截图缩放并加说明条得到，圆柱动图另含一帧纯文字限制
说明卡。它们不是新的运行、新的数据，也不是验证证据；逐帧说明见下文第 5 节。

目录还含一张派生的社交预览图 `social_preview.png`（1280 x 640 RGB PNG）：
以已公开的真实力历史图为底图，加深色背景、标题、说明条与限制条合成。它同样
不是新的运行、新的数据或验证证据；详见第 6 节。

目录另含 3 张公开只读工作台 UI 的隔离无头 Edge 浏览器 QA 截图原样副本
（`public_workbench_overview.png`、`public_workbench_help.png`、
`public_workbench_batch_progress.png`）。画面为测试夹具示例数据，不是求解器
结果；来源、哈希与限制见第 7 节。

Source run labels below are relative identifiers of the recorded runs, not
paths in the public repository. Raw solver files, case binaries, exported CSV
data and third-party report material are not included here.

## Licence and use / 许可证与使用

Unless a file states otherwise, these figures and this README are documentation
content licensed under **CC-BY-4.0** (Copyright (C) 2026 PolarisRen;
attribution: *CFDAutoPipe contributors, maintainer: PolarisRen*). See
[CONTENT_LICENSE.en.md](../../CONTENT_LICENSE.en.md). You may share and adapt them
with attribution and an indication of changes.

除非另有说明，本目录图片与本说明按 **CC-BY-4.0** 许可（署名：*CFDAutoPipe
contributors，维护者 PolarisRen*），详见
[CONTENT_LICENSE.md](../../CONTENT_LICENSE.md)。转载或改编请署名并注明修改。

**Do not** present these figures as validated, iteratively converged,
grid-independent, or certified results. Third-party names and trademarks remain
the property of their owners; no commercial solver, licence file or solver
output archive is redistributed here.

**不得**将这些图表表述为已验证、已迭代收敛、网格无关或可认证的结果。第三方
名称与商标归各自权利人所有；本目录不重新分发商业求解器、许可证文件或求解器
输出归档。

## Integrity summary / 完整性一览

All four source diagnostic PNGs are 8-bit RGBA PNGs at 11,811 px/m (about 300 dpi). Their only
non-image metadata is the standard Matplotlib `Software` text field; no host
paths, usernames, EXIF or custom text chunks are embedded.

| Public file | Pixels (W x H) | Bytes | SHA-256 |
|---|---:|---:|---|
| `cylinder_re100_force_history.png` | 3214 x 1864 | 336,777 | `c53ad5c5c5a344878e67511ff9db0e508fb4f23d0e9776b9b6c06183aad97c0b` |
| `cylinder_re100_primary_window.png` | 3154 x 1684 | 301,327 | `460cca67ca1588cdd44a39df8a9f5be7731e92e34a0d0590941f20cf4cd75fdb` |
| `cylinder_re100_residual_history.png` | 3184 x 1384 | 242,133 | `c4c770b7fd33470eba04dead31b06422553e61718fd3283cd556e6c5d111f806` |
| `suboff_sway_diagnostics.png` | 3334 x 1414 | 319,089 | `44f4ee25a7477e34d60f3c71f46068f2fd2aebf1c9835f08334307b5a67d8157` |

The SHA-256 values match the recorded source evidence manifests and the
working-run reports. Each public file is byte-identical to its source image.
公开副本与来源图逐字节一致，SHA-256 与来源证据清单及对应运行报告记录一致。

The two derived GIFs (not source evidence; hashes identify the presentation
files in this directory):

| Public file | Pixels (W x H) | Frames x duration (ms) | Bytes | SHA-256 |
|---|---:|---|---:|---|
| `cylinder_re100_evidence.gif` | 1280 x 840 | 3 x (2800, 3400, 4200) | 203,899 | `2f1ef84763186c6e44ab2d006e2a7f24d09d2188fb74656f5d5d314dfcd5b6ef` |
| `workbench_public_ui_qa.gif` | 1280 x 1024 | 2 x (4200, 4600) | 277,389 | `fed6db708eb3f05c52e1a48cc5913c55877a856a38815e75ce987bd6150d6518` |

Both GIFs loop forever, use a 128-colour global palette with no dithering, and
carry no comment, author or custom metadata fields.
两个 GIF 均无限循环，使用 128 色全局调色板、无抖动，不含注释、作者或自定义
元数据字段。

One derived social-preview card (not source evidence; the hash identifies the
presentation file in this directory):

| Public file | Pixels (W x H) | Mode | Bytes | SHA-256 |
|---|---|---:|---:|---|
| `social_preview.png` | 1280 x 640 | 8-bit RGB PNG | 327,675 | `e7b035c596836273d9f2f5b360b1465827b09609c0cc4116058951a6ade62835` |

It is an opaque RGB PNG with no text, EXIF or custom metadata chunks and no host
paths; only standard PNG image data and end chunks are present.

---

## 1. 2D cylinder Re = 100: lift and drag histories

![Lift and drag histories for the 2D cylinder at Re = 100, with the primary two-cycle window shaded](cylinder_re100_force_history.png)

- **Provenance / 来源**: run record `route_2d/cylinder_re100/workflow_saturation`,
  analysis v3 evidence; source file `fig2_force_history_v3.png`.
- **Physical quantities / 物理量**: lift coefficient `C_L(t)` in panel (a) and
  drag coefficient `C_D(t)` in panel (b) for two-dimensional laminar flow past a
  circular cylinder at `Re = 100` (`D = 1 m`, `U = 1 m/s`, density
  `1 kg/m^3`, dynamic viscosity `0.01 Pa s`). The record spans `0.05-90.0 s`
  at `dt = 0.05 s` (1,800 samples): a 600-step trial to `t = 30 s` followed by
  a 1,200-step restart. The restart at `t = 30 s` is marked by a vertical
  dashed line.
- **Window and status / 统计窗与状态**: the shaded primary two-cycle window is
  `75.352-87.303 s`. The plot marks the primary-window `C_L` mean as `0.0026`
  and its mean +/- RMS as `0.2352` (precise values `0.00259` and `0.23516`),
  and the primary-window `C_D` mean as `1.3689` (precise `1.36891`).
  Non-overlapping 5 s windows show the lift half peak-to-peak amplitude
  approaching a quasi-periodic plateau after about 55-60 s, while the 5 s mean
  drag still drifts upward (1.36046 in 55-60 s to 1.37069 in 85-90 s, +0.75%).
- **Limits / 边界**: the visible plateau is an observation from this record,
  not proof of asymptotic saturation or iterative convergence. The run used a
  single unstructured triangular mesh of about 125,356 elements (quoted from
  the configuration record), with no boundary-layer prism layers, and a single
  time step; no grid-, time-step- or domain-independence study is available.
  The results are preliminary and exploratory, not quantitatively validated.

中文说明：图为 `Re = 100` 二维层流圆柱绕流的升力系数（a）与阻力系数（b）
时程，含 `t = 30 s` 重启标记与阴影标出的主双周期统计窗
`75.352-87.303 s`。约 55-60 s 后升力幅值趋于准周期平台，但 5 s 平均阻力
仍在缓慢上漂（55-60 s 的 1.36046 到 85-90 s 的 1.37069，约 +0.75%）。
该图仅为单网格、单时间步的初步观测，平台不是渐近饱和或收敛证明；结果不是
验证级。

## 2. 2D cylinder Re = 100: primary integer-cycle window

![Enlarged lift and drag samples inside the primary two-cycle window](cylinder_re100_primary_window.png)

- **Provenance / 来源**: same run record, analysis v3 evidence; source file
  `fig4_primary_window_v3.png`.
- **Physical quantities / 物理量**: enlarged `C_L(t)` (a) and `C_D(t)` (b)
  samples inside the primary two-cycle window. The window contains **239
  samples** at `dt = 0.05 s` (sample times `75.40-87.30 s`) and spans two
  complete shedding cycles, from the zero-upward crossing at `75.352 s` to the
  next-but-one crossing at `87.303 s`.
- **Window and status / 统计窗与状态**: in this window the mean drag coefficient
  is `1.36891` (pressure contribution `1.01245`, viscous `0.35646`); the mean
  lift is `0.00259`; the lift RMS about its mean is `0.23516`; the lift half
  peak-to-peak amplitude `(max C_L - min C_L)/2` is `0.33304`; the mean period
  is `5.97527 s`, giving `St = 0.16736`. The figure marks `C_L` mean `0.00259`,
  mean +/- RMS `0.23516`, and `C_D` mean `1.36891`. The integer-cycle window
  avoids phase-dependent bias from truncating a partial cycle; changing the
  window shifts mean drag and half peak-to-peak amplitude by less than 0.1%
  in the source sensitivity check, while lift RMS is more window-sensitive.
- **Limits / 边界**: these are single-mesh, single-time-step, preliminary
  values, not validated reference data or acceptance criteria. A small
  non-zero mean lift is a finite-window mean of an oscillating signal; it does
  not mean the flow is steady or that instantaneous lift is zero. Any
  comparison with literature or project-record values in the source report is
  descriptive only, not a validation error estimate or pass/fail criterion.

中文说明：图为同一圆柱算例主整数周期窗内放大的升力、阻力样本（239 点，
覆盖两个完整周期）。窗内平均阻力 1.36891、升力 RMS 0.23516、升力半峰峰值
0.33304、平均周期 5.97527 s（`St = 0.16736`）。这些是单网格、单时间步的
初步统计量，对不同窗口选择存在敏感性，不是验证级参考值，也不能用于验收或
设计结论。

## 3. 2D cylinder Re = 100: residual histories in the restarted segment

![Inner-iteration residuals during the restarted segment, with continuity above the 1e-5 criterion](cylinder_re100_residual_history.png)

- **Provenance / 来源**: same run record, analysis v3 evidence; source file
  `fig1_residual_history_v3.png`.
- **Physical quantities / 物理量**: inner-iteration residuals (log scale) for
  continuity, x-velocity and y-velocity against physical time during the
  restarted segment `30.05-90.0 s` (1,200 time steps, 20 inner iterations per
  step). The dashed red line is the `1e-5` convergence criterion. Final values
  printed on the plot are continuity `0.00078362` (`7.8362e-4`), x-velocity
  `1.54e-8` and y-velocity `1.45e-8`.
- **Window and status / 统计窗与状态**: both velocity residuals remain near
  `1e-8`, below the criterion. The continuity residual ranges from
  `7.1588e-4` to `9.9997e-4` and **never falls below `1e-5`**; its final value
  is about 78.4 times the threshold. The solver record reports
  `converged = false`, state `not_converged` and a warning quality status; the
  mass-flow/mass-conservation checks are recorded as not run. Execution did
  complete all planned steps to `t = 90.0 s`, but that is not iterative
  convergence.
- **Limits / 边界**: passing velocity residuals do not offset the non-converged
  continuity equation, and a force plateau is not a substitute for residual
  convergence. This is the main caveat on every other figure here: the force
  histories and window statistics are post-processed from a preliminary,
  non-converged record and are not validation-grade.

中文说明：图为重启段（30.05-90.0 s，1200 个时间步）连续性、x 与 y 方向速度的
内迭代残差。速度残差约 1e-8，低于 1e-5 判据；连续性残差始终在
7.16e-4–1.00e-3 之间，从未低于 1e-5（末值 7.8362e-4，约为判据的 78.4 倍）。
求解记录为 `converged = false`、`not_converged` 且质量状态为 warning，质量
流量/守恒检查记为未运行。算到 `t = 90 s` 只表示执行完成，不等于迭代收敛；
这是本目录所有力系数与统计窗口图的共同限制。

## 4. SUBOFF sway: offline Y/N regression diagnostics

![Offline regression diagnostics for the Y channel and the blocked N channel](suboff_sway_diagnostics.png)

- **Provenance / 来源**: offline sway post-processing record
  `added_mass_3d/work/offline_sway`, analysis v2 evidence (2026-12-21);
  source file `v2_evidence/fig1_sway_regressions_v2.png`. The figure was
  produced purely by offline post-processing of two existing exported monitor
  CSVs, `hd1.csv` (header `FZ Monitor (N)`) and `hd2.csv` (header
  `NY Monitor (N-m)`). No solver was started, no new simulation was run, and
  no original data were changed.
- **Physical quantities / 物理量**: panel (a), Y channel: 4-frequency
  last-complete-cycle regression of `Y_a,report = -A_sin(hd1)` in N against
  `x = -a*omega^2` in m/s^2 at `0.2, 0.25, 0.3125` and `0.4 Hz`. The
  with-intercept OLS slope is `-627.56 kg` (`R^2 = 0.999995`, intercept
  `+29.36 N`); the zero-intercept OLS slope is `-649.53 kg`
  (`R^2 = 0.99846`). Panel (b), N channel: the raw `+hd2` 4-frequency
  `N_a` points regress with intercept to `-7.11 kg m` (`R^2 = 0.855`); an
  overall sign flip is shown as a sensitivity only (`+7.11 kg m`, same
  `R^2`), and five `Nv` values from the project-record main report table 7
  are overlaid for comparison only (their sign convention is not unified).
- **Status and limits / 状态与边界**: **offline diagnostic only, not
  independent validation, verification, design input or acceptance evidence.**
  The Y-channel calculation assumes, without independent confirmation, that
  `FZ Monitor` is the lateral force Y, that `Y_report = -hd1`, and that the
  CSV physical-time origin stays aligned with the harmonic motion phase; if
  any assumption fails, the conditional Y comparison is invalid. Under the
  stated conventions, the with-intercept Y slope magnitude differs from the
  project-record table 9 simulation value (`627.2592 kg`) by `+0.048%`, but
  this is a conditional numerical reproduction, not a robust or validated
  result: the zero-intercept variant differs by `+3.55%`, and single-frequency
  `Y'_vdot` magnitude declines by about `6.5%` from 0.2 to 0.4 Hz. The N
  channel is **blocked / unresolved**: the raw slope magnitude is only `15.7%`
  of the transcribed reference magnitude `45.2993 kg m`, and sign reversal
  does not fix the mismatch. Monitor physical identities, axes, reference
  centers and signs remain unconfirmed, so `lambda26` must not be used for
  acceptance or any quantitative conclusion. `0.4 Hz` is included only as a
  boundary case (4.72 effective cycles); `0.5 Hz` has only 2.17 cycles and is
  excluded from the main regression (sensitivity only); a separate 0.25 Hz,
  1.51-cycle segment is also excluded. `R^2 = 0.999995` only says four points
  are nearly collinear, not that the model or assumptions are correct.

中文说明：图为 SUBOFF 横荡算例的离线后处理诊断，只读取既有的两路监测 CSV，
未启动求解器。左图 Y 通道四频末周期回归：带截距斜率 -627.56 kg
（`R^2 = 0.999995`），零截距敏感性 -649.53 kg（`R^2 = 0.99846`）。带截距时
幅值与项目记录表 9 仿真行的 +0.048% 差异，是在 `FZ Monitor` 就是横向力 Y、
`Y_report = -hd1` 且 CSV 时间原点与运动相位对齐等未独立确认假设下的**条件性
数值复现**；零截距差异达 +3.55%，单频 `Y'_vdot` 幅值从 0.2 到 0.4 Hz 下降约
6.5%，因此不能称为稳健结果或独立验证。右图 N 通道为**阻塞项**：原始 `+hd2`
带截距斜率为 -7.11 kg·m（`R^2 = 0.855`），幅值仅为所转录参考值的 15.7%；
整体反号不改变幅值与 `R^2`，不能修复失配；叠加的主报告表 7 五点仅作对照，
其符号约定未统一。监测器的物理身份、轴、参考中心与符号未闭合前，`lambda26`
不得用于验收或任何定量结论。0.4 Hz 仅为边界纳入，0.5 Hz 截断点与 0.25 Hz
短段（1.51 周期）均被排除出主回归。本图不是验证级证据。

---


## 5. README animations (derived presentation assets) / README 动图（展示用派生素材）

### 5.1 `cylinder_re100_evidence.gif` — force history, primary window, limits

![Animated tour: force history, primary two-cycle window, then a text-only limits card](cylinder_re100_evidence.gif)

- **Source / 来源**: frames 1 and 2 embed the already-published figures
  `cylinder_re100_force_history.png` and `cylinder_re100_primary_window.png`
  from the same real Re = 100 cylinder run described in sections 1 and 2. Frame
  3 is a generated, text-only card that restates the caveats published in those
  sections; it contains no plot or solver data.
- **Frames and timing / 帧与时序** (1280 x 840, 3 frames, infinite loop):
  1. `0–2800 ms` — force-history figure, scaled to fit with captions outside
     the plot: 0.05–90.0 s, 1,800 samples, single mesh, restart at t = 30 s.
  2. `2800–6200 ms` — primary two-cycle window figure, scaled to fit: window
     75.352–87.303 s, 239 samples, mean C_D = 1.36891, lift RMS = 0.23516, lift
     half peak-to-peak = 0.33304, St = 0.16736.
  3. `6200–10400 ms` — limits card: single mesh (~125,356 triangles), single
     time step, no boundary-layer prism layers; continuity residual never below
     1e-5 (final 7.8362e-4, recorded `not_converged`); 5 s mean drag still
     drifting upward; no grid-, time-step- or domain-independence study;
     preliminary observation only, not validation-grade.
- **What was changed / 做了哪些处理**: the two plots were downscaled, given
  slightly rounded corners and placed on a captioned slide; caption bars live
  outside the plot area. No curve, axis, legend, annotation or number inside the
  figures was edited, and the GIF adds no simulation data. The GIF's 128-colour
  palette slightly quantises the original figure colours.
- **Limits / 边界**: the run is a preliminary single-mesh, single-time-step
  record whose continuity residual does not meet the 1e-5 criterion. Nothing in
  the animation is validation-grade, grid-independent or acceptance evidence.
  Small labels are harder to read after GIF quantisation — use the original
  PNGs and this README for exact values and provenance.

中文说明：第 1、2 帧分别嵌入同一 Re=100 真实圆柱运行的两张已公开图（力历史、
主双周期窗），只做缩放、圆角与外加说明条；曲线、坐标轴、图例、标注与数值均未
改动。第 3 帧是纯文字限制说明卡，复述上文已公开的注意事项，不含曲线或求解数据。
动图不是新仿真，也不是验证级证据；小字号标注经 GIF 量化后较难辨认，精确数值
与来源以原始 PNG 和本说明为准。

### 5.2 `workbench_public_ui_qa.gif` — public read-only workbench UI

![Animated tour of the public read-only workbench UI: light-theme formula help, then dark-theme limitations help](workbench_public_ui_qa.gif)

- **Source / 来源**: two clean screenshots from the isolated headless-Edge
  browser QA of the public read-only workbench UI adapter
  (`integrations/dsh/cfd-workbench-public/`; QA run: 5 screenshots, 0 failures).
  Only the screenshots showing the hover-help panel were used: light-theme
  CD/CL formula help and dark-theme verification-archive help.
- **Frames and timing / 帧与时序** (1280 x 1024, 2 frames, infinite loop):
  1. `0–4200 ms` — light theme, hover help explains the drag/lift coefficient
     formulas (C_D, C_L) and dynamic pressure/Reynolds number next to the
     numbers.
  2. `4200–8800 ms` — dark theme, hover help explains that the verification
     archive is read-only and that results must be read together with their
     limitations and warnings.
- **What the screenshots show / 截图内容**: **QA sample data, not solver
  results.** The visible job, run id (`qa_run_1`), sample values, "QA 示例网格"
  and the in-progress state come from the adapter's public browser QA fixture.
  The screenshots contain no local paths, raw logs, credentials or internal
  project records; the adapter has no run, write, approve, cancel or delete
  controls.
- **What was changed / 做了哪些处理**: the two screenshots were scaled to a
  common width and placed on captioned slides; rounded corners and caption bars
  were added. The UI inside each screenshot was not edited.
- **Limits / 边界**: the GIF demonstrates read-only UI help, not solver
  accuracy, convergence or validation. Values shown are fixture data and must
  not be cited as CFD results.

中文说明：两帧来自公开只读工作台 UI 适配器的隔离无头 Edge 浏览器 QA 截图
（浅色主题下的 CD/CL 公式帮助；深色主题下的验证归档与限制说明）。画面中的
任务、数值与“QA 示例网格”均为 QA 示例数据，不是求解器结果，不能当作 CFD
结果引用；截图中没有本机路径、原始日志、凭据或内部项目记录。GIF 只做缩放、
圆角与外加说明条，未改动截图内的界面。

---

## 6. `social_preview.png` — derived social-preview card

![Social preview card: CFDAutoPipe, deterministic local CFD workflow, evidence and verification platform, with the real Re = 100 force-history figure and a limits strip](social_preview.png)

- **Source / 来源**: the already-published real force-history figure
  `cylinder_re100_force_history.png` from the single-mesh, single-time-step
  Re = 100 cylinder record described in section 1. No other figure or solver
  data is embedded.
- **What was changed / 做了哪些处理**: the source plot was downscaled and placed
  on a dark navy card with rounded corners and a shadow, plus a title
  (`CFDAutoPipe`), a `v1.5.0` version badge, subtitle, three short feature lines, repository URL and a
  limits footer. The plot curves, axes, legend, annotations and numbers were not
  edited; the card adds no simulation data. The source PNG in this directory is
  unchanged.
- **Format and integrity / 格式与完整性**: 1280 x 640, 8-bit RGB PNG, 327,675
  bytes, SHA-256
  `e7b035c596836273d9f2f5b360b1465827b09609c0cc4116058951a6ade62835`.
  The file has no text, EXIF or custom metadata chunks and no host paths.
- **Limits / 边界**: this is a presentation card for sharing, not a new solver
  run, independent evidence or a validation-grade result. Its footer restates
  the caveats published for the source run: single mesh, single time step,
  continuity residual never below `1e-5`, preliminary evidence only. Because
  the plot is downscaled, use the original PNGs and this README for exact labels
  and values. Attribution: *CFDAutoPipe contributors (maintainer: PolarisRen)*,
  CC-BY-4.0; indicate changes when reusing.

中文说明：`social_preview.png` 为 1280 x 640 RGB PNG 展示用社交预览图，以第 1 节
真实 Re=100 单网格、单时间步力历史原图缩放后置于深色圆角卡片上，并添加标题、
`v1.5.0` 版本徽标、副标题、三条特点、仓库地址与底部限制说明。原图的曲线、坐标轴、图例、标注与
数值未改动，只做缩放；卡片不是新的仿真、独立证据或验证级结果，原 PNG 未被
修改。图中限制沿用第 1、3 节：单网格、单时间步、连续性残差从未低于 `1e-5`，
仅作初步证据；小字号标注以原始 PNG 和本说明为准。该卡按 CC-BY-4.0 共享，
署名 *CFDAutoPipe contributors（维护者：PolarisRen）*，再编辑请注明修改。

> **历史口径提示（2027-01-01）**：该 v1.5.0 社交预览图内烘焙的副标题“确定性本地 CFD 工作流、证据与验证平台”是当时的宣传口径，已过时；当前定位为“证据记录与工作流平台”，当前无验证级结果，2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。在重生成素材前，转发该卡时应同时保留本说明与原有非验证级限制。
>
> **Historical-positioning note (2027-01-01):** the baked subtitle on this v1.5.0 social card uses the old "workflow, evidence and verification platform" slogan and is superseded. The current positioning is "evidence-recording and workflow platform"; no validation-grade result exists yet, and 2D laminar cylinder Re=100 validation is the next mainline (unfinished; no pass is pre-written). Keep this note and the original non-validation limits with the card until it is regenerated.

---

## 7. Public read-only workbench UI screenshots (QA sample data) / 公开只读工作台界面截图（QA 示例数据）

The three PNGs are byte-identical copies of three of the five screenshots
produced by the isolated headless-Edge browser QA of the public read-only
workbench UI variant (`integrations/dsh/cfd-workbench-public/`; test
`tests/test_public_workbench_ui.py` with `tests/public_workbench_ui_driver.mjs`;
QA run: 69 checks passed, 0 failures, 5 screenshots). The QA server binds
loopback only, serves the public `client.js` and synthetic API fixtures, and
starts no real solver, no real workbench port and no external network. Only the
filenames were changed; image pixels and embedded metadata were not edited.

**The screenshots contain QA fixture sample data, not solver results.** The
visible job (`qa_run_1`), batches (`batch-qa-1`, `batch-qa-2`), sample formulas
and numbers, "QA 示例网格 · 1234 cells" and progress states come from the test
fixtures. They illustrate the read-only UI surface (five tabs, hover formula
help, zh/en switch, mobile layout and read-only batch progress), not solver
accuracy, convergence, validation or acceptance. The UI has no run, write,
approve, cancel or delete controls. The screenshots contain no local paths,
usernames, credentials, raw logs or internal records; all three PNGs are 8-bit
RGB with no text, EXIF or custom metadata chunks.

| Public file | Source QA screenshot | Pixels (W x H) | Bytes | SHA-256 |
|---|---|---:|---:|---|
| `public_workbench_overview.png` | `01_initial.png` | 1360 x 900 | 188,940 | `ad6c748c1e1d1af3f783636139b9a5042f486287b14a9ad8ce1525e09ebf0d58` |
| `public_workbench_help.png` | `02_formula_coefficients.png` | 1360 x 900 | 274,953 | `5a78fd15bbeda04b2d86bc27ad5ccc6d6b6ce57e8d6c91971797d9a7e0d94252` |
| `public_workbench_batch_progress.png` | `05_mobile_390_help.png` | 390 x 844 | 106,821 | `5b4be0eeff615c984a0ecfae71ba63a1b5abbda546af9843993d2f63ec4d08ee` |

- **Overview (`public_workbench_overview.png`) / 总览**: light theme, 1360 x
  900; run-progress page with the five read-only tabs (运行进度 / 验证归档 /
  知识与预检 / 知识地图 / 产物与环境), read-only status notes and the hover-help
  panel.
- **Formula help (`public_workbench_help.png`) / 帮助公式**: light theme,
  1360 x 900; result detail with hover help for coefficients showing `C_D` and
  `C_L` as typeset formulas, dynamic-pressure/Reynolds definitions and
  read-only usability notes.
- **Batch progress at 390 px (`public_workbench_batch_progress.png`) / 移动端批量进度**:
  light theme, 390 x 844; mobile-width layout showing read-only batch progress
  rows (`batch-qa-2`, pending/unexecuted) and the help panel explaining the
  workbench scope and data boundaries.

These screenshots are not new runs, new data or validation evidence. They
document the public read-only UI only; displayed values must not be cited as
CFD results. Attribution and licence: *CFDAutoPipe contributors (maintainer:
PolarisRen)*, CC-BY-4.0; indicate changes when reusing.

中文说明：本节 3 张 PNG 是公开只读工作台 UI 变体
（`integrations/dsh/cfd-workbench-public/`）隔离无头 Edge 浏览器 QA 所产 5 张
截图中的 3 张原样副本（测试 `tests/test_public_workbench_ui.py` 与
`tests/public_workbench_ui_driver.mjs`；QA 结果 69 项检查通过、0 失败、5 张
截图）。QA 服务仅监听回环地址，提供公开 `client.js` 与合成 API 夹具，不启动
真实求解器、不占用真实工作台端口、不访问外部网络；仅重命名，像素与内嵌元数据
均未改动。画面中的任务 `qa_run_1`、批次 `batch-qa-1` / `batch-qa-2`、示例
公式与数值、“QA 示例网格 · 1234 cells”及进度状态均来自测试夹具，**不是求解器
结果**，不能用于精度、收敛、验证或验收结论；界面不含运行、写入、审批、取消或
删除控件，也不含本机路径、用户名、凭据、原始日志或内部记录。三张图均为 8 位
RGB PNG，无文本、EXIF 或自定义元数据块；尺寸、字节数与 SHA-256 见上表。许可
与署名同本目录：CC-BY-4.0，*CFDAutoPipe contributors（维护者：PolarisRen）*，
再使用请注明修改。

---

## Scope reminder / 范围提醒

These figures and GIFs illustrate how the workflow preserves residual,
force-history and windowed-statistic evidence from real runs, and how the
read-only UI keeps explanations and limits next to the numbers. They do not
imply grid independence, time-step independence, iterative convergence,
experimental agreement or acceptance. For the two-dimensional cylinder, the
single-mesh record is preliminary and its continuity residual does not meet the
stated criterion; for the sway study, only offline post-processing diagnostics
are shown, with the N channel still blocked.

这些图与动图仅说明工作流如何保留真实运行中的残差、力历史与窗口统计证据，
以及只读界面如何把解释和限制放在数值旁边；不代表网格无关、时间步无关、迭代
收敛、与实验一致或通过验收。二维圆柱为单网格初步记录，连续性残差未达判据；
横荡图仅为离线后处理诊断，N 通道仍为阻塞项。
