"""End-to-end contract tests for the ModelFlow Studio Python Editor execution flow.

Clearly distinguishes:
1. Static wiring checks confirming the Python Editor Run Code button calls
   POST /api/python/execute with code (never as a Textbox prediction input)
   and does not call handleRunPrediction.
2. Real local Python bootstrapper tests for executionMode='script' vs
   executionMode='interface' (preserving ModelFlow Demo 6).
3. Live Express HTTP contract checks (localhost:3000).
4. Live Render gateway health & fail-closed auth checks (no secrets printed,
   no live authenticated user code execution invoked from this test script).
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend import e2b_runner  # noqa: E402

EXPRESS_URL = os.environ.get("TEST_BASE_URL", "http://localhost:3000").rstrip("/")
RENDER_URL = "https://modelflow-ai.onrender.com"


def _http_json(base_url: str, method: str, path: str, body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if body is not None:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", "replace")
        try:
            return err.code, json.loads(raw)
        except json.JSONDecodeError:
            return err.code, {"raw": raw}


def _run_bootstrap(code: str, inputs: list, execution_mode: str = "interface"):
    payload_b64 = base64.b64encode(
        json.dumps(
            {
                "code": code,
                "inputs": inputs,
                "inputSpecs": [],
                "outputSpecs": [],
                "executionMode": execution_mode,
                "isPublicDemo": False,
            }
        ).encode("utf-8")
    ).decode("ascii")
    script = e2b_runner._E2B_BOOTSTRAP_TEMPLATE.replace("__PAYLOAD_B64__", payload_b64)
    proc = subprocess.run([sys.executable, "-I", "-c", script], text=True, capture_output=True, timeout=10)
    assert proc.returncode == 0, f"Bootstrap crashed: {proc.stderr}"
    for line in proc.stdout.splitlines():
        if e2b_runner._RESULT_MARKER in line:
            return json.loads(line.split(e2b_runner._RESULT_MARKER, 1)[1].strip())
    raise AssertionError(f"Missing result marker: {proc.stdout}")


def test_editor_wiring_and_request_contract():
    editor_src = open(os.path.join(REPO_ROOT, "src/components/PythonCodeEditor.tsx"), encoding="utf-8").read()
    assert 'data-testid="editor-run-button"' in editor_src
    assert "onRun" in editor_src and "Run Code" in editor_src
    print("PASS PythonCodeEditor renders dedicated Run Code button wired to onRun")

    studio_src = open(os.path.join(REPO_ROOT, "src/components/StudioView.tsx"), encoding="utf-8").read()
    assert "onRun={handleRunEditorCode}" in studio_src
    assert "onRun={handleRunPrediction}" in studio_src
    editor_fn = studio_src[studio_src.index("const handleRunEditorCode"):studio_src.index("const handleRunPrediction")]
    assert "executePythonCode" in editor_fn
    assert "code: pythonCode" in editor_fn
    assert "inputs: []" in editor_fn
    assert "executionMode: 'script'" in editor_fn
    assert "handleRunPrediction" not in editor_fn
    print("PASS StudioView Run Code button calls executePythonCode with full code & inputs=[] (not handleRunPrediction)")

    svc_src = open(os.path.join(REPO_ROOT, "src/services/executionService.ts"), encoding="utf-8").read()
    assert "fetch('/api/python/execute'" in svc_src
    assert "getAuthBearerHeader()" in svc_src
    assert "code: params.code" in svc_src
    assert "executionMode: params.executionMode" in svc_src
    print("PASS executionService sends authenticated POST /api/python/execute request")

    server_src = open(os.path.join(REPO_ROOT, "server.ts"), encoding="utf-8").read()
    exec_section = server_src[server_src.index("async function executeViaEngine("):server_src.index("// Firestore public REST lookup")]
    assert "'/api/execute'" in exec_section
    assert "executionMode:" in exec_section
    assert "sandbox_runner" not in exec_section and "runPythonScript" not in exec_section
    assert "X-ModelFlow-Engine-Key" in server_src
    print("PASS server.ts forwards executionMode & code to FastAPI /api/execute with engine key and zero local fallback")


def test_bootstrap_script_vs_interface_modes():
    # 1. Script mode executes top-to-bottom even when a predict(x) function exists
    script_code = """
def predict(x):
    return x * 2

print("SCRIPT_RESULT:", predict(21))
"""
    res_script = _run_bootstrap(script_code, inputs=[], execution_mode="script")
    assert res_script["ok"] is True
    assert "SCRIPT_RESULT: 42" in res_script["stdout"]
    assert "Prediction (deterministic" not in json.dumps(res_script)
    print("PASS bootstrap executionMode='script' runs top-to-bottom without auto-invoking predict()")

    # 2. Script mode with mf.Interface does NOT echo starter code into deterministic prediction output
    demo6_code = """
import modelflow as mf

def predict(text, temperature):
    cleaned = str(text).strip() or "ModelFlow AI"
    mode = "creative" if float(temperature) >= 0.7 else "deterministic"
    return f"Prediction ({mode}, temp={float(temperature):.2f}): {cleaned}"

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Textbox(label="Enter text", value="Hello ModelFlow AI"),
        mf.Slider(0, 1, value=0.5, step=0.05, label="Temperature"),
    ],
    outputs=mf.Textbox(label="Prediction"),
    title="Quick Prediction Demo",
)
print("LOADED_OK")
"""
    res_demo_script = _run_bootstrap(demo6_code, inputs=[], execution_mode="script")
    assert res_demo_script["ok"] is True and "LOADED_OK" in res_demo_script["stdout"]
    assert "Prediction (deterministic" not in json.dumps(res_demo_script)
    print("PASS bootstrap executionMode='script' executes mf.Interface file without triggering prediction")

    # 3. Interface mode preserves ModelFlow Demo 6 prediction behavior faithfully
    res_demo_iface = _run_bootstrap(demo6_code, inputs=["Custom prompt", 0.5], execution_mode="interface")
    assert res_demo_iface["ok"] is True
    assert res_demo_iface["outputs"][0]["value"] == "Prediction (deterministic, temp=0.50): Custom prompt"
    print("PASS bootstrap executionMode='interface' preserves ModelFlow Demo 6 prediction behavior")


def test_live_endpoints_and_fail_closed_auth():
    # Express /api/health
    status, data = _http_json(EXPRESS_URL, "GET", "/api/health")
    assert status == 200, f"Express /api/health failed: {status} {data}"
    assert data.get("executionEngine") == "e2b"
    assert data.get("remoteReachable") is True
    assert data.get("pickleEnabled") is False
    print(f"PASS live Express GET /api/health -> executionReady={data.get('executionReady')}, e2bProbeVerified={data.get('e2bProbeVerified')}")

    # Express unauthenticated POST /api/python/execute -> 401
    status, data = _http_json(
        EXPRESS_URL,
        "POST",
        "/api/python/execute",
        {"code": "print(2 + 2)", "inputs": [], "executionMode": "script"},
    )
    assert status == 401, f"Expected 401, got {status}: {data}"
    print("PASS live Express POST /api/python/execute unauthenticated returns HTTP 401")

    # Live Render /health
    status, rhealth = _http_json(RENDER_URL, "GET", "/health")
    assert status == 200, f"Render /health failed: {status} {rhealth}"
    assert rhealth.get("engine") == "e2b"
    assert rhealth.get("e2bConfigured") is True
    assert rhealth.get("e2bSdkInstalled") is True
    assert rhealth.get("e2bProbeVerified") is True
    assert rhealth.get("e2bReady") is True
    assert rhealth.get("pickleEnabled") is False
    print("PASS live Render GET /health -> engine=e2b, e2bProbeVerified=True, e2bReady=True")

    # Live Render POST /api/execute with invalid key -> 401 (fail closed, no code executed)
    status, rdata = _http_json(
        RENDER_URL,
        "POST",
        "/api/execute",
        {"code": "print(2 + 2)", "inputs": [], "executionMode": "script"},
        headers={"X-ModelFlow-Engine-Key": "intentionally-invalid-test-key"},
    )
    assert status == 401, f"Expected 401 on invalid key, got {status}: {rdata}"
    print("PASS live Render POST /api/execute rejects invalid engine key with HTTP 401")
    print("SKIP authenticated live E2B POST /api/execute (requires user Firebase ID token / engine secret)")


def main():
    test_editor_wiring_and_request_contract()
    test_bootstrap_script_vs_interface_modes()
    test_live_endpoints_and_fail_closed_auth()
    print("\nEDITOR_EXECUTION_FLOW_TESTS_COMPLETE")


if __name__ == "__main__":
    main()
