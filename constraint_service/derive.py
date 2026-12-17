"""从约束模型派生结构化索引与 v4 兼容 spec。

LLM 只负责产出“约束集合”；这里用确定性代码把约束归类、生成旧版 v4 评分脚本
能识别的字段，避免让模型直接算分或自由发挥。
"""
from __future__ import annotations

from typing import Any

from .schemas import ConstraintModel


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    for x in items:
        if x and x not in out:
            out.append(x)
    return out


def derive_all(model: ConstraintModel, prompt: str) -> dict[str, Any]:
    constraints = model.constraints

    characters = [
        {
            "name": str(c.params.get("name", "")).strip(),
            "count": c.params.get("count"),
            "aliases": c.params.get("aliases") or [],
            "constraint_id": c.id,
            "severity": c.severity,
        }
        for c in constraints
        if c.kind == "must" and c.type == "character"
    ]
    characters = [c for c in characters if c["name"]]

    dialogue = [
        {
            "text": str(c.params.get("text", "")).strip(),
            "speaker": c.params.get("speaker"),
            "shot": c.params.get("shot"),
            "constraint_id": c.id,
            "severity": c.severity,
            "evidence": c.evidence,
            "dialogue_type": c.type,
        }
        for c in constraints
        if c.kind == "dialogue" and str(c.params.get("text", "")).strip()
    ]

    style_constraints = [c for c in constraints if c.kind == "style"]
    bw_true = any(
        c.type == "black_and_white" and bool(c.params.get("value", True))
        for c in style_constraints
    )
    color_true = any(c.type == "color" for c in style_constraints) or any(
        c.type == "black_and_white" and c.params.get("value") is False
        for c in style_constraints
    )
    bw = bool(bw_true and not color_true)
    dialect = next(
        (str(c.params.get("dialect")).strip() for c in style_constraints
         if c.type == "dialect" and str(c.params.get("dialect", "")).strip()),
        None,
    )

    forbid_constraints = [c for c in constraints if c.kind == "forbid"]
    forbid_types = {c.type for c in forbid_constraints}
    forbid_flags = {
        "subtitle": "subtitle" in forbid_types,
        "narration": "narration" in forbid_types,
        "voice": "voice" in forbid_types,
        "bgm": "bgm" in forbid_types,
    }
    negatives = [
        str(c.params.get("description") or c.statement)
        for c in forbid_constraints
        if c.type in ("negative_scene", "extra_character", "effect", "text", "other")
    ]

    shots_out = [
        {
            "index": s.index,
            "time_range": s.time_range,
            "start": s.start,
            "end": s.end,
            "description": s.description,
            "evidence": s.evidence,
        }
        for s in model.shots
    ]

    # ---- v4 兼容 spec（供后续把 LLM 约束接入 v4_score 使用）----
    chars = _dedupe([c["name"] for c in characters])
    shot_indices = {s.index for s in model.shots}
    v4_shots = []
    for s in model.shots:
        lines = [
            {"text": d["text"], "speaker": d["speaker"], "shot": s.index}
            for d in dialogue
            if d["shot"] == s.index
        ]
        v4_shots.append({"idx": s.index, "text": s.evidence or s.description, "lines": lines})
    # 没有显式 shot 的台词：如果只有一个镜头，归到该镜头
    if len(model.shots) == 1:
        only_idx = model.shots[0].index
        for d in dialogue:
            if d["shot"] is None:
                d["shot"] = only_idx
        for item in v4_shots:
            if item["idx"] == only_idx:
                item["lines"] = [
                    {"text": d["text"], "speaker": d["speaker"], "shot": only_idx}
                    for d in dialogue
                    if d["shot"] == only_idx
                ]

    # 保证 dialogue 中的 shot 都是合法值；没有对应 shot 的保持 None
    for d in dialogue:
        if d["shot"] is not None and d["shot"] not in shot_indices:
            d["shot"] = None

    v4_spec = {
        "chars": chars,
        "crowd": model.crowd_allowed,
        "bw": bw,
        "dialect": dialect,
        "forbid": forbid_flags,
        "negatives": negatives,
        "shots": v4_shots,
        "dialogue": dialogue,
        "has_dialogue": bool(dialogue),
    }

    style = {
        "black_and_white": bw,
        "dialect": dialect,
        "visual_styles": [
            str(c.params.get("description") or c.statement)
            for c in style_constraints if c.type == "visual_style"
        ],
        "aspect_ratio": next(
            (str(c.params.get("value")) for c in style_constraints
             if c.type == "aspect_ratio" and c.params.get("value")),
            None,
        ),
    }

    return {
        "characters": characters,
        "dialogue": dialogue,
        "style": style,
        "forbid": forbid_flags,
        "negatives": negatives,
        "shots": shots_out,
        "v4_spec": v4_spec,
    }
