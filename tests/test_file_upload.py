"""Automated tests for mf.FileUpload binary byte transfer, UploadedFile API,
ZIP/DOCX/XLSX/PPTX/PDF/TXT/CSV/JSON content validation, server-side staging via
sandbox.files.write(), cleanup guarantees, SDK parity, and regressions.

Note:
- Runs the real embedded E2B bootstrapper locally in isolated python3 -I
  subprocesses and mocks E2B Sandbox.create() to verify sandbox.files.write().
- Does NOT invoke live cloud E2B sandboxes (which require Render deployment of
  runnerVersion 2.7.0 and authenticated user credentials).
"""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend import e2b_runner  # noqa: E402


def _make_ooxml_zip(prefix: str, inner_name: str, inner_content: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"></Types>',
        )
        zf.writestr(f"{prefix}{inner_name}", inner_content)
    return buf.getvalue()


def _make_docx_bytes(text: str = "Hello ModelFlow DOCX") -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    return _make_ooxml_zip("word/", "document.xml", xml)


def _make_xlsx_bytes() -> bytes:
    return _make_ooxml_zip("xl/", "workbook.xml", "<workbook/>")


def _make_pptx_bytes() -> bytes:
    return _make_ooxml_zip("ppt/", "presentation.xml", "<presentation/>")


def _make_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("hello.txt", "hi")
    return buf.getvalue()


def _make_pdf_bytes() -> bytes:
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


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


INSPECT_FILE_CODE = """
import zipfile
import xml.etree.ElementTree as ET
import modelflow as mf

def inspect_file(file):
    data = file.read_bytes()
    with file.open() as f:
        head = f.read(4)
    assert head == data[:4]
    assert file.read() == data
    assert file.tell() == len(data)
    assert file.readable() is True and file.seekable() is True and file.writable() is False
    assert bytes(file) == data
    assert file.bytes == data and file.data == data and file.getvalue() == data and file.to_bytes() == data
    assert "dataBase64" not in dict(file) and "dataUrl" not in dict(file)
    assert file["name"] == file.name
    assert file["size"] == file.size == len(data)
    assert file["type"] == file.type == file.mime_type == file["mime_type"]
    info = {
        "filename": file.name,
        "size": file.size,
        "mime_type": file.mime_type,
        "bytes_read": len(data),
        "temp_path": file.path,
    }
    if file.name.lower().endswith(".docx"):
        with zipfile.ZipFile(file) as zf:
            info["entries"] = sorted(zf.namelist())
            xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            info["text"] = "".join(root.itertext())
    return info

app = mf.Interface(
    fn=inspect_file,
    inputs=mf.FileUpload(label="Upload File"),
    outputs=mf.JSON(label="File Info"),
)
app.launch()
"""


def test_all_supported_formats_and_docx_zip_inspection():
    docx = _make_docx_bytes("VEDIKA sample docx content")
    cases = [
        ("notes.txt", b"Hello UTF-8 text\n", "text/plain"),
        ("data.csv", b"a,b\n1,2\n", "text/csv"),
        ("cfg.json", b'{"ok": true, "n": 3}', "application/json"),
        ("doc.pdf", _make_pdf_bytes(), "application/pdf"),
        ("VEDIKA_A277.docx", docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("sheet.xlsx", _make_xlsx_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("deck.pptx", _make_pptx_bytes(), "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
        ("archive.zip", _make_zip_bytes(), "application/zip"),
    ]
    for name, raw, expected_mime in cases:
        res = _run_bootstrap(
            INSPECT_FILE_CODE,
            inputs=[
                {
                    "_mfFileUpload": True,
                    "name": name,
                    "size": 99999999,  # spoofed client size ignored
                    "type": "application/fake",  # spoofed client MIME ignored
                    "dataBase64": base64.b64encode(raw).decode("ascii"),
                }
            ],
            input_specs=[{"type": "file_upload", "label": "Upload File"}],
            output_specs=[{"type": "json", "label": "File Info"}],
        )
        assert res["ok"] is True, f"{name} failed: {res}"
        info = res["outputs"][0]["value"]
        assert info["filename"] == name
        assert info["size"] == len(raw)
        assert info["bytes_read"] == len(raw)
        assert info["mime_type"] == expected_mime
        if name.endswith(".docx"):
            assert "word/document.xml" in info["entries"]
            assert info["text"] == "VEDIKA sample docx content"
        tp = info["temp_path"]
        assert isinstance(tp, str) and tp.startswith("/tmp/mf_file_in_")
        assert not os.path.exists(tp), f"Temp file leaked: {tp}"
        assert not os.path.exists(os.path.dirname(tp)), f"Temp dir leaked: {os.path.dirname(tp)}"
    print("PASS TXT, CSV, JSON, PDF, DOCX (with zipfile XML read), XLSX, PPTX, ZIP, spoof override & cleanup")


def test_sandbox_path_staging_cleanup_on_error_and_traversal():
    docx = _make_docx_bytes("Staged DOCX")
    td = tempfile.mkdtemp(prefix="mf_file_in_")
    sp = os.path.join(td, "input_0.docx")
    try:
        with open(sp, "wb") as f:
            f.write(docx)
        res = _run_bootstrap(
            INSPECT_FILE_CODE,
            inputs=[{"_mfFileUpload": True, "name": "staged.docx", "sandboxPath": sp}],
        )
        assert res["ok"] is True, res
        assert res["outputs"][0]["value"]["text"] == "Staged DOCX"
        assert not os.path.exists(td)
    finally:
        shutil.rmtree(td, ignore_errors=True)

    # Cleanup even when user code raises
    td_err = tempfile.mkdtemp(prefix="mf_file_in_")
    sp_err = os.path.join(td_err, "input_0.docx")
    crash_code = """
import modelflow as mf

def boom(file):
    _ = file.read_bytes()
    raise RuntimeError("boom")

app = mf.Interface(fn=boom, inputs=mf.FileUpload(label="File"), outputs=mf.Text(label="Out"))
app.launch()
"""
    try:
        with open(sp_err, "wb") as f:
            f.write(docx)
        res = _run_bootstrap(crash_code, inputs=[{"_mfFileUpload": True, "name": "boom.docx", "sandboxPath": sp_err}])
        assert res["ok"] is False and res["errorType"] == "RuntimeError"
        assert not os.path.exists(td_err)
    finally:
        shutil.rmtree(td_err, ignore_errors=True)

    # Path traversal rejected
    res_trav = _run_bootstrap(
        INSPECT_FILE_CODE,
        inputs=[{"_mfFileUpload": True, "name": "evil.txt", "sandboxPath": "/tmp/mf_file_in_x/../../etc/passwd"}],
    )
    assert res_trav["ok"] is False and res_trav["errorType"] == "ValueError"
    print("PASS sandboxPath staging, cleanup on success & exception, and traversal rejection")


def test_server_validation_limits_non_interference_and_mocked_e2b():
    docx = _make_docx_bytes("Server validated")
    san, staged = e2b_runner.validate_and_stage_file_inputs(
        [
            {
                "_mfFileUpload": True,
                "name": "../../secret/VEDIKA_A277.docx",
                "size": 1,
                "type": "text/plain",
                "dataBase64": base64.b64encode(docx).decode("ascii"),
            }
        ],
        [{"type": "file_upload", "label": "Doc", "fileTypes": [".docx", ".pdf"]}],
    )
    assert len(staged) == 1
    assert staged[0]["name"] == "VEDIKA_A277.docx"
    assert staged[0]["mimeType"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert staged[0]["size"] == len(docx)
    assert san[0]["sandboxPath"].startswith("/tmp/mf_file_in_") and san[0]["sandboxPath"].endswith(".docx")
    assert "dataBase64" not in san[0]

    # Audio and image validators must NOT touch file_upload payloads
    a_pass, a_staged = e2b_runner.validate_and_stage_audio_inputs(
        [{"_mfFileUpload": True, "name": "a.docx", "dataBase64": base64.b64encode(docx).decode("ascii")}],
        [{"type": "file_upload"}],
    )
    i_pass, i_staged = e2b_runner.validate_and_stage_image_inputs(
        [{"_mfFileUpload": True, "name": "a.docx", "dataBase64": base64.b64encode(docx).decode("ascii")}],
        [{"type": "file_upload"}],
    )
    assert a_staged == [] and i_staged == [] and a_pass[0]["_mfFileUpload"] is True and i_pass[0]["_mfFileUpload"] is True

    # Invalid cases rejected
    bad_cases = [
        ("empty", {"_mfFileUpload": True, "name": "e.txt", "dataBase64": ""}, None),
        ("metadata-only", {"name": "VEDIKA_A277.docx", "size": 3522351, "type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}, None),
        ("bad-b64", {"_mfFileUpload": True, "name": "bad.txt", "dataBase64": "***"}, None),
        ("disallowed-ext", {"_mfFileUpload": True, "name": "malware.exe", "dataBase64": base64.b64encode(b"MZ").decode("ascii")}, None),
        ("html-blocked", {"_mfFileUpload": True, "name": "page.html", "dataBase64": base64.b64encode(b"<html></html>").decode("ascii")}, None),
        ("binary-in-txt", {"_mfFileUpload": True, "name": "fake.txt", "dataBase64": base64.b64encode(b"abc\x00def").decode("ascii")}, None),
        ("bad-json", {"_mfFileUpload": True, "name": "bad.json", "dataBase64": base64.b64encode(b"{not json").decode("ascii")}, None),
        ("bad-pdf", {"_mfFileUpload": True, "name": "bad.pdf", "dataBase64": base64.b64encode(b"NOT_A_PDF").decode("ascii")}, None),
        ("zip-as-docx", {"_mfFileUpload": True, "name": "fake.docx", "dataBase64": base64.b64encode(_make_zip_bytes()).decode("ascii")}, None),
        ("filter-mismatch", {"_mfFileUpload": True, "name": "notes.txt", "dataBase64": base64.b64encode(b"hello").decode("ascii")}, [{"type": "file_upload", "fileTypes": [".docx"]}]),
        ("oversized", {"_mfFileUpload": True, "name": "huge.txt", "dataBase64": base64.b64encode(b"A" * (8 * 1024 * 1024 + 1)).decode("ascii")}, None),
    ]
    for label, bad_item, specs in bad_cases:
        try:
            e2b_runner.validate_and_stage_file_inputs([bad_item], specs or [{"type": "file_upload"}])
            raise AssertionError(f"Expected ValueError for {label}")
        except ValueError:
            pass

    # Mocked execute_in_e2b confirms sandbox.files.write() & sandbox.kill()
    docx_b64 = base64.b64encode(docx).decode("ascii")
    writes = []
    run_codes = []
    killed = {"count": 0}

    class FakeFiles:
        def write(self, path, data):
            writes.append((path, data))

    class FakeSandbox:
        def __init__(self):
            self.files = FakeFiles()

        @classmethod
        def create(cls, **kwargs):
            return cls()

        def run_code(self, code, timeout=15):
            run_codes.append(code)
            marker_out = e2b_runner._RESULT_MARKER + json.dumps(
                {"ok": True, "outputs": [{"type": "json", "label": "Out", "value": {"bytes": len(docx)}}]}
            )
            return types.SimpleNamespace(
                logs=types.SimpleNamespace(stdout=[marker_out + "\n"], stderr=[]),
                results=[],
                error=None,
                text=None,
            )

        def kill(self):
            killed["count"] += 1

    fake_mod = types.ModuleType("e2b_code_interpreter")
    fake_mod.Sandbox = FakeSandbox
    orig_mod = sys.modules.get("e2b_code_interpreter")
    orig_find = e2b_runner.is_e2b_sdk_installed
    orig_key = os.environ.get("E2B_API_KEY")
    sys.modules["e2b_code_interpreter"] = fake_mod
    e2b_runner.is_e2b_sdk_installed = lambda: True
    os.environ["E2B_API_KEY"] = "e2b_test_dummy_key_not_real"
    try:
        res = e2b_runner.execute_in_e2b(
            code=INSPECT_FILE_CODE,
            inputs=[{"_mfFileUpload": True, "name": "VEDIKA_A277.docx", "dataBase64": docx_b64}],
            input_specs=[{"type": "file_upload", "label": "Doc"}],
            output_specs=[{"type": "json", "label": "Out"}],
            timeout_sec=10,
        )
        assert res["ok"] is True and len(writes) == 1
        assert writes[0][0].startswith("/tmp/mf_file_in_") and writes[0][0].endswith(".docx")
        assert writes[0][1] == docx
        assert len(run_codes) >= 2 and "pypdf" in run_codes[0]
        assert all(docx_b64 not in rc for rc in run_codes), "Base64 file must NOT be embedded in any run_code script"
        assert killed["count"] == 1

        # Invalid file fails with ValidationError before creating sandbox
        bad_res = e2b_runner.execute_in_e2b(
            code=INSPECT_FILE_CODE,
            inputs=[{"name": "VEDIKA_A277.docx", "size": 3522351, "type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}],
            input_specs=[{"type": "file_upload", "label": "Doc"}],
            output_specs=[{"type": "json", "label": "Out"}],
            timeout_sec=10,
        )
        assert bad_res["ok"] is False and bad_res["errorType"] == "ValidationError"
        assert killed["count"] == 1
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
    print("PASS server validation (empty, ext, binary/JSON/PDF/OOXML, size, fileTypes), non-interference & mocked E2B")


def test_sdk_parity_express_and_ui_wiring():
    sdk_dir = os.path.join(REPO_ROOT, "modelflow_sdk")
    if sdk_dir not in sys.path:
        sys.path.insert(0, sdk_dir)
    import modelflow as mf  # type: ignore

    docx = _make_docx_bytes("SDK parity")
    comp = mf.FileUpload(label="Doc", file_types=[".docx"])
    uploaded = comp.validate(
        {"name": "../VEDIKA_A277.docx", "size": 1, "type": "text/plain", "dataBase64": base64.b64encode(docx).decode("ascii")}
    )
    assert isinstance(uploaded, mf.UploadedFile)
    assert uploaded.name == "VEDIKA_A277.docx"
    assert uploaded.size == len(docx)
    assert uploaded.mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert uploaded.read_bytes() == docx
    with zipfile.ZipFile(uploaded) as zf:
        assert "word/document.xml" in zf.namelist()
    assert "dataBase64" not in dict(uploaded)

    # Express server.ts Node check
    server_src = open(os.path.join(REPO_ROOT, "server.ts"), encoding="utf-8").read()
    assert "validateAndSanitizeFileInputs" in server_src
    assert "fileUploadBytesSupported:" in server_src
    start = server_src.index("const MAX_FILE_UPLOAD_BYTES =")
    end = server_src.index("function validateAndSanitizeFileInputs(")
    snippet = (
        server_src[start:end]
        .replace(": Record<string, string>", "")
        .replace(": Buffer", "")
        .replace(": string", "")
        .replace(": { ok: true; mimeType: string; extension: string } | { ok: false; error: string }", "")
        + "\n"
        + f"const docx = Buffer.from({json.dumps(base64.b64encode(docx).decode('ascii'))}, 'base64');\n"
        + f"const plainZip = Buffer.from({json.dumps(base64.b64encode(_make_zip_bytes()).decode('ascii'))}, 'base64');\n"
        + "const okDocx = detectAndValidateUploadedFile(docx, 'VEDIKA_A277.docx');\n"
        + "if (!okDocx.ok || okDocx.mimeType !== 'application/vnd.openxmlformats-officedocument.wordprocessingml.document') process.exit(2);\n"
        + "if (detectAndValidateUploadedFile(plainZip, 'fake.docx').ok) process.exit(3);\n"
        + "if (detectAndValidateUploadedFile(Buffer.from('MZ\\x00'), 'a.exe').ok) process.exit(4);\n"
        + "if (!detectAndValidateUploadedFile(Buffer.from('{\"a\":1}'), 'ok.json').ok) process.exit(5);\n"
        + "if (detectAndValidateUploadedFile(Buffer.from('{bad'), 'bad.json').ok) process.exit(6);\n"
        + "console.log('NODE_FILE_UTIL_OK');\n"
    )
    js_proc = subprocess.run(["node", "-e", snippet], cwd=REPO_ROOT, text=True, capture_output=True, timeout=10)
    assert js_proc.returncode == 0 and "NODE_FILE_UTIL_OK" in js_proc.stdout, (
        f"Node file util check failed: {js_proc.stderr} {js_proc.stdout}"
    )

    runner_src = open(os.path.join(REPO_ROOT, "src/components/LiveDemoRunner.tsx"), encoding="utf-8").read()
    assert "_mfFileUpload: true" in runner_src
    assert "MAX_FILE_UPLOAD_BYTES = 8 * 1024 * 1024" in runner_src
    assert ".txt,.csv,.json,.pdf,.docx,.xlsx,.pptx,.zip" in runner_src
    assert "Reading file…" in runner_src

    docs_src = open(os.path.join(REPO_ROOT, "src/data/docsData.ts"), encoding="utf-8").read()
    assert "zipfile.ZipFile(file)" in docs_src
    assert "file.read_bytes()" in docs_src
    print("PASS modelflow_sdk UploadedFile parity, Node file validator, LiveDemoRunner & docs wiring")


def main():
    test_all_supported_formats_and_docx_zip_inspection()
    test_sandbox_path_staging_cleanup_on_error_and_traversal()
    test_server_validation_limits_non_interference_and_mocked_e2b()
    test_sdk_parity_express_and_ui_wiring()
    print("\nFILE_UPLOAD_TESTS_COMPLETE")


if __name__ == "__main__":
    main()
