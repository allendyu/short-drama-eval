import pathlib, subprocess, os

setup = r'''#!/bin/bash
set -euxo pipefail
echo "V4 START $(date)"
cd /content

if [ ! -x /content/mm/bin/micromamba ]; then
  curl -Ls https://micro.mamba.pm/api/micromamba/linux-64/latest -o /content/mm.tar.bz2
  mkdir -p /content/mm
  tar -xvjf /content/mm.tar.bz2 -C /content/mm bin/micromamba
fi
export MAMBA_ROOT_PREFIX=/content/mm
/content/mm/bin/micromamba create -y -p /content/venv4 -c conda-forge python=3.10
/content/venv4/bin/python -m pip install -U pip wheel
/content/venv4/bin/pip install numpy==1.26.4 opencv-python==4.10.0.84 faster-whisper rapidocr_onnxruntime soundfile librosa

mkdir -p /content/models
curl -sL https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx -o /content/models/yunet.onnx || true
curl -sL https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx -o /content/models/sface.onnx || true
ls -l /content/models

/content/venv4/bin/python -c "import cv2, numpy, faster_whisper, rapidocr_onnxruntime; print('VERIFY', cv2.__version__, numpy.__version__)"
echo "V4 DONE $(date)"
'''
pathlib.Path("/content/setup_v4.sh").write_text(setup)
os.chmod("/content/setup_v4.sh", 0o755)
log = open("/content/setup_v4.log", "w")
p = subprocess.Popen(["bash", "/content/setup_v4.sh"], stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
print("pid", p.pid, flush=True)
