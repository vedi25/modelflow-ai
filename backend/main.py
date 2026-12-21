"""ModelFlow AI — FastAPI Execution Gateway (E2B Code Interpreter).

All user Python execution is routed through ephemeral E2B Firecracker microVM
sandboxes (backend/e2b_runner.py). Arbitrary user Python is NEVER executed
inside this FastAPI application process.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.e2b_runner import (
    ALLOWED_PACKAGES,
    AUDIO_SERIALIZATION_SUPPORTED,
    AUDIO_UPLOAD_BYTES_SUPPORTED,
    DEFAULT_SANDBOX_PACKAGES,
    FILE_UPLOAD_BYTES_SUPPORTED,
    IMAGE_SERIALIZATION_SUPPORTED,
    IMAGE_UPLOAD_BYTES_SUPPORTED,
    INTERFACE_METADATA_SUPPORTED,
    PDF_TEXT_EXTRACTION_SUPPORTED,
    RUNNER_VERSION,
    execute_in_e2b,
    is_e2b_api_key_configured,
    is_e2b_sdk_installed,
    run_e2b_health_probe,
)

BASE_DIR = Path(__file__).resolve().parent.parent
SDK_DIR = BASE_DIR / "modelflow_sdk"
INSPECTOR_SCRIPT = SDK_DIR / "ast_inspector.py"

MIN_SECRET_LENGTH = 32
ENGINE_SECRET = os.environ.get("FASTAPI_ENGINE_SECRET", "")
ALLOW_INSECURE_LOCAL_DEV = os.environ.get("ALLOW_INSECURE_LOCAL_DEV", "").lower() == "true"

# Safe default: disabled until E2B_API_KEY is configured and verified on the backend
PYTHON_EXECUTION_ENABLED = os.environ.get("PYTHON_EXECUTION_ENABLED", "false").lower() == "true"

EXECUTION_TIMEOUT_SEC = max(5, min(60, int(os.environ.get("EXECUTION_TIMEOUT_SEC", "15"))))
MEMORY_LIMIT_MB = max(128, min(4096, int(os.environ.get("MEMORY_LIMIT_MB", "512"))))
MAX_CONCURRENT_EXECUTIONS = max(1, min(16, int(os.environ.get("MAX_CONCURRENT_EXECUTIONS", "2"))))
MAX_CODE_CHARS = 60_000

SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")
_EXEC_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_EXECUTIONS)


E2B_VERIFY_ON_STARTUP = os.environ.get("E2B_VERIFY_ON_STARTUP", "true").lower() == "true"
E2B_PROBE_FAILURE_COOLDOWN_SEC = 60

_PROBE_LOCK = threading.Lock()
_E2B_PROBE_STATE: Dict[str, Any] = {
    "status": "unchecked",  # "unchecked" | "passed" | "failed"
    "verified": False,
    "checkedAt": None,
    "durationMs": None,
    "errorType": None,
    "error": None,
    "pypdfAvailable": None,
    "pypdfVersion": None,
    "pypdfError": None,
}


def _update_probe_state(
    status: str,
    duration_ms: Optional[float] = None,
    error_type: Optional[str] = None,
    error: Optional[str] = None,
    pypdf_available: Optional[bool] = None,
    pypdf_version: Optional[str] = None,
    pypdf_error: Optional[str] = None,
) -> Dict[str, Any]:
    with _PROBE_LOCK:
        _E2B_PROBE_STATE["status"] = status
        _E2B_PROBE_STATE["verified"] = status == "passed"
        _E2B_PROBE_STATE["checkedAt"] = time.time()
        _E2B_PROBE_STATE["durationMs"] = duration_ms
        _E2B_PROBE_STATE["errorType"] = error_type
        _E2B_PROBE_STATE["error"] = error[:300] if isinstance(error, str) else None
        if pypdf_available is not None:
            _E2B_PROBE_STATE["pypdfAvailable"] = bool(pypdf_available)
            _E2B_PROBE_STATE["pypdfVersion"] = pypdf_version[:40] if isinstance(pypdf_version, str) else None
            _E2B_PROBE_STATE["pypdfError"] = pypdf_error[:300] if isinstance(pypdf_error, str) else None
        return dict(_E2B_PROBE_STATE)


def _get_probe_snapshot() -> Dict[str, Any]:
    with _PROBE_LOCK:
        return dict(_E2B_PROBE_STATE)


def _run_and_record_probe() -> Dict[str, Any]:
    res = run_e2b_health_probe(timeout_sec=min(15, EXECUTION_TIMEOUT_SEC))
    if res.get("ok") and res.get("verified"):
        state = _update_probe_state(
            "passed",
            duration_ms=res.get("durationMs"),
            pypdf_available=res.get("pypdfAvailable"),
            pypdf_version=res.get("pypdfVersion"),
            pypdf_error=res.get("pypdfError"),
        )
    else:
        state = _update_probe_state(
            "failed",
            duration_ms=res.get("durationMs"),
            error_type=res.get("errorType"),
            error=res.get("error"),
            pypdf_available=False if res.get("pypdfAvailable") is False else None,
            pypdf_version=None,
            pypdf_error=res.get("pypdfError"),
        )
    return {**res, "probe": state}


def _validate_secret_config() -> bool:
    return len(ENGINE_SECRET) >= MIN_SECRET_LENGTH


def _is_e2b_ready() -> bool:
    return is_e2b_sdk_installed() and is_e2b_api_key_configured()


@asynccontextmanager
async def _lifespan(_app: Any):
    if PYTHON_EXECUTION_ENABLED and E2B_VERIFY_ON_STARTUP and _is_e2b_ready():
        threading.Thread(target=_run_and_record_probe, name="e2b-startup-probe", daemon=True).start()
    yield


app = FastAPI(
    title="ModelFlow AI Execution Engine",
    version=RUNNER_VERSION,
    description="FastAPI gateway for isolated Python execution via E2B Code Interpreter sandboxes.",
    lifespan=_lifespan,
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


class ExecuteRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=MAX_CODE_CHARS)
    inputs: List[Any] = Field(default_factory=list, max_length=32)
    inputSpecs: List[ComponentSpec] = Field(default_factory=list, max_length=32)
    outputSpecs: List[ComponentSpec] = Field(default_factory=list, max_length=16)
    packages: List[str] = Field(default_factory=list, max_length=8)
    executionMode: Literal["interface", "script"] = "interface"
    userScope: Optional[str] = Field(default=None, max_length=128)
    isPublicDemo: bool = False


class InspectRequest(BaseModel):
    code: str = Field(..., max_length=MAX_CODE_CHARS)


def verify_engine_key(provided: Optional[str]) -> None:
    """Fail-closed constant-time authentication between Express and FastAPI."""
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


def _hash_user_scope(raw_scope: Optional[str]) -> str:
    """Derive an opaque per-user scope tag without placing raw UIDs/PII in sandbox metadata."""
    if not raw_scope or not SAFE_ID_RE.match(raw_scope):
        return "anonymous"
    return hashlib.sha256(raw_scope.encode("utf-8")).hexdigest()[:16]


def _run_ast_inspector(code: str) -> Dict[str, Any]:
    """Run static AST inspection (never executes user code)."""
    if not INSPECTOR_SCRIPT.is_file():
        return {"ok": False, "errorType": "InspectorMissing", "error": "AST inspector script missing."}

    with tempfile.TemporaryDirectory(prefix="mf_inspect_") as work_dir:
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "HOME": work_dir,
            "TMPDIR": work_dir,
        }
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(INSPECTOR_SCRIPT)],
                input=json.dumps({"code": code}),
                text=True,
                capture_output=True,
                cwd=work_dir,
                env=env,
                timeout=3,
            )
            trimmed = (proc.stdout or "").strip()
            return json.loads(trimmed) if trimmed else {"ok": False, "error": (proc.stderr or "Empty inspector output.")[:500]}
        except subprocess.TimeoutExpired:
            return {"ok": False, "errorType": "TimeoutError", "error": "AST inspection timed out."}
        except Exception as exc:
            return {"ok": False, "errorType": "InspectorError", "error": f"AST inspection failed: {type(exc).__name__}"}


@app.get("/health")
def health() -> Dict[str, Any]:
    sdk_installed = is_e2b_sdk_installed()
    api_key_set = is_e2b_api_key_configured()
    probe = _get_probe_snapshot()
    probe_blocking = probe["status"] == "failed"
    return {
        "ok": True,
        "engine": "e2b",
        "executionEnabled": PYTHON_EXECUTION_ENABLED,
        "e2bSdkInstalled": sdk_installed,
        "e2bConfigured": api_key_set,
        "e2bProbeStatus": probe["status"],
        "e2bProbeVerified": bool(probe["verified"]),
        "e2bProbeCheckedAt": probe["checkedAt"],
        "e2bProbeDurationMs": probe["durationMs"],
        "e2bProbeError": probe["error"],
        "e2bReady": PYTHON_EXECUTION_ENABLED and sdk_installed and api_key_set and not probe_blocking,
        "runnerVersion": RUNNER_VERSION,
        "interfaceMetadataSupported": INTERFACE_METADATA_SUPPORTED,
        "imageSerializationSupported": IMAGE_SERIALIZATION_SUPPORTED,
        "audioSerializationSupported": AUDIO_SERIALIZATION_SUPPORTED,
        "audioUploadBytesSupported": AUDIO_UPLOAD_BYTES_SUPPORTED,
        "imageUploadBytesSupported": IMAGE_UPLOAD_BYTES_SUPPORTED,
        "fileUploadBytesSupported": FILE_UPLOAD_BYTES_SUPPORTED,
        "pdfTextExtractionSupported": PDF_TEXT_EXTRACTION_SUPPORTED,
        "defaultSandboxPackages": sorted(DEFAULT_SANDBOX_PACKAGES),
        "e2bProbePypdfAvailable": probe["pypdfAvailable"],
        "e2bProbePypdfVersion": probe["pypdfVersion"],
        "e2bProbePypdfError": probe["pypdfError"],
        "authConfigured": _validate_secret_config(),
        "pythonVersion": f"Python {sys.version.split()[0]}",
        "allowedPackages": sorted(ALLOWED_PACKAGES),
        "packages": {
            "e2b_code_interpreter": sdk_installed,
            "fastapi": bool(importlib.util.find_spec("fastapi")),
            "uvicorn": bool(importlib.util.find_spec("uvicorn")),
        },
        "executionTimeoutSec": EXECUTION_TIMEOUT_SEC,
        "memoryLimitMb": MEMORY_LIMIT_MB,
        "maxConcurrentExecutions": MAX_CONCURRENT_EXECUTIONS,
        "pickleEnabled": False,
    }


@app.post("/api/health/e2b-probe")
def probe_e2b_health(
    x_modelflow_engine_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    verify_engine_key(x_modelflow_engine_key)
    acquired = _EXEC_SEMAPHORE.acquire(timeout=1.5)
    if not acquired:
        raise HTTPException(status_code=429, detail="Execution engine is busy. Please retry shortly.")
    try:
        result = _run_and_record_probe()
    finally:
        _EXEC_SEMAPHORE.release()
    if not result.get("ok"):
        raise HTTPException(status_code=503, detail=result)
    return result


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
        return _run_ast_inspector(req.code)
    finally:
        _EXEC_SEMAPHORE.release()


@app.post("/api/execute")
def execute_code(
    req: ExecuteRequest,
    _request: Request,
    x_modelflow_engine_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    # Fail closed if the execution flag is disabled
    if not PYTHON_EXECUTION_ENABLED:
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "engine": "e2b",
                "executionEnabled": False,
                "e2bConfigured": is_e2b_api_key_configured(),
                "errorType": "ExecutionDisabled",
                "error": "E2B Python execution is currently disabled. Set PYTHON_EXECUTION_ENABLED=true after configuring E2B_API_KEY on the backend.",
            },
        )

    verify_engine_key(x_modelflow_engine_key)

    # Fail closed if E2B SDK or E2B_API_KEY is missing
    if not _is_e2b_ready():
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "engine": "e2b",
                "executionEnabled": PYTHON_EXECUTION_ENABLED,
                "e2bConfigured": is_e2b_api_key_configured(),
                "e2bSdkInstalled": is_e2b_sdk_installed(),
                "errorType": "E2BNotConfigured",
                "error": "E2B sandbox execution is not configured on the backend. Add E2B_API_KEY in Render environment settings.",
            },
        )

    # Fail closed if the most recent E2B health probe failed within cooldown
    probe = _get_probe_snapshot()
    if (
        probe["status"] == "failed"
        and probe["checkedAt"] is not None
        and (time.time() - float(probe["checkedAt"])) < E2B_PROBE_FAILURE_COOLDOWN_SEC
    ):
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "engine": "e2b",
                "executionEnabled": PYTHON_EXECUTION_ENABLED,
                "e2bConfigured": is_e2b_api_key_configured(),
                "e2bSdkInstalled": is_e2b_sdk_installed(),
                "errorType": "E2BServiceUnavailable",
                "error": probe["error"] or "E2B sandbox health check failed. Execution is temporarily paused.",
            },
        )

    acquired = _EXEC_SEMAPHORE.acquire(timeout=2.0)
    if not acquired:
        raise HTTPException(
            status_code=429,
            detail={
                "ok": False,
                "engine": "e2b",
                "errorType": "ConcurrencyLimit",
                "error": "Execution concurrency limit reached. Please retry in a moment.",
            },
        )

    try:
        result = execute_in_e2b(
            code=req.code,
            inputs=req.inputs,
            input_specs=[s.model_dump() for s in req.inputSpecs],
            output_specs=[s.model_dump() for s in req.outputSpecs],
            timeout_sec=EXECUTION_TIMEOUT_SEC,
            is_public_demo=req.isPublicDemo,
            packages=req.packages if not req.isPublicDemo else [],
            execution_mode="interface" if req.isPublicDemo else getattr(req, "executionMode", "interface"),
            user_scope="public" if req.isPublicDemo else _hash_user_scope(req.userScope),
        )
    finally:
        _EXEC_SEMAPHORE.release()

    if result.get("ok"):
        _update_probe_state(
            "passed",
            duration_ms=result.get("durationMs"),
            pypdf_available=result.get("pypdfAvailable"),
            pypdf_version=result.get("pypdfVersion"),
        )
    elif result.get("errorType") in ("E2BNotConfigured", "E2BSDKMissing", "E2BServiceError"):
        _update_probe_state(
            "failed",
            duration_ms=result.get("durationMs"),
            error_type=result.get("errorType"),
            error=result.get("error"),
        )

    if not result.get("ok"):
        status_code = 504 if result.get("errorType") == "TimeoutError" else (
            503 if result.get("errorType") in ("E2BNotConfigured", "E2BSDKMissing", "E2BServiceError") else 400
        )
        raise HTTPException(status_code=status_code, detail=result)
    return result
