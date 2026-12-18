"""LLM 对“传感器证据”的约束级裁决（研究轨道 B2）。

自动检测器在这里只负责产出**传感器证据**（转写、底部文字帧计数、同脸重复比例、
饱和度统计等），**不产出 verdict**；由 LLM 按业务 rubric 决定是否违规、级别和证据。

用途：验证“自动规则不直接参与评分”时，LLM 仍能否复现人工偏好。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .llm import LLMError, OpenAIChatClient
from .semantic_judge import DEFAULT_VLM_MODEL, load_asr

ALLOWED_TYPES = {
    "dialogue",
    "dialogue_partial",
    "dialogue_order",
    "subtitle",
    "unrequested_subtitle",
    "unrequested_voice",
    "duplicate",
    "style_bw",
}
ALLOWED_LEVELS = {"critical", "major", "minor"}


def build_sensor_packet(item: dict[str, Any], prompt: str, segs: list[tuple[float, float, str]]) -> dict[str, Any]:
    spec = item.get("spec", {})
    d = item.get("dialogue", {}) or {}
    sb = item.get("subtitle", {}) or {}
    fa = item.get("face", {}) or {}
    bw = item.get("bw", {}) or {}
    required = [
        {"shot": r.get("shot"), "speaker": r.get("speaker"), "text": r.get("text")}
        for r in d.get("rated", [])
    ]
    # 只给传感器数值/证据，不把 missing/partial/status/critical/has_subtitle 等自动结论交给 LLM
    return {
        "prompt": prompt[:3500],
        "has_dialogue_requirement": bool(spec.get("has_dialogue")),
        "crowd_allowed": bool(spec.get("crowd")),
        "bw_required": bool(spec.get("bw")),
        "forbid": spec.get("forbid", {}),
        "required_dialogue": required,
        "asr_segments": [[round(a, 1), round(b, 1), t] for a, b, t in segs],
        "sensors": {
            "dialogue_best_similarity": [r.get("best") for r in d.get("rated", [])],
            "dialogue_order_flag": d.get("order_bad"),
            "subtitle_text_frames": sb.get("text_frames"),
            "subtitle_sampled_frames": sb.get("frames"),
            "face_dup_ratio": fa.get("dup_ratio"),
            "face_main_clusters": fa.get("main_clusters"),
            "face_expected_characters": fa.get("expected"),
            "face_sampled_frames": fa.get("frames"),
            "bw_face_color_frames": bw.get("face_color_frames"),
            "bw_color_ratio": bw.get("color_ratio"),
            "bw_sampled_frames": bw.get("frames"),
        },
    }


SENSOR_RULES = """你是短剧成片验收员。下面给你“传感器证据”（ASR 转写、OCR 底部文字帧计数、同脸重复比例、饱和度统计等）和默认约束。
请只根据这些证据判断以下五类客观项；**不要假设存在未展示的自动阈值**，由你按业务 rubric 判断。
只输出 JSON：{"findings":[{"level":"critical|major|minor","type":"...","desc":"...","evidence":"..."}]}；没有违规输出 {"findings":[]}。

【允许的 type】
dialogue（临界台词问题）、dialogue_partial（台词部分不准）、dialogue_order（顺序/位置错）、
subtitle（要求无字幕却出现）、unrequested_subtitle（未要求字幕却出现）、
unrequested_voice（无台词要求却有人声）、duplicate（同脸重复）、style_bw（要求黑白但彩色）。

【业务 rubric】
1) 台词：
   - 只评估 required_dialogue 中列出的台词；ASR 可能有错字，不要因单个错字判缺失；
   - 多句台词缺失达到一半及以上 → critical（type=dialogue）；顺序/位置明显错 → critical（type=dialogue_order）；
   - 台词部分不准（内容大部分对但有缺词/错词）→ minor（type=dialogue_partial）；
   - 只有 1 句台词且 ASR 未匹配时，可能是识别误差，原则上只记 minor，不要仅凭此判 critical；
   - has_dialogue_requirement=false 时，不判台词缺失/部分。
2) 字幕：
   - forbid.subtitle=true 且 bottom OCR 在至少一半采样帧检出文字 → critical（type=subtitle）；
   - has_dialogue_requirement=false 且未禁止字幕，但 OCR 在至少一半采样帧检出文字 → critical（type=unrequested_subtitle）；
   - has_dialogue_requirement=true 且 forbid.subtitle=false：不要判“未要求字幕”；
   - 2/6 帧之类少量文字可能是场景字，谨慎；只有明确像字幕才判。
3) 未要求人声：
   - has_dialogue_requirement=false，且 ASR 有明确、非空的连续语音 → critical（type=unrequested_voice）；
   - 纯环境音/拟音不要当人声；ASR 只有零散 1-2 字可谨慎。
4) 同脸重复：
   - crowd_allowed=true：不要判同脸重复（人群豁免）；
   - crowd_allowed=false 且 face_dup_ratio 明显（例如 ≥0.1）或 main_clusters 明显超过 expected → critical（type=duplicate）；
   - 注意：这里只看“同脸重复”，不要判“额外角色/同主体宠物”（另由 VLM 负责）。
5) 黑白：
   - bw_required=true 且人物/画面出现彩色（bw_face_color_frames≥1 或 color_ratio 明显>0）→ critical（type=style_bw）；
   - bw_required=false：不要判黑白。
6) 不要判：念提示词/旁白、负向画面、必需特效、场景参考、方言、主观质量、额外角色/宠物（这些由其他 LLM/VLM 处理）。不要编造时间码。
"""


def _normalize_findings(data: dict[str, Any]) -> list[dict[str, Any]]:
    raw = data.get("findings")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for f in raw:
        if not isinstance(f, dict):
            continue
        typ = str(f.get("type") or "").strip()
        level = str(f.get("level") or "").strip().lower()
        if typ not in ALLOWED_TYPES or level not in ALLOWED_LEVELS:
            continue
        out.append(
            {
                "level": level,
                "type": typ,
                "desc": str(f.get("desc") or "").strip() or typ,
                "time": str(f.get("time") or "").strip(),
                "evidence": str(f.get("evidence") or "").strip(),
                "source": "llm_sensor",
            }
        )
    return out


def judge_sensor(
    client: OpenAIChatClient,
    packet: dict[str, Any],
    *,
    model: str = DEFAULT_VLM_MODEL,
    max_tokens: int = 3500,
) -> dict[str, Any]:
    text = (
        SENSOR_RULES
        + "\n\n【提示词】\n"
        + str(packet.get("prompt") or "")
        + "\n\n【传感器证据】\n"
        + json.dumps({k: v for k, v in packet.items() if k != "prompt"}, ensure_ascii=False, indent=1)
    )
    try:
        res = client.chat_json(
            [{"role": "user", "content": text}],
            model=model,
            extra_body={"reasoning_effort": "low", "max_tokens": max_tokens},
        )
    except LLMError as e:
        return {"error": str(e), "findings": [], "raw": None}
    return {
        "findings": _normalize_findings(res.data or {}),
        "raw": res.data,
        "usage": res.usage,
        "model": res.model or model,
    }


def load_asr_dir(asr_dir: str | Path | None) -> Path | None:
    if not asr_dir:
        return None
    p = Path(asr_dir)
    return p if p.exists() else None
