"""ModelFlow AI — Hardened FastAPI Python Execution Backend.

Defense-in-depth note: AST filtering and restricted Python builtins are NOT a
standalone security boundary for arbitrary untrusted code. For multi-tenant
public execution, run this service behind OS-level isolation (e.g., nsjail,
bubblewrap, gVisor, or separate secret-free worker containers with no network).
"""

from __future__ import annotations

import hmac
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent.parent
SDK_DIR = BASE_DIR / "modelflow_sdk"
RUNNER_SCRIPT = SDK_DIR / "sandbox_runner.py"
INSPECTOR_SCRIPT = SDK_DIR / "ast_inspector.py"

MIN_SECRET_LENGTH = 32
ENGINE_SECRET = os.environ.get("FASTAPI_ENGINE_SECRET", "")
ALLOW_INSECURE_LOCAL_DEV = os.environ.get("ALLOW_INSECURE_LOCAL_DEV", "").lower() == "true"
# Hard server-side kill switch: disabled by default until OS-level isolation is deployed
PYTHON_EXECUTION_ENABLED = os.environ.get("PYTHON_EXECUTION_ENABLED", "false").lower() == "true"
EXECUTION_DISABLED_MESSAGE = (
    "Python execution is temporarily unavailable while secure execution infrastructure is being configured."
)

EXECUTION_TIMEOUT_SEC = max(1, min(15, int(os.environ.get("EXECUTION_TIMEOUT_SEC", "5"))))
MEMORY_LIMIT_MB = max(128, min(2048, int(os.environ.get("MEMORY_LIMIT_MB", "512"))))
MAX_CONCURRENT_EXECUTIONS = max(1, min(16, int(os.environ.get("MAX_CONCURRENT_EXECUTIONS", "2"))))
MAX_CODE_CHARS = 60_000

MODELS_ROOT = Path(os.environ.get("MODELS_DIR", "/var/lib/modelflow/models")).resolve()
ALLOWED_MODEL_EXTS = {".pkl", ".joblib", ".h5", ".keras", ".onnx"}
SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")

# Enforce bounded concurrent subprocess executions to protect small hosts (e.g. 512MB RAM)
_EXEC_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_EXECUTIONS)


def _validate_secret_config() -> bool:
    return len(ENGINE_SECRET) >= MIN_SECRET_LENGTH


app = FastAPI(
    title="ModelFlow AI Execution Engine",
    version="1.1.0",
    description="Hardened FastAPI backend for isolated modelflow Python execution.",
)

allowed_origins = [
    o.strip()
    for o in os.environ.get("ALLOWED_ORIGINS", "").split(",")
    if o.strip()
]
if allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-ModelFlow-Engine-Key", "Authorization"],
    )


class ComponentSpec(BaseModel):
    type: str = Field(..., max_length=40)
    label: str = Field(..., max_length=120)
    defaultValue: Any = None
    min: Optional[float] = None
    max: Optional[float] = None
    step: Optional[float] = None
    lines: Optional[int] = None
    placeholder: Optional[str] = None
    choices: Optional[List[str]] = None
    fileTypes: Optional[List[str]] = None


class ModelRef(BaseModel):
    ownerId: str = Field(..., min_length=1, max_length=128)
    projectId: str = Field(..., min_length=1, max_length=128)
    modelId: str = Field(..., min_length=1, max_length=128)
    extension: str = Field(..., min_length=2, max_length=12)


class ExecuteRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=MAX_CODE_CHARS)
    inputs: List[Any] = Field(default_factory=list, max_length=32)
    inputSpecs: List[ComponentSpec] = Field(default_factory=list, max_length=32)
    outputSpecs: List[ComponentSpec] = Field(default_factory=list, max_length=16)
    modelRef: Optional[ModelRef] = None
    isPublicDemo: bool = False


class InspectRequest(BaseModel):
    code: str = Field(..., max_length=MAX_CODE_CHARS)


def verify_engine_key(provided: Optional[str]) -> None:
    """Fail-closed constant-time engine authentication."""
    if not _validate_secret_config():
        if ALLOW_INSECURE_LOCAL_DEV and not ENGINE_SECRET:
            return
        raise HTTPException(
            status_code=503,
            detail="Execution engine authentication is not securely configured (secret must be at least 32 characters).",
        )
    if not provided or not hmac.compare_digest(
        provided.encode("utf-8"), ENGINE_SECRET.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="Invalid execution engine key.")


def resolve_scoped_model_path(model_ref: Optional[ModelRef], is_public_demo: bool) -> Optional[str]:
    """Resolve a model strictly inside MODELS_ROOT/<ownerId>/<projectId>/<modelId><ext>."""
    if model_ref is None:
        return None
    if is_public_demo:
        raise HTTPException(
            status_code=403,
            detail="Model artifact loading is disabled for public untrusted demo executions.",
        )

    ext = model_ref.extension.lower()
    if ext not in ALLOWED_MODEL_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported model extension '{ext}'.")
    if ext in (".pkl", ".joblib"):
        # Pickle/joblib deserialization executes arbitrary Python bytecode and is unconditionally disabled.
        raise HTTPException(
            status_code=403,
            detail=f"Loading {ext} models is disabled because pickle deserialization executes arbitrary code.",
        )

    for ident in (model_ref.ownerId, model_ref.projectId, model_ref.modelId):
        if not SAFE_ID_RE.match(ident):
            raise HTTPException(status_code=400, detail="Invalid model reference identifier.")

    if not MODELS_ROOT.exists() or MODELS_ROOT.is_symlink():
        raise HTTPException(status_code=404, detail="Model storage directory is unavailable on this engine.")

    owner_dir = MODELS_ROOT / model_ref.ownerId
    project_dir = owner_dir / model_ref.projectId
    candidate = project_dir / f"{model_ref.modelId}{ext}"

    # Reject symlinks at every path segment
    for segment in (owner_dir, project_dir, candidate):
        if segment.is_symlink():
            raise HTTPException(status_code=400, detail="Symlinks are not permitted in model storage paths.")

    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Requested model artifact was not found on this engine.") from exc

    if not resolved.is_relative_to(MODELS_ROOT) or not resolved.is_file():
        raise HTTPException(status_code=400, detail="Model path escapes approved storage directory.")

    return str(resolved)


def installed_packages() -> Dict[str, bool]:
    pkgs = [
        "numpy", "pandas", "sklearn", "scipy", "joblib",
        "torch", "tensorflow", "keras", "xgboost", "onnxruntime",
        "PIL", "matplotlib", "fastapi", "uvicorn",
    ]
    return {p: bool(importlib.util.find_spec(p)) for p in pkgs}


def _kill_process_group(proc: subprocess.Popen[str]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def run_isolated(script_path: Path, payload: Dict[str, Any], timeout_sec: int) -> Dict[str, Any]:
    if not script_path.is_file():
        return {"ok": False, "engine": "fastapi-engine", "errorType": "RunnerMissing", "error": f"Missing runner: {script_path.name}"}

    with tempfile.TemporaryDirectory(prefix="mf_fastapi_") as work_dir:
        # Strictly strip all server environment variables so secrets never leak to child processes
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "HOME": work_dir,
            "TMPDIR": work_dir,
        }
        start = time.perf_counter()
        proc: Optional[subprocess.Popen[str]] = None
        try:
            proc = subprocess.Popen(
                [sys.executable, "-I", str(script_path)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=work_dir,
                env=env,
                start_new_session=True,
                close_fds=True,
            )
            raw_out, raw_err = proc.communicate(input=json.dumps(payload), timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            if proc is not None:
                _kill_process_group(proc)
                try:
                    proc.communicate(timeout=2)
                except Exception:
                    pass
            return {
                "ok": False,
                "engine": "fastapi-engine",
                "errorType": "TimeoutError",
                "error": f"Execution exceeded the {timeout_sec}s time limit.",
                "durationMs": round((time.perf_counter() - start) * 1000, 2),
            }
        except Exception as exc:
            if proc is not None:
                _kill_process_group(proc)
            return {
                "ok": False,
                "engine": "fastapi-engine",
                "errorType": "RunnerError",
                "error": f"Failed to execute runner: {type(exc).__name__}",
                "durationMs": round((time.perf_counter() - start) * 1000, 2),
            }

        trimmed = (raw_out or "").strip()
        if not trimmed:
            return {
                "ok": False,
                "engine": "fastapi-engine",
                "errorType": "ExecutionError",
                "error": (raw_err or "").strip()[:1000] or f"Process exited with code {proc.returncode}.",
                "durationMs": round((time.perf_counter() - start) * 1000, 2),
            }
        try:
            return json.loads(trimmed)
        except json.JSONDecodeError:
            return {
                "ok": False,
                "engine": "fastapi-engine",
                "errorType": "ParseError",
                "error": ((raw_err or trimmed)[:1000]),
                "durationMs": round((time.perf_counter() - start) * 1000, 2),
            }


@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "ok": True,
        "engine": "fastapi-engine",
        "executionEnabled": PYTHON_EXECUTION_ENABLED,
        "authConfigured": _validate_secret_config(),
        "pythonVersion": f"Python {sys.version.split()[0]}",
        "packages": installed_packages(),
        "executionTimeoutSec": EXECUTION_TIMEOUT_SEC,
        "memoryLimitMb": MEMORY_LIMIT_MB,
        "maxConcurrentExecutions": MAX_CONCURRENT_EXECUTIONS,
        "pickleEnabled": False,
    }


@app.post("/api/inspect")
def inspect_code(
    req: InspectRequest,
    x_modelflow_engine_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    verify_engine_key(x_modelflow_engine_key)
    acquired = _EXEC_SEMAPHORE.acquire(timeout=1.0)
    if not acquired:
        raise HTTPException(status_code=429, detail="Execution engine is busy. Please retry shortly.")
    try:
        return run_isolated(INSPECTOR_SCRIPT, {"code": req.code}, timeout_sec=3)
    finally:
        _EXEC_SEMAPHORE.release()


@app.post("/api/execute")
def execute_code(
    req: ExecuteRequest,
    _request: Request,
    x_modelflow_engine_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    if not PYTHON_EXECUTION_ENABLED:
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "engine": "fastapi-engine",
                "executionEnabled": False,
                "errorType": "ExecutionDisabled",
                "error": EXECUTION_DISABLED_MESSAGE,
            },
        )
    verify_engine_key(x_modelflow_engine_key)

    resolved_model_path = resolve_scoped_model_path(req.modelRef, is_public_demo=req.isPublicDemo)
    acquired = _EXEC_SEMAPHORE.acquire(timeout=2.0)
    if not acquired:
        raise HTTPException(
            status_code=429,
            detail="Execution engine concurrency limit reached. Please retry in a moment.",
        )
    try:
        payload = {
            "code": req.code,
            "inputs": req.inputs,
            "inputSpecs": [s.model_dump() for s in req.inputSpecs],
            "outputSpecs": [s.model_dump() for s in req.outputSpecs],
            "modelPath": resolved_model_path,
            "modelsRoot": str(MODELS_ROOT),
            "allowModelLoading": not req.isPublicDemo,
            "allowPickle": False,
            "timeoutSec": EXECUTION_TIMEOUT_SEC,
            "memoryMb": MEMORY_LIMIT_MB,
            "engine": "fastapi-engine",
        }
        result = run_isolated(RUNNER_SCRIPT, payload, timeout_sec=EXECUTION_TIMEOUT_SEC)
    finally:
        _EXEC_SEMAPHORE.release()

    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result
