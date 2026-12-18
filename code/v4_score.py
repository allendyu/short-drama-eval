import json, re, pathlib, subprocess, difflib, sys, os
import numpy as np, cv2
from faster_whisper import WhisperModel
from rapidocr_onnxruntime import RapidOCR
try:
    from opencc import OpenCC
    CC = OpenCC("t2s")
except Exception:
    CC = None

REPO = pathlib.Path(os.environ.get("V4_REPO") or pathlib.Path(__file__).resolve().parent.parent)
BASE = pathlib.Path(os.environ.get("V4_BASE") or REPO)
ROOT = pathlib.Path(os.environ.get("V4_DATA") or (BASE / "duanju"))
MODELS = str(pathlib.Path(os.environ.get("V4_MODELS") or (BASE / "models")))
WAVDIR = pathlib.Path(os.environ.get("V4_WAV") or (BASE / "wav"))
OUT = pathlib.Path(os.environ.get("V4_OUT") or (BASE / "scores_v4.json"))
FINDINGS_DIR = os.environ.get("V4_FINDINGS_DIR") or ""
_manual_override = os.environ.get("V4_MANUAL_FILE") or ""
COMPLIANCE_MODE = (os.environ.get("V4_COMPLIANCE_MODE") or "hybrid").strip().lower()
if COMPLIANCE_MODE not in ("hybrid", "llm"):
    COMPLIANCE_MODE = "hybrid"
QUALITY_FLOOR = float(os.environ.get("V4_QUALITY_FLOOR") or 0.55)
QUALITY_LOW = float(os.environ.get("V4_QUALITY_LOW") or 0.65)

# assets: explicit env -> code/assets -> assets -> base
_cands = []
if os.environ.get("V4_ASSETS"):
    _cands.append(pathlib.Path(os.environ["V4_ASSETS"]))
_cands += [BASE / "code" / "assets", BASE / "assets", BASE]
ASSETS = next((p for p in _cands if (p / "correct_scores.json").exists()), BASE)

# OpenCV 的 ONNX 读取在 Windows 上不支持中文路径，这里自动把模型复制到 ASCII 临时目录
try:
    MODELS.encode("ascii")
except UnicodeEncodeError:
    import shutil, tempfile
    _src = pathlib.Path(MODELS)
    _m = pathlib.Path(tempfile.gettempdir()) / "v4_models"
    _m.mkdir(exist_ok=True)
    for _f in ("yunet.onnx", "sface.onnx"):
        _dst = _m / _f
        if (not _dst.exists()) or _dst.stat().st_size < 1000:
            shutil.copyfile(_src / _f, _dst)
    MODELS = str(_m)

PREV = json.loads((ASSETS / "correct_scores.json").read_text(encoding="utf-8-sig"))
MAN = json.loads((ASSETS / "ref_manifest.json").read_text(encoding="utf-8-sig"))
_manual_path = pathlib.Path(_manual_override) if _manual_override else (ASSETS / "manual_findings.json")
MANUAL = json.loads(_manual_path.read_text(encoding="utf-8-sig")) if _manual_path.exists() else {}

WM = WhisperModel("small", device="cpu", compute_type="int8")
OCR = RapidOCR()
CASCADE = None

def clamp(x, a=0.0, b=1.0): return max(a, min(b, x))
def norm(s): return re.sub(r"[\W_]+", "", s or "")

def parse_prompt(prompt, refs):
    chars = []
    def add(n):
        n = (n or "").strip()
        bad = ("重点", "要求", "做成", "重要", "角色是", "这里", "动作", "开门", "其次", "首先",
               "风格", "设备", "色彩", "主色", "辅助", "光线", "底噪", "提示音", "音乐", "声音",
               "场景", "设定", "规范", "脚本", "时长", "景别", "运镜", "画面", "构图", "整体")
        if 2 <= len(n) <= 8 and n not in chars and "参考" not in n and not any(b in n for b in bad) \
                and not re.search(r"图片|\+|image|jpg|png|^\d+$", n, re.I):
            chars.append(n)
    for m in re.finditer(r"名字叫([\u4e00-\u9fa5A-Za-z0-9]{1,8})", prompt): add(m.group(1))
    for m in re.finditer(r"主体为([\u4e00-\u9fa5A-Za-z0-9]{1,8})", prompt): add(m.group(1))
    for m in re.finditer(r"([\u4e00-\u9fa5]{2,6})(?:是|：)\s*［?参考", prompt): add(m.group(1))
    if not chars:
        for r in refs:
            n = re.sub(r"\.(png|jpg|jpeg)$", "", r["original"], flags=re.I)
            add(n)
    crowd = bool(re.search(r"人群|百姓|众人|围观|很多|一群|道士|侍卫|士兵|宫女", prompt))
    bw = ("黑白" in prompt or "灰度" in prompt or "monochrome" in prompt.lower())
    dialect = None
    for d in ["重庆话", "四川话", "东北话", "粤语", "方言"]:
        if d in prompt:
            dialect = d
    forbid = {"subtitle": bool(re.search(r"无字幕|不要字幕|不得出现字幕|无任何字幕|不加字幕", prompt)),
              "narration": bool(re.search(r"无旁白|不要旁白|不得旁白|无配音|不要配音|不配音|无配乐", prompt))}
    negatives = re.findall(r"(?:不出现|不要出现|不能出现|不得出现|不要|不能)([^。；\n]{2,30})", prompt)
    shots = []
    if re.search(r"镜头\s*\d+", prompt):
        parts = re.split(r"(?=镜头\s*\d+)", prompt)
        for part in parts:
            mm = re.search(r"镜头\s*(\d+)", part)
            if mm: shots.append({"idx": int(mm.group(1)), "text": part})
    else:
        parts = re.split(r"(?=时长[：:])", prompt)
        idx = 0
        for part in parts:
            if re.match(r"\s*时长[：:]", part):
                idx += 1
                shots.append({"idx": idx, "text": part})
    if not shots:
        shots = [{"idx": 1, "text": prompt}]
    for shot in shots:
        shot["lines"] = []
        seen = set()
        for q in re.findall(r"[“\"「]([^”\"」]{2,80})[”\"」]", shot["text"]):
            pos = shot["text"].find(q)
            pre = shot["text"][:pos]
            tail = pre[-14:]
            speech = any(k in tail for k in ["说", "道", "喊", "问", "答", "：", ":"])
            if len(q.strip()) < 4 or not (speech or re.search(r"[！？。，]", q)):
                continue
            spk = None
            for c in chars:
                if c in pre: spk = c
            seen.add(q.strip())
            shot["lines"].append({"text": q.strip(), "speaker": spk, "shot": shot["idx"]})
        # 未加引号的口语台词，例如：一个道士兴奋的大喊：快把他绑起来！
        for q in re.findall(r"[说喊道问答念][：:]\s*([^“”\"「」\n。！？]{2,40}[。！？!?]?)", shot["text"]):
            q = q.strip()
            if len(q) >= 4 and q not in seen:
                pos = shot["text"].find(q)
                pre = shot["text"][:pos]
                spk = None
                for c in chars:
                    if c in pre: spk = c
                shot["lines"].append({"text": q, "speaker": spk, "shot": shot["idx"]})
                seen.add(q)
    dialogue = [l for s in shots for l in s["lines"]]
    return {"chars": chars, "crowd": crowd, "bw": bw, "dialect": dialect,
            "forbid": forbid, "negatives": negatives, "shots": shots,
            "dialogue": dialogue, "has_dialogue": bool(dialogue)}

def extract_audio(path):
    wavdir = WAVDIR
    wavdir.mkdir(parents=True, exist_ok=True)
    wav = wavdir / ("a_" + pathlib.Path(path).parent.name + "_" + pathlib.Path(path).stem + ".wav")
    if (not wav.exists()) or wav.stat().st_size < 2000:
        ff = os.environ.get("FFMPEG_BIN") or "ffmpeg"
        subprocess.run([ff, "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(wav)], capture_output=True)
    return wav

def transcribe(path):
    wav = extract_audio(path)
    segs = []
    # 可选缓存：同一 wav 在同一模型/温度设置下复用转写，保证 baseline 与 LLM 约束两次评分使用同一份 ASR
    cache = wav.with_suffix(".asr.json")
    cache_key = "small/t0.0/b1"
    if cache.exists() and wav.exists() and cache.stat().st_mtime >= wav.stat().st_mtime:
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("key") == cache_key:
                return [tuple(x) for x in data.get("segs", [])]
        except Exception:
            pass
    if wav.exists() and wav.stat().st_size > 2000:
        # 固定 temperature=0 / 不做条件续写，避免 Whisper 偶发回退导致同一视频重跑结果漂移
        s, info = WM.transcribe(str(wav), vad_filter=True, beam_size=1,
                                temperature=0.0, condition_on_previous_text=False)
        segs = [(float(x.start), float(x.end), x.text.strip()) for x in s if x.text.strip()]
        try:
            cache.write_text(json.dumps({"key": cache_key, "segs": segs}, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return segs

def dnorm(s):
    s = s or ""
    if CC is not None:
        s = CC.convert(s)
    return re.sub(r"[\W_]+", "", s)

def dialogue_judge(segs, spec):
    if not spec["has_dialogue"]:
        return {"rated": [], "missing": 0, "partial": 0, "extra_ratio": None,
                "critical": False, "major": False}
    rated, idx = [], []
    for line in spec["dialogue"]:
        best, bi = 0.0, None
        lt = dnorm(line["text"])
        for i, (_, _, t) in enumerate(segs):
            r = difflib.SequenceMatcher(None, lt, dnorm(t)).ratio()
            if r > best: best, bi = r, i
        if best >= 0.75:
            status, val = "准确", 1.0
        elif best >= 0.55:
            status, val = "部分", 0.6
        else:
            status, val = "缺失", 0.0
        if bi is not None and best >= 0.55: idx.append(bi)
        rated.append({"text": line["text"], "speaker": line["speaker"], "shot": line["shot"],
                      "best": round(best, 3), "status": status})
    missing = sum(1 for r in rated if r["status"] == "缺失")
    partial = sum(1 for r in rated if r["status"] == "部分")
    order_bad = any(b <= a for a, b in zip(idx, idx[1:]))
    matched = set(idx)
    extra_chars = sum(len(t) for i, (_, _, t) in enumerate(segs) if i not in matched)
    all_chars = sum(len(t) for _, _, t in segs)
    extra_ratio = extra_chars / max(all_chars, 1)
    total = max(len(rated), 1)
    return {"rated": rated, "missing": missing, "partial": partial, "total": total,
            "extra_ratio": round(extra_ratio, 3), "order_bad": order_bad,
            "critical": ((missing / total > 0.5) and total > 1) or order_bad,
            "major": False}

def read_prompt_judge(segs, spec):
    body = spec["dialogue"] and "".join(l["text"] for l in spec["dialogue"]) or ""
    prompt_text = " ".join(s["text"] for s in spec["shots"])
    for l in spec["dialogue"]:
        prompt_text = prompt_text.replace(l["text"], " ")
    prompt_text = re.sub(r"［[^］]*］", " ", prompt_text)
    pb = norm(prompt_text)
    kept = []
    for _, _, t in segs:
        if spec["has_dialogue"] and max((difflib.SequenceMatcher(None, l["text"], t).ratio() for l in spec["dialogue"]), default=0) > 0.55:
            continue
        kept.append(t)
    text = norm("".join(kept))
    if len(text) < 12:
        return {"coverage": 0.0, "read": False}
    sh = [text[i:i + 5] for i in range(len(text) - 4)]
    hit = sum(1 for s in sh if s in pb)
    cov = hit / max(len(sh), 1)
    return {"coverage": round(cov, 3), "read": cov > 0.35}

def subtitle_judge(path):
    cap = cv2.VideoCapture(str(path))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    found, samples = 0, 0
    for i in range(6):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int((i + 0.5) * n / 6))
        ok, fr = cap.read()
        if not ok: continue
        samples += 1
        h = fr.shape[0]
        crop = fr[int(h * 0.72):, :]
        try:
            res, _ = OCR(crop)
        except Exception:
            res = None
        if res:
            ch, cw = crop.shape[:2]
            for box, txt, conf in res:
                if not (conf and conf > 0.5 and re.search(r"[\u4e00-\u9fa5]", txt) and len(txt) >= 2):
                    continue
                xs = [p[0] for p in box]; ys = [p[1] for p in box]
                bw = max(xs) - min(xs); cy = (max(ys) + min(ys)) / 2
                if bw < 0.2 * cw or cy < 0.55 * ch:
                    continue
                found += 1
                break
    cap.release()
    return {"frames": samples, "text_frames": found, "has_subtitle": found >= 3}

def face_judge(path, spec):
    if not (pathlib.Path(f"{MODELS}/yunet.onnx").exists() and pathlib.Path(f"{MODELS}/sface.onnx").exists()):
        return {"ok": False}
    det = cv2.FaceDetectorYN.create(f"{MODELS}/yunet.onnx", "", (320, 320), 0.6, 0.3, 5000)
    rec = cv2.FaceRecognizerSF.create(f"{MODELS}/sface.onnx", "")
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 24
    step = max(1, int(round(fps / 2)))
    i, frames, dup, faces_all = 0, 0, 0, []
    while True:
        ok, fr = cap.read()
        if not ok: break
        if i % step == 0:
            h, w = fr.shape[:2]
            det.setInputSize((w, h))
            _, faces = det.detect(fr)
            faces = [] if faces is None else list(faces)
            keep = []
            for f in sorted(faces, key=lambda x: float(x[-1]), reverse=True):
                if all(_iou(f, k) < 0.4 for k in keep): keep.append(f)
            frames += 1
            feats = []
            for f in keep:
                try:
                    aligned = rec.alignCrop(fr, f)
                    ft = rec.feature(aligned).flatten()
                    nn = np.linalg.norm(ft)
                    if nn > 0:
                        area = (f[2] * f[3]) / (w * h)
                        feats.append((ft / nn, area))
                except Exception:
                    continue
            for a in range(len(feats)):
                for b in range(a + 1, len(feats)):
                    if float(feats[a][0] @ feats[b][0]) > 0.55:
                        dup += 1
                        break
            faces_all.extend(feats)
        i += 1
    cap.release()
    ratio = min(dup / max(frames, 1), 1.0)
    clusters = []
    for e, area in faces_all:
        placed = False
        for c in clusters:
            if float(e @ c["mean"]) > 0.55:
                c["n"] += 1; c["area"] += area
                c["mean"] = (c["mean"] * (c["n"] - 1) + e) / c["n"]
                c["mean"] /= np.linalg.norm(c["mean"])
                placed = True; break
        if not placed: clusters.append({"mean": e, "n": 1, "area": area})
    main_need = max(3, int(frames * 0.05))
    main_clusters = [c for c in clusters if c["n"] >= main_need and c["area"] / c["n"] >= 0.008]
    return {"ok": True, "frames": frames, "dup_ratio": round(ratio, 3),
            "main_clusters": len(main_clusters), "expected": len(spec["chars"]),
            "extra": max(len(main_clusters) - len(spec["chars"]), 0)}

def _iou(a, b):
    ax, ay, aw, ah = a[:4]; bx, by, bw, bh = b[:4]
    x1 = max(ax, bx); y1 = max(ay, by)
    x2 = min(ax + aw, bx + bw); y2 = min(ay + ah, by + bh)
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    u = aw * ah + bw * bh - inter
    return inter / u if u > 0 else 0

def bw_judge(path, spec):
    if not spec["bw"]:
        return {"ok": True, "face_color_frames": 0, "color_ratio": None}
    cap = cv2.VideoCapture(str(path))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fc = 0; total = 0; color = 0
    det = cv2.FaceDetectorYN.create(f"{MODELS}/yunet.onnx", "", (320, 320), 0.6, 0.3, 5000)
    for i in range(8):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int((i + 0.5) * n / 8))
        ok, fr = cap.read()
        if not ok: continue
        total += 1
        hsv = cv2.cvtColor(fr, cv2.COLOR_BGR2HSV)
        sat = hsv[:, :, 1]
        if float(sat.mean()) > 40: color += 1
        h, w = fr.shape[:2]
        det.setInputSize((w, h))
        _, faces = det.detect(fr)
        if faces is not None and len(faces):
            f = max(faces, key=lambda x: x[2] * x[3])
            x, y, fw, fh = [int(v) for v in f[:4]]
            fs = float(sat[max(0, y):min(h, y + fh), max(0, x):min(w, x + fw)].mean())
            mask = np.ones_like(sat, bool); mask[max(0, y):min(h, y + fh), max(0, x):min(w, x + fw)] = False
            bs = float(sat[mask].mean()) if mask.any() else 0
            if fs > 35 and bs < 25: fc += 1
    cap.release()
    return {"ok": True, "face_color_frames": fc, "color_ratio": round(color / max(total, 1), 3),
            "frames": total}

def compliance_verdict(crit, major, minor):
    """只看合规 findings；质量分不参与这里。"""
    if crit or major >= 3: return "需重做"
    if major >= 1: return "建议修改"
    return "通过"

def quality_band(b):
    """画质保护线：<floor 不可用（需重做/超分）；<low 偏低（建议修改）；否则正常。"""
    if b < QUALITY_FLOOR: return "不可用"
    if b < QUALITY_LOW: return "偏低"
    return "正常"

def final_verdict(comp_v, qband):
    """合规结论 + 画质保护线；质量分不再用“总分阈值”参与。"""
    if comp_v == "需重做" or qband == "不可用": return "需重做"
    if comp_v == "建议修改" or qband == "偏低": return "建议修改"
    return "通过"

items = []
only = sorted(x.strip() for x in os.environ.get("ONLY_CASES", "").split(",") if x.strip())
constraints_dir = os.environ.get("V4_CONSTRAINTS_DIR") or ""
no_manual = (COMPLIANCE_MODE == "llm") or (os.environ.get("V4_NO_MANUAL", "").strip().lower() in ("1", "true", "yes"))
for case in sorted([p for p in ROOT.iterdir() if p.is_dir()], key=lambda p: int(p.name[1:])):
    if only and case.name not in only:
        continue
    prompt = (case / "prompt.txt").read_text(encoding="utf-8", errors="ignore")
    spec_source = "rules"
    spec = None
    if constraints_dir:
        cpath = pathlib.Path(constraints_dir) / f"{case.name}.json"
        if cpath.exists():
            artifact = json.loads(cpath.read_text(encoding="utf-8-sig"))
            spec = artifact["derived"]["v4_spec"]
            spec_source = "llm"
        else:
            print("WARN no constraint file:", cpath, flush=True)
    if spec is None:
        spec = parse_prompt(prompt, MAN.get(case.name, []))
    print("SPEC", case.name, spec["chars"], "crowd", spec["crowd"], "bw", spec["bw"],
          "sub_forbid", spec["forbid"]["subtitle"], "lines", len(spec["dialogue"]),
          "src", spec_source, flush=True)
    for v in sorted(case.glob("v*.mp4")):
        key = f"{case.name}_{v.stem}"
        if COMPLIANCE_MODE == "llm":
            # 研究轨道：自动规则不产出 verdict；只加载 LLM/VLM findings
            segs = []
            d = {"rated": [], "missing": 0, "partial": 0, "extra_ratio": None, "critical": False, "major": False}
            rd = {"coverage": 0.0, "read": False}
            sb = {"frames": 0, "text_frames": 0, "has_subtitle": False}
            fa = {"ok": False}
            bw = {"ok": True, "face_color_frames": 0, "color_ratio": None, "frames": 0}
        else:
            segs = transcribe(v)
            d = dialogue_judge(segs, spec)
            rd = read_prompt_judge(segs, spec)
            sb = subtitle_judge(v)
            fa = face_judge(v, spec)
            bw = bw_judge(v, spec)
        prev = PREV.get(key, {}).get("scores", {})
        T = prev.get("T", 0.6); S = prev.get("S", 0.6); I = prev.get("I", 0.7); A = prev.get("A", 0.6)
        B = 0.35 * T + 0.25 * S + 0.25 * I + 0.15 * A
        crit, major, minor = [], [], []
        if COMPLIANCE_MODE != "llm":
            if d["critical"]:
                crit.append({"type": "dialogue", "desc": f"台词缺失 {d['missing']} 句 / 顺序错", "time": ""})
            if rd["read"]:
                crit.append({"type": "prompt_read", "desc": f"疑似把提示词当旁白/台词念出（覆盖 {rd['coverage']}）", "time": ""})
            if spec["forbid"]["subtitle"] and sb["has_subtitle"]:
                crit.append({"type": "subtitle", "desc": "提示词要求无字幕，但检出字幕", "time": ""})
            if (not spec["has_dialogue"]) and sb["has_subtitle"] and not spec["forbid"]["subtitle"]:
                crit.append({"type": "unrequested_subtitle", "desc": "提示词未要求字幕，但检出字幕", "time": ""})
            if spec["bw"] and (bw.get("face_color_frames", 0) >= 2 or (bw.get("color_ratio") or 0) > 0.3):
                crit.append({"type": "style_bw", "desc": "要求黑白，但人物/画面出现彩色", "time": ""})
            if fa.get("ok") and not spec["crowd"]:
                if fa.get("dup_ratio", 0) > 0.05:
                    crit.append({"type": "duplicate", "desc": f"同脸同帧重复（{fa['dup_ratio']}）", "time": ""})
            if not spec["has_dialogue"] and len(norm("".join(t for _, _, t in segs))) > 12:
                crit.append({"type": "unrequested_voice", "desc": "提示词无台词，却有明显人声/旁白", "time": ""})
            if d.get("partial"):
                minor.append({"type": "dialogue_partial", "desc": f"台词部分不准（{d['partial']} 句）", "time": ""})
        sem = []
        if FINDINGS_DIR:
            fpath = pathlib.Path(FINDINGS_DIR) / f"{key}.json"
            if fpath.exists():
                sem = json.loads(fpath.read_text(encoding="utf-8-sig")).get("findings", [])
            else:
                print("WARN no semantic findings:", fpath, flush=True)
        for sf in sem:
            # 同一视频自动检测已给出 prompt_read 时，不重复叠加 LLM 版本
            if sf.get("type") == "prompt_read" and any(c.get("type") == "prompt_read" for c in crit):
                continue
            (crit if sf["level"] == "critical" else major if sf["level"] == "major" else minor).append(sf)
        for mf in ({} if no_manual else MANUAL.get(key, [])):
            (crit if mf["level"] == "critical" else major if mf["level"] == "major" else minor).append(mf)
        comp = 1 - 0.25 * len(crit) - 0.10 * len(major) - 0.03 * len(minor)
        comp = clamp(comp)
        total = B * comp
        comp_v = compliance_verdict(len(crit), len(major), len(minor))
        qband = quality_band(B)
        items.append({"case": case.name, "video": v.stem, "key": key, "spec": spec,
                      "spec_source": spec_source,
                      "mode": COMPLIANCE_MODE,
                      "dialogue": d, "read": rd, "subtitle": sb, "face": fa, "bw": bw,
                      "base": round(B, 4), "compliance": round(comp, 3),
                      "compliance_verdict": comp_v,
                      "quality_band": qband,
                      "quality_floor": QUALITY_FLOOR, "quality_low": QUALITY_LOW,
                      "total": round(total, 4), "crit": crit, "major": major, "minor": minor,
                      "verdict": final_verdict(comp_v, qband)})
        print(key, "B", round(B, 3), "comp", round(comp, 2), "total", round(total, 3),
              "comp_v", comp_v, "quality", qband, "verdict", items[-1]["verdict"],
              "crit", [c["type"] for c in crit], flush=True)

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
print("saved v4", str(OUT), flush=True)
