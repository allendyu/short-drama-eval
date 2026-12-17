"""约束模型产物保存。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def safe_case_id(case_id: str | None, prompt_sha256: str = "") -> str:
    raw = (case_id or "").strip()
    if raw:
        s = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw).strip("._")
        if s:
            return s[:80]
    return f"prompt_{prompt_sha256[:12] or 'unknown'}"


def artifact_path(out_dir: str | Path, artifact: dict[str, Any]) -> Path:
    name = safe_case_id(artifact.get("case_id"), artifact.get("prompt_sha256", ""))
    return Path(out_dir) / f"{name}.json"


def save_artifact(artifact: dict[str, Any], out_dir: str | Path) -> Path:
    path = artifact_path(out_dir, artifact)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def load_artifact(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))
