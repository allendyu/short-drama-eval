"""服务配置：全部来自环境变量 / .env，不把 API Key 写进代码或仓库。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

try:  # 可选依赖，缺失时仍可用系统环境变量
    from dotenv import load_dotenv
except Exception:  # pragma: no cover
    load_dotenv = None

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_env() -> None:
    if load_dotenv is None:
        return
    for p in (REPO_ROOT / ".env", Path(__file__).resolve().parent / ".env"):
        if p.exists():
            load_dotenv(p, override=False)


def _float_env(name: str, default: float | None) -> float | None:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "" or raw.strip().lower() in ("none", "null", "off"):
        return default if raw is None or raw.strip() == "" else None
    return float(raw)


def _int_env(name: str, default: int | None) -> int | None:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "" or raw.strip().lower() in ("none", "null", "off", "0"):
        return default if raw is None or raw.strip() == "" else None
    return int(raw)


def _path_env(name: str, default: Path) -> Path:
    raw = (os.environ.get(name) or "").strip()
    p = Path(raw) if raw else default
    if not p.is_absolute():
        p = REPO_ROOT / p
    return p


@dataclass
class Settings:
    base_url: str
    api_key: str
    model: str
    timeout: float = 120.0
    max_retries: int = 2
    temperature: Optional[float] = 0.1
    max_tokens: Optional[int] = 4096
    json_mode: str = "auto"  # auto | json_object | none
    repair_attempts: int = 2
    out_dir: Path = REPO_ROOT / "constraints"
    prompt_root: Path = REPO_ROOT / "data" / "prompts"

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.model and self.base_url)

    @classmethod
    def from_env(cls) -> "Settings":
        _load_env()
        json_mode = os.environ.get("OPENAI_JSON_MODE", "auto").strip().lower()
        if json_mode not in ("auto", "json_object", "none"):
            json_mode = "auto"
        out_dir = _path_env("CONSTRAINT_OUT_DIR", REPO_ROOT / "constraints")
        prompt_root = _path_env("CONSTRAINT_PROMPT_ROOT", REPO_ROOT / "data" / "prompts")
        return cls(
            base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            api_key=os.environ.get("OPENAI_API_KEY", "").strip(),
            model=os.environ.get("OPENAI_MODEL", "").strip(),
            timeout=_float_env("OPENAI_TIMEOUT", 120.0) or 120.0,
            max_retries=_int_env("OPENAI_MAX_RETRIES", 2) or 0,
            temperature=_float_env("OPENAI_TEMPERATURE", 0.1),
            max_tokens=_int_env("OPENAI_MAX_TOKENS", 4096),
            json_mode=json_mode,
            repair_attempts=_int_env("CONSTRAINT_REPAIR_ATTEMPTS", 2) or 0,
            out_dir=out_dir,
            prompt_root=prompt_root,
        )

    def public_info(self) -> dict:
        """给 /health 用：不包含 API Key。"""
        return {
            "configured": self.configured,
            "base_url": self.base_url,
            "model": self.model or None,
            "api_key_set": bool(self.api_key),
            "json_mode": self.json_mode,
            "timeout": self.timeout,
            "max_retries": self.max_retries,
            "repair_attempts": self.repair_attempts,
            "max_tokens": self.max_tokens,
            "out_dir": str(self.out_dir),
            "prompt_root": str(self.prompt_root),
        }
