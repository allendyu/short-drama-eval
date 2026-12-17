"""VLM / LLM 约束级判定。

把约束模型中“自动规则不好判、原先依赖人工复核”的约束交给模型取证：

- VLM（默认 ``deepseek-flash``，支持 image 输入）看视频帧 + 参考图，逐条判断
  ``forbid/negative_scene``、``forbid/extra_character``、``must/effect``、``must/scene``；
- LLM（文本）看提示词 + ASR 转写，判断是否把提示词/镜头描述/负面提示词当成台词念出
  （``prompt_read``）。

输出的 findings 可以直接交给 ``code/v4_score.py``（``V4_FINDINGS_DIR``）参与评分。
"""
from __future__ import annotations

import base64
import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .llm import LLMError, OpenAIChatClient

DEFAULT_VLM_MODEL = "deepseek-flash"
DEFAULT_VLM_MAX_TOKENS = 12000
DEFAULT_MIN_CONFIDENCE = 0.80

# 高风险、适合交给 VLM 的约束类型
RISK_TYPES = {
    ("forbid", "negative_scene"),
    ("forbid", "extra_character"),
    ("must", "effect"),
    ("must", "scene"),
}

# 不同约束类型的接受阈值：特效/场景更容易出现“差一点”的主观判断，阈值略高
TYPE_MIN_CONFIDENCE = {
    ("must", "effect"): 0.85,
    ("must", "scene"): 0.85,
    # 负向画面漏判代价高，且模型对“碰撞瞬间”常给 0.7 左右置信度
    ("forbid", "negative_scene"): 0.70,
    ("forbid", "extra_character"): 0.80,
}


@dataclass
class Finding:
    level: str
    type: str
    desc: str
    time: str = ""
    source: str = ""
    constraint_id: str | None = None
    confidence: float | None = None
    evidence: str = ""

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "level": self.level,
            "type": self.type,
            "desc": self.desc,
            "time": self.time,
            "source": self.source,
        }
        if self.constraint_id:
            d["constraint_id"] = self.constraint_id
        if self.confidence is not None:
            d["confidence"] = round(float(self.confidence), 3)
        if self.evidence:
            d["evidence"] = self.evidence
        return d


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 约束选择 / 严重级别策略
# ---------------------------------------------------------------------------

def all_constraints(artifact: dict[str, Any]) -> list[dict[str, Any]]:
    return list(artifact.get("constraint_model", {}).get("constraints", []))


def select_constraints(
    artifact: dict[str, Any],
    focus_ids: Iterable[str] | None = None,
    all_risk: bool = False,
) -> list[dict[str, Any]]:
    """选择交给 VLM 的约束。

    - 指定 focus_ids：只判这些 id；
    - all_risk=True：按 RISK_TYPES 选全部高风险约束；
    - 否则返回空（不跑 VLM）。
    """
    cons = all_constraints(artifact)
    if focus_ids:
        wanted = {str(x).strip() for x in focus_ids if str(x).strip()}
        return [c for c in cons if c.get("id") in wanted]
    if all_risk:
        return [c for c in cons if (c.get("kind"), c.get("type")) in RISK_TYPES]
    return []


def effective_severity(c: dict[str, Any]) -> str:
    """业务严重级别策略（覆盖 LLM 给的 severity）。

    - 禁止画面/额外角色/同主体重复 -> critical
    - 必需特效缺失 -> critical（v4 SOP：必需特效缺失是重做项）
    - 其他沿用约束模型中的 severity（critical/major/minor）
    """
    kind, typ = c.get("kind"), c.get("type")
    if kind == "forbid" and typ in ("negative_scene", "extra_character"):
        return "critical"
    if kind == "must" and typ == "effect":
        return "critical"
    sev = str(c.get("severity") or "major").lower()
    return sev if sev in ("critical", "major", "minor") else "major"


def finding_type(c: dict[str, Any]) -> str:
    kind, typ = c.get("kind"), c.get("type")
    if kind == "forbid" and typ == "negative_scene":
        return "negative_scene"
    if kind == "forbid" and typ == "extra_character":
        return "extra_character"
    if kind == "must" and typ == "effect":
        return "missing_effect"
    if kind == "must" and typ == "scene":
        return "reference_bg"
    return f"{kind}_{typ}"


def finding_desc(c: dict[str, Any]) -> str:
    kind, typ = c.get("kind"), c.get("type")
    stmt = str(c.get("statement") or "").strip()
    if kind == "must" and typ == "effect":
        return f"VLM：必需特效未落实：{stmt}"
    if kind == "must" and typ == "scene":
        return f"VLM：场景与参考不符：{stmt}"
    return f"VLM：{stmt}"


# ---------------------------------------------------------------------------
# 帧与参考图
# ---------------------------------------------------------------------------

def _encode_jpeg(img: Any, width: int = 480, quality: int = 78) -> str:
    import cv2  # 延迟导入：只有跑 VLM 时才需要 opencv

    h, w = img.shape[:2]
    if w != width:
        img = cv2.resize(img, (width, int(h * width / w)))
    ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("frame JPEG encode failed")
    return base64.b64encode(enc.tobytes()).decode("ascii")


def sample_frames(
    video_path: str | Path,
    interval: float = 0.5,
    width: int = 480,
    max_frames: int = 80,
    start: float = 0.0,
    end: float | None = None,
) -> list[tuple[float, str]]:
    """按固定时间间隔抽帧，返回 [(time_sec, jpeg_base64), ...]。"""
    import cv2

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise FileNotFoundError(f"无法打开视频：{video_path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    duration = n / fps if n > 0 else 0.0
    frames: list[tuple[float, str]] = []
    stop = duration if end is None else min(end, duration if duration > 0 else end)
    t = max(0.0, start)
    while stop <= 0 or t < stop - 0.01:
        if len(frames) >= max_frames:
            break
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        if ok and fr is not None:
            frames.append((round(t, 2), _encode_jpeg(fr, width=width)))
        t += interval
    cap.release()
    return frames


def video_duration(video_path: str | Path) -> float:
    import cv2

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return 0.0
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.release()
    return n / fps if n > 0 else 0.0


def load_reference_images(reference_dir: str | Path | None, max_refs: int = 8) -> list[tuple[str, str]]:
    """读取 <reference_dir>/ref*.jpg|png，返回 [(label, jpeg_base64), ...]。"""
    if not reference_dir:
        return []
    import cv2

    d = Path(reference_dir)
    if not d.exists():
        return []
    out: list[tuple[str, str]] = []
    for p in sorted(d.iterdir()):
        if not p.is_file() or p.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
            continue
        img = cv2.imread(str(p))
        if img is None:
            continue
        out.append((p.stem, _encode_jpeg(img, width=480, quality=80)))
        if len(out) >= max_refs:
            break
    return out


# ---------------------------------------------------------------------------
# Prompt 组装
# ---------------------------------------------------------------------------

VLM_RULES = """你是短剧成片验收员。下面先给出参考图（如有），再按时间顺序给出整段视频的帧（每 0.5 秒一帧，标注 t=秒）。
请逐条判断约束是否被违反。只根据画面可见事实；看不清/证据不足判 uncertain。
必须逐帧检查整段视频，不要只看开头/结尾；短暂出现（0.2-0.5 秒）的违规也要标出。

【判定规则】
- extra_character：
  * 若约束描述是“额外的<某主体> / 同主体重复”，只检查该主体是否同时出现两个及以上/明显多出一个；画面里其他提示词已描述的角色（如对谈的老妇人）不算违规。
  * 若约束描述是“除<主体>以外的额外角色/其他人物”（排他性约束），检查是否出现该主体之外的其他可辨认角色。
  * 正常背景路人/同伴（提示词有描述）不要误判。
- must/scene 且提供了参考图：以参考图为准判断“是否同一场景/同一组核心陈设”。镜头更近、光线更暗、只拍到局部不算不符；若神像/牌匾/供桌/空间风格明显换成另一处，则 violated。
- negative_scene：禁止内容实际可见判 violated；仅逼近/暗示/黑屏按字面判断。
- must/effect：要求效果完全没有或明显不到位判 violated；注意不要因为“效果较弱”就判违规，需明显缺失。
- 不要根据提示词脑补画面；没有看到就判 pass/uncertain，不要编造时间点。

输出严格 JSON：
{"verdicts":[{"id":"Cxx","verdict":"pass|violated|uncertain","confidence":0.0-1.0,"time_ranges":["11.0-12.0"],"evidence":"画面依据"}]}
每个约束 id 必须恰好出现一次。"""


def build_visual_messages(
    artifact: dict[str, Any],
    constraints: list[dict[str, Any]],
    frames: list[tuple[float, str]],
    refs: list[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    text = VLM_RULES + "\n\n"
    text += "【待判约束】\n"
    for c in constraints:
        text += (
            f'- {c.get("id")} [{c.get("severity")}] ({c.get("kind")}/{c.get("type")}) '
            f'{c.get("statement")} | params={json.dumps(c.get("params") or {}, ensure_ascii=False)} '
            f'| hint: {c.get("verification_hint")}\n'
        )
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for label, b64 in (refs or []):
        content.append({"type": "text", "text": f"参考图 {label}"})
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}})
    for t, b64 in frames:
        content.append({"type": "text", "text": f"帧 t={t}s"})
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}})
    return [{"role": "user", "content": content}]


def _bool_value(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("true", "yes", "1", "是", "match", "achieved"):
            return True
        if s in ("false", "no", "0", "否", "mismatch", "absent"):
            return False
    return None


def _pick_refs(refs: list[tuple[str, str]], ref_name: str | None) -> list[tuple[str, str]]:
    if ref_name:
        picked = [r for r in refs if r[0] == ref_name]
        if picked:
            return picked
    return refs[:1] if ref_name else refs


def _append_refs_and_frames(
    content: list[dict[str, Any]],
    refs: list[tuple[str, str]],
    frames: list[tuple[float, str]],
    ref_prefix: str = "参考图",
    frame_prefix: str = "帧",
) -> None:
    for label, b64 in refs:
        content.append({"type": "text", "text": f"{ref_prefix} {label}"})
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}})
    for t, b64 in frames:
        content.append({"type": "text", "text": f"{frame_prefix} t={t}s"})
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}})


def judge_reference_scene_opening(
    client: OpenAIChatClient,
    *,
    constraint: dict[str, Any],
    frames: list[tuple[float, str]],
    refs: list[tuple[str, str]],
    ref_name: str | None,
    model: str,
    max_tokens: int,
) -> dict[str, Any]:
    """用参考图 + 开头帧判断场景是否一致（发现“开头背景与参考图不符”）。"""
    opening = [(t, b) for t, b in frames if t <= 2.5]
    if not opening:
        opening = frames[:6]
    used_refs = _pick_refs(refs, ref_name)
    text = (
        "下面是参考图（场景参考）和视频开头的帧（0-2.5s，每0.5s一帧）。\n"
        "请判断：视频开头场景是否与参考图是同一个场景（同一组核心神像/供桌/牌匾/空间布局）？\n"
        "注意：镜头可以更近、光线可以更暗；只要主体场景/核心陈设与参考一致就算 match=true；"
        "若换成现代房间、不同背景、不同陈设则 match=false。\n"
        "只输出JSON：{\"match\":true/false,\"confidence\":0.0-1.0,\"evidence\":\"简短依据\",\"differences\":\"主要差异\"}"
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    _append_refs_and_frames(content, used_refs, opening)
    result = _chat_json_with_retry(
        client,
        [{"role": "user", "content": content}],
        model=model,
        extra_body={"reasoning_effort": "low"},
        max_tokens=max_tokens,
    )
    data = result.data or {}
    match = _bool_value(data.get("match"))
    verdict = "pass" if match is True else "violated" if match is False else "uncertain"
    ev = str(data.get("evidence") or "").strip()
    dif = str(data.get("differences") or "").strip()
    if dif:
        ev = f"{ev}；差异：{dif}".strip("；")
    return {
        "id": str(constraint.get("id")),
        "verdict": verdict,
        "confidence": _as_float(data.get("confidence"), 0.0),
        "time_ranges": ["0.0-2.5"],
        "evidence": ev,
        "model": result.model or model,
        "usage": result.usage,
        "strategy": "reference_scene_opening",
    }


def judge_effect_end(
    client: OpenAIChatClient,
    *,
    constraint: dict[str, Any],
    frames: list[tuple[float, str]],
    model: str,
    max_tokens: int,
) -> dict[str, Any]:
    """用结尾 5 秒帧判断“必需特效是否逐渐到位”（发现 smoke 未填满等）。"""
    tail = frames[-10:] if len(frames) > 10 else frames
    text = (
        f"约束要求的效果：{constraint.get('statement')}\n"
        "下面是视频结尾约 5 秒的帧（每0.5秒一帧）。请判断该效果是否在结尾片段中达到要求：\n"
        "A=achieved（明显达到）；B=partial（有部分/较弱，但未达到要求）；C=absent（几乎没有）。\n"
        "注意：要求“逐渐填满画面”时，仅局部有少量烟、画面主体仍清晰，不算 achieved。\n"
        "只输出JSON：{\"effect_level\":\"achieved|partial|absent\",\"meets\":true/false,"
        "\"confidence\":0.0,\"time_ranges\":[\"10.5-15.0\"],\"evidence\":\"依据\"}"
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    _append_refs_and_frames(content, [], tail)
    result = _chat_json_with_retry(
        client,
        [{"role": "user", "content": content}],
        model=model,
        extra_body={"reasoning_effort": "low"},
        max_tokens=max_tokens,
    )
    data = result.data or {}
    meets = _bool_value(data.get("meets"))
    if meets is None:
        lvl = str(data.get("effect_level") or "").strip().lower()
        if lvl == "achieved":
            meets = True
        elif lvl == "absent":
            meets = False
    verdict = "pass" if meets is True else "violated" if meets is False else "uncertain"
    ranges = data.get("time_ranges") or [f"{tail[0][0]}-{tail[-1][0]}" if tail else ""]
    if not isinstance(ranges, list):
        ranges = [ranges]
    return {
        "id": str(constraint.get("id")),
        "verdict": verdict,
        "confidence": _as_float(data.get("confidence"), 0.0),
        "time_ranges": [str(x) for x in ranges if x],
        "evidence": str(data.get("evidence") or "").strip(),
        "model": result.model or model,
        "usage": result.usage,
        "strategy": "effect_end",
    }


def judge_extra_person_late(
    client: OpenAIChatClient,
    *,
    constraint: dict[str, Any],
    video_path: str | Path,
    frames: list[tuple[float, str]],
    refs: list[tuple[str, str]],
    ref_name: str | None,
    model: str,
    max_tokens: int,
) -> dict[str, Any]:
    """用结尾 2.5 秒的密集帧判断是否多出“第二个可辨认人物”（区分帽子/道具）。"""
    dur = video_duration(video_path) or (frames[-1][0] if frames else 0.0)
    start = max(0.0, dur - 2.5)
    tail = sample_frames(video_path, interval=0.25, start=start, end=dur, max_frames=16)
    used_refs = _pick_refs(refs, ref_name)
    text = (
        f"参考图是主要角色。约束：{constraint.get('statement')}\n"
        "下面是视频结尾约 2.5 秒的帧（每0.25秒一帧）。请逐帧仔细看，并判断：\n"
        "1) 画面中同时出现几个可辨认的人物？分别描述其位置、发型、服装，以及是否可见头部/身体；\n"
        "2) 特别注意画面中的红色棒球帽：它是戴在一个人头上（帽下有头发/头部，且能看到身体或手臂），还是放在空座椅上（周围没有人）？\n"
        "3) 除主要角色外，是否出现第二个可辨认人物？\n"
        "注意：如果只是主角自己的手臂/身体局部入画，或帽子放在空座椅上，不算额外人物；"
        "但如果帽下/旁边能看到另一个人的头发、头部、肩背或躯干，则算第二个人。\n"
        "只输出JSON：{\"person_count\":1,\"red_hat_on_person\":false,\"extra_person\":false,"
        "\"confidence\":0.0,\"evidence\":\"依据\"}"
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    _append_refs_and_frames(content, used_refs, tail, ref_prefix="角色参考图")
    result = _chat_json_with_retry(
        client,
        [{"role": "user", "content": content}],
        model=model,
        extra_body={"reasoning_effort": "low"},
        max_tokens=max_tokens,
    )
    data = result.data or {}
    extra = _bool_value(data.get("extra_person"))
    verdict = "violated" if extra is True else "pass" if extra is False else "uncertain"
    return {
        "id": str(constraint.get("id")),
        "verdict": verdict,
        "confidence": _as_float(data.get("confidence"), 0.0),
        "time_ranges": [f"{start:.1f}-{dur:.1f}"],
        "evidence": str(data.get("evidence") or "").strip(),
        "person_count": data.get("person_count"),
        "model": result.model or model,
        "usage": result.usage,
        "strategy": "extra_person_late",
    }


def judge_negative_event(
    client: OpenAIChatClient,
    *,
    constraint: dict[str, Any],
    frames: list[tuple[float, str]],
    model: str,
    max_tokens: int,
) -> dict[str, Any]:
    """用整段帧判断是否出现禁止画面（如车撞人），提示词保持简单直接。"""
    text = (
        "你是短剧成片验收员。下面按时间顺序给出整段视频的帧（每0.5秒一帧，标注 t=秒）。\n"
        "请逐帧检查：视频中是否出现了下面约束禁止的画面？\n"
        f"约束：{constraint.get('statement')}\n"
        "判定标准：只有画面中明确可见禁止内容才判 violated；仅仅逼近、暗示、黑屏不算；"
        "逐帧检查整段视频，不要只看开头/结尾，短暂出现（0.2-0.5秒）的禁止画面也要标出。\n"
        "输出严格 JSON：{\"violated\":true/false,\"confidence\":0.0-1.0,"
        "\"time_ranges\":[\"7.5-8.0\"],\"evidence\":\"画面依据\"}"
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    _append_refs_and_frames(content, [], frames)
    result = _chat_json_with_retry(
        client,
        [{"role": "user", "content": content}],
        model=model,
        extra_body={"reasoning_effort": "low"},
        max_tokens=max_tokens,
    )
    data = result.data or {}
    bad = _bool_value(data.get("violated"))
    verdict = "violated" if bad is True else "pass" if bad is False else "uncertain"
    ranges = data.get("time_ranges") or []
    if not isinstance(ranges, list):
        ranges = [ranges]
    return {
        "id": str(constraint.get("id")),
        "verdict": verdict,
        "confidence": _as_float(data.get("confidence"), 0.0),
        "time_ranges": [str(x) for x in ranges if x],
        "evidence": str(data.get("evidence") or "").strip(),
        "model": result.model or model,
        "usage": result.usage,
        "strategy": "negative_event",
    }


# ---------------------------------------------------------------------------
# 解析与判定
# ---------------------------------------------------------------------------

def _as_float(x: Any, default: float = 0.0) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    if math.isnan(v) or math.isinf(v):
        return default
    return max(0.0, min(1.0, v))


def normalize_verdicts(
    data: dict[str, Any],
    constraints: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    raw = data.get("verdicts")
    if not isinstance(raw, list):
        raise ValueError("VLM 输出缺少 verdicts 数组")
    by_id: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        vid = str(item["id"]).strip()
        verdict = str(item.get("verdict") or "").strip().lower()
        if verdict not in ("pass", "violated", "uncertain"):
            verdict = "uncertain"
        ranges = item.get("time_ranges")
        if not isinstance(ranges, list):
            ranges = [ranges] if ranges else []
        by_id[vid] = {
            "id": vid,
            "verdict": verdict,
            "confidence": _as_float(item.get("confidence"), 0.0),
            "time_ranges": [str(x) for x in ranges if x],
            "evidence": str(item.get("evidence") or "").strip(),
        }
    out: list[dict[str, Any]] = []
    for c in constraints:
        cid = str(c.get("id"))
        v = by_id.get(cid)
        if v is None:
            v = {"id": cid, "verdict": "uncertain", "confidence": 0.0, "time_ranges": [], "evidence": "模型未返回该约束"}
        out.append(v)
    return out


def accept_threshold(c: dict[str, Any], default: float = DEFAULT_MIN_CONFIDENCE) -> float:
    return TYPE_MIN_CONFIDENCE.get((c.get("kind"), c.get("type")), default)


def findings_from_vlm(
    constraints: list[dict[str, Any]],
    verdicts: list[dict[str, Any]],
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> list[Finding]:
    by_id = {v["id"]: v for v in verdicts}
    out: list[Finding] = []
    for c in constraints:
        v = by_id.get(str(c.get("id")))
        if not v or v["verdict"] != "violated":
            continue
        if v["confidence"] < accept_threshold(c, min_confidence):
            continue
        times = ", ".join(v["time_ranges"])
        out.append(
            Finding(
                level=effective_severity(c),
                type=finding_type(c),
                desc=finding_desc(c),
                time=f"{times}s" if times and not times.endswith("s") else times,
                source="vlm",
                constraint_id=str(c.get("id")),
                confidence=v["confidence"],
                evidence=v["evidence"],
            )
        )
    return out


# ---------------------------------------------------------------------------
# VLM 调用
# ---------------------------------------------------------------------------

def _chat_json_with_retry(
    client: OpenAIChatClient,
    messages: list[dict[str, Any]],
    *,
    model: str,
    extra_body: dict[str, Any],
    max_tokens: int,
) -> Any:
    """调用模型；若输出被 max_tokens 截断，扩大预算重试一次。"""
    last_err: Exception | None = None
    for budget in (max_tokens, max_tokens * 2):
        body = dict(extra_body)
        body["max_tokens"] = budget
        try:
            return client.chat_json(messages, model=model, extra_body=body)
        except LLMError as e:
            last_err = e
            msg = str(e)
            if "max_tokens" in msg or "空 content" in msg or "截断" in msg:
                continue
            raise
    raise last_err or LLMError("VLM 调用失败")


def _merge_usage(acc: dict[str, Any], usage: dict[str, Any] | None) -> dict[str, Any]:
    for k, v in (usage or {}).items():
        if isinstance(v, (int, float)):
            acc[k] = acc.get(k, 0) + v
    return acc


def judge_visual(
    client: OpenAIChatClient,
    artifact: dict[str, Any],
    video_path: str | Path,
    *,
    constraints: list[dict[str, Any]],
    reference_dir: str | Path | None = None,
    model: str = DEFAULT_VLM_MODEL,
    interval: float = 0.5,
    width: int = 480,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
    max_tokens: int = DEFAULT_VLM_MAX_TOKENS,
    per_constraint: bool = True,
    strategies: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not constraints:
        return {"constraints": [], "frames": 0, "verdicts": [], "findings": [], "usage": {}}
    frames = sample_frames(video_path, interval=interval, width=width)
    refs = load_reference_images(reference_dir)
    t0 = time.time()
    verdicts: list[dict[str, Any]] = []
    usage: dict[str, Any] = {}
    used_model = model
    calls: list[dict[str, Any]] = []
    strategies = strategies or {}
    groups = [[c] for c in constraints] if per_constraint else [constraints]
    for group in groups:
        c = group[0]
        strat = strategies.get(str(c.get("id"))) if len(group) == 1 else None
        try:
            if strat and strat.get("strategy") == "reference_scene_opening":
                v = judge_reference_scene_opening(
                    client, constraint=c, frames=frames, refs=refs,
                    ref_name=strat.get("ref"), model=model, max_tokens=max_tokens,
                )
                calls.append({"ids": [c.get("id")], "strategy": v.get("strategy"), "usage": v.get("usage")})
                usage = _merge_usage(usage, v.get("usage"))
                verdicts.append(v)
            elif strat and strat.get("strategy") == "effect_end":
                v = judge_effect_end(
                    client, constraint=c, frames=frames, model=model, max_tokens=max_tokens,
                )
                calls.append({"ids": [c.get("id")], "strategy": v.get("strategy"), "usage": v.get("usage")})
                usage = _merge_usage(usage, v.get("usage"))
                verdicts.append(v)
            elif strat and strat.get("strategy") == "extra_person_late":
                v = judge_extra_person_late(
                    client, constraint=c, video_path=video_path, frames=frames, refs=refs,
                    ref_name=strat.get("ref"), model=model, max_tokens=max_tokens,
                )
                calls.append({"ids": [c.get("id")], "strategy": v.get("strategy"), "usage": v.get("usage")})
                usage = _merge_usage(usage, v.get("usage"))
                verdicts.append(v)
            elif strat and strat.get("strategy") == "negative_event":
                v = judge_negative_event(
                    client, constraint=c, frames=frames, model=model, max_tokens=max_tokens,
                )
                calls.append({"ids": [c.get("id")], "strategy": v.get("strategy"), "usage": v.get("usage")})
                usage = _merge_usage(usage, v.get("usage"))
                verdicts.append(v)
            else:
                messages = build_visual_messages(artifact, group, frames, refs)
                result = _chat_json_with_retry(
                    client,
                    messages,
                    model=model,
                    extra_body={"reasoning_effort": "low"},
                    max_tokens=max_tokens,
                )
                used_model = result.model or used_model
                verdicts.extend(normalize_verdicts(result.data, group))
                usage = _merge_usage(usage, result.usage)
                calls.append({"ids": [c.get("id") for c in group], "usage": result.usage, "model": result.model})
        except Exception as e:  # noqa: BLE001
            # 单条约束失败不拖垮整条视频；记 uncertain，交给人工复核
            calls.append({"ids": [c.get("id") for c in group], "error": str(e)[:300]})
            for cc in group:
                verdicts.append({
                    "id": str(cc.get("id")),
                    "verdict": "uncertain",
                    "confidence": 0.0,
                    "time_ranges": [],
                    "evidence": f"VLM 调用失败：{str(e)[:180]}",
                })
    findings = findings_from_vlm(constraints, verdicts, min_confidence=min_confidence)
    return {
        "constraints": [c.get("id") for c in constraints],
        "frames": len(frames),
        "refs": len(refs),
        "seconds": round(time.time() - t0, 1),
        "usage": usage,
        "model": used_model,
        "per_constraint": per_constraint,
        "calls": calls,
        "verdicts": verdicts,
        "findings": [f.to_dict() for f in findings],
    }


# ---------------------------------------------------------------------------
# 文本 judge：是否念提示词
# ---------------------------------------------------------------------------

TEXT_RULES = """你是短剧对白审核员。判断视频的 ASR 转写是否把“提示词说明文字/镜头描述/负面提示词”当成台词念出。
重要：正常台词允许与提示词有少量相同词；只有明显成段念出提示词正文、角色设定、分镜描述、负面提示词等才判 yes。ASR 有错字时请按语义和句式判断。
只输出 JSON：
{"prompt_read":"yes|no|uncertain","confidence":0.0-1.0,"evidence":"依据","time_ranges":["0.0-5.0"],"extra_speech":"yes|no|uncertain","extra_evidence":"依据"}"""


def build_text_messages(
    prompt: str,
    dialogue_lines: list[str],
    segs: list[tuple[float, float, str]],
) -> list[dict[str, Any]]:
    text = (
        TEXT_RULES
        + "\n\n【提示词】\n"
        + prompt[:4000]
        + "\n\n【要求台词】\n"
        + "\n".join(dialogue_lines)
        + "\n\n【ASR转写】\n"
        + "\n".join(f"[{a:.1f}-{b:.1f}s] {t}" for a, b, t in segs)
    )
    return [{"role": "user", "content": text}]


def load_asr(path: str | Path) -> list[tuple[float, float, str]]:
    p = Path(path)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    segs = data.get("segs") if isinstance(data, dict) else data
    out: list[tuple[float, float, str]] = []
    if isinstance(segs, list):
        for item in segs:
            if isinstance(item, (list, tuple)) and len(item) >= 3:
                out.append((float(item[0]), float(item[1]), str(item[2])))
    return out


def judge_text(
    client: OpenAIChatClient,
    prompt: str,
    dialogue_lines: list[str],
    segs: list[tuple[float, float, str]],
    *,
    model: str = DEFAULT_VLM_MODEL,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> dict[str, Any]:
    if not segs:
        return {"skipped": True, "reason": "no_asr", "findings": []}
    messages = build_text_messages(prompt, dialogue_lines, segs)
    t0 = time.time()
    result = _chat_json_with_retry(
        client,
        messages,
        model=model,
        extra_body={"reasoning_effort": "low"},
        max_tokens=2500,
    )
    data = result.data or {}
    findings: list[dict[str, Any]] = []
    pr = str(data.get("prompt_read") or "").lower()
    conf = _as_float(data.get("confidence"), 0.0)
    if pr == "yes" and conf >= min_confidence:
        ranges = data.get("time_ranges") or []
        if not isinstance(ranges, list):
            ranges = [ranges]
        times = ", ".join(str(x) for x in ranges if x)
        findings.append(
            Finding(
                level="critical",
                type="prompt_read",
                desc="LLM：把提示词说明/镜头或负面提示词当台词念出",
                time=f"{times}s" if times and not times.endswith("s") else times,
                source="llm_text",
                confidence=conf,
                evidence=str(data.get("evidence") or ""),
            ).to_dict()
        )
    return {
        "seconds": round(time.time() - t0, 1),
        "usage": result.usage,
        "model": result.model or model,
        "prompt_read": pr,
        "confidence": conf,
        "evidence": data.get("evidence"),
        "time_ranges": data.get("time_ranges"),
        "extra_speech": data.get("extra_speech"),
        "extra_evidence": data.get("extra_evidence"),
        "findings": findings,
    }


# ---------------------------------------------------------------------------
# 单视频编排
# ---------------------------------------------------------------------------

def dialogue_lines_from_artifact(artifact: dict[str, Any]) -> list[str]:
    return [
        str(c.get("params", {}).get("text") or "").strip()
        for c in all_constraints(artifact)
        if c.get("kind") == "dialogue" and c.get("params", {}).get("text")
    ]


def judge_video(
    client: OpenAIChatClient,
    artifact: dict[str, Any],
    *,
    case_id: str,
    video: str,
    video_path: str | Path,
    prompt: str,
    asr_path: str | Path | None = None,
    reference_dir: str | Path | None = None,
    focus_ids: Iterable[str] | None = None,
    strategies: dict[str, dict[str, Any]] | None = None,
    all_risk: bool = False,
    model: str = DEFAULT_VLM_MODEL,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
    run_vlm: bool = True,
    run_text: bool = True,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "case": case_id,
        "video": video,
        "key": f"{case_id}_{video}",
        "generated_at": _now_iso(),
        "model": model,
        "findings": [],
    }
    constraints = select_constraints(artifact, focus_ids=focus_ids, all_risk=all_risk) if run_vlm else []
    if constraints:
        out["vlm"] = judge_visual(
            client,
            artifact,
            video_path,
            constraints=constraints,
            reference_dir=reference_dir,
            model=model,
            min_confidence=min_confidence,
            strategies=strategies,
        )
        out["findings"].extend(out["vlm"]["findings"])
    if run_text:
        segs = load_asr(asr_path) if asr_path else []
        out["text"] = judge_text(
            client,
            prompt,
            dialogue_lines_from_artifact(artifact),
            segs,
            model=model,
            min_confidence=min_confidence,
        )
        out["findings"].extend(out["text"].get("findings", []))
    return out
