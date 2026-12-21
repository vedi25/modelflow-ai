"""Automated tests for pypdf PDF text extraction support in ModelFlow AI's E2B runner.

Clearly distinguishes:
1. Allowlist, install-script builder, and health capability checks (always run).
2. Local bootstrapper PDF byte reading, page-count, text-extraction, and invalid-PDF
   tests (real pypdf tests run only if pypdf is installed locally; otherwise marked SKIP).
3. Mocked E2B sandbox lifecycle tests proving pypdf installation runs in every fresh
   sandbox (including public demos with packages=[]), fails closed when required PDF
   dependencies fail to install, tolerates optional pre-install failures for unrelated
   scripts, updates probe status accurately, scrubs secrets, and always kills sandboxes.
4. Live E2B sandbox test (runs ONLY when E2B_API_KEY and e2b-code-interpreter exist locally).
"""

from __future__ import annotations

import base64
import importlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import types

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend import e2b_runner  # noqa: E402


def _build_valid_pdf(pages: list[str]) -> bytes:
    """Build a valid multi-page PDF 1.4 with Helvetica text streams and exact xref offsets."""
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder
    pages_id = add_obj(b"")  # placeholder
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for text in pages:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT\n/F1 12 Tf\n72 720 Td\n({escaped}) Tj\nET\n".encode("latin-1")
        content_id = add_obj(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream")
        page_id = add_obj(
            (
                f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _run_bootstrap(code: str, inputs=None, input_specs=None, output_specs=None, execution_mode: str = "interface"):
    payload_b64 = base64.b64encode(
        json.dumps(
            {
                "code": code,
                "inputs": inputs if inputs is not None else [],
                "inputSpecs": input_specs or [],
                "outputSpecs": output_specs or [],
                "executionMode": execution_mode,
                "isPublicDemo": False,
            }
        ).encode("utf-8")
    ).decode("ascii")
    script = e2b_runner._E2B_BOOTSTRAP_TEMPLATE.replace("__PAYLOAD_B64__", payload_b64)
    proc = subprocess.run([sys.executable, "-I", "-c", script], text=True, capture_output=True, timeout=10)
    assert proc.returncode == 0, f"Bootstrap failed (rc={proc.returncode}): {proc.stderr}\n{proc.stdout}"
    for line in proc.stdout.splitlines():
        if e2b_runner._RESULT_MARKER in line:
            return json.loads(line.split(e2b_runner._RESULT_MARKER, 1)[1].strip())
    raise AssertionError(f"Missing marker in stdout: {proc.stdout}")


PDF_READER_CODE = """
import io
import pypdf
import modelflow as mf

def read_pdf(file):
    data = file.read_bytes()
    reader = pypdf.PdfReader(io.BytesIO(data))
    pages_text = [(page.extract_text() or "").strip() for page in reader.pages]
    return {
        "filename": file.name,
        "mime_type": file.mime_type,
        "bytes_read": len(data),
        "page_count": len(reader.pages),
        "pages": pages_text,
        "full_text": "\\n".join(pages_text),
        "temp_path": file.path,
    }

app = mf.Interface(
    fn=read_pdf,
    inputs=mf.FileUpload(label="Upload PDF", file_types=[".pdf"]),
    outputs=mf.JSON(label="PDF Content"),
)
app.launch()
"""


def test_allowlist_install_script_and_capabilities():
    assert e2b_runner.RUNNER_VERSION == "2.8.0"
    assert e2b_runner.PDF_TEXT_EXTRACTION_SUPPORTED is True
    assert "pypdf" in e2b_runner.ALLOWED_PACKAGES
    assert "pypdf" in e2b_runner.DEFAULT_SANDBOX_PACKAGES
    assert e2b_runner.PACKAGE_IMPORT_MAP.get("pypdf") == "pypdf"
    assert e2b_runner.validate_requested_packages(["pypdf", "PYPDF"]) == ["pypdf"]

    script = e2b_runner._build_package_install_script(["pypdf"], check_pypdf_version=True)
    assert "importlib.util.find_spec(mod) is None" in script
    assert "pip" in script and "pypdf>=5.0.0,<7.0.0" in script
    assert e2b_runner._PYPDF_VERSION_MARKER in script

    # Reject disallowed package in install script builder
    try:
        e2b_runner._build_package_install_script(["evil-pkg"])
        raise AssertionError("Expected ValueError for disallowed package")
    except ValueError:
        pass

    # Check _execution_requires_pypdf detection
    assert e2b_runner._execution_requires_pypdf("import pypdf", [], []) is True
    assert e2b_runner._execution_requires_pypdf("print(1)", ["pypdf"], []) is True
    assert e2b_runner._execution_requires_pypdf("print(1)", [], [{"extension": ".pdf"}]) is True
    assert e2b_runner._execution_requires_pypdf("print(2 + 2)", [], []) is False

    # Verify health fields wired in Express and TypeScript types
    server_src = open(os.path.join(REPO_ROOT, "server.ts"), encoding="utf-8").read()
    types_src = open(os.path.join(REPO_ROOT, "src/types/modelflow.ts"), encoding="utf-8").read()
    docs_src = open(os.path.join(REPO_ROOT, "src/data/docsData.ts"), encoding="utf-8").read()
    for field in (
        "pdfTextExtractionSupported",
        "defaultSandboxPackages",
        "e2bProbePypdfAvailable",
        "e2bProbePypdfVersion",
        "e2bProbePypdfError",
    ):
        assert field in server_src, f"Missing {field} in server.ts"
        assert field in types_src, f"Missing {field} in src/types/modelflow.ts"
    assert "pypdf.PdfReader(io.BytesIO(data))" in docs_src
    print("PASS pypdf allowlist, install script builder, detection, and health/docs wiring")


def test_pdf_validation_and_invalid_pdfs():
    valid_pdf = _build_valid_pdf(["Page One ModelFlow", "Page Two PDF Text"])

    # Valid PDF passes server-side validation & staging
    san, staged = e2b_runner.validate_and_stage_file_inputs(
        [
            {
                "_mfFileUpload": True,
                "name": "../../docs/sample.pdf",
                "size": 1,
                "type": "text/plain",
                "dataBase64": base64.b64encode(valid_pdf).decode("ascii"),
            }
        ],
        [{"type": "file_upload", "fileTypes": [".pdf"]}],
    )
    assert len(staged) == 1
    assert staged[0]["name"] == "sample.pdf"
    assert staged[0]["mimeType"] == "application/pdf"
    assert staged[0]["extension"] == ".pdf"
    assert staged[0]["rawBytes"] == valid_pdf
    assert san[0]["sandboxPath"].startswith("/tmp/mf_file_in_") and san[0]["sandboxPath"].endswith(".pdf")

    # Invalid PDFs rejected by server validation
    bad_cases = [
        ("empty-pdf", b""),
        ("text-as-pdf", b"Not actually a PDF document"),
        ("zip-as-pdf", b"PK\x03\x04fakezip"),
        ("oversized-pdf", b"%PDF-1.4\n" + b"0" * (8 * 1024 * 1024)),
    ]
    for label, payload in bad_cases:
        try:
            e2b_runner.detect_and_validate_file_content(payload, f"{label}.pdf")
            raise AssertionError(f"Expected ValueError for {label}")
        except ValueError:
            pass

    # Bootstrapper reads raw PDF bytes even without pypdf installed
    byte_check_code = """
import io
import modelflow as mf

def inspect_pdf_bytes(file):
    data = file.read_bytes()
    stream_data = io.BytesIO(data).read()
    assert data == stream_data
    assert data.startswith(b"%PDF-1.4")
    return {
        "name": file.name,
        "mime_type": file.mime_type,
        "size": file.size,
        "bytes_read": len(data),
        "temp_path": file.path,
    }

app = mf.Interface(fn=inspect_pdf_bytes, inputs=mf.FileUpload(label="PDF", file_types=[".pdf"]), outputs=mf.JSON(label="Info"))
app.launch()
"""
    res = _run_bootstrap(
        byte_check_code,
        inputs=[{"_mfFileUpload": True, "name": "multi.pdf", "dataBase64": base64.b64encode(valid_pdf).decode("ascii")}],
        input_specs=[{"type": "file_upload", "label": "PDF", "fileTypes": [".pdf"]}],
        output_specs=[{"type": "json", "label": "Info"}],
    )
    assert res["ok"] is True, res
    info = res["outputs"][0]["value"]
    assert info["bytes_read"] == len(valid_pdf)
    assert info["mime_type"] == "application/pdf"
    assert not os.path.exists(info["temp_path"])
    assert not os.path.exists(os.path.dirname(info["temp_path"]))

    # Invalid non-%PDF- header rejected inside bootstrapper
    bad_res = _run_bootstrap(
        byte_check_code,
        inputs=[{"_mfFileUpload": True, "name": "fake.pdf", "dataBase64": base64.b64encode(b"NOPE").decode("ascii")}],
    )
    assert bad_res["ok"] is False and bad_res["errorType"] == "ValueError"

    # Real pypdf page counting, text extraction, and corrupt PDF error handling (when installed locally)
    if importlib.util.find_spec("pypdf") is not None:
        ext_res = _run_bootstrap(
            PDF_READER_CODE,
            inputs=[{"_mfFileUpload": True, "name": "multi.pdf", "dataBase64": base64.b64encode(valid_pdf).decode("ascii")}],
            input_specs=[{"type": "file_upload", "label": "Upload PDF", "fileTypes": [".pdf"]}],
            output_specs=[{"type": "json", "label": "PDF Content"}],
        )
        assert ext_res["ok"] is True, ext_res
        out = ext_res["outputs"][0]["value"]
        assert out["page_count"] == 2
        assert "Page One ModelFlow" in out["pages"][0]
        assert "Page Two PDF Text" in out["pages"][1]
        assert not os.path.exists(out["temp_path"])

        # Corrupt PDF with valid header fails cleanly inside pypdf and cleans up temp file
        corrupt_pdf = b"%PDF-1.4\ncorrupted garbage bytes without xref\n"
        corrupt_res = _run_bootstrap(
            PDF_READER_CODE,
            inputs=[{"_mfFileUpload": True, "name": "corrupt.pdf", "dataBase64": base64.b64encode(corrupt_pdf).decode("ascii")}],
            input_specs=[{"type": "file_upload", "label": "Upload PDF", "fileTypes": [".pdf"]}],
            output_specs=[{"type": "json", "label": "PDF Content"}],
        )
        assert corrupt_res["ok"] is False
        print("PASS local pypdf real PDF byte reading, page count (2), text extraction, and corrupt PDF rejection")
    else:
        print("SKIP local pypdf extraction test (pypdf is not installed in this preview container; PDF byte reading & validation PASSED)")


def test_mocked_e2b_fresh_sandbox_pypdf_install_and_probe():
    valid_pdf = _build_valid_pdf(["Sandbox Page 1"])
    pdf_b64 = base64.b64encode(valid_pdf).decode("ascii")
    fake_secret = "e2b_pdf_test_secret_never_leak_9999"

    def make_fake_sdk(install_mode: str):
        # install_mode: "ok" | "missing_marker" | "install_error"
        sandboxes = []

        class FakeSandbox:
            def __init__(self):
                self.calls = []
                self.writes = []
                self.killed = False
                self.files = types.SimpleNamespace(write=lambda p, d: self.writes.append((p, d)))
                sandboxes.append(self)

            @classmethod
            def create(cls, **kwargs):
                return cls()

            def run_code(self, code, timeout=15):
                self.calls.append((code, timeout))
                if code == "print(2 + 2)":
                    return types.SimpleNamespace(
                        logs=types.SimpleNamespace(stdout=["4\n"], stderr=[]),
                        results=[],
                        error=None,
                        text="4",
                    )
                if "importlib.util.find_spec('pypdf')" in code:
                    if install_mode == "install_error":
                        return types.SimpleNamespace(
                            logs=types.SimpleNamespace(stdout=[], stderr=[]),
                            results=[],
                            error=types.SimpleNamespace(name="CalledProcessError", value=f"pip failed secret={fake_secret}"),
                            text=None,
                        )
                    stdout = [f"{e2b_runner._PYPDF_VERSION_MARKER}5.4.0\n"] if install_mode == "ok" else []
                    return types.SimpleNamespace(
                        logs=types.SimpleNamespace(stdout=stdout, stderr=[]),
                        results=[],
                        error=None,
                        text=None,
                    )
                marker = e2b_runner._RESULT_MARKER + json.dumps(
                    {"ok": True, "outputs": [{"type": "json", "label": "PDF Content", "value": {"page_count": 1}}]}
                )
                return types.SimpleNamespace(
                    logs=types.SimpleNamespace(stdout=[marker + "\n"], stderr=[]),
                    results=[],
                    error=None,
                    text=None,
                )

            def kill(self):
                self.killed = True

        mod = types.ModuleType("e2b_code_interpreter")
        mod.__spec__ = importlib.machinery.ModuleSpec("e2b_code_interpreter", None)
        mod.Sandbox = FakeSandbox
        return mod, sandboxes

    orig_mod = sys.modules.get("e2b_code_interpreter")
    orig_find = e2b_runner.is_e2b_sdk_installed
    orig_key = os.environ.get("E2B_API_KEY")
    e2b_runner.is_e2b_sdk_installed = lambda: True
    os.environ["E2B_API_KEY"] = fake_secret
    try:
        # 1. Public demo with packages=[] STILL installs pypdf in fresh sandbox
        mod, sbs = make_fake_sdk("ok")
        sys.modules["e2b_code_interpreter"] = mod
        res = e2b_runner.execute_in_e2b(
            code=PDF_READER_CODE,
            inputs=[{"_mfFileUpload": True, "name": "demo.pdf", "dataBase64": pdf_b64}],
            input_specs=[{"type": "file_upload", "label": "PDF", "fileTypes": [".pdf"]}],
            output_specs=[{"type": "json", "label": "PDF Content"}],
            timeout_sec=10,
            is_public_demo=True,
            packages=[],
        )
        assert res["ok"] is True and res["pypdfAvailable"] is True and res["pypdfVersion"] == "5.4.0"
        assert len(sbs) == 1 and sbs[0].killed is True
        assert len(sbs[0].writes) == 1 and sbs[0].writes[0][1] == valid_pdf
        assert "pypdf>=5.0.0,<7.0.0" in sbs[0].calls[0][0]
        assert all(pdf_b64 not in c[0] for c in sbs[0].calls)

        # 2. Required pypdf install failure returns DependencyInstallError & scrubs secret
        mod, sbs = make_fake_sdk("install_error")
        sys.modules["e2b_code_interpreter"] = mod
        fail_res = e2b_runner.execute_in_e2b(
            code=PDF_READER_CODE,
            inputs=[{"_mfFileUpload": True, "name": "demo.pdf", "dataBase64": pdf_b64}],
            input_specs=[{"type": "file_upload", "label": "PDF"}],
            output_specs=[{"type": "json", "label": "PDF Content"}],
            timeout_sec=10,
        )
        assert fail_res["ok"] is False and fail_res["errorType"] == "DependencyInstallError"
        assert fail_res["pypdfAvailable"] is False
        assert fake_secret not in json.dumps(fail_res)
        assert sbs[0].killed is True

        # 3. Missing pypdf version marker when required fails closed
        mod, sbs = make_fake_sdk("missing_marker")
        sys.modules["e2b_code_interpreter"] = mod
        miss_res = e2b_runner.execute_in_e2b(
            code="import pypdf\nprint(pypdf.__version__)",
            inputs=[],
            input_specs=[],
            output_specs=[],
            timeout_sec=10,
        )
        assert miss_res["ok"] is False and miss_res["errorType"] == "DependencyInstallError"
        assert sbs[0].killed is True

        # 4. Unrelated script still succeeds when background pypdf pre-install fails (reports pypdfAvailable=False)
        mod, sbs = make_fake_sdk("install_error")
        sys.modules["e2b_code_interpreter"] = mod
        ok_res = e2b_runner.execute_in_e2b(
            code="print(2 + 2)",
            inputs=[],
            input_specs=[],
            output_specs=[],
            timeout_sec=10,
        )
        assert ok_res["ok"] is True and ok_res["pypdfAvailable"] is False
        assert sbs[0].killed is True

        # 5. Health probe records pypdf availability and version honestly
        mod, sbs = make_fake_sdk("ok")
        sys.modules["e2b_code_interpreter"] = mod
        probe_ok = e2b_runner.run_e2b_health_probe(timeout_sec=10)
        assert probe_ok["ok"] is True and probe_ok["pypdfAvailable"] is True and probe_ok["pypdfVersion"] == "5.4.0"
        assert sbs[0].killed is True

        mod, sbs = make_fake_sdk("install_error")
        sys.modules["e2b_code_interpreter"] = mod
        probe_fail = e2b_runner.run_e2b_health_probe(timeout_sec=10)
        assert probe_fail["ok"] is True and probe_fail["pypdfAvailable"] is False
        assert fake_secret not in json.dumps(probe_fail)
        assert sbs[0].killed is True
    finally:
        if orig_mod is None:
            sys.modules.pop("e2b_code_interpreter", None)
        else:
            sys.modules["e2b_code_interpreter"] = orig_mod
        e2b_runner.is_e2b_sdk_installed = orig_find
        if orig_key is None:
            os.environ.pop("E2B_API_KEY", None)
        else:
            os.environ["E2B_API_KEY"] = orig_key

    print("PASS mocked E2B fresh sandbox pypdf auto-install, fail-closed required errors, unrelated fallback, probe & cleanup")


def test_live_e2b_pdf_extraction_if_configured():
    if not (os.environ.get("E2B_API_KEY") and e2b_runner.is_e2b_sdk_installed()):
        print("SKIP LIVE E2B PDF EXTRACTION (E2B_API_KEY or e2b-code-interpreter not available in this environment)")
        return
    valid_pdf = _build_valid_pdf(["Live E2B Page One", "Live E2B Page Two"])
    res = e2b_runner.execute_in_e2b(
        code=PDF_READER_CODE,
        inputs=[{"_mfFileUpload": True, "name": "live.pdf", "dataBase64": base64.b64encode(valid_pdf).decode("ascii")}],
        input_specs=[{"type": "file_upload", "label": "Upload PDF", "fileTypes": [".pdf"]}],
        output_specs=[{"type": "json", "label": "PDF Content"}],
        timeout_sec=25,
    )
    assert res["ok"] is True and res.get("pypdfAvailable") is True, res
    out = res["outputs"][0]["value"]
    assert out["page_count"] == 2
    assert "Live E2B Page One" in out["pages"][0]
    assert "Live E2B Page Two" in out["pages"][1]
    print(f"PASS LIVE E2B PDF EXTRACTION (pypdf {res.get('pypdfVersion')}, 2 pages extracted)")


def main():
    test_allowlist_install_script_and_capabilities()
    test_pdf_validation_and_invalid_pdfs()
    test_mocked_e2b_fresh_sandbox_pypdf_install_and_probe()
    test_live_e2b_pdf_extraction_if_configured()
    print("\nPDF_EXTRACTION_TESTS_COMPLETE")


if __name__ == "__main__":
    main()
