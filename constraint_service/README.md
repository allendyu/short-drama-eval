# 约束模型服务（OpenAI 协议 / API Key）

把**每一条短剧提示词**编译成独立、可校验的**约束模型**：每条提示词得到自己的 `must / forbid / style / dialogue` 约束集合、镜头划分、证据原文与判定建议。

- 连接方式：OpenAI 协议的 `/chat/completions`，通过环境变量配置 `OPENAI_BASE_URL`、`OPENAI_API_KEY`、`OPENAI_MODEL`；
- 兼容 OpenAI / DeepSeek / OpenRouter / vLLM 等兼容服务（默认带 `response_format={"type":"json_object"}`，服务不支持时自动降级）；
- 输出经过 **Pydantic 结构校验 + 证据必须逐字来自提示词 + 语义一致性检查**，失败自动让模型修复（默认 2 次）；
- 确定性代码派生 `derived.v4_spec`，可后续接现有 v4 评分器；
- **VLM/LLM 约束级判定**（`judge` 子命令）：把负向画面、额外角色、特效、场景参考等高风险约束交给 `deepseek-flash`（image+text）取证，输出结构化 findings 供 v4 评分；
- **传感器裁决**（`audit` 子命令）：自动检测器只提供 ASR/OCR/人脸/饱和度等证据，由 LLM 按 rubric 判台词/字幕/人声/同脸/黑白，不读取自动 verdict；
- **带时间戳修改建议**（`suggest` 子命令）：findings + 画质参考 → 可执行的修改动作；
- 附本地 mock OpenAI 服务与 31 个自动化测试，**无需真实 API Key 即可跑通全链路**。

> 关于“LLM 只解析，还是也参与打分/汇总/修改意见”的取舍，见 [docs/LLM参与边界分析.md](../docs/LLM参与边界分析.md)。

---

## 1. 快速开始

```powershell
# 1) 安装服务依赖
pip install -r constraint_service/requirements.txt

# 2) 配置 API Key（二选一：仓库根目录 .env 或 constraint_service/.env）
Copy-Item constraint_service/.env.example .env
# 编辑 .env：OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL

# 3) 命令行跑一条提示词（或 --data-root data/prompts 批量）
python -m constraint_service build --prompt-file data/prompts/c5/prompt.txt
python -m constraint_service build-all --data-root data/prompts

# 4) 或启动 HTTP 服务
python -m uvicorn constraint_service.api:app --host 127.0.0.1 --port 8000
# 打开 http://127.0.0.1:8000/docs 查看 Swagger
```

**不要提交真实 API Key**：`.gitignore` 已忽略 `.env`、`.env.*`（保留 `.env.example`）。服务本身不做鉴权，默认只监听 `127.0.0.1`；如需对外，请放在网关/内网后。

---

## 2. API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 服务状态与 LLM 配置（不返回 API Key） |
| GET | `/v1/schema` | 返回约束模型的 JSON Schema |
| POST | `/v1/constraints/build` | 传 `prompt`，返回/保存约束模型 |
| POST | `/v1/constraints/build-case` | 传 `case_id`，读取 `data/prompts/<case>/prompt.txt`（或直接传 `prompt`） |
| POST | `/v1/constraints/validate` | 校验一个已有的约束模型与提示词是否一致，并派生 v4 spec |

### 2.1 构建：`POST /v1/constraints/build`

请求：

```json
{
  "prompt": "提示词原文……",
  "case_id": "c5",
  "model": null,
  "save": true,
  "repair_attempts": 2
}
```

- `case_id` 可省略（用 prompt 哈希命名；输出文件 `constraints/prompt_<hash>.json`）；
- `save=false` 不落盘；默认保存到 `CONSTRAINT_OUT_DIR`（默认 `<repo>/constraints`）；
- `repair_attempts` 省略时用 `CONSTRAINT_REPAIR_ATTEMPTS`（默认 2）。

响应（成功 200）是一个**约束模型产物 JSON**（见第 4 节），关键字段：

```json
{
  "schema_version": "1.0",
  "case_id": "c5",
  "prompt_sha256": "…",
  "prompt": "…",
  "constraint_model": { "schema_version": "1.0", "summary": "…", "shots": [], "constraints": [], "crowd_allowed": false, "ambiguities": [], "confidence": 0.9 },
  "derived": { "characters": [], "dialogue": [], "style": {}, "forbid": {}, "shots": [], "negatives": [], "v4_spec": {} },
  "validation": { "valid": true, "errors": [], "warnings": [] },
  "meta": { "model": "…", "usage": {}, "attempts": 1, "repair_attempts": 2, "created_at": "…", "saved_path": "…" }
}
```

curl：

```bash
curl -s http://127.0.0.1:8000/v1/constraints/build \
  -H "Content-Type: application/json" \
  -d '{"prompt":"镜头1（0-4秒）：女主站在门口说：“我回来了。” 要求无字幕，黑白风格。","case_id":"demo","save":false}'
```

### 2.2 按案例构建：`POST /v1/constraints/build-case`

```json
{ "case_id": "c5", "prompt": null, "save": true }
```

- `prompt` 为空时读取 `CONSTRAINT_PROMPT_ROOT/<case_id>/prompt.txt`；
- 仓库已附带 `data/prompts/c0..c9/prompt.txt`，可直接调用。

### 2.3 校验：`POST /v1/constraints/validate`

```json
{ "prompt": "提示词原文……", "constraint_model": { "schema_version": "1.0", "...": "..." } }
```

返回 `{ "valid": bool, "errors": [], "warnings": [], "derived": {...} }`（校验不通过时 HTTP 仍为 200，`valid=false`）。

### 2.4 错误码

| 状态 | 含义 |
|---|---|
| 422 `constraint_validation_failed` | 结构/证据校验失败，自动修复后仍不通过；`errors` 列出具体原因 |
| 502 `llm_http_error` / `llm_error` | 上游 LLM 返回错误、网络失败、输出截断、JSON 无法解析等 |
| 503 `llm_not_configured` | 缺少 `OPENAI_API_KEY` / `OPENAI_MODEL` / `OPENAI_BASE_URL` |
| 404 | `build-case` 找不到 `prompt.txt` |

示例（422）：

```json
{
  "ok": false,
  "error": "constraint_validation_failed",
  "detail": "约束模型校验失败（已尝试 3 次）",
  "errors": ["C02 的 evidence 未在提示词原文中找到：'不存在的句子'"],
  "attempts": 3,
  "usage": { "total_tokens": 4500 }
}
```

---

## 3. 命令行

```bash
# 单条：直接从文件读，case_id 默认取父目录名
python -m constraint_service build --prompt-file data/prompts/c5/prompt.txt --out constraints

# 单条：直接给文本
python -m constraint_service build --prompt "镜头1：..." --case-id demo

# 批量：遍历 <data-root>/c*/prompt.txt
python -m constraint_service build-all --data-root data/prompts --out constraints
python -m constraint_service build-all --data-root data/prompts --cases c5,c6

# 只打印完整 JSON（不保存）
python -m constraint_service build --prompt-file data/prompts/c5/prompt.txt --no-save --json

# 导出 JSON Schema
python -m constraint_service schema --out constraint_service/schema/constraint_model.schema.json
```

环境变量（`.env`）优先级高于默认值，命令参数可覆盖 `model`、`repair_attempts`、`out`、`data_root`：

| 变量 | 默认 | 说明 |
|---|---|---|
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI 协议地址；写到 `/v1` 或服务商 API 根路径 |
| `OPENAI_API_KEY` | 空 | API Key；只在服务端使用，不进日志/响应 |
| `OPENAI_MODEL` | 空 | 模型名，如 `gpt-4o-mini` / `deepseek-chat` / 本地模型名 |
| `OPENAI_TIMEOUT` | `120` | 单次 HTTP 超时（秒） |
| `OPENAI_MAX_RETRIES` | `2` | 429/5xx/网络错误重试次数 |
| `OPENAI_TEMPERATURE` | `0.1` | 解析约束建议低温；可设 `none` 省略 |
| `OPENAI_MAX_TOKENS` | `8192` | 输出上限；复杂提示词可调大，过小可能截断 |
| `OPENAI_JSON_MODE` | `auto` | `auto`：带 `json_object`，不支持自动降级；`json_object` 强制；`none` 不带 |
| `CONSTRAINT_OUT_DIR` | `<repo>/constraints` | 输出目录 |
| `CONSTRAINT_PROMPT_ROOT` | `<repo>/data/prompts` | `build-all` / `build-case` 的提示词根目录 |
| `CONSTRAINT_REPAIR_ATTEMPTS` | `2` | 校验失败后的修复轮数（0 = 不修复） |

---

## 4. 约束模型 schema

顶层（`constraint_model`）：

```json
{
  "schema_version": "1.0",
  "summary": "一句话概括本条提示词",
  "content_type": "short_drama",
  "crowd_allowed": false,
  "shots": [
    { "index": 1, "time_range": "0-6s", "start": 0, "end": 6, "description": "画面内容", "evidence": "提示词原文片段" }
  ],
  "constraints": [
    {
      "id": "C01",
      "kind": "must",
      "type": "character",
      "statement": "画面中出现女主",
      "evidence": "女主站在门口",
      "severity": "major",
      "detector": "face",
      "auto_checkable": true,
      "params": { "name": "女主" },
      "verification_hint": "未出现则违规"
    }
  ],
  "ambiguities": [ { "question": "……", "assumption": "……", "evidence": "……" } ],
  "confidence": 0.9
}
```

### 4.1 四类约束与 type

| kind | type | params |
|---|---|---|
| `must` | `character` | `{name, count?, aliases?}` |
| `must` | `action` | `{subject?, description}` |
| `must` | `scene` / `camera` / `effect` / `audio` / `other` | `{description}` |
| `must` | `prop` | `{name}` |
| `must` | `duration` | `{seconds}` |
| `forbid` | `subtitle` / `narration` / `voice` / `bgm` | `{}` |
| `forbid` | `negative_scene` / `extra_character` / `text` / `effect` / `other` | `{description}` |
| `style` | `black_and_white` | `{value: true}` |
| `style` | `color` | `{}` |
| `style` | `dialect` | `{dialect}` |
| `style` | `visual_style` / `lighting` / `other` | `{description}` |
| `style` | `aspect_ratio` | `{value}` |
| `dialogue` | `line` | `{shot?, speaker?, text}` |
| `dialogue` | `other` | `{description}` |

- 每条约束**必须**有 `evidence`，且必须逐字出现在提示词原文中（允许换行/空白差异）；
- 一条约束只验收一件事；`statement` 写清“要求什么 / 怎样算违规”；
- `auto_checkable=true` 仅用于 `asr/ocr/face/style_bw/clip/rule/audio`；`vlm/manual` 应为 `false`；
- `crowd_allowed=true` 时不对人群/百姓/道士等群体写精确 `count` 或“多出角色”约束；
- `severity` 采用 v4 的 critical / major / minor 规则（详见系统提示 `prompts.py`）。

完整 JSON Schema：[constraint_service/schema/constraint_model.schema.json](schema/constraint_model.schema.json)（也可 `GET /v1/schema`）。

### 4.2 校验与自动修复

每次生成后依次检查：

1. **结构**：Pydantic 类型、必填项、`kind/type` 组合、参数约定、镜头引用、id 唯一；
2. **证据**：每个 shot / constraint / ambiguity 的 `evidence` 必须能逐字在 prompt 中定位（先精确匹配，失败时忽略空白再匹配）；
3. **语义**：人群词与 `crowd_allowed` 一致性、黑白/彩色是否冲突、说话人是否在角色列表、vlm/manual 的 `auto_checkable` 建议等（warning）。

若 errors 非空，把错误列表回传模型，让它重新输出完整 JSON（最多 `repair_attempts` 轮）；全部失败返回 422 和具体 errors。warnings 不阻断，随产物返回。

### 4.3 确定性派生

`derived` 由代码从 `constraint_model` 计算，不让模型自由发挥：

- `characters`：`must/character` 汇总；
- `dialogue`：`dialogue/line` 汇总（按约束顺序，带 `constraint_id` / `severity` / `evidence`）；
- `style`：黑白、方言、视觉风格、画幅；
- `forbid`：`subtitle/narration/voice/bgm` 布尔标记；`negatives` 为负向描述列表；
- `shots`：镜头与台词归属；
- `v4_spec`：与现有 [code/v4_score.py](../code/v4_score.py) 兼容的 `chars/crowd/bw/dialect/forbid/negatives/shots/dialogue/has_dialogue` 结构。

> 说明：`code/v4_score.py` 已支持 `V4_CONSTRAINTS_DIR` 读取 `derived.v4_spec`；LLM-only 轨道通过 `V4_COMPLIANCE_MODE=llm` 关闭自动规则 verdict，只消费 findings。

---

## 5. 示例（mock 输出，仅演示格式）

仓库自带 mock OpenAI 服务，不连真实模型即可看到完整产物。示例 prompt：

> 镜头1（0-4秒）：女主站在门口说：“我回来了。” 要求无字幕，黑白风格。

对应产物核心片段（`constraint_model`）：

```json
{
  "schema_version": "1.0",
  "summary": "女主在门口说出指定台词，无字幕，黑白画面。",
  "content_type": "short_drama",
  "crowd_allowed": false,
  "shots": [
    {"index": 1, "time_range": "0-4秒", "start": 0.0, "end": 4.0,
     "description": "女主站在门口", "evidence": "镜头1（0-4秒）：女主站在门口"}
  ],
  "constraints": [
    {"id": "C01", "kind": "must", "type": "character", "statement": "画面中出现女主",
     "evidence": "女主站在门口", "severity": "major", "detector": "face", "auto_checkable": true,
     "params": {"name": "女主"}, "verification_hint": "确认女主作为主要角色出现；未出现则违规。"},
    {"id": "C02", "kind": "dialogue", "type": "line", "statement": "女主说出“我回来了。”",
     "evidence": "女主站在门口说：“我回来了。”", "severity": "critical", "detector": "asr",
     "auto_checkable": true, "params": {"shot": 1, "speaker": "女主", "text": "我回来了。"},
     "verification_hint": "台词缺失、顺序错或被改成其他内容即违规。"},
    {"id": "C03", "kind": "forbid", "type": "subtitle", "statement": "画面不得出现字幕",
     "evidence": "要求无字幕", "severity": "critical", "detector": "ocr", "auto_checkable": true,
     "params": {}, "verification_hint": "底部出现可读字幕即违规。"},
    {"id": "C04", "kind": "style", "type": "black_and_white", "statement": "画面为黑白风格",
     "evidence": "黑白风格", "severity": "critical", "detector": "style_bw", "auto_checkable": true,
     "params": {"value": true}, "verification_hint": "人物或画面出现明显彩色即违规。"}
  ],
  "ambiguities": [],
  "confidence": 0.9
}
```

实际产物还包含 `prompt`、`derived`、`validation`、`meta`；`derived.v4_spec` 会得到 `chars=["女主"]`、`bw=true`、`forbid.subtitle=true`、`dialogue=[{text:"我回来了。",speaker:"女主",shot:1}]` 等。

---

## 6. 测试

```powershell
python -m unittest discover -s constraint_service/tests -p "test_*.py" -v
```

当前 **31 / 31 通过**，覆盖：

- schema / 派生 / 证据校验 / kind-type 校验 / 台词镜头引用；
- 正常构建与落盘、证据修复、非法 JSON 修复、非法 schema 修复、修复耗尽后报错、`response_format` 自动降级；
- FastAPI 的 health / build / build-case / validate / schema、缺 Key 503、校验失败 422、404。
- 传感器裁决：只传测量值不传自动 verdict、findings 类型/级别过滤；修改建议 payload 与异常输入。
- VLM/LLM 语义判定：严重级别策略、置信度阈值、verdict 归一化、缺失约束处理、类型映射。

mock OpenAI 服务也可单独启动：

```powershell
python constraint_service/tests/mock_openai_server.py --port 8765
# 另一个终端：设置 OPENAI_BASE_URL=http://127.0.0.1:8765/v1、OPENAI_API_KEY=test、OPENAI_MODEL=mock-ok
```

mock 场景（通过请求 `model` 切换）：`mock-ok`、`mock-repair`、`mock-invalid-json`、`mock-invalid-schema`、`mock-bad`、`mock-format-fallback`。

### 真实 API 复跑（2026-12-17）

已用 `deepseek-chat`（`https://api.deepseek.com`，OpenAI 协议；服务端实际返回 `deepseek-flash`）跑通 10 条提示词：

- 10/10 成功，schema + 证据逐字校验通过；合计 88,420 tokens；c6、c9 各触发 1 次自动修复；
- 产物在 [results/llm/constraints/](../results/llm/constraints/)；
- 接入评分后的结果与差异见 [docs/LLM接入复跑记录.md](../docs/LLM接入复跑记录.md)；
- 本轮根据真实输出做了两处提示词/校验收紧：背景同伴不再算 `crowd_allowed`（c6 修复）；单数主体补 `forbid/extra_character`（c2/c3/c4/c7/c8/c9 等生效）。

### 约束级判定（VLM/LLM，`judge` 子命令）

把“自动规则不好判、原先靠人工复核”的约束交给模型取证：

```powershell
python -m constraint_service judge `
  --data-root "C:\Users\Allen_work\duanju_v4_run\duanju" `
  --constraints constraints `
  --asr-dir "C:\Users\Allen_work\duanju_v4_run\wav" `
  --reference-dir "C:\Users\Allen_work\duanju_v4_run\refs" `
  --focus-file data\semantic_focus.json `
  --out results\llm\semantic_findings
```

- **VLM**：`deepseek-flash`（OpenAI 协议，支持 image 输入）；0.5s 抽帧 + 参考图；输出 `verdict / confidence / time_ranges / evidence`；
- **文本 LLM**：提示词 + 要求台词 + ASR 转写，判断是否把提示词/镜头/负面提示词当台词念出（`prompt_read`）；
- **核验策略**（由 `data/semantic_focus.json` 指定约束与策略）：
  - `reference_scene_opening`：参考图 vs 开头 0-2.5s，判断开头场景是否与参考一致；
  - `effect_end`：结尾 5s 判断“烟雾填满”等必需特效是否到位；
  - `extra_person_late`：结尾 2.5s 密集帧，区分“帽子放空椅”与“多出第二个人”；
  - `negative_event`：整段帧判断禁止画面（如车撞人）；
  - `generic`：逐条 VLM 判断额外角色/同主体重复；
- **严重级别策略**：`forbid/negative_scene`、`forbid/extra_character`、`must/effect` 违规 → critical；`must/scene` 按约束 severity；
- **置信度**：负向画面 ≥0.70、额外角色 ≥0.80、特效/场景 ≥0.85；低置信度不进入评分；
- **输出**：`<case>_<video>.json`（含原始 verdict/evidence/usage，可审计）+ `findings.json`；`code/v4_score.py` 用 `V4_FINDINGS_DIR` 加载；
- **`--all-risk`**：不按 focus、自动选全部 `negative_scene/extra_character/effect/scene` 约束；本轮主结果使用 focus（一次性全量判定噪声更大）；
- 实际结果：人工复核项 10→2（残留 c5_v2 主观质量、c6_v2 方言），16/16 校准在 **0 人工项** 下仍成立；完整记录见 [docs/VLM约束级判定记录.md](../docs/VLM约束级判定记录.md)。

### 传感器裁决（`audit` 子命令，LLM-only 轨道 B2）

自动检测器只负责测量，LLM 负责判定：

```powershell
python -m constraint_service audit `
  --scores results\llm\scores_v4_semantic.json `
  --data-root "C:\Users\Allen_work\duanju_v4_run\duanju" `
  --asr-dir "C:\Users\Allen_work\duanju_v4_run\wav" `
  --out results\llm\sensor_findings
```

- 传入 LLM 的只有传感器证据：ASR、台词最佳相似度、字幕命中帧数/采样帧数、同脸重复比例、主脸聚类/预期角色数、黑白彩色帧数/比例；
- **不传**自动 `missing / partial / status / critical / has_subtitle / extra` 等 verdict 字段；
- LLM 按 rubric 判 `dialogue / dialogue_partial / dialogue_order / subtitle / unrequested_subtitle / unrequested_voice / duplicate / style_bw`；
- 21 条实测 42,691 tokens、11 条 findings；c6_v2（同脸+黑白）、c9_v2（字幕+人声）被找回；详见 [docs/v4.1_整改与LLM_only实验.md](../docs/v4.1_整改与LLM_only实验.md)；
- 这是 B2（LLM 裁决 + 工具取证），不是纯 VLM/LLM 无工具（B1）。

### 修改建议（`suggest` 子命令）

```powershell
python -m constraint_service suggest `
  --findings results\llm\llm_only_findings `
  --scores results\llm\scores_v5_llm_only.json `
  --data-root "C:\Users\Allen_work\duanju_v4_run\duanju" `
  --out results\llm\revisions
```

- 输入：提示词、findings（含证据）、画质 B/画质档；
- 输出：`time / issue / action / priority / expected_effect`；12 条视频、41 条建议；
- 未做人工评分；传感器没有时间戳时会写“需人工定位”；没有“修改后复检”闭环。

---

## 7. 已知边界

- **真实输出仍需人工抽检**：10 条真实提示词已跑出，但 LLM 仍可能漏约束/错分严重级别（如 c0 只给“运输使”补了唯一性约束；c6 的 `crowd` 首轮判错已通过校验修复）；正式使用前建议人工过一遍约束模型。
- **证据校验防的是“编造原文”，不是“理解错误”**：LLM 仍可能漏约束、错分 kind/severity、把动作当台词；需要人工确认或二次评审。
- **对每条提示词独立生成**：不做跨提示词模板复用；如果提示词风格高度同质，可按需缓存/共享，但本版未做。
- **长提示词**：默认 `OPENAI_MAX_TOKENS=8192`；c1/c3 这类 1500–2700 字提示词输出较长，调小可能被截断报错。
- **v4 已接入约束 + 语义 findings**：`V4_CONSTRAINTS_DIR` 读 `derived.v4_spec`，`V4_FINDINGS_DIR` 读 VLM/LLM findings；但语义判定目前只覆盖重点高风险约束（`data/semantic_focus.json`）+ 念稿，`must/action`/`must/camera` 等未系统覆盖；方言/主观质量仍建议人工。
- **服务鉴权**：无内置鉴权，仅用于本机/内网；对外部署请加网关。
