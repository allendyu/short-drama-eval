# 数据与模型不随仓库分发；以下为本地运行所需布局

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

- `prompt.txt`：UTF-8，原始提示词（角色、分镜、台词、风格、禁止项）。
- `v*.mp4`：5–15 秒成片；脚本按 `v` 后数字排序。
- 参考图**不参与 v4 评分**：`I`（参考相似度）来自 `assets/correct_scores.json` 中预先算好的结果；`ref_manifest.json` 只用于解析参考图命名。
- 本项目使用的 10 个案例 / 21 条成片为私有批次，未随仓库上传。
