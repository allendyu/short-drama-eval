# LLM 约束接入复跑记录（DeepSeek）

> 2026-12-17 ｜ 模型：`deepseek-chat`（`https://api.deepseek.com`，OpenAI 协议；服务端实际返回 `deepseek-flash` / DeepSeek-V4.1-Flash）｜ 10 条提示词 → 10 份独立约束模型 → 21 条重新评分
>
> API Key 仅写入本地 `.env`（已 gitignore），未进入仓库。
>
> **v4.1 口径（2026-12-18）**：本记录是约束模型接入阶段；评分口径已改为“合规与质量分开 + 低分保护线”，并新增 LLM-only 研究轨道。当前结论见 [v4.1 整改记录](v4.1_整改与LLM_only实验.md)。

## 1. 这次做了什么

1. 在本地配置 `.env`：`OPENAI_BASE_URL=https://api.deepseek.com`、`OPENAI_MODEL=deepseek-chat`；
2. 用 `constraint_service` 对 `data/prompts/c0..c9/prompt.txt` 逐条生成独立约束模型；
3. 在 `code/v4_score.py` 增加 `V4_CONSTRAINTS_DIR` 入口：用 LLM 约束的 `derived.v4_spec` 替换原来的正则 `parse_prompt`；
4. 做三组对照评分：
   - **A. 规则解析基线**：`parse_prompt` + 同一份 `manual_findings.json`；
   - **B. LLM 约束 + 同一份 `manual_findings.json`**；
   - **C. LLM 约束、不使用 `manual_findings.json`**（只看 LLM 约束 + 自动检测器能覆盖多少）；
5. 两处工程修正：c6 的 `crowd_allowed` 误判（见 §3）、Whisper ASR 固定 `temperature=0` 并缓存（见 §4）。

## 2. 约束模型生成结果

- **10/10 成功**，全部通过 schema + 证据逐字校验；
- 生成 token 合计 **88,420**（含 c6、c9 各 1 次自动修复，总尝试 12 次）；
- 最终 warnings **0**；
- 约束数 12–36 条/条提示词（c6 36 条、c5 30 条、c2 30 条；c9 12 条）；
- 全量产物：[results/llm/constraints/](../results/llm/constraints/)；每个文件含 `prompt`、`constraint_model`、`derived`、`validation`、`meta`（模型/token/尝试次数）。

> 说明：首轮生成合计 87,699 tokens；后续为语义判定重生成 c1/c3（新增“单角色排他性”/“除主角外的额外角色”约束），当前产物合计 88,420 tokens。

生成过程中的两次修复：

| 用例 | 触发 | 修复后 |
|---|---|---|
| c6 | 第一次 `crowd_allowed=true`（把“小伙伴们/大人们”当成了人群），校验报错 | 第二次 `crowd_allowed=false`，通过 |
| c9 | 第一次校验未过，触发自动修复 | 第二次通过 |

> 随后把“背景同伴不算 `crowd_allowed`”写进系统提示词与校验规则，并重新生成了 c6。

## 3. 评分结果对照

### 3.1 三组对照的总览

| 方案 | 口径 | 16 条人工校准 |
|---|---|---|
| A. 规则基线 | 规则解析 + 自动检测 + 人工复核项 | **16/16** |
| B. LLM 约束 | LLM 约束 + 自动检测 + 同一份人工复核项 | **16/16** |
| C. LLM 约束（无人工复核） | LLM 约束 + 自动检测 | **10/16** |

- **B 与 A 的 21 条结论完全一致**；只有 1 条分数变化：
  - **c0_v2：58.7 → 39.1（均需重做）**。原因：规则解析漏掉了“没有字幕”和第三镜台词“这可如何是好”；LLM 正确提取后，c0_v2 新增 `subtitle` critical。
- 其余 20 条分数与基线完全相同。
- C 组（不用人工复核）掉到 **10/16**，失败项全部是语义/非自动项：

| 用例 | 预期 | C 组实际 | 依赖的未自动化检查 |
|---|---|---|---|
| c2_v2 | 需重做 | 通过 | 11s 马夫出现两个（人群场景，人工确认） |
| c3_v2 | 需重做 | 通过 | 13s 右侧额外角色（人工确认） |
| c4_v2 | 需重做 | 通过 | 结尾烟雾缺失、开头背景与参考不符（人工/VLM） |
| c6_v1 | 需重做 | 建议修改 | 7–8s 出现禁止的车撞小女孩（人工/VLM） |
| c7_v2 | 需重做 | 通过 | 小猫把提示词当台词念出（人工/ASR 语义） |
| c8_v2 | 需重做 | 通过 | 两只黑猫（人工/物体检测） |

> 注意：LLM 约束模型**已经抽出了**其中不少约束（如 c6“不得展示大货车撞小菊洪的碰撞镜头”、c8“额外的小黑猫”、c3“额外的郑晚棠”、c4“烟雾逐渐填满画面”、c2“额外的马夫”），但当前 v4 自动评分只执行 `asr/ocr/face/style_bw/rule/audio` 等自动判断器，`vlm/manual` 约束还没有自动执行器；所以 B 组仍沿用原 `manual_findings.json`。

### 3.2 逐条分数

完整逐条报告：[results/llm/汇总_v4.md](../results/llm/汇总_v4.md) 与 [results/llm/c0..c9/](../results/llm/)；原始指标：[scores_v4_llm.json](../results/llm/scores_v4_llm.json)。

| 案例 | 视频 | 规则基线 | LLM 约束 | 变化 |
|---|---|---|---|---|
| c0 | v1 | 58.5 | 58.5 | - |
| c0 | v2 | 58.7 | **39.1** | -19.6（新增 subtitle critical） |
| c0 | v3 | 84.7 | 84.7 | - |
| c1 | v1 | 80.1 | 80.1 | - |
| c1 | v2 | 80.8 | 80.8 | - |
| c2 | v1 | 72.4 | 72.4 | - |
| c2 | v2 | 35.4 | 35.4 | - |
| c3 | v1 | 71.2 | 71.2 | - |
| c3 | v2 | 54.6 | 54.6 | - |
| c4 | v1 | 68.9 | 68.9 | - |
| c4 | v2 | 47.1 | 47.1 | - |
| c5 | v1 | 67.0 | 67.0 | - |
| c5 | v2 | 59.2 | 59.2 | - |
| c6 | v1 | 48.0 | 48.0 | - |
| c6 | v2 | 26.6 | 26.6 | - |
| c7 | v1 | 71.0 | 71.0 | - |
| c7 | v2 | 58.9 | 58.9 | - |
| c8 | v1 | 78.0 | 78.0 | - |
| c8 | v2 | 57.9 | 57.9 | - |
| c9 | v1 | 77.7 | 77.7 | - |
| c9 | v2 | 42.0 | 42.0 | - |

## 4. 规则解析 vs LLM 约束：差异清单

这张表是“接入大模型后变化了什么”的核心：分数变化小，但**约束解析质量变化大**。

| 用例 | 规则解析 | LLM 约束 | 变化 |
|---|---|---|---|
| c0 | 字幕禁止=false，台词 1 句 | 字幕禁止=true（“没有字幕”），台词 2 句，bgm 禁止，extra 运输使 | **修正漏抽** |
| c1 | 1 shot，无 extra | 4 shots，extra 班尼、除班尼外额外角色 | 补全（后半句为排他性规则重生成） |
| c2 | 6 台词，2 角色 | 6 台词，bgm 禁止，extra 女骗子/马夫 | 补全 |
| c3 | chars=`郑晚棠-不戴帽子`，字幕禁止=false，1 shot，无 extra | chars=`郑晚棠`，字幕禁止=true（“不要出现字幕”），9 shots，extra 郑晚棠 + 除郑晚棠外额外角色，负向约束 | **修正名称/漏抽**（额外角色约束为语义判定重生成） |
| c4 | chars=`马冬梅`，6 台词，无方言 | chars=`马冬梅`+`中年女人`，6 台词（2 对白 + 4 旁白），方言=东北话，extra 马冬梅，must effect 烟雾 | **补全** |
| c5 | chars=[]，1 shot | chars=怪物/道士，2 shots，角色复制/同脸约束，血腥负向约束 | 补全 |
| c6 | chars=[]，字幕禁止=false，1 shot | chars=小菊洪，7 shots，字幕禁止=true，负向“车撞小菊洪”，旁白/额外对白/音效禁止，重庆话 | **补全（含 c6v1 负向）** |
| c7 | chars=MoMo/图1，字幕禁止=false | chars=MoMo，字幕禁止=true，bgm 禁止，6 条负向，extra 猫 | **修正参考图误当角色/漏抽** |
| c8 | chars=张秀举三视图，2 shots，无 extra | chars=张秀举/小黑猫，3 shots，extra 小黑猫 | **补全** |
| c9 | chars=[]，无 bgm 标记 | chars=白衣/黑衣小孩，bgm 禁止，extra 两小孩 | 补全 |

其他观察：

- **c6 的 crowd 误判**：首轮 LLM 因“小伙伴们/大人们”把 `crowd_allowed` 设为 true，导致 c6v2 的自动同脸重复被豁免，分数从 26.6 变 43.2；我们在提示词与校验中明确“背景同伴不算 crowd”后，重新生成 c6，`crowd_allowed=false`，c6v2 恢复到 26.6。
- **c0 的 extra 只补了运输使**：LLM 认为皇帝/贵妃是固定座位角色，没有为它们加 extra 约束；这类“唯一性”约束目前不完整，但不影响当前自动评分。
- **c4 的旁白台词**：LLM 用 `dialogue/other` 标注 4 句旁白；`derive` 已把所有带 `text` 的 dialogue（`line` 与 `other`）纳入 `v4_spec.dialogue`，所以 c4 仍按 6 句核对。
- **c3/c0 的字幕要求**：提示词写的是“没有字幕”“不要出现字幕”，旧正则没有覆盖；LLM 补上后，若检测到字幕会正确触发 critical（本批只有 c0_v2 命中）。
- **c9_v2 的 42.0 与 63.0**：不是 LLM 变化，而是 Whisper 之前默认温度回退导致 ASR 输出偶发漂移（曾未检出人声）。本次固定 `temperature=0` 并缓存转写后，基线也稳定为 42.0（与 Colab 一致）。

## 5. LLM 约束覆盖人工问题清单（部分）

| 人工问题 | LLM 约束是否抽出 | 当前自动评分是否执行 |
|---|---|---|
| c2v2 11s 马夫两个 | 是：`forbid/extra_character` 额外的马夫 | 否（人群场景，人工复核） |
| c3v2 13s 右侧额外角色 | 是：`forbid/extra_character` 额外的郑晚棠 | 否（人工复核） |
| c4v2 烟雾缺失 | 是：`must/effect` 烟雾逐渐填满画面 | 否（VLM/人工） |
| c4v2 背景与参考不符 | 部分：场景以参考图锚定 | 由 CLIP/人工复核 |
| c6v1 车撞小女孩 | 是：`forbid/negative_scene` 不得展示碰撞 | 否（VLM/人工） |
| c6v2 黑白/重庆话/字幕/额外台词 | 是：style_bw、dialect、forbid/subtitle、forbid/other | 黑白/字幕自动；方言/额外台词人工 |
| c7v2 小猫念提示词 | 否（提示词没有“不要念提示词”，属元规则） | 否（人工/ASR 语义） |
| c8v2 两只黑猫 | 是：`forbid/extra_character` 额外的小黑猫 | 否（人工/物体检测） |
| c9v2 多余字幕/配音 | 部分：bgm 禁止；字幕/人声由“未要求”检测 | 字幕/人声自动 |

结论：LLM 显著提升了“要求覆盖”，但**约束抽出 ≠ 自动验收**；要让 LLM 约束真正变成监督信号，下一步是把 `vlm/manual` 约束交给 VLM/LLM 做约束级取证（输出 verdict + 时间码 + 证据），再由代码按 critical/major/minor 汇总。这与 [LLM参与边界分析.md](LLM参与边界分析.md) 的建议一致。

## 6. 复现

```powershell
# 1) 配置 .env（base_url / key / model），不要提交
Copy-Item constraint_service/.env.example .env

# 2) 生成 10 条约束模型
python -m constraint_service build-all --data-root data/prompts --out constraints

# 3) 规则基线（确定性 ASR）
$env:V4_BASE="<数据根目录>"      # 含 duanju/ 与 models/
$env:V4_OUT="results/local/scores_v4_local.json"
python code/v4_score.py

# 4) LLM 约束评分
$env:V4_CONSTRAINTS_DIR="constraints"
$env:V4_OUT="results/llm/scores_v4_llm.json"
python code/v4_score.py

# 5) 不启用手工复核项（看自动覆盖）
$env:V4_NO_MANUAL="1"
$env:V4_OUT="results/llm/scores_v4_llm_nomanual.json"
python code/v4_score.py

# 6) 生成报告
python code/v4_report.py --scores results/llm/scores_v4_llm.json --out results/llm --title "短剧评分 v4 + LLM 约束（DeepSeek deepseek-chat）"
```

> 上述路径以仓库根目录为当前目录；实际本地运行时数据根目录为 `C:\Users\Allen_work\duanju_v4_run`（该目录不在仓库内）。

## 7. 文件

- 约束模型：`results/llm/constraints/c0..c9.json`
- 评分原始指标：`results/llm/scores_v4_llm.json`、`results/llm/scores_v4_llm_nomanual.json`
- 报告：`results/llm/汇总_v4.md`、`results/llm/c0..c9/评分报告_v4.md`
- 确定性基线：`results/local/scores_v4_local.json`、`results/local/汇总_v4_local.md`
- 代码：`code/v4_score.py`（新增 `V4_CONSTRAINTS_DIR` / `V4_NO_MANUAL` / 确定性 ASR 缓存）、`constraint_service/`

---

> 后续（第二轮）：VLM/LLM 约束级判定已把人工复核项从 10 条降到 2 条，保留残留项 16/16、完全不用人工项也 16/16；见 [VLM约束级判定记录.md](VLM约束级判定记录.md)。
