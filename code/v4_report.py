#!/usr/bin/env python3
"""根据 v4 评分结果生成 Markdown 汇总与分案例报告。

用法：
    python code/v4_report.py --scores results/local/scores_v4_local.json --out reports/local
    python code/v4_report.py --scores results/colab/scores_v4.json --out reports/colab \
        --title "短剧评分 v4 汇总（约束验收版）"
"""
import argparse
import datetime
import json
import os
import pathlib
import sys
from decimal import Decimal, ROUND_HALF_UP

EXPECT = {
    "c2_v1": "通过", "c2_v2": "需重做", "c3_v1": "通过", "c3_v2": "需重做",
    "c4_v1": "通过", "c4_v2": "需重做", "c5_v1": "通过", "c5_v2": "建议修改",
    "c6_v1": "需重做", "c6_v2": "需重做", "c7_v1": "通过", "c7_v2": "需重做",
    "c8_v1": "通过", "c8_v2": "需重做", "c9_v1": "通过", "c9_v2": "需重做",
}


def load_json(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8-sig"))


def fmt_verdict_list(items):
    return "；".join(x["desc"] for x in items) or "-"


def pct(total):
    """百分制总分，四舍五入（与既有报告一致）。"""
    return (Decimal(str(total)) * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def f2(x):
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def build_summary(items, title, note="", compare=None):
    by_case = {}
    for it in items:
        by_case.setdefault(it["case"], []).append(it)

    lines = [f"# {title}", ""]
    if note:
        lines += [note, ""]
    lines += [f"生成时间：{datetime.date.today()}", "",
              "**总分 = 基础质量分 B × 合规系数**；任一 critical → 需重做。", "",
              "| 案例 | 视频 | B | 合规 | 总分 | 结论 | critical | major |",
              "|---|---|---|---|---|---|---|---|"]
    for case in sorted(by_case, key=lambda c: int(c[1:])):
        for it in sorted(by_case[case], key=lambda x: x["video"]):
            lines.append(
                f"| {case} | {it['video']} | {f2(it['base'])} | {f2(it['compliance'])} | "
                f"**{pct(it['total'])}** | {it['verdict']} | "
                f"{fmt_verdict_list(it['crit'])} | {fmt_verdict_list(it['major'])} |"
            )

    ok, bad = 0, []
    for it in items:
        key = f"{it['case']}_{it['video']}"
        if key in EXPECT:
            if EXPECT[key] == it["verdict"]:
                ok += 1
            else:
                bad.append((key, EXPECT[key], it["verdict"]))
    lines += ["", f"## 校准结果：{ok}/16 一致", ""]
    if bad:
        lines += ["| 用例 | 预期 | 实际 |", "|---|---|---|"]
        lines += [f"| {k} | {e} | {a} |" for k, e, a in bad]
    else:
        lines.append("**16 条校准用例全部一致。**")

    if compare is not None:
        ref = {}
        for it in compare:
            ref[f"{it['case']}_{it['video']}"] = it
        same, diff = 0, []
        for it in items:
            key = f"{it['case']}_{it['video']}"
            if key not in ref:
                continue
            r = ref[key]
            if r["verdict"] == it["verdict"] and abs(r["total"] - it["total"]) < 0.002:
                same += 1
            else:
                diff.append((key, it["total"], it["verdict"], r["total"], r["verdict"]))
        lines += ["", f"## 与对照结果对比：{same}/{len(items)} 完全一致", ""]
        if diff:
            lines += ["| 用例 | 本次总分 | 本次结论 | 对照总分 | 对照结论 |", "|---|---|---|---|---|"]
            lines += [f"| {k} | {pct(a)} | {b} | {pct(c)} | {d} |" for k, a, b, c, d in diff]
        else:
            lines.append("全部一致。")
    return "\n".join(lines) + "\n", by_case, ok


def build_case(case, group):
    group = sorted(group, key=lambda x: x["video"])
    lines = [f"# 短剧案例 {case} 评分 v4", "", f"生成时间：{datetime.date.today()}", "",
             "| 视频 | B | 合规 | 总分 | 结论 |", "|---|---|---|---|---|"]
    for it in group:
        lines.append(f"| {it['video']} | {f2(it['base'])} | {f2(it['compliance'])} | "
                     f"**{pct(it['total'])}** | {it['verdict']} |")
    lines += ["", "## 违规清单", "", "| 视频 | 级别 | 类型 | 说明 | 时间 |", "|---|---|---|---|---|"]
    for it in group:
        for lvl, arr in (("critical", it["crit"]), ("major", it["major"]), ("minor", it["minor"])):
            for c in arr:
                lines.append(f"| {it['video']} | {lvl} | {c['type']} | {c['desc']} | {c.get('time', '')} |")
    lines += ["", "## 自动检查明细", "",
              "| 视频 | 念稿覆盖 | 字幕 | 重复率 | 黑白彩色帧 | 台词缺失/部分 |",
              "|---|---|---|---|---|---|"]
    for it in group:
        lines.append(f"| {it['video']} | {it['read']['coverage']} | {it['subtitle']['has_subtitle']} | "
                     f"{it['face'].get('dup_ratio')} | {it['bw'].get('face_color_frames')} | "
                     f"{it['dialogue'].get('missing')}/{it['dialogue'].get('partial')} |")
    lines += ["", "> 说明：念稿/字幕/重复/黑白为自动检查；负向画面、特效、场景参考、额外角色可由 VLM/LLM 约束级判定；方言/主观质量仍为人工复核项，已在违规清单标注。", ""]
    return "\n".join(lines)


def main():
    repo = pathlib.Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scores", default=os.environ.get("V4_SCORES") or str(repo / "scores_v4.json"),
                    help="scores_v4*.json 路径")
    ap.add_argument("--out", default=os.environ.get("V4_REPORTS") or str(repo / "reports"),
                    help="输出目录")
    ap.add_argument("--title", default="短剧评分 v4 汇总（约束验收版）")
    ap.add_argument("--note", default="")
    ap.add_argument("--compare", default="", help="可选：对照 scores json，用于生成本地/Colab 差异表")
    args = ap.parse_args()

    items = load_json(args.scores)
    compare = load_json(args.compare) if args.compare else None
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    summary, by_case, ok = build_summary(items, args.title, args.note, compare)
    (out / "汇总_v4.md").write_text(summary, encoding="utf-8")
    for case, group in sorted(by_case.items(), key=lambda kv: int(kv[0][1:])):
        case_dir = out / case
        case_dir.mkdir(parents=True, exist_ok=True)
        (case_dir / "评分报告_v4.md").write_text(build_case(case, group), encoding="utf-8")

    print(f"wrote {out} (calibration {ok}/16, cases {len(by_case)}, rows {len(items)})")


if __name__ == "__main__":
    main()
