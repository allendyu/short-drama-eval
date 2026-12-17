# 模型

v4 使用两个 OpenCV Zoo 模型：

| 文件 | 用途 | 大小 | SHA256 |
|---|---|---|---|
| `yunet.onnx` | 人脸检测（`cv2.FaceDetectorYN`） | 232,589 B | `8f2383e4...2552fa4` |
| `sface.onnx` | 人脸识别/同脸判断（`cv2.FaceRecognizerSF`） | 38,696,353 B | `0ba9fbfa...c34e79` |

下载（自动校验哈希）：

```bash
python code/download_models.py
```

已知坑：

- OpenCV 在 Windows 上不能读取中文路径的 ONNX；`code/v4_score.py` 会自动把模型复制到 `%TEMP%\v4_models`；
- HuggingFace 上的 `opencv/opencv_zoo` 仓库同名文件与 GitHub LFS 哈希不一致（下载后 ONNX 解析失败），请使用 `ytfeng/opencv_zoo` 或 GitHub media 源，脚本会校验 SHA256。
