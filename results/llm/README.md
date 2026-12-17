# LLM 约束 + VLM/LLM 约束级判定结果（DeepSeek）

## 1. LLM 约束接入（第一轮）

- `constraints/c0..c9.json`：10 条提示词的独立约束模型（含 prompt、constraint_model、derived、validation、meta）
- `scores_v4_llm.json`：LLM 约束 + 自动判定 + 人工复核项 的 21 条评分
- `scores_v4_llm_nomanual.json`：LLM 约束 + 自动判定，**不使用**人工复核项
- `汇总_v4.md`、`c0..c9/评分报告_v4.md`：由 `code/v4_report.py` 生成
- 对照结论、约束差异与限制见 [docs/LLM接入复跑记录.md](../../docs/LLM接入复跑记录.md)

## 2. VLM/LLM 约束级判定（第二轮）

- `semantic_findings/`：VLM/LLM 对重点约束的逐条取证结果（21 个视频 JSON + `findings.json`）
- `scores_v4_semantic.json`：LLM 约束 + 语义 findings + 残留 2 条人工项（c5_v2 quality、c6_v2 dialect）
- `scores_v4_semantic_nomanual.json`：同上但**完全不用人工项**
- `semantic/汇总_v4.md`、`semantic/c0..c9/评分报告_v4.md`：语义版报告
- 结论：人工复核项 10 → 2；保留残留项 16/16；完全不用人工项也 **16/16**；21 条结论与规则基线一致
- 完整记录：[docs/VLM约束级判定记录.md](../../docs/VLM约束级判定记录.md)

> `constraints/c1.json`、`c3.json` 为加入“单角色排他性”规则后的重新生成版本（c3 新增“除郑晚棠以外的额外角色”约束，用于发现 13s 额外人物）。
