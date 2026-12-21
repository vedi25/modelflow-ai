"""Automated tests for mf.AudioUpload binary byte transfer, server validation,
temp file cleanup, mocked E2B files.write staging, SDK parity, and regressions.

Note:
- Runs the real embedded E2B bootstrapper locally in isolated python3 -I
  subprocesses and mocks E2B Sandbox.create() to verify sandbox.files.write().
- Does NOT invoke live cloud E2B sandboxes (which require Render deployment of
  runnerVersion 2.5.0 and authenticated user credentials).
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
import wave

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend import e2b_runner  # noqa: E402


def _make_wav_bytes(sample_rate: int = 8000, frames: int = 800) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


def _make_m4a_bytes(payload_len: int = 256) -> bytes:
    # Minimal valid ISO BMFF ftyp box with 'M4A ' major brand
    ftyp = b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00M4A isommp42"
    return ftyp + (b"\x11\x22\x33\x44" * (payload_len // 4))


def _make_mp3_bytes() -> bytes:
    return b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + (b"\x00" * 64)


def _make_ogg_bytes() -> bytes:
    return b"OggS\x00\x02" + (b"\x00" * 40)


def _make_flac_bytes() -> bytes:
    return b"fLaC\x80\x00\x00\x22" + (b"\x00" * 40)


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


INSPECT_AUDIO_CODE = """
import modelflow as mf

def inspect_audio(audio):
    data = audio.read_bytes()
    with audio.open() as f:
        stream_head = f.read(4)
    audio.seek(0)
    stream_all = audio.read()
    assert stream_head == data[:4]
    assert stream_all == data
    assert bytes(audio) == data
    assert audio.bytes == data
    assert audio.data == data
    assert audio.getvalue() == data
    assert audio.to_bytes() == data
    assert audio.tell() == len(data)
    assert "dataBase64" not in dict(audio)
    assert "dataUrl" not in dict(audio)
    assert audio["name"] == audio.name
    assert audio["size"] == audio.size == len(data)
    assert audio["mime_type"] == audio.mime_type == audio["type"]
    return {
        "filename": audio.name,
        "size": audio.size,
        "mime_type": audio.mime_type,
        "bytes_read": len(data),
        "first4_hex": data[:4].hex(),
        "temp_path": audio.path,
    }

app = mf.Interface(
    fn=inspect_audio,
    inputs=mf.AudioUpload(label="Upload Audio"),
    outputs=mf.JSON(label="Audio Info"),
)
app.launch()
"""


def test_wav_and_m4a_via_database64_and_cleanup():
    wav = _make_wav_bytes()
    m4a = _make_m4a_bytes()
    cases = [
        ("sample.wav", wav, "audio/wav", "52494646"),
        ("Recording.m4a", m4a, "audio/mp4", "00000018"),
        ("clip.mp3", _make_mp3_bytes(), "audio/mpeg", "49443304"),
        ("voice.ogg", _make_ogg_bytes(), "audio/ogg", "4f676753"),
        ("track.flac", _make_flac_bytes(), "audio/flac", "664c6143"),
    ]
    for name, raw, expected_mime, expected_hex in cases:
        res = _run_bootstrap(
            INSPECT_AUDIO_CODE,
            inputs=[
                {
                    "_mfAudioUpload": True,
                    "name": name,
                    "size": 12345678,  # spoofed client size must be ignored
                    "type": "audio/fake",  # spoofed client mime must be ignored
                    "dataBase64": base64.b64encode(raw).decode("ascii"),
                }
            ],
            input_specs=[{"type": "audio_upload", "label": "Upload Audio"}],
            output_specs=[{"type": "json", "label": "Audio Info"}],
        )
        assert res["ok"] is True, f"{name} failed: {res}"
        info = res["outputs"][0]["value"]
        assert info["filename"] == name
        assert info["size"] == len(raw)
        assert info["mime_type"] == expected_mime
        assert info["bytes_read"] == len(raw)
        assert info["first4_hex"] == expected_hex
        temp_path = info["temp_path"]
        assert isinstance(temp_path, str) and temp_path.startswith("/tmp/mf_audio_in_")
        assert not os.path.exists(temp_path), f"Temp audio file leaked: {temp_path}"
        assert not os.path.exists(os.path.dirname(temp_path)), f"Temp dir leaked: {os.path.dirname(temp_path)}"
    print("PASS WAV, M4A, MP3, OGG, FLAC byte reads, API methods, spoof override, and temp cleanup")


def test_sandbox_path_staging_and_cleanup_on_error():
    m4a = _make_m4a_bytes(512)
    # 1. Success path
    td = tempfile.mkdtemp(prefix="mf_audio_in_")
    sp = os.path.join(td, "input_0.m4a")
    try:
        with open(sp, "wb") as f:
            f.write(m4a)
        res = _run_bootstrap(
            INSPECT_AUDIO_CODE,
            inputs=[
                {
                    "_mfAudioUpload": True,
                    "name": "Recording.m4a",
                    "size": len(m4a),
                    "type": "audio/mp4",
                    "mimeType": "audio/mp4",
                    "sandboxPath": sp,
                }
            ],
        )
        assert res["ok"] is True, res
        info = res["outputs"][0]["value"]
        assert info["filename"] == "Recording.m4a"
        assert info["size"] == len(m4a)
        assert info["mime_type"] == "audio/mp4"
        assert info["bytes_read"] == len(m4a)
        assert info["first4_hex"] == "00000018"
        assert not os.path.exists(td), "Staged sandbox temp dir must be deleted after execution"
    finally:
        shutil.rmtree(td, ignore_errors=True)

    # 2. Exception path must STILL clean up temp directory
    td_err = tempfile.mkdtemp(prefix="mf_audio_in_")
    sp_err = os.path.join(td_err, "input_0.wav")
    wav = _make_wav_bytes()
    crash_code = """
import modelflow as mf

def boom(audio):
    _ = audio.read_bytes()
    raise RuntimeError("intentional user failure")

app = mf.Interface(fn=boom, inputs=mf.AudioUpload(label="Audio"), outputs=mf.Text(label="Out"))
app.launch()
"""
    try:
        with open(sp_err, "wb") as f:
            f.write(wav)
        res = _run_bootstrap(
            crash_code,
            inputs=[
                {
                    "_mfAudioUpload": True,
                    "name": "boom.wav",
                    "size": len(wav),
                    "type": "audio/wav",
                    "mimeType": "audio/wav",
                    "sandboxPath": sp_err,
                }
            ],
        )
        assert res["ok"] is False and res["errorType"] == "RuntimeError"
        assert not os.path.exists(td_err), "Staged temp dir must be deleted even when user code raises"
    finally:
        shutil.rmtree(td_err, ignore_errors=True)

    # 3. Path traversal sandboxPath must be rejected
    res_trav = _run_bootstrap(
        INSPECT_AUDIO_CODE,
        inputs=[
            {
                "_mfAudioUpload": True,
                "name": "evil.wav",
                "sandboxPath": "/tmp/mf_audio_in_fake/../../etc/passwd",
            }
        ],
    )
    assert res_trav["ok"] is False and res_trav["errorType"] == "ValueError"
    print("PASS sandboxPath staging, cleanup on success & exception, and traversal rejection")


def test_server_validation_and_limits():
    wav = _make_wav_bytes()
    m4a = _make_m4a_bytes()

    # Spoofed metadata & path traversal filename sanitized
    sanitized, staged = e2b_runner.validate_and_stage_audio_inputs(
        [
            {
                "_mfAudioUpload": True,
                "name": "../../etc/Recording.m4a",
                "size": 1,
                "type": "audio/wav",
                "dataBase64": base64.b64encode(m4a).decode("ascii"),
            }
        ],
        [{"type": "audio_upload", "label": "Audio"}],
    )
    assert len(staged) == 1
    assert staged[0]["name"] == "Recording.m4a"
    assert staged[0]["size"] == len(m4a)
    assert staged[0]["mimeType"] == "audio/mp4"
    assert staged[0]["rawBytes"] == m4a
    assert sanitized[0]["name"] == "Recording.m4a"
    assert sanitized[0]["size"] == len(m4a)
    assert sanitized[0]["mimeType"] == "audio/mp4"
    assert "dataBase64" not in sanitized[0]
    assert sanitized[0]["sandboxPath"].startswith("/tmp/mf_audio_in_")
    assert sanitized[0]["sandboxPath"].endswith(".m4a")

    # Empty audio rejected
    for label, bad_item in [
        ("empty", {"_mfAudioUpload": True, "name": "empty.wav", "dataBase64": ""}),
        ("metadata-only", {"name": "Recording.m4a", "size": 116652, "type": "audio/x-m4a"}),
        ("invalid-b64", {"_mfAudioUpload": True, "name": "bad.wav", "dataBase64": "!!!not-base64!!!"}),
        (
            "non-audio",
            {
                "_mfAudioUpload": True,
                "name": "fake.wav",
                "type": "audio/wav",
                "dataBase64": base64.b64encode(b"NOT_AUDIO_FILE_CONTENT").decode("ascii"),
            },
        ),
        (
            "oversized",
            {
                "_mfAudioUpload": True,
                "name": "huge.wav",
                "type": "audio/wav",
                "dataBase64": base64.b64encode(b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * (8 * 1024 * 1024)).decode("ascii"),
            },
        ),
    ]:
        try:
            e2b_runner.validate_and_stage_audio_inputs([bad_item], [{"type": "audio_upload"}])
            raise AssertionError(f"Expected ValueError for {label}")
        except ValueError:
            pass

    # None is allowed for empty optional audio_upload slot
    san_none, staged_none = e2b_runner.validate_and_stage_audio_inputs([None], [{"type": "audio_upload"}])
    assert san_none == [None] and staged_none == []

    # Non-audio inputs untouched
    san_txt, staged_txt = e2b_runner.validate_and_stage_audio_inputs(
        ["hello", {"name": "doc.csv", "size": 10, "type": "text/csv"}],
        [{"type": "textbox"}, {"type": "file_upload"}],
    )
    assert san_txt == ["hello", {"name": "doc.csv", "size": 10, "type": "text/csv"}]
    assert staged_txt == []
    assert e2b_runner.detect_audio_mime_from_bytes(wav) == "audio/wav"
    assert e2b_runner.detect_audio_mime_from_bytes(b"\x00\x00\x00\x18ftypM4P \x00\x00\x00\x00") == "audio/mp4"
    print("PASS server-side validation, spoof override, empty/invalid/oversized rejection, and non-audio passthrough")


def test_execute_in_e2b_uses_files_write_and_kills_sandbox():
    m4a = _make_m4a_bytes(128)
    m4a_b64 = base64.b64encode(m4a).decode("ascii")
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
                {
                    "ok": True,
                    "outputs": [{"type": "json", "label": "Audio Info", "value": {"bytes_read": len(m4a)}}],
                    "stdout": "",
                    "stderr": "",
                }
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
            code=INSPECT_AUDIO_CODE,
            inputs=[
                {
                    "_mfAudioUpload": True,
                    "name": "Recording.m4a",
                    "size": 1,
                    "type": "audio/x-m4a",
                    "dataBase64": m4a_b64,
                }
            ],
            input_specs=[{"type": "audio_upload", "label": "Upload Audio"}],
            output_specs=[{"type": "json", "label": "Audio Info"}],
            timeout_sec=10,
        )
        assert res["ok"] is True, res
        assert len(writes) == 1
        assert writes[0][0].startswith("/tmp/mf_audio_in_") and writes[0][0].endswith(".m4a")
        assert writes[0][1] == m4a
        assert len(run_codes) >= 2 and "pypdf" in run_codes[0]
        assert all(m4a_b64 not in rc for rc in run_codes), "Raw base64 audio must NOT be embedded in any run_code script"
        assert killed["count"] == 1, "Sandbox must always be killed"

        # Invalid audio must fail with ValidationError BEFORE creating sandbox
        bad_res = e2b_runner.execute_in_e2b(
            code=INSPECT_AUDIO_CODE,
            inputs=[{"name": "Recording.m4a", "size": 116652, "type": "audio/x-m4a"}],
            input_specs=[{"type": "audio_upload", "label": "Upload Audio"}],
            output_specs=[{"type": "json", "label": "Audio Info"}],
            timeout_sec=10,
        )
        assert bad_res["ok"] is False and bad_res["errorType"] == "ValidationError"
        assert killed["count"] == 1, "Sandbox should not have been created for invalid audio"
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
    print("PASS execute_in_e2b transfers audio via sandbox.files.write, omits base64 from code, and kills sandbox")


def test_sdk_parity_and_regressions():
    sdk_dir = os.path.join(REPO_ROOT, "modelflow_sdk")
    if sdk_dir not in sys.path:
        sys.path.insert(0, sdk_dir)
    import modelflow as mf  # type: ignore

    wav = _make_wav_bytes()
    m4a = _make_m4a_bytes()
    comp = mf.AudioUpload(label="Upload Audio")

    uploaded = comp.validate(
        {
            "name": "../Recording.m4a",
            "size": 999,
            "type": "audio/wav",
            "dataBase64": base64.b64encode(m4a).decode("ascii"),
        }
    )
    assert isinstance(uploaded, mf.UploadedAudio)
    assert uploaded.name == "Recording.m4a"
    assert uploaded.size == len(m4a)
    assert uploaded.mime_type == "audio/mp4"
    assert uploaded.read_bytes() == m4a
    assert uploaded.open().read(4).hex() == "00000018"
    assert "dataBase64" not in dict(uploaded)

    # Raw bytes and binary stream supported in SDK
    assert comp.validate(wav).mime_type == "audio/wav"
    assert comp.validate(io.BytesIO(wav)).read_bytes() == wav

    # Metadata-only rejected in SDK
    try:
        comp.validate({"name": "Recording.m4a", "size": 116652, "type": "audio/x-m4a"})
        raise AssertionError("Expected ValueError for metadata-only dict")
    except ValueError:
        pass

    # Regression: Audio output round-trip works from uploaded WAV
    roundtrip_code = """
import modelflow as mf

def echo_audio(audio):
    return audio.read_bytes()

app = mf.Interface(
    fn=echo_audio,
    inputs=mf.AudioUpload(label="In Audio"),
    outputs=mf.Audio(label="Out Audio"),
)
app.launch()
"""
    res = _run_bootstrap(
        roundtrip_code,
        inputs=[
            {
                "_mfAudioUpload": True,
                "name": "echo.wav",
                "size": len(wav),
                "type": "audio/wav",
                "dataBase64": base64.b64encode(wav).decode("ascii"),
            }
        ],
    )
    assert res["ok"] is True, res
    out_audio = res["outputs"][0]
    assert out_audio["type"] == "audio"
    assert out_audio["mimeType"] == "audio/wav"
    assert out_audio["value"].startswith("data:audio/wav;base64,")
    assert out_audio["sizeBytes"] == len(wav)

    # Regression: ImageUpload and FileUpload now both require real validated file bytes
    tiny_png = base64.b64encode(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
    ).decode("ascii")
    tiny_csv = base64.b64encode(b"col1,col2\n1,2\n").decode("ascii")
    upload_reg_code = """
import modelflow as mf

def check(img, fl):
    return {"img": img["name"], "img_bytes": len(img.read_bytes()), "file": fl["name"], "file_bytes": len(fl.read_bytes())}

app = mf.Interface(
    fn=check,
    inputs=[mf.ImageUpload(label="Img"), mf.FileUpload(label="File")],
    outputs=mf.JSON(label="Res"),
)
app.launch()
"""
    reg_res = _run_bootstrap(
        upload_reg_code,
        inputs=[
            {"_mfImageUpload": True, "name": "photo.png", "size": 120, "type": "image/png", "dataBase64": tiny_png},
            {"_mfFileUpload": True, "name": "data.csv", "size": 45, "type": "text/csv", "dataBase64": tiny_csv},
        ],
    )
    assert reg_res["ok"] is True, reg_res
    assert reg_res["outputs"][0]["value"]["img"] == "photo.png"
    assert reg_res["outputs"][0]["value"]["img_bytes"] > 0
    assert reg_res["outputs"][0]["value"]["file"] == "data.csv"
    assert reg_res["outputs"][0]["value"]["file_bytes"] == len(b"col1,col2\n1,2\n")
    print("PASS modelflow_sdk parity, Audio output round-trip, ImageUpload & FileUpload regressions")


def test_express_and_frontend_wiring():
    server_src = open(os.path.join(REPO_ROOT, "server.ts"), encoding="utf-8").read()
    assert "express.json({ limit: '12mb' })" in server_src
    assert "req.path === '/api/python/execute'" in server_src
    assert "validateAndSanitizeAudioInputs" in server_src
    assert "detectUploadedAudioMime" in server_src
    assert "audioUploadBytesSupported:" in server_src
    assert "'M4P '" in server_src

    runner_src = open(os.path.join(REPO_ROOT, "src/components/LiveDemoRunner.tsx"), encoding="utf-8").read()
    assert "_mfAudioUpload: true" in runner_src
    assert "dataBase64: b64" in runner_src
    assert "readingFiles" in runner_src
    assert "file-upload-error" in runner_src
    assert "MAX_AUDIO_UPLOAD_BYTES = 8 * 1024 * 1024" in runner_src
    assert ".wav,.mp3,.m4a,.ogg,.flac,audio/*" in runner_src

    # Verify Express MIME detection logic directly with Node
    start = server_src.index("const MAX_AUDIO_UPLOAD_BYTES =")
    end = server_src.index("function validateAndSanitizeAudioInputs(")
    snippet = (
        "const path = require('node:path');\n"
        + server_src[start:end]
        .replace(": Buffer", "")
        .replace(": string | null", "")
        .replace(": unknown", "")
        .replace(": string", "")
        + "\n"
        + "const wav = Buffer.concat([Buffer.from('RIFF'), Buffer.alloc(4), Buffer.from('WAVE')]);\n"
        + "const m4a = Buffer.concat([Buffer.from([0,0,0,0x18]), Buffer.from('ftypM4A '), Buffer.alloc(4)]);\n"
        + "const bad = Buffer.from('NOT_AUDIO_DATA_AT_ALL');\n"
        + "if (detectUploadedAudioMime(wav) !== 'audio/wav') process.exit(2);\n"
        + "if (detectUploadedAudioMime(m4a) !== 'audio/mp4') process.exit(3);\n"
        + "if (detectUploadedAudioMime(bad) !== null) process.exit(4);\n"
        + "if (sanitizeUploadFilename('../../etc/Recording.m4a') !== 'Recording.m4a') process.exit(5);\n"
        + "console.log('NODE_AUDIO_UTIL_OK');\n"
    )
    js_proc = subprocess.run(["node", "-e", snippet], cwd=REPO_ROOT, text=True, capture_output=True, timeout=10)
    assert js_proc.returncode == 0 and "NODE_AUDIO_UTIL_OK" in js_proc.stdout, (
        f"Node audio util check failed: {js_proc.stderr} {js_proc.stdout}"
    )

    docs_src = open(os.path.join(REPO_ROOT, "src/data/docsData.ts"), encoding="utf-8").read()
    assert "audio.read_bytes()" in docs_src
    assert "audio.mime_type" in docs_src
    assert "data[:4].hex()" in docs_src
    print("PASS server.ts, LiveDemoRunner.tsx, Node MIME helper, and docs wiring verified")


def main():
    test_wav_and_m4a_via_database64_and_cleanup()
    test_sandbox_path_staging_and_cleanup_on_error()
    test_server_validation_and_limits()
    test_execute_in_e2b_uses_files_write_and_kills_sandbox()
    test_sdk_parity_and_regressions()
    test_express_and_frontend_wiring()
    print("\nAUDIO_UPLOAD_TESTS_COMPLETE")


if __name__ == "__main__":
    main()
