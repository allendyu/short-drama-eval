# LLM 约束接入复跑结果（DeepSeek）

- `constraints/c0..c9.json`：10 条提示词的独立约束模型（含 prompt、constraint_model、derived、validation、meta）
- `scores_v4_llm.json`：LLM 约束 + 自动判定 + 人工复核项 的 21 条评分
- `scores_v4_llm_nomanual.json`：LLM 约束 + 自动判定，**不使用**人工复核项（用于对照自动覆盖）
- `汇总_v4.md`、`c0..c9/评分报告_v4.md`：由 `code/v4_report.py` 生成
- 对照结论、约束差异与限制见 [docs/LLM接入复跑记录.md](../../docs/LLM接入复跑记录.md)
