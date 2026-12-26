# CFDAutoPipe 知识库（公开版）

[English](README.en.md) | [简体中文](README.md)

本目录是公开知识库的入口：**问题库 + 配方/解法库 + 被引用的公开证据**。

当前公开种子：**8 张问题卡、10 张配方卡**（共 44 条已核验证据 ID）；被引用的公开证据文件在 `evidence/`。卡片状态以各自 `catalog.yaml`、校验输出和卡片内容为准：问题卡均为 `draft`，配方卡为 `draft`/`proposed`/`diagnostic_only`，**0 个 `reviewed` / 0 个 `verified`**。新增卡片覆盖二维 NACA 0012 高 Re 定常 RANS 基准/诊断流程与三维薄展向圆柱网格质量/Poly-Hexcore Watertight 经验（仅内部网格试作，非验证级）。

> 公开仓库只包含被公开种子卡引用的证据子集；完整内部证据库、PDF/外部全文与未公开材料不在本仓库分发。

## 从哪开始

| 我想…… | 先看 |
|---|---|
| 看有哪些物理问题和状态 | [problems/README.md](problems/README.md) |
| 看同一问题有哪些解法/配方 | [recipes/README.md](recipes/README.md) |
| 5 分钟提交第一个问题，或给已有问题加一个新配方 | [docs/快速开始_贡献问题与配方.md](../docs/快速开始_贡献问题与配方.md) |
| 看完整规则、红线、许可证与 DCO | [docs/贡献指南_问题与解法.md](../docs/贡献指南_问题与解法.md) |
| 验收口径：5% 工程可行 vs 学术验证 | [docs/验收标准_工程可行与学术验证.md](../docs/验收标准_工程可行与学术验证.md) |
| 评审卡片、判断能否升级状态 | [REVIEW_CHECKLIST.md](REVIEW_CHECKLIST.md) |
| 查引用政策 | [CITATION_POLICY.md](CITATION_POLICY.md) |
| 查被引用的公开证据 | [evidence/](evidence/) |
| 本地校验（离线、只读） | `python scripts/validate_problem_library.py --ci`、`python tests/test_problem_library.py` |

## 目录结构

```text
knowledge/
  README.md                 # 本文件
  CITATION_POLICY.md        # 引用/证据等级规则
  REVIEW_CHECKLIST.md       # 问题/配方评审清单与状态升级条件
  evidence/                 # 公开种子卡引用的已核验证据子集
  problems/                 # 问题库：README、catalog.yaml、cards/*.yaml、schema
  recipes/                  # 配方库：README、catalog.yaml、cards/*.yaml、schema
```

## 规则（最短版）

- **问题（what）与解法（how）分开**：问题卡写物理问题与验收目标；配方卡写求解方法、证据和局限；同一问题可有多张配方。
- **状态如实**：`proposed → draft → reviewed → verified → deprecated`；未经验证不得写 `verified`，`reviewed`/`verified` 需要独立评审与冻结证据（见评审清单）。
- **证据只用已核验 EV-ID**：没有核验证据就明确说“没有”，不要编造引用/数值。
- **许可证**：问题/配方卡、文档与报告模板 **CC-BY-4.0**；代码/脚本 **GPL-3.0-or-later**；第三方材料不得擅自再分发。
- **不要上传**：涉密/私有/受控材料、未授权文献全文/图表、个人敏感信息、密钥、大二进制（CAD/网格/PDF 等）。
