"""命令行入口：python -m constraint_service ..."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .builder import ConstraintBuildError, ConstraintBuilder
from .config import Settings
from .llm import LLMConfigError, LLMError, OpenAIChatClient
from .schemas import ConstraintModel
from .semantic_judge import (
    DEFAULT_MIN_CONFIDENCE,
    DEFAULT_VLM_MODEL,
    judge_video,
    load_asr,
)
from .sensor_audit import build_sensor_packet, judge_sensor
from .revisions import suggest_revisions


def _configure(args: argparse.Namespace) -> Settings:
    s = Settings.from_env()
    if getattr(args, "data_root", None):
        s.prompt_root = Path(args.data_root)
    if getattr(args, "out", None):
        s.out_dir = Path(args.out)
    if getattr(args, "model", None):
        s.model = args.model
    if getattr(args, "repair_attempts", None) is not None:
        s.repair_attempts = max(0, args.repair_attempts)
    return s


def _print_summary(artifact: dict) -> None:
    m = artifact["constraint_model"]
    kinds: dict[str, int] = {}
    sev: dict[str, int] = {}
    for c in m["constraints"]:
        kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
        sev[c["severity"]] = sev.get(c["severity"], 0) + 1
    print(f"  summary: {m['summary']}")
    print(f"  shots: {len(m['shots'])}, dialogue: {len(artifact['derived']['dialogue'])}")
    print(f"  constraints: {len(m['constraints'])} {kinds} | severity {sev}")
    print(f"  crowd_allowed: {m['crowd_allowed']} | confidence: {m['confidence']}")
    warns = artifact.get("validation", {}).get("warnings", [])
    print(f"  warnings: {len(warns)}")
    for w in warns:
        print(f"    - {w}")
    saved = artifact.get("meta", {}).get("saved_path")
    if saved:
        print(f"  saved: {saved}")


def _run_build(settings: Settings, prompt: str, case_id: str | None, save: bool) -> dict:
    builder = ConstraintBuilder(settings)
    return builder.build(prompt, case_id=case_id, save=save, out_dir=str(settings.out_dir))


def cmd_build(args: argparse.Namespace) -> int:
    settings = _configure(args)
    case_id = args.case_id
    if args.prompt is not None:
        prompt = args.prompt
    else:
        p = Path(args.prompt_file)
        if not p.exists():
            print(f"prompt file not found: {p}", file=sys.stderr)
            return 2
        prompt = p.read_text(encoding="utf-8", errors="ignore")
        if not case_id and p.parent.name:
            case_id = p.parent.name
    try:
        artifact = _run_build(settings, prompt, case_id, save=not args.no_save)
    except (LLMConfigError, ConstraintBuildError, LLMError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        if isinstance(e, ConstraintBuildError):
            for err in e.errors:
                print(f"  - {err}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(artifact, ensure_ascii=False, indent=2))
    else:
        print(f"[ok] {case_id or artifact['prompt_sha256'][:12]}")
        _print_summary(artifact)
    return 0


def cmd_build_all(args: argparse.Namespace) -> int:
    settings = _configure(args)
    root = settings.prompt_root
    if not root.exists():
        print(f"data root not found: {root}", file=sys.stderr)
        return 2
    wanted = {x.strip() for x in args.cases.split(",") if x.strip()} if args.cases else None
    dirs = [p for p in root.iterdir() if p.is_dir() and (p / "prompt.txt").exists()]
    dirs.sort(key=lambda p: (0, int(p.name[1:])) if p.name[0] == "c" and p.name[1:].isdigit() else (1, p.name))
    if wanted:
        dirs = [p for p in dirs if p.name in wanted]
    if not dirs:
        print(f"no prompt.txt found under {root}", file=sys.stderr)
        return 2
    ok, failed = 0, []
    for d in dirs:
        prompt = (d / "prompt.txt").read_text(encoding="utf-8", errors="ignore")
        print(f"[run ] {d.name}", flush=True)
        try:
            artifact = _run_build(settings, prompt, d.name, save=not args.no_save)
        except (LLMConfigError, ConstraintBuildError, LLMError) as e:
            failed.append(d.name)
            print(f"[fail] {d.name}: {e}", file=sys.stderr)
            if isinstance(e, ConstraintBuildError):
                for err in e.errors:
                    print(f"  - {err}", file=sys.stderr)
            continue
        ok += 1
        saved = artifact.get("meta", {}).get("saved_path")
        print(f"[ok  ] {d.name} -> {saved}")
        if args.json:
            print(json.dumps(artifact, ensure_ascii=False, indent=2))
    print(f"done: {ok} ok, {len(failed)} failed; out={settings.out_dir}")
    return 0 if not failed else 1


def cmd_judge(args: argparse.Namespace) -> int:
    """对指定视频跑约束级判定（VLM 视觉风险约束 + LLM 念稿检测）。"""
    s = Settings.from_env()
    if not s.configured:
        print("LLM 未配置：请设置 OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL（或 .env）", file=sys.stderr)
        return 2
    client = OpenAIChatClient(s)
    data_root = Path(args.data_root).resolve() if args.data_root else None
    if not data_root or not data_root.exists():
        print("judge 需要 --data-root（含 c0..c9/v*.mp4 与 prompt.txt 的目录）", file=sys.stderr)
        return 2
    constraints_dir = Path(args.constraints).resolve() if args.constraints else s.out_dir
    out_dir = Path(args.out).resolve() if args.out else (Path.cwd() / "findings")
    out_dir.mkdir(parents=True, exist_ok=True)
    model = args.model or DEFAULT_VLM_MODEL
    reference_root = Path(args.reference_dir).resolve() if args.reference_dir else None
    asr_dir = Path(args.asr_dir).resolve() if args.asr_dir else None

    focus: dict[str, list[str]] = {}
    strategies: dict[str, dict[str, dict]] = {}
    if args.focus_file:
        fp = Path(args.focus_file)
        raw = json.loads(fp.read_text(encoding="utf-8-sig"))
        for k, v in raw.items():
            if str(k).startswith("_") or not isinstance(v, list):
                continue
            ids: list[str] = []
            strat: dict[str, dict] = {}
            for item in v:
                if isinstance(item, str):
                    ids.append(item)
                elif isinstance(item, dict) and item.get("id"):
                    cid = str(item["id"])
                    ids.append(cid)
                    if item.get("strategy"):
                        strat[cid] = item
            focus[str(k)] = ids
            if strat:
                strategies[str(k)] = strat
        print(f"focus: {fp} ({len(focus)} cases)")
    elif not args.all_risk and not args.no_vlm:
        print("未提供 --focus-file 且未开启 --all-risk：VLM 判定跳过，只跑文本念稿检测。")

    wanted = {x.strip() for x in (args.cases or "").split(",") if x.strip()}
    cases = sorted(
        [p for p in data_root.iterdir() if p.is_dir() and p.name.startswith("c") and p.name[1:].isdigit()],
        key=lambda p: int(p.name[1:]),
    )
    if wanted:
        cases = [c for c in cases if c.name in wanted]

    combined: dict[str, list[dict]] = {}
    total_findings = 0
    for case_dir in cases:
        case = case_dir.name
        cpath = constraints_dir / f"{case}.json"
        if not cpath.exists():
            print(f"WARN 跳过 {case}：缺少约束模型 {cpath}")
            continue
        artifact = json.loads(cpath.read_text(encoding="utf-8-sig"))
        prompt = (case_dir / "prompt.txt").read_text(encoding="utf-8", errors="ignore") if (case_dir / "prompt.txt").exists() else ""
        focus_ids = focus.get(case) if focus else None
        case_strategies = strategies.get(case)
        ref_dir = (reference_root / case) if reference_root else None
        for video_path in sorted(case_dir.glob("v*.mp4")):
            video = video_path.stem
            key = f"{case}_{video}"
            asr_path = (asr_dir / f"a_{key}.asr.json") if asr_dir else None
            rec = judge_video(
                client,
                artifact,
                case_id=case,
                video=video,
                video_path=video_path,
                prompt=prompt,
                asr_path=asr_path,
                reference_dir=ref_dir,
                focus_ids=focus_ids,
                strategies=case_strategies,
                all_risk=args.all_risk,
                model=model,
                min_confidence=args.min_confidence,
                run_vlm=not args.no_vlm,
                run_text=not args.no_text,
            )
            (out_dir / f"{key}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            combined[key] = rec["findings"]
            total_findings += len(rec["findings"])
            vlm = rec.get("vlm", {})
            bad = [v for v in vlm.get("verdicts", []) if v.get("verdict") != "pass"]
            pr = rec.get("text", {}).get("prompt_read", "-")
            print(
                f"{key}: vlm_ids={len(vlm.get('constraints', []))} verdicts={[(v['id'], v['verdict'], v['confidence']) for v in bad]} "
                f"prompt_read={pr} findings={len(rec['findings'])}"
            )
            if args.json:
                print(json.dumps(rec, ensure_ascii=False, indent=2))

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "constraints_dir": str(constraints_dir),
        "data_root": str(data_root),
        "focus_file": str(Path(args.focus_file).resolve()) if args.focus_file else None,
        "findings": combined,
    }
    (out_dir / "findings.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"done: {len(combined)} videos, {total_findings} findings; out={out_dir}")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    """研究轨道 B2：自动检测器只做传感器，LLM 裁决客观项（不读自动 verdict）。"""
    s = Settings.from_env()
    if not s.configured:
        print("LLM 未配置：请设置 OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL（或 .env）", file=sys.stderr)
        return 2
    client = OpenAIChatClient(s)
    data_root = Path(args.data_root).resolve() if args.data_root else None
    if not data_root or not data_root.exists():
        print("audit 需要 --data-root（含 c0..c9/v*.mp4 与 prompt.txt）", file=sys.stderr)
        return 2
    scores_path = Path(args.scores).resolve()
    items = json.loads(scores_path.read_text(encoding="utf-8-sig"))
    out_dir = Path(args.out).resolve() if args.out else (Path.cwd() / "sensor_findings")
    out_dir.mkdir(parents=True, exist_ok=True)
    asr_dir = Path(args.asr_dir).resolve() if args.asr_dir else None
    wanted = {x.strip() for x in (args.cases or "").split(",") if x.strip()}
    model = args.model or DEFAULT_VLM_MODEL
    combined: dict[str, list[dict]] = {}
    total = 0
    for item in items:
        case, video = item["case"], item["video"]
        if wanted and case not in wanted:
            continue
        key = item["key"]
        prompt_path = data_root / case / "prompt.txt"
        prompt = prompt_path.read_text(encoding="utf-8", errors="ignore") if prompt_path.exists() else ""
        segs = load_asr(asr_dir / f"a_{key}.asr.json") if asr_dir else []
        packet = build_sensor_packet(item, prompt, segs)
        rec = judge_sensor(client, packet, model=model)
        rec.update({"case": case, "video": video, "key": key})
        (out_dir / f"{key}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        combined[key] = rec.get("findings", [])
        total += len(combined[key])
        print(f"{key}: findings={[(f['level'], f['type']) for f in combined[key]]}")
        if args.json:
            print(json.dumps(rec, ensure_ascii=False, indent=2))
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "scores": str(scores_path),
        "findings": combined,
    }
    (out_dir / "findings.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"done: {len(combined)} videos, {total} findings; out={out_dir}")
    return 0


def cmd_suggest(args: argparse.Namespace) -> int:
    """把 findings + 画质参考变成带时间戳修改建议。"""
    s = Settings.from_env()
    if not s.configured:
        print("LLM 未配置：请设置 OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL（或 .env）", file=sys.stderr)
        return 2
    client = OpenAIChatClient(s)
    findings_dir = Path(args.findings).resolve()
    data_root = Path(args.data_root).resolve() if args.data_root else None
    if not data_root or not data_root.exists():
        print("suggest 需要 --data-root（含 c0..c9/prompt.txt）", file=sys.stderr)
        return 2
    scores = {}
    if args.scores:
        for it in json.loads(Path(args.scores).read_text(encoding="utf-8-sig")):
            scores[it["key"]] = it
    out_dir = Path(args.out).resolve() if args.out else (Path.cwd() / "revisions")
    out_dir.mkdir(parents=True, exist_ok=True)
    model = args.model or DEFAULT_VLM_MODEL
    wanted = {x.strip() for x in (args.cases or "").split(",") if x.strip()}
    keys = sorted(p.stem for p in findings_dir.glob("c*.json"))
    combined: dict[str, list[dict]] = {}
    total = 0
    for key in keys:
        case = key.split("_")[0]
        if wanted and case not in wanted:
            continue
        rec = json.loads((findings_dir / f"{key}.json").read_text(encoding="utf-8"))
        findings = rec.get("findings", [])
        score = scores.get(key)
        prompt_path = data_root / case / "prompt.txt"
        prompt = prompt_path.read_text(encoding="utf-8", errors="ignore") if prompt_path.exists() else ""
        res = suggest_revisions(client, prompt, findings, score=score, model=model)
        if res.get("skipped"):
            continue
        out = {
            "key": key,
            "case": case,
            "video": key.split("_", 1)[1],
            "findings": findings,
            "quality": {
                "B": score.get("base") if score else None,
                "quality_band": score.get("quality_band") if score else None,
            },
            "suggestions": res.get("suggestions", []),
            "usage": res.get("usage"),
            "model": res.get("model", model),
            "error": res.get("error"),
        }
        (out_dir / f"{key}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        combined[key] = out["suggestions"]
        total += len(out["suggestions"])
        print(f"{key}: issues={len(findings)} quality={out['quality']['quality_band']} suggestions={len(out['suggestions'])}")
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
    (out_dir / "revisions.json").write_text(
        json.dumps({"generated_at": datetime.now(timezone.utc).isoformat(), "model": model, "revisions": combined}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"done: {len(combined)} videos, {total} suggestions; out={out_dir}")
    return 0


def cmd_schema(args: argparse.Namespace) -> int:
    data = ConstraintModel.model_json_schema()
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m constraint_service", description="短剧提示词 → 约束模型（OpenAI 协议）")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--out", default=None, help="输出目录（默认 CONSTRAINT_OUT_DIR 或 constraints/）")
        sp.add_argument("--model", default=None, help="覆盖 OPENAI_MODEL")
        sp.add_argument("--repair-attempts", type=int, default=None, help="校验失败后的自动修复次数（默认 2）")
        sp.add_argument("--json", action="store_true", help="在 stdout 打印完整 JSON")
        sp.add_argument("--no-save", action="store_true", help="不落盘，只返回 JSON（配合 --json）")

    b = sub.add_parser("build", help="构建单条提示词的约束模型")
    b.add_argument("--prompt", default=None, help="直接给提示词文本")
    b.add_argument("--prompt-file", default=None, help="从文件读取提示词")
    b.add_argument("--case-id", default=None, help="案例 id；从 --prompt-file 读取时默认取父目录名")
    common(b)
    b.set_defaults(func=cmd_build)

    a = sub.add_parser("build-all", help="批量构建目录下 c*/prompt.txt 的约束模型")
    a.add_argument("--data-root", default=None, help="数据根目录（默认 CONSTRAINT_PROMPT_ROOT 或 ./duanju）")
    a.add_argument("--cases", default=None, help="只跑指定案例，如 c0,c3,c5")
    common(a)
    a.set_defaults(func=cmd_build_all)

    j = sub.add_parser("judge", help="对视频跑 VLM/LLM 约束级判定（生成 findings）")
    j.add_argument("--data-root", default=None, help="含 c0..c9/prompt.txt 与 v*.mp4 的目录")
    j.add_argument("--constraints", default=None, help="约束模型目录（默认 CONSTRAINT_OUT_DIR 或 constraints/）")
    j.add_argument("--asr-dir", default=None, help="v4 生成的 ASR 缓存目录（a_<case>_<video>.asr.json）")
    j.add_argument("--reference-dir", default=None, help="参考图根目录（其下 cX/ref*.jpg）")
    j.add_argument("--focus-file", default=None, help="VLM 重点约束配置：{\"c2\":[\"C28\",\"C29\"],...}")
    j.add_argument("--all-risk", action="store_true", help="不用 focus，自动选全部高风险约束（negative/extra/effect/scene）")
    j.add_argument("--cases", default=None, help="只跑指定案例，如 c2,c3,c4")
    j.add_argument("--model", default=None, help=f"VLM/LLM 模型（默认 {DEFAULT_VLM_MODEL}）")
    j.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONFIDENCE, help="违规接受阈值（默认 0.80）")
    j.add_argument("--interval", type=float, default=0.5, help="抽帧间隔秒（默认 0.5）")
    j.add_argument("--no-vlm", action="store_true", help="跳过视觉判定，只跑文本念稿检测")
    j.add_argument("--no-text", action="store_true", help="跳过文本念稿检测")
    j.add_argument("--out", default=None, help="输出目录（默认 ./findings）")
    j.add_argument("--json", action="store_true", help="在 stdout 打印每条视频完整 JSON")
    j.set_defaults(func=cmd_judge)

    au = sub.add_parser("audit", help="研究轨道 B2：传感器证据 → LLM 裁决客观项（不读自动 verdict）")
    au.add_argument("--scores", required=True, help="含 dialogue/subtitle/face/bw 传感器诊断的 scores JSON")
    au.add_argument("--data-root", default=None, help="含 c0..c9/prompt.txt 与 v*.mp4 的目录")
    au.add_argument("--asr-dir", default=None, help="ASR 缓存目录（a_<case>_<video>.asr.json）")
    au.add_argument("--cases", default=None, help="只跑指定案例，如 c6,c9")
    au.add_argument("--model", default=None, help=f"模型（默认 {DEFAULT_VLM_MODEL}）")
    au.add_argument("--out", default=None, help="输出目录（默认 ./sensor_findings）")
    au.add_argument("--json", action="store_true", help="在 stdout 打印每条视频完整 JSON")
    au.set_defaults(func=cmd_audit)

    su = sub.add_parser("suggest", help="根据 findings + 画质参考生成带时间戳修改建议")
    su.add_argument("--findings", required=True, help="findings 目录（cX_vY.json）")
    su.add_argument("--scores", default=None, help="可选：scores JSON（提供 B/画质档）")
    su.add_argument("--data-root", default=None, help="含 c0..c9/prompt.txt 的目录")
    su.add_argument("--cases", default=None, help="只跑指定案例，如 c4,c6")
    su.add_argument("--model", default=None, help=f"模型（默认 {DEFAULT_VLM_MODEL}）")
    su.add_argument("--out", default=None, help="输出目录（默认 ./revisions）")
    su.add_argument("--json", action="store_true", help="在 stdout 打印每条视频完整 JSON")
    su.set_defaults(func=cmd_suggest)

    s = sub.add_parser("schema", help="输出约束模型 JSON Schema")
    s.add_argument("--out", default=None)
    s.set_defaults(func=cmd_schema)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "build" and not args.prompt and not args.prompt_file:
        parser.error("build 需要 --prompt 或 --prompt-file")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
