"""约束模型的 Pydantic 定义与结构校验。

约束集合是“每条提示词独立”的：信封固定，内部约束随提示词变化。
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Severity = Literal["critical", "major", "minor"]
Detector = Literal["asr", "ocr", "face", "style_bw", "clip", "vlm", "manual", "rule", "audio"]
Kind = Literal["must", "forbid", "style", "dialogue"]

ALLOWED_TYPES: dict[str, set[str]] = {
    "must": {
        "character", "action", "scene", "camera", "effect", "prop",
        "audio", "duration", "other",
    },
    "forbid": {
        "subtitle", "narration", "voice", "bgm", "negative_scene",
        "extra_character", "text", "effect", "other",
    },
    "style": {
        "black_and_white", "color", "dialect", "visual_style",
        "aspect_ratio", "lighting", "other",
    },
    "dialogue": {"line", "other"},
}

ConstraintType = Literal[
    "character", "action", "scene", "camera", "effect", "prop", "audio",
    "duration", "other", "subtitle", "narration", "voice", "bgm",
    "negative_scene", "extra_character", "text", "black_and_white", "color",
    "dialect", "visual_style", "aspect_ratio", "lighting", "line",
]

TYPE_LABELS: dict[str, str] = {
    "character": "角色",
    "action": "动作",
    "scene": "场景",
    "camera": "运镜/构图",
    "effect": "特效",
    "prop": "道具",
    "audio": "声音",
    "duration": "时长",
    "subtitle": "字幕",
    "narration": "旁白",
    "voice": "配音/人声",
    "bgm": "背景音乐",
    "negative_scene": "禁止画面",
    "extra_character": "额外角色",
    "text": "画面文字",
    "black_and_white": "黑白风格",
    "color": "彩色风格",
    "dialect": "方言",
    "visual_style": "视觉风格",
    "aspect_ratio": "画幅",
    "lighting": "光线",
    "line": "台词",
    "other": "其他",
}


class Shot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=1, description="镜头序号，从 1 开始")
    time_range: str | None = Field(default=None, description="如 0-6s；没有明确时间可空")
    start: float | None = Field(default=None, ge=0, description="起始秒")
    end: float | None = Field(default=None, ge=0, description="结束秒")
    description: str = Field(min_length=1, description="该镜头画面内容")
    evidence: str = Field(min_length=1, description="提示词中的原文依据（连续片段）")

    @model_validator(mode="after")
    def _check_time(self) -> "Shot":
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("shot.end 必须大于 shot.start")
        return self


class Constraint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^C\d{2,3}$", description="约束编号，如 C01")
    kind: Kind
    type: ConstraintType
    statement: str = Field(min_length=2, description="可独立验收的约束陈述")
    evidence: str = Field(min_length=1, description="提示词中的原文依据（连续片段）")
    severity: Severity
    detector: Detector
    auto_checkable: bool = True
    params: dict[str, Any] = Field(default_factory=dict)
    verification_hint: str = Field(default="", description="怎么判、判到什么算违规")

    @model_validator(mode="after")
    def _check_type_and_params(self) -> "Constraint":
        if self.type not in ALLOWED_TYPES[self.kind]:
            allowed = "、".join(sorted(ALLOWED_TYPES[self.kind]))
            raise ValueError(f"kind={self.kind} 不支持 type={self.type}；可选：{allowed}")

        p = self.params
        if self.kind == "must":
            if self.type == "character":
                if not str(p.get("name", "")).strip():
                    raise ValueError("must/character 需要 params.name")
                count = p.get("count")
                if count is not None and (not isinstance(count, int) or isinstance(count, bool) or count < 1):
                    raise ValueError("must/character 的 params.count 必须是正整数或省略")
            if self.type == "duration":
                sec = p.get("seconds")
                if not isinstance(sec, (int, float)) or isinstance(sec, bool) or sec <= 0:
                    raise ValueError("must/duration 需要 params.seconds（正数）")
        elif self.kind == "forbid":
            if self.type == "negative_scene" and not str(p.get("description", "")).strip():
                raise ValueError("forbid/negative_scene 需要 params.description")
            if self.type == "extra_character" and not str(p.get("description", "")).strip():
                raise ValueError("forbid/extra_character 需要 params.description")
        elif self.kind == "style":
            if self.type == "black_and_white" and not isinstance(p.get("value", True), bool):
                raise ValueError("style/black_and_white 的 params.value 必须是布尔值")
            if self.type == "dialect" and not str(p.get("dialect", "")).strip():
                raise ValueError("style/dialect 需要 params.dialect")
        elif self.kind == "dialogue":
            if self.type == "line" and not str(p.get("text", "")).strip():
                raise ValueError("dialogue/line 需要 params.text")
        return self


class Ambiguity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=2)
    assumption: str = Field(min_length=1, description="在本模型中采用的处理假设")
    evidence: str = Field(default="", description="可选：提示词原文依据")


class ConstraintModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    case_id: str | None = None
    prompt_sha256: str | None = None
    summary: str = Field(min_length=2, description="一句话概括本条提示词的整体要求")
    content_type: str = "short_drama"
    crowd_allowed: bool = Field(default=False, description="提示词是否明确允许人群/群体（人群豁免）")
    shots: list[Shot] = Field(min_length=1)
    constraints: list[Constraint] = Field(min_length=1)
    ambiguities: list[Ambiguity] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_consistency(self) -> "ConstraintModel":
        ids = [c.id for c in self.constraints]
        if len(ids) != len(set(ids)):
            dup = sorted({x for x in ids if ids.count(x) > 1})
            raise ValueError(f"约束 id 重复：{dup}")

        idxs = [s.index for s in self.shots]
        if len(idxs) != len(set(idxs)):
            dup = sorted({x for x in idxs if idxs.count(x) > 1})
            raise ValueError(f"镜头 index 重复：{dup}")

        shot_set = set(idxs)
        for c in self.constraints:
            if c.kind == "dialogue" and c.type == "line":
                shot = c.params.get("shot")
                if shot is not None:
                    if not isinstance(shot, int) or isinstance(shot, bool):
                        raise ValueError(f"{c.id} 的 params.shot 必须是整数")
                    if shot not in shot_set:
                        raise ValueError(f"{c.id} 引用不存在的 shot={shot}（已有 {sorted(shot_set)}）")
        return self
