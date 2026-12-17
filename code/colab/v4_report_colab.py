import json, pathlib, datetime

ROOT = pathlib.Path("/content/duanju")
items = json.loads((ROOT / "scores_v4.json").read_text(encoding="utf-8"))
by = {}
for it in items:
    by.setdefault(it["case"], []).append(it)

EXPECT = {
    "c2_v1": "通过", "c2_v2": "需重做", "c3_v1": "通过", "c3_v2": "需重做",
    "c4_v1": "通过", "c4_v2": "需重做", "c5_v1": "通过", "c5_v2": "建议修改",
    "c6_v1": "需重做", "c6_v2": "需重做", "c7_v1": "通过", "c7_v2": "需重做",
    "c8_v1": "通过", "c8_v2": "需重做", "c9_v1": "通过", "c9_v2": "需重做",
}

def f(x):
    return "-" if x is None else f"{x:.2f}"

L = ["# 短剧评分 v4 汇总（约束验收版）", "", f"生成时间：{datetime.date.today()}", "",
     "**总分 = 基础质量分 B × 合规系数**；任一 critical → 需重做。", "",
     "| 案例 | 视频 | B | 合规 | 总分 | 结论 | critical | major |",
     "|---|---|---|---|---|---|---|---|"]
for case in sorted(by, key=lambda c: int(c[1:])):
    for it in sorted(by[case], key=lambda x: x["video"]):
        L.append(f"| {case} | {it['video']} | {it['base']:.2f} | {it['compliance']:.2f} | "
                 f"**{it['total']*100:.1f}** | {it['verdict']} | "
                 f"{('；'.join(c['desc'] for c in it['crit']) or '-')} | "
                 f"{('；'.join(c['desc'] for c in it['major']) or '-')} |")

ok = 0
bad = []
for it in items:
    k = f"{it['case']}_{it['video']}"
    if k in EXPECT:
        if EXPECT[k] == it["verdict"]:
            ok += 1
        else:
            bad.append((k, EXPECT[k], it["verdict"]))
L += ["", f"## 校准结果：{ok}/16 一致", ""]
if bad:
    L += ["| 用例 | 预期 | 实际 |", "|---|---|---|"]
    for k, e, a in bad:
        L.append(f"| {k} | {e} | {a} |")
else:
    L.append("全部一致。")
(ROOT / "汇总_v4.md").write_text("\n".join(L), encoding="utf-8")

for case in sorted(by, key=lambda c: int(c[1:])):
    g = sorted(by[case], key=lambda x: x["video"])
    S = [f"# 短剧案例 {case} 评分 v4", "", f"生成时间：{datetime.date.today()}", "",
         "| 视频 | B | 合规 | 总分 | 结论 |", "|---|---|---|---|---|"]
    for it in g:
        S.append(f"| {it['video']} | {it['base']:.2f} | {it['compliance']:.2f} | "
                 f"**{it['total']*100:.1f}** | {it['verdict']} |")
    S += ["", "## 违规清单", "", "| 视频 | 级别 | 类型 | 说明 | 时间 |", "|---|---|---|---|---|"]
    for it in g:
        for lvl, arr in [("critical", it["crit"]), ("major", it["major"]), ("minor", it["minor"])]:
            for c in arr:
                S.append(f"| {it['video']} | {lvl} | {c['type']} | {c['desc']} | {c.get('time','')} |")
    S += ["", "## 自动检查明细", "",
          "| 视频 | 念稿覆盖 | 字幕 | 重复率 | 黑白彩色帧 | 台词缺失/部分 |",
          "|---|---|---|---|---|---|"]
    for it in g:
        S.append(f"| {it['video']} | {it['read']['coverage']} | {it['subtitle']['has_subtitle']} | "
                 f"{it['face'].get('dup_ratio')} | {it['bw'].get('face_color_frames')} | "
                 f"{it['dialogue'].get('missing')}/{it['dialogue'].get('partial')} |")
    S += ["", "> 说明：念稿/字幕/重复/黑白为自动检查；负向画面、特效、方言为人工复核项，已在违规清单标注。", ""]
    (ROOT / case / "评分报告_v4.md").write_text("\n".join(S), encoding="utf-8")

print("v4 reports written", flush=True)
print("\n".join(L[:14]), flush=True)
