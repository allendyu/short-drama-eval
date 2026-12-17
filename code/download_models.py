#!/usr/bin/env python3
"""下载并校验 v4 需要的两个 OpenCV Zoo 模型：YuNet + SFace。

用法：
    python code/download_models.py            # 下载到仓库根目录 models/
    python code/download_models.py --out models

说明：
- 直接访问 GitHub / HuggingFace 都可能不稳定，脚本会依次尝试候选源；
- 某些镜像（如 HF 上的 opencv/opencv_zoo）虽然文件名和大小一致，但内容损坏，
  所以这里强制校验 SHA256，只有哈希正确才会落盘。
"""
import argparse
import hashlib
import pathlib
import sys
import urllib.request

MODELS = [
    {
        "name": "yunet.onnx",
        "size": 232589,
        "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
        "urls": [
            "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
            "https://hf-mirror.com/ytfeng/opencv_zoo/resolve/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
            "https://huggingface.co/ytfeng/opencv_zoo/resolve/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        ],
    },
    {
        "name": "sface.onnx",
        "size": 38696353,
        "sha256": "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
        "urls": [
            "https://hf-mirror.com/ytfeng/opencv_zoo/resolve/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
            "https://huggingface.co/ytfeng/opencv_zoo/resolve/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
            "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        ],
    },
]


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check(path, spec):
    if not path.exists():
        return False, "missing"
    size = path.stat().st_size
    if size != spec["size"]:
        return False, f"size {size} != {spec['size']}"
    digest = sha256_of(path)
    if digest != spec["sha256"]:
        return False, f"sha256 mismatch ({digest[:12]}...)"
    return True, "ok"


def download_one(spec, outdir, force=False):
    path = outdir / spec["name"]
    if not force:
        ok, reason = check(path, spec)
        if ok:
            print(f"[skip] {spec['name']} already valid ({reason})")
            return True
        if path.exists():
            print(f"[warn] {spec['name']} invalid ({reason}), re-downloading")
    for url in spec["urls"]:
        tmp = path.with_suffix(path.suffix + ".part")
        print(f"[get ] {spec['name']} <- {url}")
        try:
            with urllib.request.urlopen(url, timeout=120) as resp, open(tmp, "wb") as f:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
        except Exception as e:  # noqa: BLE001
            print(f"       failed: {e}")
            if tmp.exists():
                tmp.unlink()
            continue
        ok, reason = check(tmp, spec)
        if not ok:
            print(f"       rejected: {reason}")
            tmp.unlink()
            continue
        tmp.replace(path)
        print(f"[ok  ] {spec['name']} sha256={spec['sha256'][:12]}...")
        return True
    return False


def main():
    repo = pathlib.Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(repo / "models"))
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    outdir = pathlib.Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    ok = True
    for spec in MODELS:
        ok = download_one(spec, outdir, force=args.force) and ok
    if not ok:
        print("模型下载失败：请检查网络，或手动从 OpenCV Zoo 获取并校验哈希。", file=sys.stderr)
        sys.exit(1)
    print("all models ready in", outdir)


if __name__ == "__main__":
    main()
