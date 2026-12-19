"""ModelFlow AI — Production FastAPI Python Execution Backend.

Deploy this service alongside your Node/React frontend (set FASTAPI_ENGINE_URL
and FASTAPI_ENGINE_SECRET in environment variables) to execute Python functions
and ML models (.pkl, .joblib, .h5, .keras, .onnx) in isolated subprocesses with
strict timeouts, memory limits, and input validation.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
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

ENGINE_SECRET = os.environ.get("FASTAPI_ENGINE_SECRET", "")
EXECUTION_TIMEOUT_SEC = int(os.environ.get("EXECUTION_TIMEOUT_SEC", "5"))
MEMORY_LIMIT_MB = int(os.environ.get("MEMORY_LIMIT_MB", "512"))
MAX_CODE_CHARS = 60_000

app = FastAPI(
    title="ModelFlow AI Execution Engine",
    version="1.0.0",
    description="Isolated FastAPI backend for executing modelflow Python functions and ML models.",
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
    modelPath: Optional[str] = Field(default=None, max_length=300)


class InspectRequest(BaseModel):
    code: str = Field(..., max_length=MAX_CODE_CHARS)


def verify_engine_key(provided: Optional[str]) -> None:
    if ENGINE_SECRET and provided != ENGINE_SECRET:
        raise HTTPException(status_code=401, detail="Invalid execution engine key.")


def installed_packages() -> Dict[str, bool]:
    pkgs = [
        "numpy", "pandas", "sklearn", "scipy", "joblib",
        "torch", "tensorflow", "keras", "xgboost", "onnxruntime",
        "PIL", "matplotlib", "fastapi", "uvicorn",
    ]
    return {p: bool(importlib.util.find_spec(p)) for p in pkgs}


def run_isolated(script_path: Path, payload: Dict[str, Any], timeout_sec: int) -> Dict[str, Any]:
    if not script_path.is_file():
        return {"ok": False, "errorType": "RunnerMissing", "error": f"Missing runner: {script_path.name}"}

    with tempfile.TemporaryDirectory(prefix="mf_fastapi_") as work_dir:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
        }
        start = time.perf_counter()
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(script_path)],
                input=json.dumps(payload),
                text=True,
                capture_output=True,
                cwd=work_dir,
                env=env,
                timeout=timeout_sec,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "engine": "fastapi-engine",
                "errorType": "TimeoutError",
                "error": f"Execution exceeded the {timeout_sec}s time limit.",
                "durationMs": round((time.perf_counter() - start) * 1000, 2),
            }

        raw_out = (proc.stdout or "").strip()
        if not raw_out:
            return {
                "ok": False,
                "engine": "fastapi-engine",
                "errorType": "ExecutionError",
                "error": (proc.stderr or "").strip() or f"Process exited with code {proc.returncode}.",
            }
        try:
            return json.loads(raw_out)
        except json.JSONDecodeError:
            return {
                "ok": False,
                "engine": "fastapi-engine",
                "errorType": "ParseError",
                "error": (proc.stderr or raw_out)[:2000],
            }


@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "ok": True,
        "engine": "fastapi-engine",
        "pythonVersion": f"Python {sys.version.split()[0]}",
        "packages": installed_packages(),
        "executionTimeoutSec": EXECUTION_TIMEOUT_SEC,
        "memoryLimitMb": MEMORY_LIMIT_MB,
    }


@app.post("/api/inspect")
def inspect_code(
    req: InspectRequest,
    x_modelflow_engine_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    verify_engine_key(x_modelflow_engine_key)
    return run_isolated(INSPECTOR_SCRIPT, {"code": req.code}, timeout_sec=3)


@app.post("/api/execute")
def execute_code(
    req: ExecuteRequest,
    _request: Request,
    x_modelflow_engine_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    verify_engine_key(x_modelflow_engine_key)
    payload = {
        "code": req.code,
        "inputs": req.inputs,
        "inputSpecs": [s.model_dump() for s in req.inputSpecs],
        "outputSpecs": [s.model_dump() for s in req.outputSpecs],
        "modelPath": req.modelPath,
        "timeoutSec": EXECUTION_TIMEOUT_SEC,
        "memoryMb": MEMORY_LIMIT_MB,
        "engine": "fastapi-engine",
    }
    result = run_isolated(RUNNER_SCRIPT, payload, timeout_sec=EXECUTION_TIMEOUT_SEC)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result
