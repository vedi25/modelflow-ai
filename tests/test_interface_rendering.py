"""Automated tests for ModelFlow SDK interface registration, metadata transfer,
sanitization, Live Preview wiring, and prediction execution.

Note:
- Tests run the real embedded E2B bootstrapper locally in isolated python3 -I
  subprocesses and test server-side sanitization in backend/e2b_runner.py.
- They do NOT invoke live cloud E2B sandboxes (which require Render redeploy +
  secret keys/user Firebase session).
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import types

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend import e2b_runner  # noqa: E402

USER_SNIPPET = """
import modelflow as mf

app = mf.Interface(
    fn=lambda name: f"Hello, {name}! Welcome to ModelFlow AI.",
    inputs=mf.Textbox(label="Enter your name"),
    outputs=mf.Textbox(label="Greeting")
)

app.launch()
"""


def _run_bootstrap(code: str, inputs=None, execution_mode: str = "script"):
    payload_b64 = base64.b64encode(
        json.dumps(
            {
                "code": code,
                "inputs": inputs or [],
                "inputSpecs": [],
                "outputSpecs": [],
                "executionMode": execution_mode,
                "isPublicDemo": False,
            }
        ).encode("utf-8")
    ).decode("ascii")
    script = e2b_runner._E2B_BOOTSTRAP_TEMPLATE.replace("__PAYLOAD_B64__", payload_b64)
    proc = subprocess.run([sys.executable, "-I", "-c", script], text=True, capture_output=True, timeout=10)
    assert proc.returncode == 0, f"Bootstrap failed: {proc.stderr}"
    for line in proc.stdout.splitlines():
        if e2b_runner._RESULT_MARKER in line:
            return json.loads(line.split(e2b_runner._RESULT_MARKER, 1)[1].strip())
    raise AssertionError(f"Missing marker in stdout: {proc.stdout}")


def test_sdk_exports():
    sdk_dir = os.path.join(REPO_ROOT, "modelflow_sdk")
    if sdk_dir not in sys.path:
        sys.path.insert(0, sdk_dir)
    import modelflow as mf  # type: ignore

    assert hasattr(mf, "Interface") and hasattr(mf, "Textbox")
    app = mf.Interface(
        fn=lambda name: f"Hello, {name}!",
        inputs=mf.Textbox(label="Enter your name"),
        outputs=mf.Textbox(label="Greeting"),
    )
    schema = app.to_schema()
    assert schema["inputs"][0]["type"] == "textbox"
    assert schema["outputs"][0]["label"] == "Greeting"
    assert hasattr(app, "launch")
    print("PASS modelflow_sdk exports Interface, Textbox, and launch()")


def test_user_snippet_registration_and_prediction():
    # 1. Script execution registers interface metadata instead of saying "no output printed"
    reg = _run_bootstrap(USER_SNIPPET, inputs=[], execution_mode="script")
    assert reg["ok"] is True, reg
    iface = reg.get("interface")
    assert isinstance(iface, dict), f"Expected interface metadata, got: {reg}"
    assert iface["launched"] is True
    assert iface["title"] == "Interactive App"
    assert iface["inputs"] == [
        {"id": "input_1", "type": "textbox", "label": "Enter your name", "defaultValue": ""}
    ]
    assert iface["outputs"] == [
        {"id": "output_1", "type": "text", "label": "Greeting", "defaultValue": ""}
    ]
    assert "no output printed" not in reg["outputs"][0]["value"].lower()
    assert "Interface ready" in reg["outputs"][0]["value"]
    print("PASS user snippet registers launched interface metadata in script mode")

    # 2. Prediction execution runs the lambda with entered textbox value
    pred = _run_bootstrap(USER_SNIPPET, inputs=["Ankit"], execution_mode="interface")
    assert pred["ok"] is True, pred
    assert pred["outputs"] == [
        {"type": "text", "label": "Greeting", "value": "Hello, Ankit! Welcome to ModelFlow AI."}
    ]
    assert pred["interface"]["launched"] is True
    print("PASS Run Prediction executes lambda with entered textbox value")


def test_all_components_and_launched_precedence():
    multi_code = """
import modelflow as mf

unlaunched = mf.Interface(fn=lambda x: x, inputs=mf.Textbox(label="Unused"))

def demo(name, count, ratio, mode, pick, active, dt, f, img, aud):
    return name, count, "https://example.com/a.png", "a.wav", {"k": 1}, [{"a": 1}], {"A": 0.9}, [1, 2, 3]

app = mf.Interface(
    fn=demo,
    inputs=[
        mf.Textbox(label="Name", value="Ada", placeholder="Your name", lines=2),
        mf.Number(label="Count", value=3, minimum=1, maximum=10, step=1),
        mf.Slider(0, 1, value=0.4, step=0.1, label="Ratio"),
        mf.Dropdown(["fast", "slow"], value="fast", label="Mode"),
        mf.Radio(["A", "B"], value="B", label="Pick"),
        mf.Checkbox(label="Active", value=True),
        mf.DatePicker(label="Date", value="2026-01-01"),
        mf.FileUpload(label="File", file_types=[".csv"]),
        mf.ImageUpload(label="Image"),
        mf.AudioUpload(label="Audio"),
    ],
    outputs=[
        mf.Text(label="Text"),
        mf.Number(label="Number"),
        mf.Image(label="Img"),
        mf.Audio(label="Aud"),
        mf.JSON(label="Json"),
        mf.DataFrame(label="DF"),
        mf.Label(label="Lbl"),
        mf.Plot(label="Plt"),
    ],
    title="Full Component Suite",
    description="All supported inputs and outputs",
)
app.launch()
"""
    res = _run_bootstrap(multi_code, inputs=[], execution_mode="script")
    assert res["ok"] is True
    iface = res["interface"]
    assert iface["title"] == "Full Component Suite"
    assert iface["description"] == "All supported inputs and outputs"
    assert iface["launched"] is True
    assert [c["type"] for c in iface["inputs"]] == [
        "textbox", "number", "slider", "dropdown", "radio",
        "checkbox", "date_picker", "file_upload", "image_upload", "audio_upload",
    ]
    assert iface["inputs"][0]["placeholder"] == "Your name" and iface["inputs"][0]["lines"] == 2
    assert iface["inputs"][7]["fileTypes"] == [".csv"]
    assert [c["type"] for c in iface["outputs"]] == [
        "text", "number", "image", "audio", "json", "dataframe", "label", "plot",
    ]
    print("PASS all 10 input + 8 output components serialized & launched interface wins precedence")


def test_normal_script_unchanged():
    res = _run_bootstrap("print(2 + 2)", inputs=[], execution_mode="script")
    assert res["ok"] is True
    assert res.get("interface") is None
    assert "4" in res["stdout"]
    print("PASS normal Python script execution unchanged (interface=None)")


def test_server_side_metadata_sanitization():
    secret = "e2b_secret_should_be_scrubbed_xyz"
    raw_marker = e2b_runner._RESULT_MARKER + json.dumps(
        {
            "ok": True,
            "outputs": [{"type": "text", "label": "Output", "value": "ready"}],
            "interface": {
                "title": f"Demo {secret}",
                "description": "D" * 1000,
                "launched": True,
                "inputs": [
                    {"type": "textbox", "label": f"Name {secret}", "placeholder": "P" * 300, "lines": 99},
                    {"type": "script_evil", "label": "Should Drop"},
                ],
                "outputs": [
                    {"type": "textbox", "label": "Greeting"},
                    {"type": "bad_output", "label": "Drop"},
                ],
            },
        }
    )
    fake_exec = types.SimpleNamespace(
        logs=types.SimpleNamespace(stdout=[raw_marker + "\n"], stderr=[]),
        results=[],
        error=None,
        text=None,
    )
    extracted = e2b_runner._extract_result_from_execution(fake_exec, secret)
    assert secret not in json.dumps(extracted)
    iface = extracted["interface"]
    assert "[REDACTED]" in iface["title"]
    assert len(iface["description"]) == 500
    assert len(iface["inputs"]) == 1 and iface["inputs"][0]["type"] == "textbox"
    assert iface["inputs"][0]["lines"] == 20
    assert len(iface["inputs"][0]["placeholder"]) == 200
    assert len(iface["outputs"]) == 1 and iface["outputs"][0]["type"] == "text"
    print("PASS server-side interface metadata sanitizes types, lengths, textbox->text, and secrets")


def test_frontend_wiring():
    studio_src = open(os.path.join(REPO_ROOT, "src/components/StudioView.tsx"), encoding="utf-8").read()
    assert "sanitizeInterfaceSpec" in studio_src
    assert "setLaunchedInterface(cleanIface)" in studio_src
    assert "setInputsConfig(cleanIface.inputs)" in studio_src
    assert "setOutputsConfig(cleanIface.outputs)" in studio_src
    assert "title={launchedInterface?.title || name || 'Untitled Demo'}" in studio_src
    assert "executionMode: 'interface'" in studio_src
    assert "executionMode: 'script'" in studio_src
    assert "missing-interface-metadata-notice" in studio_src
    assert "interfaceMetadataSupported" in studio_src

    runner_src = open(os.path.join(REPO_ROOT, "src/components/LiveDemoRunner.tsx"), encoding="utf-8").read()
    assert "comp.type === 'textbox'" in runner_src
    assert "item.type === 'text'" in runner_src
    assert "Run Prediction" in runner_src
    print("PASS StudioView + LiveDemoRunner wired to render returned interface metadata and show diagnostic if missing")


def test_stale_modelflow_module_reset():
    """Ensure a pre-existing modelflow stub in sys.modules cannot hide _registry."""
    payload_b64 = base64.b64encode(
        json.dumps(
            {
                "code": USER_SNIPPET,
                "inputs": [],
                "inputSpecs": [],
                "outputSpecs": [],
                "executionMode": "script",
                "isPublicDemo": False,
            }
        ).encode("utf-8")
    ).decode("ascii")
    preamble = (
        "import sys, types\n"
        "stale = types.ModuleType('modelflow')\n"
        "class _OldIface:\n"
        "    def __init__(self, **kw): pass\n"
        "    def launch(self): return None\n"
        "stale.Interface = _OldIface\n"
        "stale.Textbox = lambda **kw: None\n"
        "sys.modules['modelflow'] = stale\n"
    )
    script = preamble + e2b_runner._E2B_BOOTSTRAP_TEMPLATE.replace("__PAYLOAD_B64__", payload_b64)
    proc = subprocess.run([sys.executable, "-I", "-c", script], text=True, capture_output=True, timeout=10)
    assert proc.returncode == 0, f"Bootstrap failed with stale module: {proc.stderr}"
    parsed = None
    for line in proc.stdout.splitlines():
        if e2b_runner._RESULT_MARKER in line:
            parsed = json.loads(line.split(e2b_runner._RESULT_MARKER, 1)[1].strip())
            break
    assert parsed is not None and parsed["ok"] is True
    assert parsed["interface"]["launched"] is True
    assert parsed["interface"]["inputs"][0]["label"] == "Enter your name"
    print("PASS stale sys.modules['modelflow'] is cleanly replaced per execution")


def test_health_capability_flags_and_proxy_flow():
    assert e2b_runner.RUNNER_VERSION == "2.8.0"
    assert e2b_runner.INTERFACE_METADATA_SUPPORTED is True
    assert e2b_runner.IMAGE_SERIALIZATION_SUPPORTED is True
    assert e2b_runner.AUDIO_SERIALIZATION_SUPPORTED is True
    assert e2b_runner.AUDIO_UPLOAD_BYTES_SUPPORTED is True
    assert e2b_runner.IMAGE_UPLOAD_BYTES_SUPPORTED is True
    assert e2b_runner.FILE_UPLOAD_BYTES_SUPPORTED is True
    assert e2b_runner.PDF_TEXT_EXTRACTION_SUPPORTED is True
    assert "pypdf" in e2b_runner.ALLOWED_PACKAGES
    assert "pypdf" in e2b_runner.DEFAULT_SANDBOX_PACKAGES

    main_src = open(os.path.join(REPO_ROOT, "backend/main.py"), encoding="utf-8").read()
    assert "version=RUNNER_VERSION" in main_src
    assert '"runnerVersion": RUNNER_VERSION' in main_src
    assert '"interfaceMetadataSupported": INTERFACE_METADATA_SUPPORTED' in main_src
    assert '"imageSerializationSupported": IMAGE_SERIALIZATION_SUPPORTED' in main_src
    assert '"audioSerializationSupported": AUDIO_SERIALIZATION_SUPPORTED' in main_src
    assert '"audioUploadBytesSupported": AUDIO_UPLOAD_BYTES_SUPPORTED' in main_src
    assert '"imageUploadBytesSupported": IMAGE_UPLOAD_BYTES_SUPPORTED' in main_src
    assert '"fileUploadBytesSupported": FILE_UPLOAD_BYTES_SUPPORTED' in main_src
    assert '"pdfTextExtractionSupported": PDF_TEXT_EXTRACTION_SUPPORTED' in main_src
    assert '"defaultSandboxPackages": sorted(DEFAULT_SANDBOX_PACKAGES)' in main_src
    assert '"e2bProbePypdfAvailable": probe["pypdfAvailable"]' in main_src
    assert '"e2bProbePypdfVersion": probe["pypdfVersion"]' in main_src
    assert '"pickleEnabled": False' in main_src

    try:
        from backend import main as fastapi_main  # noqa: E402
    except ModuleNotFoundError:
        fastapi_main = None

    if fastapi_main is not None:
        assert fastapi_main.app.version == e2b_runner.RUNNER_VERSION
        health_data = fastapi_main.health()
        assert health_data["runnerVersion"] == e2b_runner.RUNNER_VERSION
        assert health_data["interfaceMetadataSupported"] is True
        assert health_data["pdfTextExtractionSupported"] is True
        assert "pypdf" in health_data["allowedPackages"]
        assert "pypdf" in health_data["defaultSandboxPackages"]
        assert health_data["pickleEnabled"] is False

    server_src = open(os.path.join(REPO_ROOT, "server.ts"), encoding="utf-8").read()
    assert "return json;" in server_src
    assert "res.status(status).json(data);" in server_src
    assert "runnerVersion:" in server_src
    assert "interfaceMetadataSupported:" in server_src
    assert "executionMode: payload.isPublicDemo ? 'interface' : payload.executionMode || 'interface'" in server_src
    print("PASS backend/main.py /health exposes runnerVersion & interfaceMetadataSupported and server.ts preserves response")


def test_full_response_pipeline_through_execution_service():
    """Exercise bootstrap -> _extract_result_from_execution -> executionService.parseExecutionResponse."""
    payload_b64 = base64.b64encode(
        json.dumps(
            {
                "code": USER_SNIPPET,
                "inputs": [],
                "inputSpecs": [],
                "outputSpecs": [],
                "executionMode": "script",
                "isPublicDemo": False,
            }
        ).encode("utf-8")
    ).decode("ascii")
    script = e2b_runner._E2B_BOOTSTRAP_TEMPLATE.replace("__PAYLOAD_B64__", payload_b64)
    proc = subprocess.run([sys.executable, "-I", "-c", script], text=True, capture_output=True, timeout=10)
    assert proc.returncode == 0, proc.stderr

    fake_exec = types.SimpleNamespace(
        logs=types.SimpleNamespace(stdout=[proc.stdout], stderr=[proc.stderr]),
        results=[],
        error=None,
        text=None,
    )
    extracted = e2b_runner._extract_result_from_execution(fake_exec, "")
    assert extracted["ok"] is True
    assert isinstance(extracted.get("interface"), dict)

    # Verify src/services/executionService.ts parseExecutionResponse preserves interface verbatim
    exec_svc_src = open(os.path.join(REPO_ROOT, "src/services/executionService.ts"), encoding="utf-8").read()
    assert "const parsed = JSON.parse(rawText) as ExecutionResult;" in exec_svc_src
    assert "return parsed;" in exec_svc_src
    assert "return await parseExecutionResponse(resp);" in exec_svc_src

    start = exec_svc_src.index("export async function parseExecutionResponse(")
    end = exec_svc_src.index("export async function executePythonCode(")
    fn_src = (
        exec_svc_src[start:end]
        .replace("export async function parseExecutionResponse(resp: Response): Promise<ExecutionResult>", "async function parseExecutionResponse(resp)")
        .replace("JSON.parse(rawText) as ExecutionResult", "JSON.parse(rawText)")
    )
    js_check = (
        fn_src
        + "\n(async () => {\n"
        + f"  const raw = {json.dumps(json.dumps(extracted))};\n"
        + "  const resp = new Response(raw, { status: 200, headers: { 'Content-Type': 'application/json' } });\n"
        + "  const out = await parseExecutionResponse(resp);\n"
        + "  if (!out.ok || !out.interface || out.interface.launched !== true) { process.exit(2); }\n"
        + "  if (out.interface.inputs?.[0]?.type !== 'textbox' || out.interface.inputs?.[0]?.label !== 'Enter your name') { process.exit(3); }\n"
        + "  if (out.interface.outputs?.[0]?.type !== 'text' || out.interface.outputs?.[0]?.label !== 'Greeting') { process.exit(4); }\n"
        + "  if (!String(out.outputs?.[0]?.value || '').includes('Interface ready')) { process.exit(5); }\n"
        + "  console.log('JS_PARSE_OK');\n"
        + "})().catch((err) => { console.error(err); process.exit(1); });\n"
    )
    js_proc = subprocess.run(
        ["node", "-e", js_check],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        timeout=10,
    )
    assert js_proc.returncode == 0 and "JS_PARSE_OK" in js_proc.stdout, (
        f"parseExecutionResponse check failed (rc={js_proc.returncode}): {js_proc.stderr} {js_proc.stdout}"
    )
    print("PASS full pipeline (bootstrap -> _extract_result_from_execution -> parseExecutionResponse) preserves interface metadata")


def main():
    test_sdk_exports()
    test_user_snippet_registration_and_prediction()
    test_all_components_and_launched_precedence()
    test_normal_script_unchanged()
    test_server_side_metadata_sanitization()
    test_stale_modelflow_module_reset()
    test_health_capability_flags_and_proxy_flow()
    test_full_response_pipeline_through_execution_service()
    test_frontend_wiring()
    print("\nINTERFACE_RENDERING_TESTS_COMPLETE")


if __name__ == "__main__":
    main()
