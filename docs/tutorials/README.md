# Tutorials / 教程

[简体中文](#简体中文) | [English](#english) · [返回 README](../../README.md)

## 简体中文

| 教程 | 你会做什么 | 用时 |
|---|---|---|
| [离线快速上手：安装、规划、审批、估算、读结果](quickstart_offline_workflow.md) | 在干净检出上完整走一遍公开 CLI：一键安装 → `detect` → `dry-run` → 知识库校验 → 审批记录 → 耗时估算 → 离线批量规划 → 阅读真实 Re=100 圆柱结果与限制 | 约 10 分钟 |

离线快速上手**不会**：启动 Fluent/ANSYS、签出许可证或运行求解器。只有 `run` 和 `batch-run --execute` 才可能启动求解器；两者都不在教程范围内，且需要显式批准和本机已授权的 ANSYS 安装。

开始之前：Python 3.10+、安装阶段可访问网络以使用 `pip`，以及本仓库的克隆或解压副本。离线走查不要求安装 ANSYS。另见 [INSTALL.md](../../INSTALL.md)、[图源、哈希与限制](../images/README.md) 和 [ARCHITECTURE.md](../../ARCHITECTURE.md)。

相关文档：[安全更新指南](../UPDATING.md)、[STAR-CCM+ 2306 离线适配计划](../STARCCM_2306_ADAPTER_PLAN.md) 与 [公开工作台 UI README](../../integrations/dsh/cfd-workbench-public/README.md)（独立中英文切换与只读脱敏边界）。

## English

| Tutorial | What you will do | Time |
|---|---|---|
| [Offline quickstart: install, plan, approve, estimate, read results](quickstart_offline_workflow.en.md) | Run the public CLI end to end on a clean checkout: one-command install → `detect` → `dry-run` → knowledge-library validation → approval record → runtime estimate → offline batch planning → read the real Re = 100 cylinder results and their limits | about 10 minutes |

What the offline quickstart does **not** do: it never starts Fluent/ANSYS, never checks out a licence and never runs a solver. Only `run` and `batch-run --execute` can start a solver; both are outside the tutorial and require explicit approval plus a licensed local ANSYS installation.

Before you start: Python 3.10+, network access for `pip` during installation, and a clone or extracted archive of this repository. ANSYS is not required for the offline walkthrough. See also [INSTALL.en.md](../../INSTALL.en.md), [figure provenance and limits](../images/README.md), and [ARCHITECTURE.en.md](../../ARCHITECTURE.en.md).

Related references: [safe updating guide](../UPDATING.en.md), [STAR-CCM+ 2306 offline adapter plan](../STARCCM_2306_ADAPTER_PLAN.en.md), and the [public workbench UI README](../../integrations/dsh/cfd-workbench-public/README.en.md) (independent Chinese/English switch and read-only display boundaries).
