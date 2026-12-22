# work/（本地工作草稿）

- 放只属于本机的派生草稿：intake 笔记、只读 preflight 输出摘录、方案/计划草稿、后处理思路等。
- 这里**不是原始输入目录**：`work/` 中的文件不计入 `project.yaml` 的 `input_files`，也不应写回/覆盖 `input/` 原始文件。
- 实际运行产物（case/data/日志/快照/报告）统一放 `data/runs/...`（gitignored），不要把大产物塞进 `input/`；需要入库的结果只保留路径/哈希引用与结论摘要。
- 不在这里保存一次性求解脚本作为求解路径；附加质量/动网格等能力缺口先做 capability gap 评估，再按通用链路补齐（见 `docs/算例导入与验证流程.md`）。
