"""Automated tests confirming Express & FastAPI block execution by default until E2B is configured and enabled."""

from __future__ import annotations

import importlib
import importlib.machinery
import json
import os
import sys
import types
import urllib.error
import urllib.request

EXPECTED_MSG = (
    "E2B Python execution is not enabled yet. Configure E2B_API_KEY and set PYTHON_EXECUTION_ENABLED=true on the backend."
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
    status, data = http_json("GET", "/api/health")
    assert status == 200, f"/api/health returned {status}: {data}"
    assert data.get("executionEngine") == "e2b"
    assert data.get("executionEnabled") is False
    assert data.get("executionReady") is False
    assert data.get("e2bReady") is False
    assert data.get("e2bProbeStatus") in ("unchecked", "passed", "failed")
    assert data.get("pickleEnabled") is False
    print("PASS express GET /api/health -> executionEngine=e2b, executionEnabled=false, executionReady=false")

    for method in ("POST", "GET"):
        payload = {"code": "def predict(x): return 42", "inputs": ["test"]} if method == "POST" else None
        status, data = http_json(method, "/api/execute", payload)
        assert status == 503 and data.get("errorType") == "ExecutionDisabled" and data.get("error") == EXPECTED_MSG
    print("PASS express /api/execute blocked with HTTP 503")

    for slug in ("sample-demo", "nonexistent-slug", "bad!slug"):
        status, data = http_json("POST", f"/api/demo/{slug}/predict", {"inputs": ["hello"]})
        assert status == 503 and data.get("errorType") == "ExecutionDisabled" and "outputs" not in data
    print("PASS express POST /api/demo/:slug/predict (unauthenticated) blocked with HTTP 503")

    status, _ = http_json("POST", "/api/python/execute", {"code": "print(1)", "inputs": []})
    assert status == 401
    print("PASS express POST /api/python/execute unauthenticated returns HTTP 401")

    status, _ = http_json("POST", "/api/python/inspect", {"code": "def predict(x): return x"})
    assert status == 401
    print("PASS express POST /api/python/inspect unauthenticated returns HTTP 401")

    status, _ = http_json("POST", "/api/health/verify-e2b", {})
    assert status == 401
    print("PASS express POST /api/health/verify-e2b unauthenticated returns HTTP 401")

    # Static check: no local sandbox_runner.py execution fallback in server.ts
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    server_src = open(os.path.join(repo_root, "server.ts"), encoding="utf-8").read()
    exec_body = server_src[server_src.index("async function executeViaEngine("):server_src.index("// Firestore public REST lookup")]
    assert "sandbox_runner" not in exec_body and "runPythonScript" not in exec_body
    assert "PYTHON_EXECUTION_ENABLED" in exec_body
    print("PASS static check: zero local subprocess execution fallback in server.ts")


def test_fastapi_defaults():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    class _HTTPException(Exception):
        def __init__(self, status_code, detail):
            super().__init__(str(detail))
            self.status_code = status_code
            self.detail = detail

    try:
        import fastapi  # noqa: F401
        exc_cls = fastapi.HTTPException
    except ImportError:
        exc_cls = _HTTPException
        for name, attrs in [
            ("fastapi", {"FastAPI": lambda **kw: types.SimpleNamespace(add_middleware=lambda *a, **k: None, get=lambda *a, **k: (lambda f: f), post=lambda *a, **k: (lambda f: f)), "Header": lambda default=None: default, "HTTPException": _HTTPException, "Request": object}),
            ("fastapi.middleware.cors", {"CORSMiddleware": object}),
            ("pydantic", {"BaseModel": object, "Field": lambda default=None, **kw: default}),
        ]:
            m = types.ModuleType(name)
            m.__spec__ = importlib.machinery.ModuleSpec(name, None)
            for k, v in attrs.items():
                setattr(m, k, v)
            sys.modules[name] = m

    os.environ.pop("PYTHON_EXECUTION_ENABLED", None)
    os.environ.pop("E2B_API_KEY", None)
    os.environ["FASTAPI_ENGINE_SECRET"] = "x" * 32
    sys.modules.pop("backend.main", None)
    bm = importlib.import_module("backend.main")
    assert bm.PYTHON_EXECUTION_ENABLED is False
    assert bm.health()["pickleEnabled"] is False
    assert bm.health()["e2bReady"] is False
    req = types.SimpleNamespace(code="print(1)", inputs=[], inputSpecs=[], outputSpecs=[], packages=[], userScope="u1", isPublicDemo=False)
    try:
        bm.execute_code(req, None, x_modelflow_engine_key="x" * 32)
        raise AssertionError("Should return 503 when disabled")
    except exc_cls as e:
        assert e.status_code == 503
    print("PASS FastAPI defaults disabled (503), pickleEnabled=False, e2bReady=False")


if __name__ == "__main__":
    test_express_endpoints()
    test_fastapi_defaults()
    print("\nALL_EXECUTION_DISABLED_TESTS_PASSED")
