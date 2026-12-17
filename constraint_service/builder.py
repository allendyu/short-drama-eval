"""调用 LLM 生成约束模型，做结构校验 / 证据校验 / 自动修复，并派生 v4 spec。"""
from __future__ import annotations

import datetime
import hashlib
import re
from typing import Any

from pydantic import ValidationError

from . import __version__
from .config import Settings
from .derive import derive_all
from .llm import LLMError, LLMJSONError, OpenAIChatClient
from .prompts import SYSTEM_PROMPT, build_repair_prompt, build_user_prompt
from .schemas import ConstraintModel
from .storage import save_artifact


class ConstraintBuildError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        errors: list[str] | None = None,
        attempts: int = 0,
        raw_output: str | None = None,
        usage: dict[str, Any] | None = None,
    ):
        self.errors = errors or []
        self.attempts = attempts
        self.raw_output = raw_output
        self.usage = usage or {}
        super().__init__(message)


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def evidence_ok(evidence: str, prompt: str) -> bool:
    ev = (evidence or "").strip()
    if len(ev) < 2:
        return False
    if ev in prompt:
        return True
    return _norm_ws(ev) in _norm_ws(prompt)


def format_validation_errors(exc: ValidationError) -> list[str]:
    out = []
    for e in exc.errors():
        loc = ".".join(str(x) for x in e.get("loc", ()))
        msg = e.get("msg", "invalid")
        out.append(f"{loc}: {msg}" if loc else str(msg))
    return out


def validate_semantics(model: ConstraintModel, prompt: str) -> tuple[list[str], list[str]]:
    """证据必须逐字来自提示词；返回 (errors, warnings)。"""
    errors: list[str] = []
    warnings: list[str] = []

    for s in model.shots:
        if not evidence_ok(s.evidence, prompt):
            errors.append(f"shot{s.index} 的 evidence 未在提示词原文中找到：{s.evidence[:50]!r}")
    for a in model.ambiguities:
        if a.evidence and not evidence_ok(a.evidence, prompt):
            errors.append(f"ambiguity 的 evidence 未在提示词原文中找到：{a.evidence[:50]!r}")

    char_names = {
        str(c.params.get("name", "")).strip()
        for c in model.constraints
        if c.kind == "must" and c.type == "character"
    }
    char_names.discard("")

    for c in model.constraints:
        if not evidence_ok(c.evidence, prompt):
            errors.append(f"{c.id} 的 evidence 未在提示词原文中找到：{c.evidence[:50]!r}")
        if c.detector in ("vlm", "manual") and c.auto_checkable:
            warnings.append(f"{c.id}: detector={c.detector}，建议 auto_checkable=false（需 VLM/人工复核）")
        if c.kind == "dialogue" and c.type == "line":
            p = c.params
            text = str(p.get("text", "")).strip()
            if text and (text not in prompt) and (text not in c.evidence):
                warnings.append(f"{c.id}: 台词 text 未逐字出现在提示词或 evidence 中：{text[:30]!r}")
            sp = p.get("speaker")
            if sp and char_names and sp not in char_names and sp not in ("旁白", "画外音"):
                warnings.append(f"{c.id}: 说话人 {sp!r} 不在 must/character 角色列表中")
            if p.get("shot") is None and len(model.shots) > 1:
                warnings.append(f"{c.id}: 多镜头提示词未给 params.shot，时间对齐可能不准")
        if c.kind == "must" and c.type == "character":
            name = str(c.params.get("name", "")).strip()
            aliases = [str(x).strip() for x in (c.params.get("aliases") or []) if str(x).strip()]
            if name and name not in prompt and not any(a in prompt for a in aliases):
                warnings.append(f"{c.id}: 角色名 {name!r} 未在提示词原文中直接出现（请核对别名）")

    style_types = {(c.type, c.params.get("value")) for c in model.constraints if c.kind == "style"}
    has_bw = any(t == "black_and_white" and v is True for t, v in style_types)
    has_color = any(t == "color" for t, _ in style_types) or any(
        t == "black_and_white" and v is False for t, v in style_types
    )
    if has_bw and has_color:
        warnings.append("同时出现黑白与彩色风格约束，请确认是否矛盾")

    group_re = re.compile(
        r"人群|百姓|众人|围观|很多|一群|上万个|上万|数千|成千|众多|大量|"
        r"人山人海|满街|熙攘|侍卫|士兵|宫女|道士|民众|宾客|路人"
    )
    if model.crowd_allowed and not group_re.search(prompt):
        errors.append(
            "crowd_allowed=true，但提示词中没有明确的群体/人群主体词（如人群/百姓/很多/一群/上万个/侍卫/道士等）；"
            "背景中顺带出现的同伴/大人/路人请改为 crowd_allowed=false"
        )
    if not model.crowd_allowed and group_re.search(prompt):
        warnings.append("提示词含人群/群体词，但 crowd_allowed=false；若该群体允许出现请置 true，避免人数误报")

    return errors, warnings


def _accumulate_usage(total: dict[str, Any], usage: dict[str, Any]) -> None:
    for k, v in (usage or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            total[k] = total.get(k, 0) + v


class ConstraintBuilder:
    def __init__(self, settings: Settings | None = None, client: OpenAIChatClient | None = None):
        self.settings = settings or Settings.from_env()
        self.client = client or OpenAIChatClient(self.settings)

    def build(
        self,
        prompt: str,
        *,
        case_id: str | None = None,
        model: str | None = None,
        repair_attempts: int | None = None,
        save: bool = False,
        out_dir: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(prompt, str) or len(prompt.strip()) < 2:
            raise ValueError("prompt 不能为空")
        sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        max_repair = self.settings.repair_attempts if repair_attempts is None else max(0, int(repair_attempts))
        messages: list[dict[str, str]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_prompt(prompt, case_id, sha)},
        ]
        usage_total: dict[str, Any] = {}
        attempts = 0
        last_raw: str | None = None
        last_errors: list[str] = []
        model_used = model or self.settings.model

        for attempt in range(max_repair + 1):
            try:
                res = self.client.chat_json(messages, model=model)
            except LLMJSONError as e:
                attempts += 1
                last_raw = e.raw
                last_errors = ["模型输出不是合法 JSON 对象"]
                if attempt < max_repair:
                    messages.append({"role": "assistant", "content": e.raw})
                    messages.append({"role": "user", "content": build_repair_prompt(last_errors, prompt, case_id)})
                    continue
                raise ConstraintBuildError(
                    "模型输出不是合法 JSON，且自动修复失败",
                    errors=last_errors, attempts=attempts, raw_output=last_raw, usage=usage_total,
                ) from e
            except LLMError:
                raise

            attempts += 1
            _accumulate_usage(usage_total, res.usage)
            last_raw = res.content
            model_used = res.model or model_used

            try:
                parsed = ConstraintModel.model_validate(res.data)
                errors, warnings = validate_semantics(parsed, prompt)
            except ValidationError as e:
                errors = format_validation_errors(e)
                warnings = []
                parsed = None

            if not errors and parsed is not None:
                parsed = parsed.model_copy(update={"case_id": case_id, "prompt_sha256": sha})
                derived = derive_all(parsed, prompt)
                artifact: dict[str, Any] = {
                    "schema_version": "1.0",
                    "case_id": case_id,
                    "prompt_sha256": sha,
                    "prompt": prompt,
                    "constraint_model": parsed.model_dump(mode="json"),
                    "derived": derived,
                    "validation": {"valid": True, "errors": [], "warnings": warnings},
                    "meta": {
                        "service": "constraint_service",
                        "service_version": __version__,
                        "model": model_used,
                        "usage": usage_total,
                        "attempts": attempts,
                        "repair_attempts": max_repair,
                        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    },
                }
                if save:
                    path = save_artifact(artifact, out_dir or self.settings.out_dir)
                    artifact["meta"]["saved_path"] = str(path)
                return artifact

            last_errors = errors
            if attempt < max_repair:
                messages.append({"role": "assistant", "content": res.content})
                messages.append({"role": "user", "content": build_repair_prompt(errors, prompt, case_id)})

        raise ConstraintBuildError(
            f"约束模型校验失败（已尝试 {attempts} 次）",
            errors=last_errors, attempts=attempts, raw_output=last_raw, usage=usage_total,
        )


def build_constraint_model(
    prompt: str,
    *,
    case_id: str | None = None,
    model: str | None = None,
    save: bool = False,
    out_dir: str | None = None,
    repair_attempts: int | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    return ConstraintBuilder(settings).build(
        prompt, case_id=case_id, model=model, repair_attempts=repair_attempts, save=save, out_dir=out_dir
    )
