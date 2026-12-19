"""E2B execution gateway & security test suite for ModelFlow AI.

Clearly distinguishes:
- UNIT/CONTRACT tests using a stubbed E2B Sandbox (verifying lifecycle, timeout,
  cleanup, secret scrubbing, error mapping, user isolation, and package guards).
- REAL local Python tests of the embedded E2B bootstrap script itself.
- LIVE cloud E2B test (runs ONLY if E2B_API_KEY and e2b-code-interpreter are installed).
"""

from __future__ import annotations

import base64
import importlib
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import types

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend import e2b_runner  # noqa: E402


def _run_bootstrap_locally(code, inputs=None, input_specs=None, output_specs=None, is_public_demo=False):
    payload_b64 = base64.b64encode(
        json.dumps(
            {
                "code": code,
                "inputs": inputs or [],
                "inputSpecs": input_specs or [],
                "outputSpecs": output_specs or [],
                "isPublicDemo": is_public_demo,
            }
        ).encode("utf-8")
    ).decode("ascii")
    script = e2b_runner._E2B_BOOTSTRAP_TEMPLATE.replace("__PAYLOAD_B64__", payload_b64)
    proc = subprocess.run([sys.executable, "-I", "-c", script], text=True, capture_output=True, timeout=10)
    assert proc.returncode == 0, f"Bootstrap crashed: {proc.stderr}"
    for line in proc.stdout.splitlines():
        if e2b_runner._RESULT_MARKER in line:
            return json.loads(line.split(e2b_runner._RESULT_MARKER, 1)[1].strip())
    raise AssertionError(f"Missing result marker in stdout: {proc.stdout}")


def test_bootstrap_real_python():
    # 1. Real execution of standalone predict() with UI component specs
    res = _run_bootstrap_locally(
        code='''
def predict(text, count, threshold, mode, active):
    score = round(len(text) * count * threshold * (1.2 if active else 0.8), 2)
    return f"{mode.upper()}: {text}", score, {"score": score}, {"columns": ["K", "V"], "rows": [["len", len(text)]]}
''',
        inputs=["hello", 2, 0.5, "fast", True],
        input_specs=[
            {"type": "textbox", "label": "Text"},
            {"type": "number", "label": "Count", "min": 1, "max": 10},
            {"type": "slider", "label": "Threshold", "min": 0, "max": 1},
            {"type": "dropdown", "label": "Mode", "choices": ["fast", "accurate"]},
            {"type": "checkbox", "label": "Active"},
        ],
        output_specs=[
            {"type": "text", "label": "Summary"},
            {"type": "number", "label": "Score"},
            {"type": "json", "label": "Meta"},
            {"type": "dataframe", "label": "Table"},
        ],
    )
    assert res["ok"] is True and res["outputs"][0]["value"] == "FAST: hello" and res["outputs"][1]["value"] == 6.0
    print("PASS bootstrap real standalone predict() execution")

    # 2. Real execution of mf.Interface script
    res2 = _run_bootstrap_locally(
        code='''
import modelflow as mf
def greet(name):
    print("inside greet")
    return f"Hello {name}!"
app = mf.Interface(fn=greet, inputs=mf.Textbox(label="Name"), outputs=mf.Text(label="Out"))
''',
        inputs=["Ada"],
    )
    assert res2["ok"] is True and res2["outputs"][0]["value"] == "Hello Ada!" and "inside greet" in res2["stdout"]
    print("PASS bootstrap real mf.Interface execution + stdout capture")

    # 3. Real syntax error reporting
    res3 = _run_bootstrap_locally("def predict(x)\n    return x\n")
    assert res3["ok"] is False and res3["errorType"] == "SyntaxError" and res3["line"] == 1
    print("PASS bootstrap real SyntaxError reporting")

    # 4. Pickle/model loading disabled inside bootstrapper
    res4 = _run_bootstrap_locally("def predict(x):\n    load_model('foo.pkl')\n    return x\n", inputs=["a"])
    assert res4["ok"] is False and res4["errorType"] == "PermissionError"
    print("PASS bootstrap blocks load_model() / pickle loading")

    # 5. Real arithmetic & runtime error reporting
    res5 = _run_bootstrap_locally("def predict(a, b):\n    return float(a) + float(b)\n", inputs=[19, 23], output_specs=[{"type": "number", "label": "Sum"}])
    assert res5["ok"] is True and res5["outputs"][0]["value"] == 42.0
    print("PASS bootstrap real arithmetic execution")

    res6 = _run_bootstrap_locally("def predict(x):\n    return 10 / 0\n", inputs=["x"])
    assert res6["ok"] is False and res6["errorType"] == "ZeroDivisionError" and res6["line"] == 2
    print("PASS bootstrap real runtime error (ZeroDivisionError)")

    # 6. JSON-safe NaN/Inf and DataFrame-like normalization (list of dicts + object with columns/values)
    res7 = _run_bootstrap_locally(
        code='''
import modelflow as mf
def predict():
    return ([{"feature": "x", "score": float("nan")}, {"feature": "y", "score": 0.91}], {"inf_val": float("inf")})
app = mf.Interface(fn=predict, inputs=[], outputs=[mf.DataFrame(label="DF"), mf.JSON(label="Meta")])
''',
    )
    assert res7["ok"] is True
    assert res7["outputs"][0]["value"]["rows"][0][1] is None
    assert res7["outputs"][1]["value"]["inf_val"] is None
    print("PASS bootstrap JSON-safe DataFrame & NaN/Inf normalization")

    # 7. Conditional real NumPy / Pandas tests if installed locally
    for pkg, snippet, expected in [
        ("numpy", "import numpy as np\nprint('NP_MEAN:', float(np.mean([2, 4, 6])))", "NP_MEAN: 4.0"),
        ("pandas", "import pandas as pd\ndf = pd.DataFrame({'a':[1,2],'b':[3,4]})\nprint('PD_SUM:', int(df['b'].sum()))", "PD_SUM: 7"),
    ]:
        if importlib.util.find_spec(pkg):
            rpkg = _run_bootstrap_locally(snippet)
            assert rpkg["ok"] is True and expected in rpkg["stdout"]
            print(f"PASS bootstrap real {pkg} execution")
        else:
            print(f"SKIP bootstrap local {pkg} execution ({pkg} not installed in preview container)")



def _install_fake_e2b_sdk(behavior):
    """Install a temporary fake e2b_code_interpreter module to test runner contracts."""
    created_instances = []

    class FakeLogs:
        def __init__(self, stdout=None, stderr=None):
            self.stdout = stdout or []
            self.stderr = stderr or []

    class FakeResult:
        def __init__(self, png=None):
            self.png = png

    class FakeError:
        def __init__(self, name, value, tb=""):
            self.name = name
            self.value = value
            self.traceback = tb

    class FakeExecution:
        def __init__(self, stdout=None, stderr=None, results=None, error=None, text=None):
            self.logs = FakeLogs(stdout, stderr)
            self.results = results or []
            self.error = error
            self.text = text

    class FakeSandbox:
        def __init__(self, api_key=None, timeout=None, metadata=None):
            self.api_key = api_key
            self.timeout = timeout
            self.metadata = metadata or {}
            self.killed = False
            self.calls = []
            created_instances.append(self)

        @classmethod
        def create(cls, api_key=None, timeout=None, metadata=None):
            if behavior == "service_down":
                raise ConnectionError(f"E2B service unreachable (key={api_key})")
            return cls(api_key=api_key, timeout=timeout, metadata=metadata)

        def run_code(self, code, timeout=None):
            self.calls.append((code, timeout))
            if behavior == "timeout":
                raise TimeoutError("Sandbox execution timed out")
            if behavior == "syntax_error":
                marker = e2b_runner._RESULT_MARKER + json.dumps(
                    {"ok": False, "errorType": "SyntaxError", "error": "Line 1: invalid syntax", "line": 1}
                )
                return FakeExecution(stdout=[marker + "\n"])
            if behavior == "runtime_secret_leak":
                return FakeExecution(
                    error=FakeError("RuntimeError", f"boom secret={self.api_key}", f"tb {self.api_key}")
                )
            if behavior == "success_with_plot":
                marker = e2b_runner._RESULT_MARKER + json.dumps(
                    {
                        "ok": True,
                        "outputs": [{"type": "text", "label": "Output", "value": "OK:42"}],
                        "stdout": "computed 42\n",
                        "stderr": "",
                    }
                )
                return FakeExecution(stdout=[marker + "\n"], results=[FakeResult(png="iVBORw0KGgo=")])
            return FakeExecution(stdout=["fallback\n"])

        def kill(self):
            self.killed = True

    mod = types.ModuleType("e2b_code_interpreter")
    mod.__spec__ = importlib.machinery.ModuleSpec("e2b_code_interpreter", None)
    mod.Sandbox = FakeSandbox
    sys.modules["e2b_code_interpreter"] = mod
    return created_instances


def test_e2b_runner_contracts():
    fake_secret = "e2b_test_secret_value_should_never_leak_123456"

    # 1. Missing E2B_API_KEY fails closed
    os.environ.pop("E2B_API_KEY", None)
    r = e2b_runner.execute_in_e2b("print(1)", [], [], [], timeout_sec=10)
    assert r["ok"] is False and r["errorType"] == "E2BNotConfigured"
    print("PASS missing E2B_API_KEY fails closed (E2BNotConfigured)")

    # 2. Disallowed package rejected
    os.environ["E2B_API_KEY"] = fake_secret
    _install_fake_e2b_sdk("success_with_plot")
    r_pkg = e2b_runner.execute_in_e2b("print(1)", [], [], [], timeout_sec=10, packages=["evil-pkg;rm -rf /"])
    assert r_pkg["ok"] is False and r_pkg["errorType"] == "ValidationError"
    print("PASS disallowed package rejected")

    # 3. Mocked success + PNG plot + cleanup + user isolation
    created = _install_fake_e2b_sdk("success_with_plot")
    r1 = e2b_runner.execute_in_e2b("print(42)", [], [], [], timeout_sec=10, user_scope="userA_hash")
    r2 = e2b_runner.execute_in_e2b("print(42)", [], [], [], timeout_sec=10, user_scope="userB_hash")
    assert r1["ok"] is True and r1["engine"] == "e2b" and len(r1["outputs"]) == 2
    assert r1["outputs"][1]["value"].startswith("data:image/png;base64,")
    assert len(created) == 2 and created[0] is not created[1]
    assert created[0].killed is True and created[1].killed is True
    assert created[0].metadata["scope"] == "userA_hash" and created[1].metadata["scope"] == "userB_hash"
    assert fake_secret not in json.dumps(r1)
    print("PASS mocked E2B success + PNG output + guaranteed cleanup + separate per-user sandboxes")

    # 4. Syntax error + cleanup
    created = _install_fake_e2b_sdk("syntax_error")
    r_syn = e2b_runner.execute_in_e2b("def bad(", [], [], [], timeout_sec=10)
    assert r_syn["ok"] is False and r_syn["errorType"] == "SyntaxError"
    assert len(created) == 1 and created[0].killed is True
    print("PASS mocked E2B syntax error + sandbox cleanup")

    # 5. Timeout + cleanup
    created = _install_fake_e2b_sdk("timeout")
    r_to = e2b_runner.execute_in_e2b("while True: pass", [], [], [], timeout_sec=5)
    assert r_to["ok"] is False and r_to["errorType"] == "TimeoutError"
    assert len(created) == 1 and created[0].killed is True
    print("PASS mocked E2B timeout + sandbox cleanup")

    # 6. Service unavailable + secret redaction
    _install_fake_e2b_sdk("service_down")
    r_down = e2b_runner.execute_in_e2b("print(1)", [], [], [], timeout_sec=10)
    assert r_down["ok"] is False and r_down["errorType"] == "E2BServiceError"
    assert fake_secret not in json.dumps(r_down) and "[REDACTED]" in r_down["error"]
    print("PASS mocked E2B service unavailable + API key redacted")

    # 7. Runtime error secret redaction + cleanup
    created = _install_fake_e2b_sdk("runtime_secret_leak")
    r_leak = e2b_runner.execute_in_e2b("raise RuntimeError()", [], [], [], timeout_sec=10)
    assert r_leak["ok"] is False and fake_secret not in json.dumps(r_leak)
    assert created[0].killed is True
    print("PASS mocked E2B runtime error secret redacted + sandbox cleanup")

    # Clean up fake SDK
    sys.modules.pop("e2b_code_interpreter", None)
    os.environ.pop("E2B_API_KEY", None)


def test_fastapi_gateway_auth_and_flags():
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

    os.environ["FASTAPI_ENGINE_SECRET"] = "s" * 32
    os.environ.pop("PYTHON_EXECUTION_ENABLED", None)
    os.environ.pop("E2B_API_KEY", None)
    sys.modules.pop("backend.main", None)
    bm = importlib.import_module("backend.main")

    # Default disabled -> 503
    h = bm.health()
    assert h["engine"] == "e2b" and h["executionEnabled"] is False and h["e2bReady"] is False and h["pickleEnabled"] is False
    req = types.SimpleNamespace(code="print(1)", inputs=[], inputSpecs=[], outputSpecs=[], packages=[], userScope="u1", isPublicDemo=False)
    try:
        bm.execute_code(req, None, x_modelflow_engine_key="s" * 32)
        raise AssertionError("Should be 503 when disabled")
    except exc_cls as e:
        assert e.status_code == 503
    print("PASS FastAPI gateway default disabled (503) & /health reports e2bReady=False")

    # Enabled without E2B_API_KEY -> fails closed 503, and bad secret -> 401
    bm.PYTHON_EXECUTION_ENABLED = True
    try:
        bm.execute_code(req, None, x_modelflow_engine_key="wrong")
        raise AssertionError("Should be 401 for wrong key")
    except exc_cls as e:
        assert e.status_code == 401
    try:
        bm.execute_code(req, None, x_modelflow_engine_key="s" * 32)
        raise AssertionError("Should be 503 when E2B_API_KEY missing")
    except exc_cls as e:
        assert e.status_code == 503
    print("PASS FastAPI gateway unauthorized (401) & missing E2B_API_KEY (503)")

    # User scope hashing avoids exposing raw UID
    assert bm._hash_user_scope("firebase_uid_123") != "firebase_uid_123"
    assert bm._hash_user_scope("firebase_uid_123") != bm._hash_user_scope("firebase_uid_456")
    print("PASS opaque SHA-256 userScope hashing")

    # Health probe endpoint auth + mocked live probe pass/fail/cooldown
    fake_secret = "e2b_probe_secret_should_never_leak_987654"
    os.environ["E2B_API_KEY"] = fake_secret
    created = _install_fake_e2b_sdk("success_with_plot")
    # Customize fake run_code to return "4\n" for print(2 + 2)
    fake_mod = sys.modules["e2b_code_interpreter"]
    orig_run = fake_mod.Sandbox.run_code
    fake_mod.Sandbox.run_code = lambda self, code, timeout=None: (
        types.SimpleNamespace(logs=types.SimpleNamespace(stdout=["4\n"], stderr=[]), results=[], error=None, text="4")
        if "print(2 + 2)" in code
        else orig_run(self, code, timeout=timeout)
    )
    try:
        bm.probe_e2b_health(x_modelflow_engine_key="bad")
        raise AssertionError("Probe should be 401 with invalid key")
    except exc_cls as e:
        assert e.status_code == 401
    pr = bm.probe_e2b_health(x_modelflow_engine_key="s" * 32)
    assert pr["ok"] is True and pr["verified"] is True and created[0].killed is True
    h2 = bm.health()
    assert h2["e2bProbeStatus"] == "passed" and h2["e2bProbeVerified"] is True and fake_secret not in json.dumps(h2)
    print("PASS FastAPI /api/health/e2b-probe auth (401), pass state, cleanup & health status")

    # Probe failure pauses execution (fail-closed 503) & redacts API key
    _install_fake_e2b_sdk("service_down")
    try:
        bm.probe_e2b_health(x_modelflow_engine_key="s" * 32)
        raise AssertionError("Probe should be 503 when E2B is down")
    except exc_cls as e:
        assert e.status_code == 503 and fake_secret not in json.dumps(e.detail)
    h3 = bm.health()
    assert h3["e2bProbeStatus"] == "failed" and h3["e2bReady"] is False and fake_secret not in json.dumps(h3)
    try:
        bm.execute_code(req, None, x_modelflow_engine_key="s" * 32)
        raise AssertionError("Execute should fail closed 503 during probe failure cooldown")
    except exc_cls as e:
        assert e.status_code == 503
    print("PASS FastAPI probe failure blocks execution (503) & redacts key")

    sys.modules.pop("e2b_code_interpreter", None)
    os.environ.pop("E2B_API_KEY", None)


def main():
    test_bootstrap_real_python()
    test_e2b_runner_contracts()
    test_fastapi_gateway_auth_and_flags()
    if os.environ.get("E2B_API_KEY") and e2b_runner.is_e2b_sdk_installed():
        r = e2b_runner.execute_in_e2b(
            "import numpy as np, pandas as pd\n"
            "df = pd.DataFrame({'x': [1, 2, 3]})\n"
            "print('ARITH:', 2 + 2, 'NP:', int(np.sum([1, 2, 3, 4])), 'PD:', int(df['x'].sum()))",
            [],
            [],
            [],
            timeout_sec=20,
        )
        assert r["ok"] is True and "ARITH: 4 NP: 10 PD: 6" in r.get("stdout", ""), f"Live E2B failed: {r}"
        print("PASS LIVE E2B CLOUD EXECUTION (arithmetic + NumPy + Pandas):", r["stdout"].strip())
    else:
        print("SKIP LIVE E2B CLOUD EXECUTION (E2B_API_KEY or e2b-code-interpreter not present in this environment)")
    print("\nE2B_TEST_SUITE_COMPLETE")


if __name__ == "__main__":
    main()
