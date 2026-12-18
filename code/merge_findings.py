#!/usr/bin/env python3
"""合并 VLM/LLM 语义 findings 与 LLM 传感器裁决 findings，生成 LLM-only findings 目录。

用法：
    python code/merge_findings.py \
      --semantic results/llm/semantic_findings \
      --sensor results/llm/sensor_findings \
      --out results/llm/llm_only_findings
"""
import argparse
import json
import pathlib


def load_dir(path):
    out = {}
    for p in sorted(pathlib.Path(path).glob("c*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        out[p.stem] = rec.get("findings", [])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--semantic", required=True)
    ap.add_argument("--sensor", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    sem = load_dir(args.semantic)
    sen = load_dir(args.sensor)
    keys = sorted(set(sem) | set(sen))
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    combined = {}
    for key in keys:
        findings = sem.get(key, []) + sen.get(key, [])
        combined[key] = findings
        (out / f"{key}.json").write_text(
            json.dumps({"key": key, "mode": "llm_only", "sources": ["semantic_findings", "sensor_findings"], "findings": findings},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    (out / "findings.json").write_text(
        json.dumps({"mode": "llm_only", "findings": combined}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"merged {len(keys)} videos, {sum(len(v) for v in combined.values())} findings -> {out}")


if __name__ == "__main__":
    main()
