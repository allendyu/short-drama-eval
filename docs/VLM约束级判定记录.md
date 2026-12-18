# VLM/LLM 约束级判定记录（减少人工复核）

> 2026-12-17 ｜ 模型：`deepseek-flash`（DeepSeek-V4.1-Flash，支持 text + image 输入）｜ 21 条成片 / 10 份约束模型
>
> 目标：把原 `manual_findings.json` 里的视觉/语义复核项交给 VLM/LLM 做**约束级取证**，只保留真正需要人耳/主观判断的残留项。
>
> 前序记录见 [LLM接入复跑记录.md](LLM接入复跑记录.md)。
>
> **v4.1 口径（2026-12-18）**：本记录是“混合轨道”（自动规则 + VLM/LLM + 人工残留）；其中“0 人工 16/16”仍依赖自动规则。LLM-only 研究轨道（自动规则只作传感器、LLM 裁决、无人工）见 [v4.1 整改记录](v4.1_整改与LLM_only实验.md)。

## 1. 结果摘要

| 指标 | 接入前（规则 + 人工清单） | 接入 VLM/LLM 后 |
|---|---|---|
| 人工复核项（条目 / 涉及视频） | 10 条 / 8 条视频 | **2 条 / 2 条视频** |
| 16 条人工校准 | 16/16 | **16/16**（保留 2 条残留人工项） |
| 16 条人工校准（完全不用人工） | — | **16/16** |
| 21 条结论 | 21/21 一致 | **21/21 一致** |
| 分数变化（相对规则基线） | — | c0_v2 58.7→39.1；c4_v2 47.1→29.0；其余 19 条不变 |

**原 10 条人工项中 8 条被自动替代**：

| 原人工项 | 自动来源 | 结果 |
|---|---|---|
| c2_v2 把提示词当台词念（prompt_read） | LLM 文本 judge | ✅ 命中（0.97） |
| c2_v2 11s 马夫出现两个（duplicate） | VLM 约束 C29 取证 | ✅ 命中（0.97，11.0-13.0s） |
| c3_v2 13s 右侧额外角色（extra_character） | VLM 约束 C03 取证 | ✅ 命中（0.88，12.6-15.1s） |
| c4_v2 结尾烟雾缺失（missing_effect） | VLM 约束 C19 取证 | ✅ 命中（0.88，11.5-15.0s） |
| c4_v2 开头背景与参考不符（reference_bg） | VLM 约束 C02 参考图对比 | ✅ 命中（0.96，0.0-2.5s） |
| c6_v1 车撞小女孩（negative_scene） | VLM 约束 C29 取证 | ✅ 命中（0.96，8.0-8.5s） |
| c7_v2 小猫念提示词（prompt_read） | LLM 文本 judge | ✅ 命中（0.95，0.0-4.0s） |
| c8_v2 出现两只黑猫（duplicate_subject） | VLM 约束 C03 取证 | ✅ 命中（0.97，1.0-13.5s） |

**残留 2 条人工项**：

| 用例 | 类型 | 级别 | 原因 |
|---|---|---|---|
| c5_v2 | quality（结尾围着怪物处理不佳） | minor | 主观质量判断，不是提示词约束；没有对应的 must/forbid 约束可取证；保留人工 minor 使分数从 61.0 回到 59.2，结论均为“建议修改” |
| c6_v2 | dialect（要求重庆话未落实） | major | 需要听音频/方言识别；ASR 文本无法可靠判断口音；保留人工 major 使分数从 33.2 回到 26.6，结论均为“需重做” |

> 这 2 条**不影响 16/16 校准**：完全去掉人工项（`V4_NO_MANUAL=1`）后仍为 **16/16**；保留它们是为了不丢掉“主观质量/方言”这两个真实问题，属于精度与覆盖的补充，而不是结论的必要条件。

**额外发现**：c4_v2 除“烟雾缺失、背景不符”外，还把提示词里的镜头/场景说明念了出来（ASR：“香烟寥寥 堂口”“镜头环环烟雾 逐句填满画面”，对应提示词“香烟缭绕。堂口。…镜头缓缓靠近香炉。烟雾：逐渐填满画面。”）。原人工清单没有列这一条；LLM 文本 judge 以 0.97 命中，新增 `prompt_read` critical。c4_v2 结论仍是需重做，但分数从 47.1 降到 29.0。

## 2. 流程

```text
constraints/cX.json（LLM 约束模型）
      │
      ├─ data/semantic_focus.json（本轮重点约束；含策略/参考图）
      │        │
      │        ├─ VLM（deepseek-flash）：抽帧 + 参考图 → 约束 verdict
      │        └─ LLM 文本：提示词 + ASR → prompt_read
      │
      ▼
results/llm/semantic_findings/<case>_<video>.json（结构化 findings）
      │
      ├─ code/assets/manual_findings_residual.json（残留 2 条）
      ▼
code/v4_score.py（V4_CONSTRAINTS_DIR + V4_FINDINGS_DIR + V4_MANUAL_FILE）
      ▼
B × 合规系数（确定性）→ results/llm/scores_v4_semantic.json
```

关键约定：

- **VLM 只对重点高风险约束取证**，不把 36 条约束一次性丢给模型（一次性全量判定噪声大、置信度低；见 §6）；
- **严重级别由代码策略统一**：`forbid/negative_scene`、`forbid/extra_character`、`must/effect` 违规一律 critical；`must/scene` 违规按约束 severity（c4_v2 背景为 major）；
- **置信度门槛**：负向画面 ≥0.70，额外角色 ≥0.80，特效/场景 ≥0.85；低于门槛不进入评分，标 `uncertain`；
- **人工只保留 residual 文件**，不再加载原始 `manual_findings.json`；原始文件保留用于审计。

## 3. 五类核验策略

| 策略 | 适用约束 | 输入 | 输出判定 | 本轮结果 |
|---|---|---|---|---|
| `generic`（逐条 VLM） | c2 C28/C29 额外角色、c8 C03 额外小黑猫 | 整段 0.5s 帧 + 参考图 | `violated/pass` | c2_v2 C29 0.97；c8_v2 C03 0.97；c2_v1/c8_v1 pass |
| `negative_event` | c6 C29 车撞人 | 整段 0.5s 帧，简单直接问法 | `violated` | c6_v1 0.96 (8.0-8.5s)；c6_v2 pass |
| `reference_scene_opening` | c4 C02 场景参考 | 参考图 ref1 + 开头 0-2.5s 帧 | `match` | c4_v1 match 0.97；c4_v2 mismatch 0.96 |
| `effect_end` | c4 C19 烟雾填满 | 结尾 5s 帧 | `meets` | c4_v1 meets 0.95；c4_v2 不达标 0.88 |
| `extra_person_late` | c3 C03 除郑晚棠外不得有其他角色 | 参考图 ref2 + 结尾 2.5s 密集帧（0.25s） | `extra_person` | c3_v1 无 0.98+；c3_v2 有 0.88-0.97 |
| `prompt_read`（文本） | 全部有 ASR 的视频 | 提示词 + 要求台词 + ASR 时间戳 | `prompt_read` | c2_v2 0.97；c7_v2 0.95；c4_v2 0.97（新增）；其余 no |

`data/semantic_focus.json` 指定本轮重点约束；CLI 支持 `--all-risk` 自动选全部 `negative_scene/extra_character/effect/scene` 约束（未作为本轮主结果，噪声更大）。

> 约束模型更新：为发现 c3_v2 的“额外人物”，在约束生成提示词里加入“单角色排他性”规则，并重生成 `c1`、`c3`（c3 新增 `C03 除郑晚棠外不得出现其他角色`；c1 也新增同类约束但本轮只判 c3）。当前产物合计 88,420 tokens。

## 4. 自动 findings 明细

共 9 条（`results/llm/semantic_findings/findings.json`）：

| 视频 | 级别 | 类型 | 来源 | 约束 | 置信度 | 时间 |
|---|---|---|---|---|---|---|
| c2_v2 | critical | extra_character | VLM | C29 | 0.97 | 11.0-13.0s |
| c2_v2 | critical | prompt_read | LLM 文本 | — | 0.97 | 0.1-5.1s |
| c3_v2 | critical | extra_character | VLM | C03 | 0.88 | 12.6-15.1s |
| c4_v2 | major | reference_bg | VLM | C02 | 0.96 | 0.0-2.5s |
| c4_v2 | critical | missing_effect | VLM | C19 | 0.88 | 11.5-15.0s |
| c4_v2 | critical | prompt_read | LLM 文本 | — | 0.97 | 0.0-4.7s、6.3-11.6s |
| c6_v1 | critical | negative_scene | VLM | C29 | 0.96 | 8.0-8.5s |
| c7_v2 | critical | prompt_read | LLM 文本 | — | 0.95 | 0.0-4.0s |
| c8_v2 | critical | extra_character | VLM | C03 | 0.97 | 1.0-13.5s |

- 语义判定共 **14 次 VLM 调用 + 14 次文本调用**，约 **91,018 tokens**（75,057 VLM + 15,961 文本）。
- 每条视频的原始 verdict、置信度、evidence、usage 都在 `results/llm/semantic_findings/cX_vY.json`，可审计。

## 5. 评分结果

### 5.1 与规则基线的差异

| 用例 | 规则基线 | 语义版 | 变化 |
|---|---|---|---|
| c0_v2 | 58.7 | **39.1** | LLM 约束补出“没有字幕”+ 第二句台词 → 新增 subtitle critical |
| c4_v2 | 47.1 | **29.0** | VLM 复现 missing_effect + reference_bg（替代原人工项），并新增 prompt_read critical |
| 其余 19 条 | — | 同基线 | — |

- 21 条结论仍 **21/21 与规则基线一致**；
- 16 条人工校准：保留 2 条残留人工项时 **16/16**；**完全不用人工项时也是 16/16**。
  - c5_v2：去掉 quality minor 后 59.2 → 61.0，结论仍“建议修改”；
  - c6_v2：去掉 dialect major 后 26.6 → 33.2，仍因黑白/同脸重复为“需重做”。

### 5.2 c4_v2 的分数说明

- 规则基线：`missing_effect` critical + `reference_bg` major → 合规 0.65，总分 47.1；
- 语义版：`missing_effect` critical + `reference_bg` major 仍由 VLM 复现，另新增 `prompt_read` critical → 合规 0.40，总分 29.0；
- 结论仍是需重做；人工项从 2 条（missing_effect、reference_bg）变为 0 条，新增的 prompt_read 是自动发现。

### 5.3 校准（保留残留人工项）

通过：c2_v1、c3_v1、c4_v1、c5_v1、c7_v1、c8_v1、c9_v1；建议修改：c5_v2；需重做：c2_v2、c3_v2、c4_v2、c6_v1、c6_v2、c7_v2、c8_v2、c9_v2 → **16/16**。

## 6. 可靠性与工程记录

这一轮跑下来，**“把约束直接丢给 VLM 一次判完”不够稳定**，最后采用“重点约束 + 分策略取证”：

1. **c3 的帽子歧义**：c3_v1 结尾红帽放在空座椅上，只有郑晚棠一人；c3_v2 红帽戴在另一人头上，右侧还有第二人。通用约束判定曾把 c3_v1 判成额外角色 0.95、c3_v2 判成 pass；改成 `extra_person_late`，明确问“红帽是戴在人头上还是放在空座椅上”，并给 0.25s 密集帧后，变成 c3_v1 无（0.98+）、c3_v2 有（0.88-0.97）。
2. **c4 场景**：一次性看整段会把 10.5s 后出现的祭坛当成“场景符合”，漏掉开头背景不符；`reference_scene_opening` 只比较参考图 ref1 与 0-2.5s，稳定得到 v1 match / v2 mismatch。
3. **c4 烟雾**：通用 C19 判定曾给 c4_v2 pass 0.78（“有烟就算”）；`effect_end` 明确“只是局部少量烟、主体仍清晰不算填满”，稳定得到 v1 meets / v2 不达标。
4. **c6 撞车**：通用 prompt 的 C29 置信度在 0.70-0.95 间波动；`negative_event` 用简单直接的“是否出现禁止画面”问法，稳定到 0.96；同时门槛设 0.70，避免边界波动漏判。
5. **c2/c8 额外主体**：通用逐条判定表现好（c2_v2 0.97、c8_v2 0.97），未加特殊策略。
6. **文本念稿**：LLM 直接比较“提示词 + 要求台词 + ASR”，c2_v1/c7_v1/c4_v1 均为 no，c2_v2/c7_v2 为 yes；c4_v2 的额外发现来自真实 ASR 文本。`extra_speech` 字段噪声较大（c0_v2/c6_v1 等被标 yes），本轮**没有**用它自动扣分。
7. **c0_v2 念稿**：一次低置信度 0.65 的 yes 被门槛拦住；没有进入评分（c0_v2 已因字幕/重复需重做）。

## 7. 残留人工与下一步

- **c5_v2 主观质量**：要自动化需要单独的质量 rubric（表演/构图/动作自然度），不宜从提示词约束硬推；建议保留人工抽检或另接 VLM 质量评审。去掉它不影响校准，但会把 59.2 报成 61.0。
- **c6_v2 方言**：需要音频/方言识别模型（当前 VLM 输入只有 text+image，听不到声音；ASR 文本也不足以判断口音）；在接入语音方言模型前保留人工 major。去掉它不影响“需重做”，但会把 26.6 报成 33.2。
- **稳定性**：VLM 仍有随机波动，重要 critical 建议 2-3 次重复投票/取最大置信度；当前小样本已通过策略化 prompt 将关键项稳定到 0.88+。
- **覆盖面**：本轮 VLM 只覆盖 5 个有视觉人工复核的案例 + 高风险约束；`must/action`、`must/camera` 等仍未做自动语义判定。下一步可扩展到全部 `vlm/manual` 约束，但要接受更高的调用成本和误报率。
- **汇总仍由代码算**：VLM/LLM 只输出“约束 id + verdict + confidence + 时间 + 证据”，总分仍由 `B × 合规系数` 和 critical 门控计算；不让 LLM 自由汇总。

## 8. 复现

```powershell
# 0) 依赖：pip install -r constraint_service/requirements.txt

# 1) VLM/LLM 约束级判定（重点约束；c2/c3/c4/c6/c8）
python -m constraint_service judge `
  --data-root "C:\Users\Allen_work\duanju_v4_run\duanju" `
  --constraints constraints `
  --asr-dir "C:\Users\Allen_work\duanju_v4_run\wav" `
  --reference-dir "C:\Users\Allen_work\duanju_v4_run\refs" `
  --focus-file data\semantic_focus.json `
  --out results\llm\semantic_findings

# 2) 评分：LLM 约束 + 语义 findings + 残留 2 条人工项
$env:V4_CONSTRAINTS_DIR="constraints"
$env:V4_FINDINGS_DIR="results\llm\semantic_findings"
$env:V4_MANUAL_FILE="code\assets\manual_findings_residual.json"
$env:V4_OUT="results\llm\scores_v4_semantic.json"
python code\v4_score.py

# 3) 完全不用人工项（看自动覆盖）
$env:V4_NO_MANUAL="1"
$env:V4_OUT="results\llm\scores_v4_semantic_nomanual.json"
python code\v4_score.py

# 4) 报告
python code\v4_report.py --scores results\llm\scores_v4_semantic.json --out results\llm\semantic --title "短剧评分 v4 + LLM 约束 + VLM/LLM 约束级判定（残留人工 2 项）"
```

## 9. 文件

- 语义 findings：`results/llm/semantic_findings/`（21 条视频 JSON + `findings.json`）
- 评分：`results/llm/scores_v4_semantic.json`、`results/llm/scores_v4_semantic_nomanual.json`
- 报告：`results/llm/semantic/汇总_v4.md`、`results/llm/semantic/c0..c9/评分报告_v4.md`
- 代码：`constraint_service/semantic_judge.py`、`constraint_service/cli.py`（`judge` 子命令）、`code/v4_score.py`（`V4_FINDINGS_DIR` / `V4_MANUAL_FILE`）
- 配置：`data/semantic_focus.json`、`code/assets/manual_findings_residual.json`
- 测试：`constraint_service/tests/test_semantic_judge.py`（共 26 个测试）
