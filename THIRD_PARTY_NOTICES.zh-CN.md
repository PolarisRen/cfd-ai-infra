# 第三方声明

[English](THIRD_PARTY_NOTICES.md) | [简体中文](THIRD_PARTY_NOTICES.zh-CN.md)

CFDAutoPipe 的代码与脚本采用 **GPL-3.0-or-later** 许可；社区问题卡/配方卡、文档与报告/论文模板采用 **CC-BY-4.0** 许可（见 `LICENSE` 与 `CONTENT_LICENSE.md`）。下列依赖是各自许可下的独立作品，并未随本源码树捆绑分发；它们由用户或包管理器安装。

本声明是实用摘要，不构成法律意见。务必查阅你所安装的确切版本随附的许可与版权文件，尤其是在再分发二进制 wheel 或捆绑资源时。

## 直接依赖（来自 `pyproject.toml`）

| 组件 | 版本要求 | 典型许可 / 说明 |
|---|---|---|
| PyYAML | `==6.0.3` | MIT |
| NumPy | `>=2.0,<3` | BSD-3-Clause |
| NiceGUI | `>=3.18,<4` | MIT |
| h5py（extra：`ansys`） | `>=3.10` | BSD-3-Clause |
| protobuf（extra：`ansys`） | `>=5.29,<7` | BSD-3-Clause |
| ansys-fluent-core（extra：`ansys`） | `==0.42.1` | 可选；需要获得单独许可的 ANSYS 安装。请查阅其包元数据以及适用于你的安装的 Ansys 条款。 |
| ansys-meshing-prime（extra：`prime`） | `==0.10.4` | 可选；包元数据列有 MIT 分类，但使用网格划分内核仍需要有效的 Ansys 安装/许可。 |
| ansys-mechanical-core（extra：`mechanical`） | `==0.12.12` | 可选；请查阅包元数据以及适用于你的安装的 Ansys 许可/EULA。 |
| mcp（extra：`mcp`） | `==2.2.0` | MIT |
| python-docx（extra：`report`） | `==1.2.0` | MIT |
| matplotlib（extra：`report`） | `>=3.7` | Matplotlib 自有的 PSF 风格许可；wheel 可能捆绑 OFL-1.1、Apache-2.0、MIT 及其他许可下的字体/组件（见已安装 wheel 中的许可文件）。 |
| pyvista（extra：`viz`） | `>=0.44` | MIT |
| setuptools（构建后端） | `>=68` | MIT |

## 可选运行时辅助组件与仅用于 QA 的组件

- `python-docx`（MIT）、`pypdf` 或 `PyPDF2`（BSD 风格）仅在已安装时使用，用于 `cfdautopipe/case_documents.py` 中的只读文档元数据提取。缺少这些包会产生明确的 "unavailable" 元数据结果；规范化过程不会安装软件包。
- `jsonschema`（MIT）在离线测试中用于可选的 schema 交叉检查；未安装时，校验器与测试会跳过这些可选检查。
- `pyproject.toml` 未声明、`requirements-lock.txt` 未锁定，且当前源码树中也没有导入任何 `pydpf` / PyDPF 包。
- 公开工作台 UI 插件（`integrations/dsh/cfd-workbench-public/`）使用宿主提供的 React 运行时，不捆绑 JS 依赖。隔离 QA 可以使用本机 Node.js 与 Microsoft Edge（不在此处捆绑）；仅用于该 QA 的本地 React 生产文件不包含在本源码导出中。React 采用 MIT 许可；Node.js 与 Microsoft Edge 受其各自许可约束。

上述列表已在可用的情况下与项目元数据及开发环境中安装的软件包进行交叉核对。元数据字段在不同版本之间会有所差异；请使用 `pip-licenses` 之类的工具或已安装的 `.dist-info` 许可文件来获得特定版本的清单。

## 许可兼容性说明

- 上述宽松许可（MIT、BSD-3-Clause、Apache-2.0 与 PSF 风格条款）在通常的组合作品/分发场景下，一般被认为与 GPLv3 兼容。这是一般性观察，不是法律意见，也不构成对每个捆绑二进制的保证。
- 可选的 ANSYS 软件包、ANSYS Fluent/Prime/Mechanical 软件本身、其许可文件以及生成的求解器输出**不**受本项目 GPLv3 许可的覆盖。用户必须自行获取获得许可的安装并遵守 Ansys 条款。不要将 ANSYS 软件、许可文件或受限的求解器输出随本项目再分发。
- 如果你分发的是已安装环境或二进制 wheel 而不是源码，请附上这些组件所要求的第三方许可文本与声明。GPLv3 还要求你为受 GPL 覆盖的作品提供对应源码，并保留适用的声明。
- 社区问题卡/配方卡、文档与模板采用 CC-BY-4.0 许可；`knowledge/evidence/` 中的第三方文献证据保留其自身权利且不被重新许可。复用 CC-BY-4.0 内容时请给予适当署名。
- 本暂存副本不包含任何第三方 PDF、复制的研究快照、第三方学位论文模板、示例几何 STL 二进制或 ANSYS 生成的算例输出。只有在确认许可兼容并满足所需署名要求后才可添加这些内容。
