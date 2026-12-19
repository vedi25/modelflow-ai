"""Automated security tests proving Python execution is disabled by default.

Covers:
1. Express server endpoints when PYTHON_EXECUTION_ENABLED is false (default):
   - GET /api/health reports executionEnabled: false and pickleEnabled: false
   - POST /api/execute returns HTTP 503 with ExecutionDisabled (unauthenticated)
   - POST /api/demo/:slug/predict returns HTTP 503 (unauthenticated public request)
   - POST /api/demo/:slug/predict with arbitrary code in body still returns HTTP 503
   - POST /api/python/execute (unauthenticated) returns HTTP 401 (auth preserved)
   - Static check: server.ts contains zero fallback invocation of sandbox_runner.py
2. FastAPI backend/main.py (unit-tested with lightweight stubs if FastAPI isn't installed):
   - PYTHON_EXECUTION_ENABLED defaults to False
   - GET /health reports executionEnabled: False and pickleEnabled: False
   - POST /api/execute returns HTTP 503 with ExecutionDisabled even with valid secret
   - resolve_scoped_model_path unconditionally rejects .pkl and .joblib (HTTP 403)
"""

from __future__ import annotations

import importlib
import json
import os
import re
import sys
import tempfile
import types
import urllib.error
import urllib.request

EXPECTED_MSG = (
    "Python execution is temporarily unavailable while secure execution infrastructure is being configured."
)
BASE_URL = os.environ.get("TEST_BASE_URL", "http://localhost:3000").rstrip("/")


def http_json(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(f"{BASE_URL}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", "replace")
        try:
            return err.code, json.loads(raw)
        except json.JSONDecodeError:
            return err.code, {"raw": raw}


def test_express_endpoints():
    # 1. /api/health
    status, data = http_json("GET", "/api/health")
    assert status == 200, f"/api/health returned {status}: {data}"
    assert data.get("executionEnabled") is False, f"Expected executionEnabled=False, got {data}"
    assert data.get("pickleEnabled") is False, f"Expected pickleEnabled=False, got {data}"
    print("PASS express GET /api/health -> executionEnabled=false, pickleEnabled=false")

    # 2. /api/execute (unauthenticated & authenticated-looking bodies blocked with 503)
    for method in ("POST", "GET"):
        payload = {"code": "def predict(x): return 42", "inputs": ["test"]} if method == "POST" else None
        status, data = http_json(method, "/api/execute", payload)
        assert status == 503, f"{method} /api/execute expected 503, got {status}: {data}"
        assert data.get("ok") is False
        assert data.get("errorType") == "ExecutionDisabled"
        assert data.get("error") == EXPECTED_MSG
    print("PASS express /api/execute blocked with HTTP 503")

    # 3. Public demo prediction endpoint (unauthenticated public request)
    for slug in ("sample-demo", "nonexistent-slug", "bad!slug"):
        status, data = http_json(
            "POST",
            f"/api/demo/{slug}/predict",
            {"inputs": ["hello"], "code": "import os; os.system('id')"},
        )
        assert status == 503, f"/api/demo/{slug}/predict expected 503, got {status}: {data}"
        assert data.get("ok") is False
        assert data.get("executionEnabled") is False
        assert data.get("errorType") == "ExecutionDisabled"
        assert data.get("error") == EXPECTED_MSG
        assert "outputs" not in data, f"Unexpected prediction output returned: {data}"
    print("PASS express POST /api/demo/:slug/predict (unauthenticated) blocked with HTTP 503")

    # 4. Authenticated execution endpoint preserves 401 for unauthenticated requests
    status, data = http_json(
        "POST",
        "/api/python/execute",
        {"code": "def predict(x): return x", "inputs": ["hi"]},
    )
    assert status == 401, f"/api/python/execute unauth expected 401, got {status}: {data}"
    print("PASS express POST /api/python/execute unauthenticated returns HTTP 401")

    # 5. Static verification: no fallback invocation of sandbox_runner.py remains in server.ts
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    server_src = open(os.path.join(repo_root, "server.ts"), encoding="utf-8").read()
    assert "sandbox_runner.py" not in server_src.split("runPythonScript(")[1].split("}\n")[0], (
        "Unexpected sandbox_runner reference in helper"
    )
    exec_start = server_src.index("async function executeViaEngine(")
    exec_end = server_src.index("// Firestore public REST lookup")
    exec_fn_body = server_src[exec_start:exec_end]
    assert "sandbox_runner" not in exec_fn_body, "executeViaEngine still references sandbox_runner"
    assert "runPythonScript" not in exec_fn_body, "executeViaEngine still references runPythonScript"
    assert "PYTHON_EXECUTION_ENABLED" in exec_fn_body, "executeViaEngine missing flag guard"
    # Verify /api/python/execute route checks PYTHON_EXECUTION_ENABLED before executeViaEngine
    py_exec_route = re.search(r"app\.post\('/api/python/execute'[\s\S]*?\n\}\);", server_src)
    assert py_exec_route and "if (!PYTHON_EXECUTION_ENABLED)" in py_exec_route.group(0)
    assert "buildExecutionDisabledResponse()" in py_exec_route.group(0)
    print("PASS static check: zero local sandbox_runner.py execution fallback in server.ts")


def test_fastapi_backend():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    # Provide minimal FastAPI/Pydantic stubs only if not installed in this runtime
    class _HTTPException(Exception):
        def __init__(self, status_code, detail):
            super().__init__(str(detail))
            self.status_code = status_code
            self.detail = detail

    try:
        import fastapi  # noqa: F401
        http_exc_cls = fastapi.HTTPException
    except ImportError:
        http_exc_cls = _HTTPException
        import importlib.machinery
        fastapi_mod = types.ModuleType("fastapi")
        fastapi_mod.__spec__ = importlib.machinery.ModuleSpec("fastapi", None)
        fastapi_mod.FastAPI = lambda **kw: types.SimpleNamespace(
            add_middleware=lambda *a, **k: None,
            get=lambda *a, **k: (lambda f: f),
            post=lambda *a, **k: (lambda f: f),
        )
        fastapi_mod.Header = lambda default=None: default
        fastapi_mod.HTTPException = _HTTPException
        fastapi_mod.Request = object
        cors_mod = types.ModuleType("fastapi.middleware.cors")
        cors_mod.__spec__ = importlib.machinery.ModuleSpec("fastapi.middleware.cors", None)
        cors_mod.CORSMiddleware = object
        pyd_mod = types.ModuleType("pydantic")
        pyd_mod.__spec__ = importlib.machinery.ModuleSpec("pydantic", None)
        pyd_mod.BaseModel = object
        pyd_mod.Field = lambda default=None, **kw: default
        sys.modules["fastapi"] = fastapi_mod
        sys.modules["fastapi.middleware.cors"] = cors_mod
        sys.modules["pydantic"] = pyd_mod

    with tempfile.TemporaryDirectory() as mroot:
        os.environ.pop("PYTHON_EXECUTION_ENABLED", None)
        os.environ["ALLOW_PICKLE_MODELS"] = "true"  # Must still be ignored!
        os.environ["MODELS_DIR"] = mroot
        os.environ["FASTAPI_ENGINE_SECRET"] = "x" * 32
        sys.modules.pop("backend.main", None)
        bm = importlib.import_module("backend.main")

        assert bm.PYTHON_EXECUTION_ENABLED is False, "Default PYTHON_EXECUTION_ENABLED must be False"
        h = bm.health()
        assert h["executionEnabled"] is False and h["pickleEnabled"] is False
        print("PASS FastAPI GET /health defaults -> executionEnabled=False, pickleEnabled=False")

        # Calling /api/execute even with valid 32-char secret must return 503
        fake_req = types.SimpleNamespace(
            code="def predict(x): return x",
            inputs=["hello"],
            inputSpecs=[],
            outputSpecs=[],
            modelRef=None,
            isPublicDemo=False,
        )
        try:
            bm.execute_code(fake_req, None, x_modelflow_engine_key="x" * 32)
            raise AssertionError("execute_code should raise HTTP 503 when disabled")
        except http_exc_cls as exc:
            assert exc.status_code == 503, f"Expected 503, got {exc.status_code}"
            assert exc.detail["errorType"] == "ExecutionDisabled"
            assert exc.detail["error"] == EXPECTED_MSG
        print("PASS FastAPI POST /api/execute blocked with HTTP 503 even with valid secret")

        # Calling /api/execute with unauthenticated/wrong secret also returns 503
        try:
            bm.execute_code(fake_req, None, x_modelflow_engine_key=None)
            raise AssertionError("execute_code should raise HTTP 503 when disabled")
        except http_exc_cls as exc:
            assert exc.status_code == 503
        print("PASS FastAPI POST /api/execute (unauthenticated) blocked with HTTP 503")

        # Pickle and joblib unconditionally rejected even if ALLOW_PICKLE_MODELS=true
        for ext in (".pkl", ".joblib"):
            ref = types.SimpleNamespace(ownerId="u1", projectId="p1", modelId="m1", extension=ext)
            try:
                bm.resolve_scoped_model_path(ref, is_public_demo=False)
                raise AssertionError(f"{ext} should be rejected")
            except http_exc_cls as exc:
                assert exc.status_code == 403, f"Expected 403 for {ext}, got {exc.status_code}"
        print("PASS FastAPI unconditionally blocks .pkl and .joblib even when ALLOW_PICKLE_MODELS=true")


def main():
    test_express_endpoints()
    test_fastapi_backend()
    print("\nALL_EXECUTION_DISABLED_TESTS_PASSED")


if __name__ == "__main__":
    main()
