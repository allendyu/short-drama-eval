"""把验收 findings + 画质参考变成带时间戳的修改建议（LLM）。

输入：提示词、findings（level/type/desc/time/evidence）、可选的画质 B/画质档。
输出：可执行的修改动作（重生成/重剪/补拍/字幕/配音/超分等），带时间点或时间段。

这是原始设计第 3 条的后半段：检查结果不仅扣分，还要能指导修改。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .llm import LLMError, OpenAIChatClient
from .semantic_judge import DEFAULT_VLM_MODEL

SUGGEST_RULES = """你是短剧后期/重制顾问。请根据提示词、验收 findings（含证据）和画质参考，给出**可执行、带时间点/时间段**的修改建议。

要求：
1. 每条建议必须有：time（具体时间点或时间段，可由 findings 的时间/证据推出）、issue（对应问题）、action（具体怎么改：重生成/补拍/重剪/重配音/字幕清除/超分/换镜头等）、priority（高/中/低）、expected_effect（预期效果）。
2. 建议必须针对证据，不要泛泛而谈；不要编造 findings 中没有出现的时间点；如果时间无法确定，写“全片”或“需人工定位”。
3. 不要重复罗列 findings；要给“下一步做什么”。
4. 如果画质档为“偏低/不可用”，给出超分/画质增强/重生成建议；如果画质正常，不必硬提。
5. 只输出 JSON：{"suggestions":[{"time":"","issue":"","action":"","priority":"高|中|低","expected_effect":""}]}；没有需要修改的返回 {"suggestions":[]}。
"""


def _normalize(data: dict[str, Any]) -> list[dict[str, Any]]:
    raw = data.get("suggestions")
    if not isinstance(raw, list):
        return []
    out = []
    for s in raw:
        if not isinstance(s, dict):
            continue
        out.append({
            "time": str(s.get("time") or "").strip(),
            "issue": str(s.get("issue") or "").strip(),
            "action": str(s.get("action") or "").strip(),
            "priority": str(s.get("priority") or "中").strip(),
            "expected_effect": str(s.get("expected_effect") or "").strip(),
        })
    return out


def build_messages(
    prompt: str,
    findings: list[dict[str, Any]],
    *,
    score: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    quality = {}
    if score:
        quality = {
            "B": score.get("base"),
            "quality_band": score.get("quality_band"),
            "quality_floor": score.get("quality_floor"),
            "quality_low": score.get("quality_low"),
        }
    payload = {
        "findings": findings,
        "quality": quality,
    }
    text = (
        SUGGEST_RULES
        + "\n\n【提示词】\n"
        + prompt[:4000]
        + "\n\n【验收结果与画质参考】\n"
        + json.dumps(payload, ensure_ascii=False, indent=1)
    )
    return [{"role": "user", "content": text}]


def suggest_revisions(
    client: OpenAIChatClient,
    prompt: str,
    findings: list[dict[str, Any]],
    *,
    score: dict[str, Any] | None = None,
    model: str = DEFAULT_VLM_MODEL,
    max_tokens: int = 3500,
) -> dict[str, Any]:
    if not findings and (not score or score.get("quality_band") == "正常"):
        return {"suggestions": [], "skipped": True, "reason": "no_findings_and_quality_ok"}
    try:
        res = client.chat_json(
            build_messages(prompt, findings, score=score),
            model=model,
            extra_body={"reasoning_effort": "low", "max_tokens": max_tokens},
        )
    except LLMError as e:
        return {"suggestions": [], "error": str(e)}
    return {
        "suggestions": _normalize(res.data or {}),
        "raw": res.data,
        "usage": res.usage,
        "model": res.model or model,
    }
