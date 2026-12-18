# 短剧成片评分 v4.1：合规优先 × 质量参考（含 LLM-only 研究轨道）

> 10 个案例 / 21 条 AI 短剧成片 ｜ 16 条人工基准 **16/16 一致** ｜ 通过 10、建议修改 1、需重做 10
>
> **v4.1 更新**：合规结论与质量分分开；质量仅保留低分保护线（B＜0.55 不可用、0.55≤B＜0.65 偏低）；新增 **LLM-only 研究轨道**（自动规则只作传感器证据、不产出 verdict、不加载人工 findings），同样 **16/16**、21 条结论 **21/21** 与混合基线一致。详见 [v4.1 整改记录](docs/v4.1_整改与LLM_only实验.md)。

这套方案把评分对象从“这条视频好不好”改成两个问题：

1. **它有没有做到提示词要求的事、有没有做提示词禁止的事？**（约束验收）
2. **画面、稳定、参考一致、音频这些质量项如何？**（质量基础）

合规结论由 findings 决定；质量分 B 单独参考；`总分(参考)=100×B×合规系数` 只用于排序。违规不再被平均分稀释，多余内容只扣分、不加分。

> 相关讨论：[MicroDramaEval issue #6](https://github.com/ThinkFlowLab/MicroDramaEval/issues/6)
>
> 数据说明：本仓库不包含 10 个案例的原始视频（私有批次）；代码、提示词解析结果、判定逻辑、分数与校准结果全部在仓库内。
>
> 新增：[约束模型服务（OpenAI 协议 / API Key）](constraint_service/README.md)：把每条提示词编译成独立约束模型；支持 `judge`（语义判定）、`audit`（传感器证据 → LLM 裁决）、`suggest`（带时间戳修改建议）；共 31 个测试。

---

## 1. 结果速览

### 1.1 v4.1 两条轨道

| 轨道 | 自动规则 verdict | 人工 findings | 16 条校准 | 21 条结论 | findings | 说明 |
|---|---|---|---|---|---|---|
| **A. 混合轨道** | 参与评分 | 2 条残留（c5_v2 质量、c6_v2 方言） | **16/16** | 10 / 1 / 10 | 22（自动 + VLM/LLM + 人工） | 生产对照 |
| **B. LLM-only 研究轨道（B2）** | **不参与**；只作传感器证据 | **不加载** | **16/16** | 10 / 1 / 10 | 20（9 条 VLM/LLM 语义 + 11 条 LLM 传感器裁决） | 验证“LLM 检测与偏好一致” |

- 16 条校准与 21 条结论：两条轨道均与人工基准一致；
- 问题级（相对原规则基线 20 条 findings）：LLM-only 匹配 **16/20（80%）**；缺 c2_v2/c4_v1 台词 partial、c5_v2 质量、c6_v2 方言；多出 c0_v2 字幕、c4_v2 prompt_read、c6_v1/c6_v2 partial，待人工裁决；详见 [问题级对比](results/llm/llm_only_issue_eval.md)；
- 画质保护线：当前无 `B<0.55` 样本；c5_v2（B=0.61）、c6_v1（B=0.64）为“偏低”，c5_v2 因此建议修改；
- 两条轨道的报告：[混合轨道](results/llm/v5_hybrid/汇总_v4.md)、[LLM-only](results/llm/v5_llm_only/汇总_v4.md)；
- **限制**：21 条仍是设计内样本；VLM 的 focus/策略仍是设计期人工配置；没有留出集/双人标注/重复稳定性实验。LLM-only 是对“混合方案去除自动 verdict + 人工”的可行性验证，不是泛化证明。

### 1.2 v4 规则基线（历史，Colab 参考结果）

| 案例 | 视频 | B | 合规 | 总分 | 结论 | critical / major |
|---|---|---|---|---|---|---|
| c0 | v1 | 0.78 | 0.75 | 58.5 | 需重做 | 同脸同帧重复（0.226） |
| c0 | v2 | 0.78 | 0.75 | 58.7 | 需重做 | 同脸同帧重复（0.226） |
| c0 | v3 | 0.85 | 1.00 | 84.7 | 通过 | - |
| c1 | v1 | 0.80 | 1.00 | 80.1 | 通过 | - |
| c1 | v2 | 0.81 | 1.00 | 80.9 | 通过 | - |
| c2 | v1 | 0.72 | 0.97 | 70.2 | 通过 | - |
| c2 | v2 | 0.75 | 0.47 | 35.4 | 需重做 | 女骗子台词混入提示词；11s 马夫出现两个 |
| c3 | v1 | 0.71 | 1.00 | 71.2 | 通过 | - |
| c3 | v2 | 0.73 | 0.75 | 54.6 | 需重做 | 13s 右侧额外角色 |
| c4 | v1 | 0.71 | 0.97 | 68.9 | 通过 | - |
| c4 | v2 | 0.72 | 0.12 | 8.7 | 需重做 | 台词缺失 5 句/顺序错、同脸重复、烟雾缺失；背景与参考不符（major） |
| c5 | v1 | 0.67 | 1.00 | 67.0 | 通过 | - |
| c5 | v2 | 0.61 | 0.97 | 59.2 | 建议修改 | 结尾怪物处理不佳（minor） |
| c6 | v1 | 0.64 | 0.75 | 48.0 | 需重做 | 7–8s 出现禁止的车撞小女孩 |
| c6 | v2 | 0.66 | 0.40 | 26.6 | 需重做 | 黑白不彻底/同脸重复；重庆话缺失（major） |
| c7 | v1 | 0.73 | 1.00 | 73.2 | 通过 | - |
| c7 | v2 | 0.82 | 0.75 | 61.4 | 需重做 | 把提示词当台词让小猫说出 |
| c8 | v1 | 0.78 | 1.00 | 78.0 | 通过 | - |
| c8 | v2 | 0.77 | 0.75 | 57.9 | 需重做 | 出现两只黑猫 |
| c9 | v1 | 0.78 | 1.00 | 77.7 | 通过 | - |
| c9 | v2 | 0.84 | 0.50 | 42.0 | 需重做 | 未要求字幕/人声却出现 |

完整报告：[results/colab/汇总_v4.md](results/colab/汇总_v4.md)、[results/colab/c0..c9/](results/colab/)；原始指标：[results/colab/scores_v4.json](results/colab/scores_v4.json)。

### 1.2 16 条人工校准

| 预期 | 用例 | 数量 |
|---|---|---|
| 通过 | c2v1、c3v1、c4v1、c5v1、c7v1、c8v1、c9v1 | 7 |
| 建议修改 | c5v2 | 1 |
| 需重做 | c2v2、c3v2、c4v2、c6v1、c6v2、c7v2、c8v2、c9v2 | 8 |

**16/16 一致**。本仓库 `code/v4_report.py` 会自动校验并输出这个结果。

### 1.3 本地复核

在无 GPU 的 Windows 机器上用 Python 3.10 重跑了全部 21 条：

- 结果：通过 10 / 建议修改 1 / 需重做 10；
- 16 条校准仍 **16/16**；
- 与 Colab 结论 **21/21 一致**，其中 17 条总分完全一致，4 条因“原始视频 vs 压缩版”导致 ASR 差异而分数不同（结论不变）。

详见 [docs/本地运行记录.md](docs/本地运行记录.md) 和 [results/local/](results/local/)。

| 用例 | 本地总分 | Colab 总分 | 差异原因 |
|---|---|---|---|
| c2_v1 | 72.4 | 70.2 | 繁简/标点修正后 6 句全准确 |
| c4_v2 | 47.1 | 8.7 | 本地原始音频只缺 3/6 句，Colab 压缩音频缺 5/6 句 |
| c7_v1 | 71.0 | 73.2 | 本地一句台词判“部分”扣 minor |
| c7_v2 | 58.9 | 61.4 | 同上 |

> 说明：本地 ASR 固定 `temperature=0` 并缓存转写，避免 Whisper 温度回退造成分数漂移；早先本地跑的 c9_v2 曾为 63.0，确定性版本稳定为 42.0，与 Colab 一致。

---

## 2. 方法

### 2.1 四类约束

提示词先解析成四类约束（`code/v4_score.py::parse_prompt`）：

| 类型 | 示例 |
|---|---|
| 必须 `must` | 角色、人数、分镜动作、必需特效（烟雾） |
| 禁止 `forbid` | 无字幕、无旁白、不要配音、不出现车撞小女孩、额外主角 |
| 风格 `style` | 黑白、胶片、方言（重庆话） |
| 台词 `dialogue` | 第几镜、谁、说什么 |

解析防误判：

- 角色名从提示词正文取，不用参考图文件名；
- 出现“人群/百姓/道士/侍卫/很多”等 → `crowd_allowed=true`，不做人数偏多判定；
- 引号台词长度 ≥4 且前文有“说/道/喊/问/答/：”或含标点；本次还补了**未加引号的口语台词**（如“大喊：快把他绑起来！”）；
- “无字幕/不要字幕/无旁白/不要配音/不出现XX” → 进 `forbid`。

### 2.2 判定器

| 检查项 | 方法 | 自动度 | 违规判定 |
|---|---|---|---|
| 台词缺失/部分 | faster-whisper + 字符相似（繁转简、去标点） | 自动 | 缺失率 >50% critical；部分仅 minor |
| 台词顺序 | 匹配段落的时间顺序 | 自动 | 倒置 critical |
| 念提示词/旁白 | ASR 去台词后与提示词正文 5-gram 覆盖 | 自动 | 覆盖 >0.35 critical |
| 字幕 | RapidOCR 底部居中、宽度 >20%、≥3 帧 | 自动 | 要求无字幕却检出 critical |
| 未要求字幕 | 同上 | 自动 | 提示词无台词要求却检出 critical |
| 未要求人声 | ASR 文本长度 >12 且无台词要求 | 自动 | critical |
| 同脸重复 | YuNet + SFace，同帧余弦 >0.55 | 自动 | 重复帧 >5% critical（人群豁免） |
| 黑白分区 | 人脸区 vs 背景区饱和度 | 自动 | 人脸彩色/背景黑白 ≥2 帧 critical |
| 参考一致 | CLIP 相似度（预计算） | 自动 | <0.45 critical / <0.55 major |
| 负向画面 | VLM 约束级判定（`negative_event`）+ 人工兜底 | 自动/VLM | 命中 → critical |
| 必需特效 | VLM 约束级判定（`effect_end` 等） | 自动/VLM | 缺失 → critical |
| 方言 | 人工抽听（待接语音方言模型） | 人工 | 不符 → major |
| 同主体重复（宠物/物/额外角色） | VLM 约束级判定（`extra_person_late` / `generic`） | 自动/VLM | 多出 → critical |

自动项输出证据（时间码、帧、转写片段）；原人工复核项记录在 `code/assets/manual_findings.json`，语义版残留项在 `code/assets/manual_findings_residual.json`；重点约束与核验策略在 `data/semantic_focus.json`。VLM/LLM 语义判定见 §6.2。

### 2.3 评分与结论

```
B = 0.35·T + 0.25·S + 0.25·I + 0.15·A
合规系数 = max(0, 1 − 0.25×critical − 0.10×major − 0.03×minor)
总分(参考) = 100 × B × 合规系数        # 只用于排序/参考，不决定结论
```

| 合规结论（只看 findings） | 结果 |
|---|---|
| 任一 critical 或 major ≥3 | 需重做 |
| major 1–2 | 建议修改 |
| 其余 | 通过 |

| 画质档（只看 B） | 结果 |
|---|---|
| B < 0.55（默认 `V4_QUALITY_FLOOR`） | 不可用 → 需重做（先超分/处理） |
| 0.55 ≤ B < 0.65（默认 `V4_QUALITY_LOW`） | 偏低 → 建议修改 |
| B ≥ 0.65 | 正常 |

**最终结论** = 合规结论 + 画质保护线：`需重做` 优先于 `建议修改`，`建议修改` 优先于 `通过`。质量分不再通过“总分 55/65 阈值”决定结论；`minor` 只影响合规系数/参考分，不单独触发建议修改。

- T 成像/美学、S 主体/背景一致性、I 参考相似度、A 音频质量（来源：`code/assets/correct_scores.json`，为前序 VBench/CLIP/音频结果；完整 VBench 六维未跑全，详见“局限”）。
- 分数与结论分离：合规决定“对不对/能不能用”，质量 B 只作参考；低分保护线用于“低到不可用”的情况（c5_v2 B=0.61 → 建议修改；无当前 B<0.55 样本）。
- 阈值可用 `V4_QUALITY_FLOOR` / `V4_QUALITY_LOW` 调整；若只保留一条不可用线，把两者都设为 0.55。
- 取舍：若只保留 `B<0.55` 一条线，c5_v2（B=0.61）会从“建议修改”变“通过”，校准会变成 15/16；当前保留 0.55–0.65“偏低→建议修改”，对应“画质偏低至少建议优化/超分”的口径。

---

## 3. 与 v3 的差异

| 维度 | v3（八维加权） | v4（约束验收） |
|---|---|---|
| 核心 | 8 维加权求和 | 约束验收 × 质量基础 |
| 台词 | 固定时间窗硬对，多余算中性 | 按提示词逐句核对；多余只扣分 |
| 念提示词 | 不检测 | 5-gram 覆盖检测 |
| 人数 | 簇数 > 角色数即判多 | 人群豁免；只判同脸重复/明确多余 |
| 字幕 | 不检测 | OCR 底部检测；无字幕要求时 critical |
| 黑白 | 只看全帧饱和度 | 人脸/背景分区 |
| 负向约束 | 不解析 | 进 forbid 清单 |
| 结论 | 分数阈值 + 封顶 55 | critical 决定是否重做 |
| 人工校准 | 7/16 | 16/16 |

历史结果：`results/history/v1/`（初版六维）、`v2/`（加入台词/风格）、`v3/`（提示词驱动，7/16）。

---

## 4. 仓库结构

```
code/
  v4_score.py              # 主评分脚本（约束解析 + 判定器 + 评分，跨平台）
  v4_report.py             # 生成汇总/分案例报告，并校验 16 条校准
  download_models.py       # 下载并校验 YuNet/SFace
  run_local.ps1            # Windows 本地运行包装（配置 ffmpeg / HF 镜像）
  assets/
    correct_scores.json    # 基础质量分来源（T/S/I/A）
    ref_manifest.json      # 参考图命名映射
    manual_findings.json   # 人工复核项（负向画面/特效/方言/同主体重复等）
  colab/
    setup_v4.py            # Colab T4 环境搭建（原始）
    v4_score_colab.py      # Colab 原始评分脚本（/content 路径）
    v4_report_colab.py     # Colab 原始报告脚本
docs/
  评分SOP.md               # v4 标准作业流程
  AI视频评分系统设计方案_v2.md  # 总体设计
  AI视频评分系统设计方案_v1.md  # 旧版八维设计（历史）
  本地运行记录.md          # Windows 本地复现记录与差异
  microdrama-eval-issue.md # 发布到 MicroDramaEval 的 issue 正文
  校准基准-业务反馈.txt    # 16 条人工预期（原始反馈）
results/
  colab/                   # v4 Colab 结果（权威）
  local/                   # v4 本地复核结果（确定性 ASR 版本）
  llm/                     # v4 + LLM 约束 + VLM/LLM 语义判定：约束/分数/报告/findings/无人工对照
  history/v1,v2,v3/        # 历史版本结果
data/README.md             # 数据布局（视频不随仓库）
data/prompts/c0..c9/       # 10 条原始提示词（约束服务直接可用）
constraint_service/        # LLM 约束模型服务（OpenAI 协议 / API Key）
  api.py / cli.py / ...    # 约束服务 API、CLI、schema、builder
  tests/                   # mock OpenAI 服务与 31 个自动化测试
models/README.md           # 模型来源与哈希
requirements.txt
```

---

## 5. 快速开始

### 5.1 本地（Windows / CPU）

```powershell
pip install -r requirements.txt
python code/download_models.py

# 把 21 条视频与提示词放到仓库根目录 duanju/（结构见 data/README.md）
powershell -ExecutionPolicy Bypass -File code/run_local.ps1

# 生成报告
python code/v4_report.py --scores scores_v4.json --out reports
```

`run_local.ps1` 会：

- 使用 `V4_PYTHON`（默认 `python`）；
- 自动定位 ffmpeg（PATH 或 WinGet 目录），写入 `FFMPEG_BIN`；
- 默认 `HF_ENDPOINT=https://hf-mirror.com`（首次会下载 faster-whisper small，约 460 MB）；
- `V4_BASE` 默认为仓库根目录，`V4_OUT` 默认为 `scores_v4.json`。

跨平台 / Colab 可直接设置环境变量：

```bash
export V4_BASE=/content        # 包含 duanju/、models/ 的目录
export V4_OUT=/content/scores_v4.json
python code/v4_score.py
python code/v4_report.py --scores "$V4_OUT" --out reports
```

`v4_score.py` 支持环境变量：

| 变量 | 默认 | 作用 |
|---|---|---|
| `V4_BASE` | 仓库根目录 | 数据/模型根目录 |
| `V4_DATA` | `$V4_BASE/duanju` | 案例目录 |
| `V4_MODELS` | `$V4_BASE/models` | 人脸模型目录 |
| `V4_WAV` | `$V4_BASE/wav` | 抽出的 16k 音频 |
| `V4_OUT` | `$V4_BASE/scores_v4.json` | 输出 JSON |
| `V4_ASSETS` | 自动查找 `code/assets` | 三个 JSON 资产所在目录 |
| `ONLY_CASES` | 空（全部） | 单案例调试，如 `c5,c6` |
| `V4_CONSTRAINTS_DIR` | 空（用规则解析） | 指向 `constraints/`，用 LLM 约束模型的 `derived.v4_spec` 评分 |
| `V4_NO_MANUAL` | 空 | 设为 `1` 时不加载人工清单；`V4_COMPLIANCE_MODE=llm` 强制不加载 |
| `V4_FINDINGS_DIR` | 空 | findings 目录；混合轨道用 `results/llm/semantic_findings`，LLM-only 用 `results/llm/llm_only_findings` |
| `V4_MANUAL_FILE` | `code/assets/manual_findings.json` | 覆盖人工清单路径；语义版使用 `manual_findings_residual.json` |
| `V4_COMPLIANCE_MODE` | `hybrid` | `hybrid`=自动规则 + findings + 人工残留；`llm`=研究轨道：自动规则不产出 verdict、不加载人工、只读 findings |
| `V4_QUALITY_FLOOR` | `0.55` | 画质可用线：B 低于此值 → 需重做/预超分 |
| `V4_QUALITY_LOW` | `0.65` | 画质偏低线：FLOOR ≤ B 低于此值 → 建议修改；设为 0.55 可只保留一条保护线 |

`v4_score.py` 的 ASR 固定 `temperature=0`、`condition_on_previous_text=False`，并把转写缓存为 `wav/*.asr.json`；同一视频重跑不会因 Whisper 温度回退产生分数漂移。

### 5.2 LLM-only 研究轨道

```powershell
# 1) 约束（已有 constraints/ 可跳过）
python -m constraint_service build-all --data-root data/prompts --out constraints

# 2) VLM/LLM 语义 findings（已有 results/llm/semantic_findings 可跳过）
python -m constraint_service judge `
  --data-root C:\Users\Allen_work\duanju_v4_run\duanju `
  --constraints constraints `
  --asr-dir C:\Users\Allen_work\duanju_v4_run\wav `
  --reference-dir C:\Users\Allen_work\duanju_v4_run\refs `
  --focus-file data\semantic_focus.json `
  --out results\llm\semantic_findings

# 3) 传感器证据 → LLM 裁决（21 条）
python -m constraint_service audit `
  --scores results/llm/scores_v4_semantic.json `
  --data-root C:\Users\Allen_work\duanju_v4_run\duanju `
  --asr-dir C:\Users\Allen_work\duanju_v4_run\wav `
  --out results/llm/sensor_findings

# 4) 合并 findings
python code/merge_findings.py --semantic results/llm/semantic_findings --sensor results/llm/sensor_findings --out results/llm/llm_only_findings

# 5) LLM-only 评分（不跑自动检测器，不加载人工）
$env:V4_COMPLIANCE_MODE="llm"
$env:V4_FINDINGS_DIR="$PWD\results\llm\llm_only_findings"
$env:V4_OUT="$PWD\results\llm\scores_v5_llm_only.json"
python code/v4_score.py

# 6) 报告
python code/v4_report.py --scores results/llm/scores_v5_llm_only.json --out results/llm/v5_llm_only
```

混合轨道把 `V4_COMPLIANCE_MODE` 设为 `hybrid`（默认），`V4_FINDINGS_DIR=results/llm/semantic_findings`，`V4_MANUAL_FILE=code/assets/manual_findings_residual.json`。

在 Colab 上复现原始环境：先运行 `code/colab/setup_v4.py`，再把资产放到 `/content/`（`correct_scores.json` 等）和 `/content/duanju`、`/content/models`；原始 `v4_score_colab.py` 使用 `/content` 硬编码路径。

### 5.3 模型

`python code/download_models.py` 会依次尝试多个源并强制校验 SHA256（见 `models/README.md`）。注意：

- OpenCV 在 Windows 上不能读取中文路径的 ONNX，`v4_score.py` 会自动复制到 `%TEMP%\v4_models`；
- HF 上 `opencv/opencv_zoo` 的同名 SFace 文件已损坏（大小相同但哈希不符），请使用脚本里的校验源。

---

## 6. 约束模型服务（LLM，实验）

`constraint_service/` 用 OpenAI 协议 + API Key 把**每条提示词**编译成独立的约束模型：

- 输入：提示词；输出：`shots` + `constraints`（must / forbid / style / dialogue）+ 每条约束的原文 `evidence`、`severity`、`detector`、`verification_hint` + `ambiguities` + `confidence`；
- 通过 `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `OPENAI_MODEL` 连接任意 OpenAI 兼容服务；`response_format=json_object` 不支持时自动降级；
- Pydantic 结构校验 + 证据必须逐字来自提示词 + 语义一致性检查；失败自动让模型修复（默认 2 轮）；
- 确定性派生 `derived.v4_spec`，为后续替换 `v4_score.py` 的正则解析做准备；
- 已用 DeepSeek（`deepseek-chat`）真实跑通 10 条提示词；同时自带本地 mock OpenAI 服务与 31 个测试，无真实 Key 也能跑通全链路。

```powershell
pip install -r constraint_service/requirements.txt
Copy-Item constraint_service/.env.example .env    # 填 OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL
python -m constraint_service build-all --data-root data/prompts
python -m uvicorn constraint_service.api:app --host 127.0.0.1 --port 8000
```

详细用法、API、schema 与测试见 [constraint_service/README.md](constraint_service/README.md)。

### 6.1 首轮 LLM 约束接入复跑（2026-12-17）

- 10 条提示词 → 10 份独立约束模型（10/10 成功，schema + 证据校验通过，共 88,420 tokens）；
- **规则基线 16/16，LLM 约束 + 同一份人工复核项 16/16**；
- 21 条中只有 **c0_v2** 分数变化：58.7 → 39.1（LLM 补出了“没有字幕”和第三镜台词，c0_v2 新增 `subtitle` critical；结论仍为需重做）；其余 20 条完全一致；
- 若**不使用人工复核项**、只看“LLM 约束 + 自动检测器”，校准掉到 **10/16**：未覆盖的 6 条都是语义/隐含项（c2v2 两个马夫、c3v2 额外角色、c4v2 烟雾/背景、c6v1 车撞人、c7v2 念提示词、c8v2 两只黑猫）。LLM 已经抽出了其中多数约束，但 v4 自动评分还没有执行 `vlm/manual` 约束的判定器；
- 还发现并修复了 LLM 的 c6 `crowd_allowed` 误判（背景“小伙伴们/大人们”被当人群），以及 Whisper 温度回退造成的 c9_v2 分数漂移（固定 `temperature=0` 后本地稳定 42.0，与 Colab 一致）。

完整记录：[docs/LLM接入复跑记录.md](docs/LLM接入复跑记录.md)；LLM 结果：[results/llm/](results/llm/)；约束模型：[results/llm/constraints/](results/llm/constraints/)。

### 6.2 VLM/LLM 约束级判定（2026-12-17，混合轨道）

用 `constraint_service judge` 把原人工复核项交给 `deepseek-flash`（支持 image + text）做约束级取证：

- **人工复核项 10 条 → 2 条**（残留：c5_v2 主观质量、c6_v2 方言，均不影响结论）；
- 16 条校准：保留残留项 **16/16**；**完全不用人工项也是 16/16**；
- 保留残留项时 c5_v2=59.2、c6_v2=26.6；去掉后分别为 61.0、33.2，结论不变（建议修改 / 需重做）；
- 21 条结论与规则基线 **21/21 一致**；分数变化仍只有 c0_v2（58.7→39.1）与 c4_v2（47.1→29.0，VLM 复现烟雾/背景问题并新增“念镜头描述”prompt_read）；
- 自动替代的 8 条：c2_v2 马夫重复 + 念提示词、c3_v2 额外人物、c4_v2 烟雾缺失 + 背景不符、c6_v1 车撞人、c7_v2 念提示词、c8_v2 两只黑猫；
- 关键工程点：VLM 不是“一次性判全部”，而是按策略取证——`reference_scene_opening`（场景参考对比）、`effect_end`（结尾特效）、`extra_person_late`（结尾额外人物）、`negative_event`（禁止画面）、`prompt_read`（LLM 文本）；低置信度不进入评分，严重级别由代码策略统一。

> 口径修正：这里的“完全不用人工项也是 16/16”仍然是**自动规则 + VLM/LLM 的混合结果**，自动规则（字幕/人声/同脸/黑白/台词）仍在评分里；它不等于“LLM 独立检测已验证”。v4.1 的 LLM-only 轨道见 6.3。

完整记录：[docs/VLM约束级判定记录.md](docs/VLM约束级判定记录.md)；findings：[results/llm/semantic_findings/](results/llm/semantic_findings/)；语义版评分与报告：[results/llm/scores_v4_semantic.json](results/llm/scores_v4_semantic.json)、[results/llm/semantic/汇总_v4.md](results/llm/semantic/汇总_v4.md)。

### 6.3 v4.1 LLM-only 研究轨道（2026-12-18）

对应方法评审里“自动规则不直接参与评分、验证 LLM 检测与偏好一致”的要求：

- **自动规则退出 verdict**：`V4_COMPLIANCE_MODE=llm` 下不运行自动检测器；自动检测器只提供传感器证据；
- **新增传感器裁决**：`constraint_service audit` 把 ASR、字幕帧计数、同脸重复比例、黑白彩色统计等交给 LLM，由 LLM 按 rubric 判 8 类客观项（台词/字幕/人声/同脸/黑白），不读取自动 `missing/status/critical/has_subtitle` 等 verdict；21 条共 42,691 tokens，产出 11 条 findings，找回 c6_v2（同脸+黑白）与 c9_v2（字幕+人声）；
- **不加载人工 findings**；VLM/LLM 语义 findings（9 条）+ 传感器 findings（11 条）合并为 20 条；
- **结果**：16 条校准 **16/16**；21 条结论 **21/21** 与混合基线一致（10/1/10）；问题级对比 16/20（80%），缺 c2_v2/c4_v1 台词 partial、c5_v2 质量、c6_v2 方言，多出 4 条待裁决；
- **修改建议**：`constraint_service suggest` 生成 12 条视频、41 条带时间戳建议（未人工评分）；
- **仍未解决**：21 条仍是设计内样本；VLM focus/策略仍是设计期人工配置；没有留出集、双人标注、重复稳定性；纯 VLM/LLM 无工具（B1）未跑；
- 详细记录：[docs/v4.1_整改与LLM_only实验.md](docs/v4.1_整改与LLM_only实验.md)。

关于“大模型只解析提示词，还是也参与打分/汇总/修改意见”的分析，见 [docs/LLM参与边界分析.md](docs/LLM参与边界分析.md)：

- **LLM 负责**：提示词 → 约束模型；约束级语义取证（负向画面/特效/方言/说话人）；基于违规清单写修改意见；
- **确定性代码负责**：最终汇总 `B × 合规系数` 与 critical 门控；
- **不建议**：把各维度分数丢给 LLM 让它自由汇总总分——分数已丢证据，且会破坏 critical 一票否决与 16/16 校准。

---

## 7. 已知局限

1. **说话人身份未验证**：能核对“这句台词是否在该镜头出现、内容对不对”，但无法判断是角色说的还是旁白/别人配的；需要声纹分离。
2. **同主体重复（宠物/物体）**：两只黑猫、两个马夫、额外人物等已由 VLM 约束级判定覆盖；但依赖参考图/提示词约束与重点配置，不是通用物体跟踪。
3. **负向画面、必需特效、场景参考**已可由 VLM 约束级判定覆盖（c4/c6 等）；**方言/口音仍依赖人耳或语音方言模型**，**主观质量**（如 c5_v2 结尾处理）仍建议人工抽检。
4. **T/S/I/A 不是完整 VBench 六维**：本次 VBench 在 21 条上单维超时，只完成 subject/imaging；画质分代表性有限。
5. **字幕 OCR 对场景文字仍有误报**：阈值收紧到 3 帧后好转，但招牌、字幕贴纸仍可能误判。
6. **完整剧集未验证**：21 条都是 5–15 秒单条片段，不是多集多镜头成片；自动拆分分镜、跨镜头角色一致性都还没有数据。
7. **无提示词视频**：v4 的合规系数依赖提示词；没有提示词时只能出质量参考分，不能验收。
8. **VLM 语义判定仍有限**：本轮覆盖 c2/c3/c4/c6/c8 的高风险约束 + 全部念稿检测；`must/action`、`must/camera` 等未系统覆盖；VLM 存在波动（关键 critical 建议多次投票）；方言/主观质量仍需人工或专门模型。
9. **LLM-only 仍不是盲测**：21 条是设计内样本；VLM 的 focus/策略（c3 红帽、c4 参考图/烟雾、c6 撞车）仍是设计期人工配置；没有留出集、双人标注、重复稳定性；B1 纯 VLM/LLM 无工具尚未运行。
10. **问题级仍有缺口**：LLM-only 相对原基线缺 c2_v2/c4_v1 台词 partial、c5_v2 质量、c6_v2 方言；多出 4 条待人工裁决；人工清单本身不完整。
11. **画质保护线未标定**：0.55/0.65 是业务初始值，当前 21 条没有 B<0.55 样本；c5_v2 处于“偏低→建议修改”。需要更多低分样本标定；可用 `V4_QUALITY_FLOOR` / `V4_QUALITY_LOW` 调整。
12. **修改建议未人工评估**：41 条建议只做了生成与抽看；时间码部分只能写“需人工定位”；没有“修改后复检”闭环。

这些也是我们希望继续讨论/改进的方向。

---

## 8. 相关链接

- [MicroDramaEval issue #6：评测方法探讨](https://github.com/ThinkFlowLab/MicroDramaEval/issues/6)
- 讨论稿全文：[docs/microdrama-eval-issue.md](docs/microdrama-eval-issue.md)
- 技术报告（含 v3→v4 动机、完整方法、校准与边界）：[docs/技术报告.md](docs/技术报告.md)
- 新手讲解（全部指标含义、方法、评分与 LLM 使用）：[docs/指标与LLM讲解_小白版.md](docs/指标与LLM讲解_小白版.md)
- 方法评审（当前 benchmark 与原始 LLM-only 设计的偏差与整改建议）：[docs/方法评审_当前benchmark与原始设计.md](docs/方法评审_当前benchmark与原始设计.md)
- v4.1 整改记录（合规/质量分离、LLM-only 轨道、传感器裁决、修改建议、限制）：[docs/v4.1_整改与LLM_only实验.md](docs/v4.1_整改与LLM_only实验.md)
- LLM-only 报告：[results/llm/v5_llm_only/汇总_v4.md](results/llm/v5_llm_only/汇总_v4.md)；问题级对比：[results/llm/llm_only_issue_eval.md](results/llm/llm_only_issue_eval.md)
- SOP：[docs/评分SOP.md](docs/评分SOP.md)
- 总体设计：[docs/AI视频评分系统设计方案_v2.md](docs/AI视频评分系统设计方案_v2.md)
- 约束模型服务：[constraint_service/README.md](constraint_service/README.md)
- LLM 参与边界分析：[docs/LLM参与边界分析.md](docs/LLM参与边界分析.md)
- LLM 接入复跑记录（DeepSeek / 21 条 / 三组对照）：[docs/LLM接入复跑记录.md](docs/LLM接入复跑记录.md)
- VLM/LLM 约束级判定记录（混合轨道：人工复核 10→2，0 人工仍 16/16）：[docs/VLM约束级判定记录.md](docs/VLM约束级判定记录.md)

---

## 9. 数据与许可说明

- 原始短剧视频为私有批次，**未随仓库上传**；10 条提示词已放入 `data/prompts/` 供约束服务使用；仓库中的报告与 `scores_*.json` 包含提示词解析结果、台词文本与判定证据；
- 代码供评测方法研究与复现使用；引用/转载报告内容请注明来源；
- 模型来自 [OpenCV Zoo](https://github.com/opencv/opencv_zoo)（YuNet / SFace），请遵循其原始许可。
