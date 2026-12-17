# 数据

## 已包含：提示词

`data/prompts/c0..c9/prompt.txt` 是 10 个案例的原始提示词（UTF-8），供约束服务直接读取：

```bash
python -m constraint_service build-all --data-root data/prompts
```

## 不包含：原始视频与模型

本仓库不包含 10 个案例的 21 条原始视频（私有批次）和三个 ONNX 模型。

运行 v4 评分脚本时，请按下面布局自行放置：

```
<repo>/
  duanju/
    c0/
      prompt.txt
      v1.mp4
      v2.mp4
      ...
    ...
    c9/
  models/
    yunet.onnx      # python code/download_models.py 下载并校验
    sface.onnx
  code/
    assets/         # correct_scores.json / ref_manifest.json / manual_findings.json
```

- `v*.mp4`：5–15 秒成片；脚本按 `v` 后数字排序。
- 参考图**不参与 v4 评分**：`I`（参考相似度）来自 `assets/correct_scores.json` 中预先算好的结果；`ref_manifest.json` 只用于解析参考图命名。
- 约束服务（`constraint_service/`）只需要提示词，不需要视频。
