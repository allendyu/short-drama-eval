# 数据

## 已包含：提示词

`data/prompts/c0..c9/prompt.txt` 是 10 个案例的原始提示词（UTF-8），供约束服务直接读取：

```bash
python -m constraint_service build-all --data-root data/prompts
```

`data/semantic_focus.json` 是 VLM/LLM 约束级判定的重点约束配置（案例 → 约束 id / 核验策略 / 参考图）。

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
  refs/             # 约束级判定用的参考图：refs/cX/ref1.jpg..（按 ref_manifest 映射）
  wav/              # v4 抽出的 16k wav 与 a_cX_vY.asr.json ASR 缓存
```

- `v*.mp4`：5–15 秒成片；脚本按 `v` 后数字排序。
- v4 的 `I`（参考相似度）来自 `assets/correct_scores.json` 中预先算好的结果；`ref_manifest.json` 用于解析参考图命名；**VLM/LLM 约束级判定**（`constraint_service judge`）会读取 `refs/` 里的参考图。
- 约束模型服务（`build-all`）只需要提示词；约束级判定（`judge`）需要视频、`wav/*.asr.json` 与可选参考图。
