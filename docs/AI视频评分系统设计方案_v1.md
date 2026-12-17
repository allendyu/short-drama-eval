# AI 视频评分系统（VQ-Score）设计方案

> 版本：v0.1（方案稿） · 日期：2026-12-02
> 目标：对**单条** AI 生成视频给出可解释、可校准、可分类型的质量分数，而不是做模型横评。

---

## 1. 目标与非目标

### 目标
1. 输入一条视频（+ 可选参考素材/剧本），输出 **0–100 总分 + 等级 + 8 维雷达 + 带时间码的问题清单**。
2. 支持多类型：短剧、人物换脸、产品广告、数字人口播、舞蹈/MV、空镜、动画、VFX。
3. 新增类型**只加配置，不改代码**。
4. 分数可校准：与人工评分 Spearman ≥ 0.7。
5. 单机可跑、可批量、可 API 化。

### 非目标
- 不做模型排行榜/横评（Elo 那套不适用）。
- 不做视频生成。
- 不评价"艺术创作水平"，只做可判定的质量代理。
- 不替代终审人，只做初筛 + 定位问题。

---

## 2. 总体架构

```
                    ┌──────────────────────────────────────────┐
                    │              接入层                       │
                    │  CLI  ·  REST API  ·  Gradio UI  ·  批量   │
                    └──────────────────┬───────────────────────┘
                                       ▼
                    ┌──────────────────────────────────────────┐
                    │           调度层 Job Orchestrator         │
                    │  队列 · GPU 锁 · 重试 · 优先级 · 缓存      │
                    └──────────────────┬───────────────────────┘
                                       ▼
   ┌───────────────────────────────────────────────────────────────────┐
   │                        测量层 Measurement（贵、可缓存）             │
   │  归一化 → 类型路由 → 切镜 → 逐镜指标 → 跨镜指标 → 音频/OCR → Judge  │
   │  产出：measurements.json（原始测量值，与权重无关，按内容哈希缓存）    │
   └───────────────────────────────┬───────────────────────────────────┘
                                   ▼
   ┌───────────────────────────────────────────────────────────────────┐
   │                        打分层 Scoring（便宜、可重跑）               │
   │  类型包：权重 · 阈值 · 归一化曲线 · rubric · veto · 锚点            │
   │  产出：scorecard.json（总分/等级/维度/问题/置信度）                 │
   └───────────────────────────────┬───────────────────────────────────┘
                                   ▼
                    ┌──────────────────────────────┐
                    │   报告层 Report               │
                    │  HTML · JSON · CSV · 截图     │
                    └──────────────────────────────┘
```

### 两个关键设计

**① 测量与打分分离**
- 测量层跑 GPU 模型，输出**原始数值**（相似度、IoU、置信度……），与权重无关。
- 打分层只做加权/阈值/映射，纯 CPU，毫秒级。
- 好处：改权重、改阈值、加新类型包**不用重跑 GPU**；同一视频可被多个类型包复用。
- 缓存键 = `sha256(视频) + 测量配置版本`；命中直接读 `measurements.json`。

**② 内核 + 类型包**
- 内核：8 个原子指标，所有类型都跑。
- 类型包：权重、指标启用清单、归一化阈值、VLM checklist、锚点、veto 规则。
- 类型包是数据（YAML），不是代码。

---

## 3. Pipeline（11 步）

以一条 60 秒、1080p、8 个镜头的短剧为例，单卡 24GB 实测预估：

| # | 阶段 | 做什么 | 耗时 | 产出 |
|---|---|---|---|---|
| 1 | Probe | ffprobe 读时长/分辨率/fps/音轨；统一转 24fps、H.264、16:9 工作副本 | 5s | `meta.json` |
| 2 | Hash | 内容哈希，查缓存 | <1s | `cache_key` |
| 3 | Route | VLM 看 3 帧 + 音频，输出 top-2 类型 + 置信度 | 10s | `type.json` |
| 4 | Reference Check | 检查参考素材（源人脸/产品图/剧本）是否齐全、质量是否达标 | 1s | `refs.json` |
| 5 | Shot Detect | PySceneDetect 切镜，合并 <0.5s 碎镜 | 5s | `shots.json` |
| 6 | Per-Shot | 每镜跑 T/S/P + pyiqa + 抽帧 | 2–3 min | 逐镜指标 |
| 7 | Cross-Shot | ArcFace / DINOv2 / 场景 CLIP 跨镜相似矩阵 | 30s | 一致性矩阵 |
| 8 | Audio | faster-whisper 转录 + 时间戳；SyncNet；DNSMOS；LUFS | 30s | `audio.json` |
| 9 | Text | PaddleOCR 抽字幕/画面文字，与剧本精确比对 | 20s | `text.json` |
| 10 | Judge | Qwen3-VL-8B 按类型 rubric 逐镜检查，3 次采样取多数 | 60–90s | `judge.json` |
| 11 | Score & Report | 施加类型包 → 总分/等级/问题清单/HTML | 2s | `scorecard.json` + `report.html` |

**总计约 4–6 分钟/条**（1 分钟视频）。瓶颈是第 6 步和第 10 步。

### 快速模式（批量初筛）
跳过 VBench-2.0、跨镜矩阵、Judge 三采样，只跑 T/S/C + 单次 Judge：**约 60–90 秒/条**，用于每天几百条的粗筛；高分/低分/低置信度再进全量模式。

---

## 4. 评分模型

### 4.1 八个原子维度

| 代号 | 维度 | 主要指标 | 说明 |
|---|---|---|---|
| T | 画质 | pyiqa MUSIQ / CLIP-IQA / TOPIQ | 取均值 + p10（抓最差帧） |
| S | 时序稳定 | VBench flickering / motion smoothness / 光流抖动 | 逐镜 |
| I | 主体保真 | ArcFace（人）/ DINOv2（物）/ CLIP 风格（动画） | 有参考时才算 |
| P | 物理与结构 | VBench-2.0 Human Anatomy / Physics、手部关键点 | 逐镜 |
| C | 内容遵循 | VLM judge 对照剧本/prompt；ViCLIP 对齐 | 逐镜 + 整条 |
| A | 音频口型 | Whisper、SyncNet、DNSMOS、LUFS | 有音轨时才算 |
| X | 文字品牌 | PaddleOCR 精确匹配、品牌色 ΔE | 有文字时才算 |
| E | 美学节奏 | 美学预测器、镜头时长分布、前 3 秒信息密度 | 整条 |

### 4.2 聚合公式

```
维度分 D_d   = Σ(metric_score_i × w_i)            # 维度内加权，0–100
总分 Total   = Σ(D_d × W_d) / Σ W_d               # 类型包权重，0–100
等级 Grade   = S(≥90) / A(80–89) / B(70–79) / C(60–69) / D(<60)
置信度 Conf  = f(指标覆盖率, judge 一致性, 参考素材质量, 镜头数)
```

- **缺失维度的处理**：该维度不参与加权，分母同步缩减，同时扣减置信度（不补 0 分）。
- **置信度 <0.6** 的分数标"低置信，建议人工复核"。

### 4.3 一票否决（Veto）

先跑 veto 再算分，命中直接 `decision = reject`：

| 代码 | 含义 | 适用类型 |
|---|---|---|
| `NSFW` | 色情/暴力内容 | 全部 |
| `NO_PORTRAIT_AUTH` | 换脸缺少肖像授权 | 换脸 |
| `FALSE_CLAIM` | 广告绝对化用语/虚假宣称 | 产品 |
| `COPYRIGHT_AUDIO` | 未授权音乐 | 全部 |
| `LOGO_TAMPER` | 竞品/品牌 logo 被篡改 | 产品 |

### 4.4 输出示例（scorecard.json）

```json
{
  "schema_version": "1.0",
  "scoring_version": "core-0.3.1+drama-2026.11+judge-qwen3vl-8b@rev2",
  "video": {"id": "ep01", "duration": 62.4, "fps": 24, "resolution": [1080, 1920], "hash": "sha256:..."},
  "type": {"id": "drama", "confidence": 0.93, "confirmed": true},
  "total": 78.4,
  "grade": "B",
  "decision": "minor_fix",
  "confidence": 0.81,
  "dimensions": {
    "T": {"score": 84.2, "weight": 10, "metrics": {"musiq": 71.3, "clipiqa": 0.68}},
    "I": {"score": 66.0, "weight": 20, "metrics": {"face_cos_p20": 0.52, "wardrobe_deltaE": 9.1}},
    "C": {"score": 81.5, "weight": 20, "metrics": {"shot_adherence": 0.86}},
    "A": {"score": 73.1, "weight": 15, "metrics": {"dnsmos": 3.2, "sync_conf": 0.71}}
  },
  "shots": [
    {"index": 3, "start": 23.1, "end": 27.0, "scores": {"T": 80, "I": 48, "P": 61},
     "issues": ["FACE_ID_DRIFT", "HAND_ARTIFACT"]}
  ],
  "issues": [
    {"severity": "high", "dimension": "I", "start": 23.1, "end": 27.0,
     "code": "FACE_ID_DRIFT", "message": "女主第 4 镜与第 1 镜脸型差异大（cos=0.48）",
     "evidence": "thumbs/shot3_00.jpg"}
  ],
  "veto": [],
  "measurements_ref": "sha256:...",
  "timings": {"per_shot": 142.0, "judge": 78.0, "total": 271.0}
}
```

---

## 5. 类型包规范

### 5.1 YAML 结构

```yaml
id: product
name: 产品广告
version: 2026.11
requires:
  image_reference: true        # 产品图
  text_reference: true         # 卖点/字幕脚本
  audio: false
weights: {T: 10, S: 5, I: 30, P: 10, C: 15, A: 5, X: 20, E: 5}
enabled_metrics: [quality, temporal, identity_dino, physics, adherence, ocr, brand_color, aesthetic]
normalize:                     # 原始值 → 0–100 的分段线性映射
  face_cos:      [[0.25, 0], [0.60, 100]]
  dino_cos:      [[0.40, 0], [0.85, 100]]
  ocr_exact:     [[0.90, 0], [1.00, 100]]
rubric:
  - id: P01
    q: "产品外形与参考图是否一致，有无变形/融化？"
    labels: [是, 否, 无法判断]
  - id: X01
    q: "画面中 logo 与文案是否与参考完全一致（逐字）？"
    labels: [完全一致, 有错字, 缺失, 无法判断]
anchors: [anchor_pd_90.mp4, anchor_pd_75.mp4, anchor_pd_60.mp4]
veto: [NSFW, FALSE_CLAIM, LOGO_TAMPER]
```

### 5.2 首批三个包

| 包 | 关键要求 | 与其它包的核心差异 |
|---|---|---|
| `drama` | 剧本 + 分镜表 | 多镜头叙事、跨镜角色一致、口型 |
| `face_swap` | 源人脸正脸图 | I 权重 40，边界/光影/时序抖动 |
| `product` | 产品图 + 卖点文案 | X 权重 20，OCR 精确匹配、DINO 商品保真 |

### 5.3 权重矩阵（起始值，需校准）

| 类型 | T | S | I | P | C | A | X | E |
|---|---|---|---|---|---|---|---|---|
| 短剧 | 10 | 10 | 20 | 10 | 20 | 15 | 5 | 10 |
| 换脸 | 10 | 15 | 40 | 10 | 5 | 5 | 0 | 15 |
| 产品 | 10 | 5 | 30 | 10 | 15 | 5 | 20 | 5 |
| 口播 | 5 | 5 | 15 | 5 | 10 | 45 | 5 | 10 |
| 舞蹈 | 10 | 15 | 10 | 20 | 5 | 20 | 0 | 20 |
| 空镜 | 20 | 20 | 0 | 10 | 5 | 0 | 0 | 45 |
| 动画 | 10 | 15 | 25 | 5 | 10 | 5 | 5 | 25 |
| VFX | 10 | 10 | 15 | 40 | 5 | 0 | 0 | 20 |

---

## 6. 校准与质量保证

### 6.1 三层校准

1. **锚点（Anchor）**：每个类型 5 条人工定标视频（90/80/70/60/50），打分时作为参考一并给 judge。
2. **人工标注**：每类型 30 条 × 2 人盲评，算 ICC（标注者一致性）与 Spearman（对自动分）。
3. **权重拟合**：用人工总分做**非负、和为 1 的约束最小二乘**，反解维度权重，替换手填值。

### 6.2 验收标准

| 指标 | 目标 |
|---|---|
| Spearman（自动 vs 人工） | ≥ 0.70 |
| 标注者 ICC | ≥ 0.75 |
| 等级一致率（±1 档） | ≥ 80% |
| 问题定位命中率（时间码 ±2s） | ≥ 70% |

### 6.3 漂移控制
- judge 模型锁版本，升级必须用 10 条固定片复标，偏移 >3 分则重新拟合。
- 每季度用 anchor 复跑，出漂移报告。

---

## 7. 系统实现

### 7.1 技术栈

| 层 | 选型 |
|---|---|
| 服务 | Python 3.11 + FastAPI + Pydantic |
| 任务 | 单机 `multiprocessing` + GPU 文件锁（v1）；Redis + RQ（v2） |
| 存储 | SQLite（v1）/ PostgreSQL（v2）+ 本地文件系统 / MinIO |
| GPU | PyTorch 2.x + CUDA 12.x |
| 视频 | ffmpeg、PySceneDetect、OpenCV |
| 模型 | pyiqa、insightface、DINOv2、PaddleOCR、faster-whisper、SyncNet、Qwen3-VL-8B |
| 前端 | Gradio（人评/单条试用）+ Jinja2 HTML 报告 |
| 部署 | Docker Compose |

### 7.2 目录结构

```
vqscore/
├── core/
│   ├── ingest.py           # probe / 归一化 / 哈希
│   ├── shots.py            # 切镜
│   ├── measure.py          # 测量编排（产出 measurements.json）
│   ├── metrics/
│   │   ├── quality.py      # T
│   │   ├── temporal.py     # S
│   │   ├── identity.py     # I（ArcFace / DINOv2 / CLIP）
│   │   ├── physics.py      # P
│   │   ├── adherence.py    # C
│   │   ├── audio.py        # A
│   │   ├── text.py         # X
│   │   └── aesthetic.py    # E
│   ├── judge.py            # VLM rubric 判分
│   ├── score.py            # 施加类型包 → scorecard
│   └── report.py           # HTML / CSV
├── types/
│   ├── _schema.py          # YAML 校验
│   ├── drama.yaml
│   ├── face_swap.yaml
│   └── product.yaml
├── router.py               # 类型分类
├── calibrate/
│   ├── labels.csv
│   └── fit_weights.py
├── anchors/
├── api/                    # FastAPI
├── ui/                     # Gradio
├── cli.py
├── tests/
└── docker-compose.yml
```

### 7.3 关键接口

```
POST /v1/jobs          {video, type|auto, refs, script}  → {job_id}
GET  /v1/jobs/{id}                                       → {status, scorecard}
POST /v1/score/sync    （≤60s 视频同步返回）
GET  /v1/types                                           → 类型包清单
POST /v1/calibrate     {type, labels}                    → {weights, spearman}
GET  /v1/videos/{id}/report                              → HTML
```

### 7.4 缓存与幂等

- `measurements` 按 `sha256(视频)+measure_version` 缓存，重复提交零成本。
- `scorecard` 按 `measurements_ref + pack_version` 缓存，改权重秒出结果。
- 任务幂等：同一 `job_key` 重复提交返回同一结果。

### 7.5 版本与可复现

`scoring_version = core@{ver} + {pack}@{ver} + {judge_model}@{rev}`，写入 scorecard；任何时候可用旧版本重算。

---

## 8. 怎么使用

### 8.1 单条终审

```bash
vqscore score ./ep01.mp4 \
  --type auto \
  --refs ./refs/ep01/ \
  --script ./script/ep01.txt \
  --out ./out/ep01/
```

输出：`./out/ep01/scorecard.json`、`report.html`、`thumbs/`。

### 8.2 批量初筛

```bash
vqscore batch ./daily/ \
  --type product \
  --mode fast \
  --workers 1 \
  --csv ./out/summary.csv
```

`summary.csv` 每行：文件名、类型、总分、等级、置信度、Top3 问题、建议。

### 8.3 只改权重，不重跑

```bash
vqscore rescore ./out/ep01/measurements.json --pack drama@2026.12
```

### 8.4 校准

```bash
vqscore calibrate --type face_swap --labels ./calibrate/fs_labels.csv
# 输出拟合权重、Spearman、混淆矩阵
```

### 8.5 服务化

```bash
docker compose up -d        # api + worker + ui
# 打开 http://localhost:8080
```

### 8.6 报告长什么样

```
┌──────────────────────────────────────────────┐
│ ep01.mp4  短剧  总分 78.4  B  建议：小修       │
│ 置信度 0.81                                   │
├──────────────────────────────────────────────┤
│ 雷达图：T84 S77 I66 P72 C82 A73 X90 E70       │
│ 时间轴热力图：00:23–00:27 红色（角色崩）       │
│ 问题清单：                                    │
│  [高] 00:23–00:27 女主换脸 cos=0.48  → 截图   │
│  [中] 00:41 字幕"的/得"错误           → 截图   │
│  [低] 00:55 镜头轻微抖动                      │
└──────────────────────────────────────────────┘
```

---

## 9. 资源需求

### 9.1 硬件

| 档位 | GPU | CPU | 内存 | 存储 | 适用 | 参考预算 |
|---|---|---|---|---|---|---|
| 开发/试用 | 24GB（4090/5090） | 8–12 核 | 32GB | 1TB NVMe | 单条调试、跑通 | ¥2.5–3.5 万 |
| 小团队生产 | 24–32GB（5090 32GB / L4） | 16 核 | 64GB | 4TB NVMe | 200 条/天 | ¥3.5–5 万 |
| 高吞吐 | 2×24GB 或 1×48GB | 32 核 | 128GB | 8TB NVMe | 500–1000 条/天 | ¥8–12 万 |
| 生成+评分一体 | 48GB+（RTX 6000 Ada / H100） | 32 核 | 128GB | 8TB+ | 本地出片再评分 | ¥10 万+ / 租用 |

**显存账**（顺序加载，峰值约 20GB）：

| 模型 | 显存 |
|---|---|
| pyiqa（MUSIQ/CLIP-IQA/TOPIQ） | 1–2GB |
| 光流/时序（RAFT 或 Farneback） | 4–6GB |
| ArcFace + DINOv2 ViT-L | 3GB |
| PaddleOCR | 1GB（可 CPU） |
| faster-whisper large-v3（int8） | ~3GB |
| SyncNet | 1GB |
| **Qwen3-VL-8B（bf16）** | **16–18GB** |

> 结论：**24GB 是打分的门槛，32GB 更从容**；只有"本地生成"才需要 48GB+。

### 9.2 吞吐与存储

- 全量模式：约 5 分钟/条 → 单卡 **10–12 条/小时**，一天可跑 200+。
- 快速模式：约 1.5 分钟/条 → 单卡 **35–40 条/小时**。
- 存储：1 分钟 1080p ≈ 80–150MB；200 条/天 ≈ 20–30GB/天。
  → 策略：**视频 30 天后归档/删除，只留 scorecard + 缩略图**（每条 <2MB）。

### 9.3 云成本参考

| 用途 | 机型 | 单价 | 200 条/天成本 |
|---|---|---|---|
| 评分 | L4 / A10G 24GB | $0.5–1.3/h | $8–14/天 |
| 评分（高吞吐） | A100 40GB | $2–3/h | $25–35/天 |
| 生成+评分 | H100 80GB | $2–3/h | 按出片量计 |

### 9.4 人力

| 角色 | 投入 | 职责 |
|---|---|---|
| 后端/ML 工程师 | 1 人 × 4 周 | 内核、pipeline、API |
| 标注/质检 | 2 人 × 每周 2 天 | 校准集标注、锚点挑选 |
| 设计/前端 | 0.2 人 × 1 周 | 报告模板 |

---

## 10. 里程碑（4 周 MVP）

| 周 | 交付 | 验收 |
|---|---|---|
| W1 | 内核 + `drama` 包 + CLI + JSON 输出 | 3 条短剧出分，时间码可定位 |
| W2 | `face_swap` + `product` 包 + HTML 报告 + 批量 | 每类 5 条跑通，报告可读 |
| W3 | 校准工具 + 人评 UI + REST API + Docker | 30 条标注，Spearman ≥0.6 |
| W4 | 压测、缓存、监控、文档；试运行 | 200 条/天稳定，Spearman ≥0.7 |

**W2 结束即可内部试用，W4 可对外提供服务。**

---

## 11. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 类型误判 | 全链路错 | top-2 + 置信度阈值 + 批量前人工确认一次 |
| Judge 漂移 | 分数不可比 | 锁版本 + 锚点 + 季度复标 |
| 参考素材缺失/低质 | 保真维度失真 | 降级为无参考模式 + 置信度惩罚 + 提示补素材 |
| OCR 误判 | 品牌事故 | 精确匹配 + 人工复核高分区 |
| 身份指标被"贴图"骗过 | 换脸场景失效 | 加运动/活体检测，ID 相似度与运动幅度联合判定 |
| 存储爆炸 | 成本失控 | 视频 30 天归档，只留分数与缩略图 |
| GPU 争用 | 延迟 | 队列 + 单卡串行 + 优先级 |
| **许可证** | 商用风险 | InsightFace 模型、CoTracker、部分 VLM 权重为**非商用/研究许可**，上线前逐一审计；必要时换开放许可模型或采购授权 |
| 肖像/隐私 | 合规风险 | 参考图加密存储、不用于训练、支持删除 |

---

## 12. 附录

### A. 指标 → 维度映射

| 维度 | 指标 | 依赖 | 逐镜/整条 |
|---|---|---|---|
| T | MUSIQ、CLIP-IQA、TOPIQ | pyiqa | 逐帧→逐镜 |
| S | temporal flickering、motion smoothness、flow jitter | VBench/RAFT | 逐镜 |
| I | ArcFace cos、DINOv2 cos、CLIP style var | insightface/DINOv2 | 跨镜 |
| P | Human Anatomy、Physics、hand keypoints | VBench-2.0/MediaPipe | 逐镜 |
| C | rubric judge、ViCLIP 对齐 | Qwen3-VL/ViCLIP | 逐镜+整条 |
| A | SyncNet、DNSMOS、LUFS、CER | whisper/syncnet | 整条 |
| X | OCR 精确匹配、品牌色 ΔE | PaddleOCR | 逐帧 |
| E | 美学分、镜头时长分布、hook 规则 | pyiqa/统计 | 整条 |

### B. 与公开 benchmark 的关系

- 复用其**指标实现**（VBench、VBench-2.0、VideoPhy 的 VideoCon-Physics、T2V-CompBench 判分逻辑）。
- 不复用其**榜单协议**（对比排序、固定题库、Elo）。
- 本系统是"绝对评分 + 类型化"，与公开榜互补：公开榜选模型，本系统验成片。

### C. 术语

- **类型包（Type Pack）**：某类视频的权重、阈值、rubric、锚点集合。
- **测量（Measurement）**：与权重无关的原始数值。
- **打分（Scoring）**：把测量值按类型包映射为分数。
- **Veto**：不参与加权的一票否决项。
- **Anchor**：人工定标、用于稳定 judge 绝对分的参考视频。
