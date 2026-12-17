"""FastAPI 服务：OpenAI 协议 + API Key，一提示词一约束模型。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from . import __version__
from .builder import ConstraintBuildError, ConstraintBuilder, format_validation_errors, validate_semantics
from .config import Settings
from .derive import derive_all
from .llm import LLMConfigError, LLMError, LLMHTTPError
from .schemas import ConstraintModel

app = FastAPI(
    title="Short Drama Constraint Service",
    version=__version__,
    description="把每条短剧提示词编译成独立的约束模型（OpenAI 协议 / API Key）。",
)


class BuildRequest(BaseModel):
    prompt: str = Field(min_length=2, description="提示词原文")
    case_id: str | None = Field(default=None, description="案例 id，如 c0；不提供时用 prompt 哈希命名")
    model: str | None = Field(default=None, description="可选：覆盖 OPENAI_MODEL")
    save: bool = Field(default=True, description="是否保存到 CONSTRAINT_OUT_DIR")
    repair_attempts: int | None = Field(default=None, ge=0, le=5, description="校验失败后的自动修复次数")


class BuildCaseRequest(BaseModel):
    case_id: str = Field(min_length=1)
    prompt: str | None = Field(default=None, description="不提供则读取 CONSTRAINT_PROMPT_ROOT/<case_id>/prompt.txt")
    model: str | None = None
    save: bool = True
    repair_attempts: int | None = Field(default=None, ge=0, le=5)


class ValidateRequest(BaseModel):
    prompt: str = Field(min_length=2)
    constraint_model: dict[str, Any]


def _settings() -> Settings:
    return Settings.from_env()


@app.get("/")
def root() -> dict[str, Any]:
    return {
        "service": "short-drama-constraint-service",
        "version": __version__,
        "docs": "/docs",
        "health": "/health",
        "endpoints": ["/v1/constraints/build", "/v1/constraints/build-case", "/v1/constraints/validate", "/v1/schema"],
    }


@app.get("/health")
def health() -> dict[str, Any]:
    s = _settings()
    return {"status": "ok", "service": "short-drama-constraint-service", "version": __version__, **s.public_info()}


@app.get("/v1/schema")
def schema() -> dict[str, Any]:
    return {
        "envelope": "constraint_model",
        "json_schema": ConstraintModel.model_json_schema(),
        "notes": {
            "top_level": ["schema_version", "summary", "content_type", "crowd_allowed", "shots", "constraints", "ambiguities", "confidence"],
            "kinds": ["must", "forbid", "style", "dialogue"],
            "example": "见 constraint_service/README.md",
        },
    }


@app.post("/v1/constraints/build")
def build(req: BuildRequest) -> dict[str, Any]:
    settings = _settings()
    builder = ConstraintBuilder(settings)
    return builder.build(
        req.prompt,
        case_id=req.case_id,
        model=req.model,
        repair_attempts=req.repair_attempts,
        save=req.save,
    )


@app.post("/v1/constraints/build-case")
def build_case(req: BuildCaseRequest) -> dict[str, Any]:
    settings = _settings()
    prompt = req.prompt
    if prompt is None:
        path = Path(settings.prompt_root) / req.case_id / "prompt.txt"
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"找不到提示词文件：{path}")
        prompt = path.read_text(encoding="utf-8", errors="ignore")
    builder = ConstraintBuilder(settings)
    return builder.build(
        prompt,
        case_id=req.case_id,
        model=req.model,
        repair_attempts=req.repair_attempts,
        save=req.save,
    )


@app.post("/v1/constraints/validate")
def validate(req: ValidateRequest) -> dict[str, Any]:
    try:
        model = ConstraintModel.model_validate(req.constraint_model)
    except ValidationError as e:
        return {"valid": False, "errors": format_validation_errors(e), "warnings": [], "derived": None}
    errors, warnings = validate_semantics(model, req.prompt)
    derived = derive_all(model, req.prompt) if not errors else None
    return {"valid": not errors, "errors": errors, "warnings": warnings, "derived": derived}


@app.exception_handler(LLMConfigError)
async def _llm_config_handler(request: Request, exc: LLMConfigError) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"ok": False, "error": "llm_not_configured", "detail": str(exc)},
    )


@app.exception_handler(ConstraintBuildError)
async def _build_error_handler(request: Request, exc: ConstraintBuildError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "ok": False,
            "error": "constraint_validation_failed",
            "detail": str(exc),
            "errors": exc.errors,
            "attempts": exc.attempts,
            "usage": exc.usage,
        },
    )


@app.exception_handler(LLMHTTPError)
async def _http_error_handler(request: Request, exc: LLMHTTPError) -> JSONResponse:
    return JSONResponse(
        status_code=502,
        content={"ok": False, "error": "llm_http_error", "status": exc.status, "detail": exc.body[:500]},
    )


@app.exception_handler(LLMError)
async def _llm_error_handler(request: Request, exc: LLMError) -> JSONResponse:
    return JSONResponse(
        status_code=502,
        content={"ok": False, "error": "llm_error", "detail": str(exc)},
    )
