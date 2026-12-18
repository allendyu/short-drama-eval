#!/usr/bin/env python3
"""问题级对比：某个 scores JSON 的 findings 相对于参考 findings 的召回/多报。

用法：
    python code/evaluate_findings.py \
      --reference results/local/scores_v4_local.json \
      --candidate results/llm/scores_v5_llm_only.json \
      --out results/llm/llm_only_issue_eval.md

注意：这里是“问题级”而不是“结论级”。类型会做少量归一化（duplicate/extra_character/
duplicate_subject 都视为“同主体/额外主体”），但语义相近不等于人工裁决；多报项需要人工
确认是否为真问题。
"""
import argparse
import json
import pathlib
from collections import Counter

TYPE_ALIASES = {
    "duplicate": "extra_or_duplicate",
    "extra_character": "extra_or_duplicate",
    "duplicate_subject": "extra_or_duplicate",
    "missing_effect": "missing_effect",
    "reference_bg": "reference_bg",
    "prompt_read": "prompt_read",
    "negative_scene": "negative_scene",
    "style_bw": "style_bw",
    "dialogue_partial": "dialogue_partial",
    "unrequested_subtitle": "unrequested_subtitle",
    "unrequested_voice": "unrequested_voice",
    "subtitle": "subtitle",
    "dialect": "dialect",
    "quality": "quality",
}


def norm_type(t):
    return TYPE_ALIASES.get(t, t)


def findings_of(item):
    out = []
    for level, arr in (("critical", item.get("crit", [])), ("major", item.get("major", [])), ("minor", item.get("minor", []))):
        for f in arr:
            out.append({"level": level, "type": norm_type(f.get("type", "")), "raw_type": f.get("type", ""), "desc": f.get("desc", "")})
    return out


def compare(reference, candidate):
    ref = {f"{x['case']}_{x['video']}": findings_of(x) for x in reference}
    cand = {f"{x['case']}_{x['video']}": findings_of(x) for x in candidate}
    rows = []
    tot_ref = tot_cand = matched = 0
    for key in sorted(ref, key=lambda k: (int(k.split("_")[0][1:]), k.split("_")[1])):
        rc = Counter(f["type"] for f in ref[key])
        cc = Counter(f["type"] for f in cand.get(key, []))
        hit = {t: min(rc[t], cc[t]) for t in rc}
        miss = {t: rc[t] - hit.get(t, 0) for t in rc if rc[t] > hit.get(t, 0)}
        extra = {t: cc[t] - hit.get(t, 0) for t in cc if cc[t] > hit.get(t, 0)}
        m = sum(hit.values())
        tot_ref += sum(rc.values())
        tot_cand += sum(cc.values())
        matched += m
        rows.append({"key": key, "ref": sum(rc.values()), "cand": sum(cc.values()), "matched": m,
                     "missing": miss, "extra": extra})
    return {
        "ref_total": tot_ref, "cand_total": tot_cand, "matched": matched,
        "recall": matched / tot_ref if tot_ref else 0,
        "cand_relevance": matched / tot_cand if tot_cand else 0,
        "rows": rows,
    }


def fmt_counter(c):
    return "、".join(f"{k}×{v}" for k, v in sorted(c.items())) or "-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reference", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    ref = json.loads(pathlib.Path(args.reference).read_text(encoding="utf-8-sig"))
    cand = json.loads(pathlib.Path(args.candidate).read_text(encoding="utf-8-sig"))
    r = compare(ref, cand)
    lines = [
        "# 问题级对比（参考 vs 候选）",
        "",
        f"- 参考：`{args.reference}`",
        f"- 候选：`{args.candidate}`",
        f"- 参考 findings：**{r['ref_total']}**；候选 findings：**{r['cand_total']}**；匹配：**{r['matched']}**",
        f"- 召回（匹配 / 参考）：**{r['recall']:.1%}**",
        f"- 候选中与参考匹配的比例：**{r['cand_relevance']:.1%}**（未匹配项不一定错，可能是参考清单漏标）",
        "",
        "> 类型归一化：`duplicate` / `extra_character` / `duplicate_subject` → `extra_or_duplicate`。",
        "> 这是问题级对比，不是人工裁决；未匹配项需要逐条确认。",
        "",
        "| 视频 | 参考 | 候选 | 匹配 | 参考有而候选缺 | 候选多出 |",
        "|---|---|---|---|---|---|",
    ]
    for row in r["rows"]:
        if row["ref"] == 0 and row["cand"] == 0:
            continue
        lines.append(f"| {row['key']} | {row['ref']} | {row['cand']} | {row['matched']} | "
                     f"{fmt_counter(row['missing'])} | {fmt_counter(row['extra'])} |")
    lines += ["", "## 说明", "",
              "- 参考使用的是原规则基线（自动规则 + 原始人工清单）的 findings；人工清单并不完整，"
              "因此“候选多出”不能直接判误报，需要 adjudication。",
              "- 候选是 LLM-only 轨道（无自动 verdict、无人工 findings）；画质档只影响最终结论，不产生 finding。"]
    pathlib.Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {args.out}; recall={r['recall']:.1%}; matched={r['matched']}/{r['ref_total']}")


if __name__ == "__main__":
    main()
