# 问题级对比（参考 vs 候选）

- 参考：`results\local\scores_v4_local.json`
- 候选：`results\llm\scores_v5_llm_only.json`
- 参考 findings：**20**；候选 findings：**20**；匹配：**16**
- 召回（匹配 / 参考）：**80.0%**
- 候选中与参考匹配的比例：**80.0%**（未匹配项不一定错，可能是参考清单漏标）

> 类型归一化：`duplicate` / `extra_character` / `duplicate_subject` → `extra_or_duplicate`。
> 这是问题级对比，不是人工裁决；未匹配项需要逐条确认。

| 视频 | 参考 | 候选 | 匹配 | 参考有而候选缺 | 候选多出 |
|---|---|---|---|---|---|
| c0_v1 | 1 | 1 | 1 | - | - |
| c0_v2 | 1 | 2 | 1 | - | subtitle×1 |
| c2_v2 | 3 | 2 | 2 | dialogue_partial×1 | - |
| c3_v2 | 1 | 1 | 1 | - | - |
| c4_v1 | 1 | 0 | 0 | dialogue_partial×1 | - |
| c4_v2 | 2 | 3 | 2 | - | prompt_read×1 |
| c5_v2 | 1 | 0 | 0 | quality×1 | - |
| c6_v1 | 1 | 2 | 1 | - | dialogue_partial×1 |
| c6_v2 | 3 | 3 | 2 | dialect×1 | dialogue_partial×1 |
| c7_v1 | 1 | 1 | 1 | - | - |
| c7_v2 | 2 | 2 | 2 | - | - |
| c8_v2 | 1 | 1 | 1 | - | - |
| c9_v2 | 2 | 2 | 2 | - | - |

## 说明

- 参考使用的是原规则基线（自动规则 + 原始人工清单）的 findings；人工清单并不完整，因此“候选多出”不能直接判误报，需要 adjudication。
- 候选是 LLM-only 轨道（无自动 verdict、无人工 findings）；画质档只影响最终结论，不产生 finding。
