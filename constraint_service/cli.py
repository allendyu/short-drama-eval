"""命令行入口：python -m constraint_service ..."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .builder import ConstraintBuildError, ConstraintBuilder
from .config import Settings
from .llm import LLMConfigError, LLMError
from .schemas import ConstraintModel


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
