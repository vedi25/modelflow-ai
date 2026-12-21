"""Automated tests for mf.ImageUpload binary transfer, Pillow Image.open(image)
compatibility, server-side magic-byte/size/pixel validation, sandbox.files.write
staging, temp file cleanup, SDK parity, and regressions.

Note:
- Runs the real embedded E2B bootstrapper locally in isolated python3 -I
  subprocesses and mocks E2B Sandbox.create() to verify sandbox.files.write().
- Uses real Pillow (PIL) when installed in the test environment to verify
  direct Image.open(image) decoding and top-left pixel readout, and gracefully
  reports if PIL is absent.
- Does NOT invoke live cloud E2B sandboxes (which require Render deployment of
  runnerVersion 2.6.0 and authenticated user credentials).
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import types
import zlib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend import e2b_runner  # noqa: E402

HAS_PIL = bool(importlib.util.find_spec("PIL"))


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _make_png_bytes(width: int = 2, height: int = 2, rgb: tuple[int, int, int] = (255, 10, 20)) -> bytes:
    """Create a valid RGB PNG using only the Python standard library."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_rows = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    idat = zlib.compress(raw_rows)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _make_png_header_bomb(width: int = 10000, height: int = 10000) -> bytes:
    """Valid PNG signature + IHDR claiming 100 MP (exceeds 25 MP limit) without allocating huge pixels."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IEND", b"")


def _make_gif_bytes(width: int = 2, height: int = 3) -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00\x3b"


def _make_webp_vp8l_bytes(width: int = 4, height: int = 5) -> bytes:
    # Minimal RIFF WEBP VP8L header with packed 14-bit (w-1), (h-1)
    bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    payload = b"\x2f" + struct.pack("<I", bits) + b"\x00" * 10
    chunk = b"VP8L" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def _make_jpeg_stub_bytes(width: int = 640, height: int = 480) -> bytes:
    # Minimal JPEG header with SOI + SOF0 frame dimensions + EOI (for header parser checks)
    sof0 = b"\xff\xc0" + struct.pack(">HBHH", 11, 8, height, width) + b"\x01\x01\x11\x00"
    return b"\xff\xd8" + b"\xff\xe0\x00\x04\x00\x00" + sof0 + b"\xff\xd9"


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


INSPECT_IMAGE_BYTES_CODE = """
import modelflow as mf

def inspect_image(image):
    data = image.read_bytes()
    with image.open() as f:
        head = f.read(8)
    # Simulate reading stream first, then checking seek/tell
    first_read = image.read()
    assert head == data[:8]
    assert first_read == data
    assert image.tell() == len(data)
    assert image.readable() is True
    assert image.seekable() is True
    assert image.writable() is False
    assert image.closed is False
    assert bytes(image) == data
    assert image.bytes == data
    assert image.data == data
    assert image.getvalue() == data
    assert image.to_bytes() == data
    assert "dataBase64" not in dict(image)
    assert "dataUrl" not in dict(image)
    assert image["name"] == image.name
    assert image["size"] == image.size == len(data)
    assert image["type"] == image.type == image.mime_type == image["mime_type"]
    # Verify stream seek back to 0 works for Pillow
    image.seek(0)
    assert image.read(4) == data[:4]
    return {
        "filename": image.name,
        "bytes": len(data),
        "mime_type": image.mime_type,
        "width": image.width,
        "height": image.height,
        "first4_hex": data[:4].hex(),
        "temp_path": image.path,
    }

app = mf.Interface(
    fn=inspect_image,
    inputs=mf.ImageUpload(label="Upload Image"),
    outputs=mf.JSON(label="Image Info"),
)
app.launch()
"""


def test_png_gif_webp_jpeg_bytes_api_and_cleanup():
    png = _make_png_bytes(4, 3, (12, 34, 56))
    gif = _make_gif_bytes(2, 3)
    webp = _make_webp_vp8l_bytes(4, 5)
    jpeg = _make_jpeg_stub_bytes(640, 480)
    cases = [
        ("sample.png", png, "image/png", 4, 3, "89504e47"),
        ("anim.gif", gif, "image/gif", 2, 3, "47494638"),
        ("pic.webp", webp, "image/webp", 4, 5, "52494646"),
        ("photo.jpg", jpeg, "image/jpeg", 640, 480, "ffd8ffe0"),
    ]
    for name, raw, expected_mime, exp_w, exp_h, exp_hex in cases:
        res = _run_bootstrap(
            INSPECT_IMAGE_BYTES_CODE,
            inputs=[
                {
                    "_mfImageUpload": True,
                    "name": name,
                    "size": 99999999,  # spoofed client size must be ignored
                    "type": "image/fake",  # spoofed client MIME must be ignored
                    "dataBase64": base64.b64encode(raw).decode("ascii"),
                }
            ],
            input_specs=[{"type": "image_upload", "label": "Upload Image"}],
            output_specs=[{"type": "json", "label": "Image Info"}],
        )
        assert res["ok"] is True, f"{name} failed: {res}"
        info = res["outputs"][0]["value"]
        assert info["filename"] == name
        assert info["bytes"] == len(raw)
        assert info["mime_type"] == expected_mime
        assert info["width"] == exp_w
        assert info["height"] == exp_h
        assert info["first4_hex"] == exp_hex
        tp = info["temp_path"]
        assert isinstance(tp, str) and tp.startswith("/tmp/mf_image_in_")
        assert not os.path.exists(tp), f"Temp image leaked: {tp}"
        assert not os.path.exists(os.path.dirname(tp)), f"Temp image dir leaked: {os.path.dirname(tp)}"
    print("PASS PNG, GIF, WebP, JPEG byte reads, stream API, spoof override, dimensions, and temp cleanup")


def test_pillow_image_open_direct():
    png = _make_png_bytes(5, 4, (201, 42, 99))
    if HAS_PIL:
        pil_code = """
from PIL import Image
import modelflow as mf

def inspect_image(image):
    data = image.read_bytes()
    # Intentionally read stream once to verify Pillow still seeks to 0 and opens directly!
    _ = image.read(3)
    with Image.open(image) as img:
        return {
            "filename": image.name,
            "bytes": len(data),
            "width": img.width,
            "height": img.height,
            "mode": img.mode,
            "top_left_pixel": list(img.getpixel((0, 0))),
            "dict_type": image["type"],
            "temp_path": image.path,
        }

app = mf.Interface(
    fn=inspect_image,
    inputs=mf.ImageUpload(label="Upload Image"),
    outputs=mf.JSON(label="Image Info"),
)
app.launch()
"""
        res = _run_bootstrap(
            pil_code,
            inputs=[
                {
                    "_mfImageUpload": True,
                    "name": "swatch.png",
                    "size": len(png),
                    "type": "image/png",
                    "dataBase64": base64.b64encode(png).decode("ascii"),
                }
            ],
            input_specs=[{"type": "image_upload", "label": "Upload Image"}],
            output_specs=[{"type": "json", "label": "Image Info"}],
        )
        assert res["ok"] is True, res
        out = res["outputs"][0]["value"]
        assert out["filename"] == "swatch.png"
        assert out["bytes"] == len(png)
        assert out["width"] == 5 and out["height"] == 4
        assert out["mode"] == "RGB"
        assert out["top_left_pixel"] == [201, 42, 99]
        assert out["dict_type"] == "image/png"
        assert not os.path.exists(out["temp_path"])
        print("PASS real PIL.Image.open(image) decoded PNG directly and returned top-left pixel")
    else:
        # Also verify file-like protocol with a minimal Pillow-behavior double inside isolated python3 -I
        pil_proto_code = """
import io
import modelflow as mf

def fake_pil_open(fp):
    assert hasattr(fp, "read") and hasattr(fp, "seek") and hasattr(fp, "tell")
    assert fp.readable() and fp.seekable() and not fp.writable()
    fp.seek(0)
    header = fp.read(8)
    assert header == b"\\x89PNG\\r\\n\\x1a\\n"
    fp.seek(0)
    return fp.read()

def inspect_image(image):
    raw_via_read = image.read(3)
    assert raw_via_read == b"\\x89PN"
    full = fake_pil_open(image)
    assert full == image.read_bytes()
    return {"bytes": len(full), "width": image.width, "height": image.height}

app = mf.Interface(fn=inspect_image, inputs=mf.ImageUpload(label="Img"), outputs=mf.JSON(label="Out"))
app.launch()
"""
        res = _run_bootstrap(
            pil_proto_code,
            inputs=[{"_mfImageUpload": True, "name": "swatch.png", "dataBase64": base64.b64encode(png).decode("ascii")}],
        )
        assert res["ok"] is True and res["outputs"][0]["value"] == {"bytes": len(png), "width": 5, "height": 4}
        print("PASS Pillow stream protocol verified (PIL not installed in preview container)")


def test_sandbox_path_staging_cleanup_on_error_and_traversal():
    png = _make_png_bytes(3, 3, (0, 128, 255))
    td = tempfile.mkdtemp(prefix="mf_image_in_")
    sp = os.path.join(td, "input_0.png")
    try:
        with open(sp, "wb") as f:
            f.write(png)
        res = _run_bootstrap(
            INSPECT_IMAGE_BYTES_CODE,
            inputs=[
                {
                    "_mfImageUpload": True,
                    "name": "staged.png",
                    "size": len(png),
                    "type": "image/png",
                    "sandboxPath": sp,
                }
            ],
        )
        assert res["ok"] is True, res
        assert res["outputs"][0]["value"]["bytes"] == len(png)
        assert not os.path.exists(td), "Staged image temp dir must be cleaned up on success"
    finally:
        shutil.rmtree(td, ignore_errors=True)

    # Exception path must still delete temp dir
    td_err = tempfile.mkdtemp(prefix="mf_image_in_")
    sp_err = os.path.join(td_err, "input_0.png")
    crash_code = """
import modelflow as mf

def boom(image):
    _ = image.read_bytes()
    raise RuntimeError("boom")

app = mf.Interface(fn=boom, inputs=mf.ImageUpload(label="Img"), outputs=mf.Text(label="Out"))
app.launch()
"""
    try:
        with open(sp_err, "wb") as f:
            f.write(png)
        res = _run_bootstrap(
            crash_code,
            inputs=[{"_mfImageUpload": True, "name": "boom.png", "sandboxPath": sp_err}],
        )
        assert res["ok"] is False and res["errorType"] == "RuntimeError"
        assert not os.path.exists(td_err), "Staged image temp dir must be cleaned up even on exception"
    finally:
        shutil.rmtree(td_err, ignore_errors=True)

    # Traversal attempt rejected
    res_trav = _run_bootstrap(
        INSPECT_IMAGE_BYTES_CODE,
        inputs=[{"_mfImageUpload": True, "name": "evil.png", "sandboxPath": "/tmp/mf_image_in_x/../../etc/passwd"}],
    )
    assert res_trav["ok"] is False and res_trav["errorType"] == "ValueError"
    print("PASS sandboxPath staging, cleanup on success & exception, and traversal rejection")


def test_server_validation_limits_and_mocked_e2b():
    png = _make_png_bytes(10, 8, (1, 2, 3))
    san, staged = e2b_runner.validate_and_stage_image_inputs(
        [
            {
                "_mfImageUpload": True,
                "name": "../../etc/avatar.png",
                "size": 1,
                "type": "image/jpeg",  # spoofed wrong type
                "dataBase64": base64.b64encode(png).decode("ascii"),
            }
        ],
        [{"type": "image_upload", "label": "Image"}],
    )
    assert len(staged) == 1
    assert staged[0]["name"] == "avatar.png"
    assert staged[0]["mimeType"] == "image/png"
    assert staged[0]["size"] == len(png)
    assert staged[0]["width"] == 10 and staged[0]["height"] == 8
    assert san[0]["sandboxPath"].startswith("/tmp/mf_image_in_") and san[0]["sandboxPath"].endswith(".png")
    assert "dataBase64" not in san[0]

    # Audio validator must NOT swallow ImageUpload items
    audio_pass, audio_staged = e2b_runner.validate_and_stage_audio_inputs(
        [{"_mfImageUpload": True, "name": "avatar.png", "dataBase64": base64.b64encode(png).decode("ascii")}],
        [{"type": "image_upload", "label": "Image"}],
    )
    assert audio_staged == [] and audio_pass[0]["_mfImageUpload"] is True

    # Invalid cases rejected
    for label, bad_item in [
        ("empty", {"_mfImageUpload": True, "name": "empty.png", "dataBase64": ""}),
        ("metadata-only", {"name": "photo.png", "size": 1234, "type": "image/png"}),
        ("invalid-b64", {"_mfImageUpload": True, "name": "bad.png", "dataBase64": "%%%bad%%%"}),
        (
            "non-image",
            {
                "_mfImageUpload": True,
                "name": "fake.png",
                "type": "image/png",
                "dataBase64": base64.b64encode(b"NOT_AN_IMAGE_FILE").decode("ascii"),
            },
        ),
        (
            "pixel-bomb",
            {
                "_mfImageUpload": True,
                "name": "bomb.png",
                "type": "image/png",
                "dataBase64": base64.b64encode(_make_png_header_bomb(10000, 10000)).decode("ascii"),
            },
        ),
        (
            "oversized",
            {
                "_mfImageUpload": True,
                "name": "huge.png",
                "type": "image/png",
                "dataBase64": base64.b64encode(_make_png_bytes(1, 1) + b"\x00" * (4 * 1024 * 1024)).decode("ascii"),
            },
        ),
    ]:
        try:
            e2b_runner.validate_and_stage_image_inputs([bad_item], [{"type": "image_upload"}])
            raise AssertionError(f"Expected ValueError for {label}")
        except ValueError:
            pass

    # Mocked execute_in_e2b verifies sandbox.files.write() & kills sandbox
    png_b64 = base64.b64encode(png).decode("ascii")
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
                {"ok": True, "outputs": [{"type": "json", "label": "Out", "value": {"bytes": len(png)}}]}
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
            code=INSPECT_IMAGE_BYTES_CODE,
            inputs=[{"_mfImageUpload": True, "name": "avatar.png", "size": 1, "type": "image/jpeg", "dataBase64": png_b64}],
            input_specs=[{"type": "image_upload", "label": "Image"}],
            output_specs=[{"type": "json", "label": "Out"}],
            timeout_sec=10,
        )
        assert res["ok"] is True and len(writes) == 1
        assert writes[0][0].startswith("/tmp/mf_image_in_") and writes[0][0].endswith(".png")
        assert writes[0][1] == png
        assert len(run_codes) >= 2 and "pypdf" in run_codes[0]
        assert all(png_b64 not in rc for rc in run_codes), "Base64 image must NOT be embedded in any run_code script"
        assert killed["count"] == 1

        # Invalid image fails with ValidationError before creating sandbox
        bad_res = e2b_runner.execute_in_e2b(
            code=INSPECT_IMAGE_BYTES_CODE,
            inputs=[{"name": "avatar.png", "size": 100, "type": "image/png"}],
            input_specs=[{"type": "image_upload", "label": "Image"}],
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
    print("PASS server validation (size, magic bytes, pixel bomb), audio non-interference, and mocked E2B files.write")


def test_sdk_parity_image_output_roundtrip_and_wiring():
    sdk_dir = os.path.join(REPO_ROOT, "modelflow_sdk")
    if sdk_dir not in sys.path:
        sys.path.insert(0, sdk_dir)
    import modelflow as mf  # type: ignore

    png = _make_png_bytes(4, 2, (99, 120, 200))
    comp = mf.ImageUpload(label="Upload Image")
    uploaded = comp.validate(
        {"name": "../test.png", "size": 1, "type": "image/jpeg", "dataBase64": base64.b64encode(png).decode("ascii")}
    )
    assert isinstance(uploaded, mf.UploadedImage)
    assert uploaded.name == "test.png"
    assert uploaded.size == len(png)
    assert uploaded.mime_type == "image/png"
    assert uploaded.width == 4 and uploaded.height == 2
    assert uploaded.read_bytes() == png
    assert uploaded.readable() and uploaded.seekable() and not uploaded.writable()
    assert uploaded.open().read(8) == b"\x89PNG\r\n\x1a\n"
    assert "dataBase64" not in dict(uploaded)

    # Round-trip: ImageUpload bytes -> mf.Image output
    rt_code = """
import modelflow as mf

def echo_img(image):
    return image.read_bytes()

app = mf.Interface(fn=echo_img, inputs=mf.ImageUpload(label="In"), outputs=mf.Image(label="Out"))
app.launch()
"""
    rt_res = _run_bootstrap(
        rt_code,
        inputs=[{"_mfImageUpload": True, "name": "rt.png", "dataBase64": base64.b64encode(png).decode("ascii")}],
    )
    assert rt_res["ok"] is True
    assert rt_res["outputs"][0]["type"] == "image"
    assert rt_res["outputs"][0]["value"].startswith("data:image/png;base64,")
    assert rt_res["outputs"][0]["sizeBytes"] == len(png)

    # Verify Node helpers from server.ts
    server_src = open(os.path.join(REPO_ROOT, "server.ts"), encoding="utf-8").read()
    assert "validateAndSanitizeImageInputs" in server_src
    assert "imageUploadBytesSupported:" in server_src
    start = server_src.index("const MAX_IMAGE_UPLOAD_BYTES =")
    end = server_src.index("function validateAndSanitizeImageInputs(")
    snippet = (
        server_src[start:end]
        .replace(": Buffer", "")
        .replace(": { width: number; height: number } | null", "")
        .replace(": string | null", "")
        .replace(": string", "")
        + "\n"
        + f"const png = Buffer.from({json.dumps(base64.b64encode(png).decode('ascii'))}, 'base64');\n"
        + f"const bomb = Buffer.from({json.dumps(base64.b64encode(_make_png_header_bomb(9000, 9000)).decode('ascii'))}, 'base64');\n"
        + "const bad = Buffer.from('NOT_IMAGE');\n"
        + "if (detectUploadedImageMime(png) !== 'image/png') process.exit(2);\n"
        + "const d = parseUploadedImageDimensions(png, 'image/png');\n"
        + "if (!d || d.width !== 4 || d.height !== 2) process.exit(3);\n"
        + "const bd = parseUploadedImageDimensions(bomb, 'image/png');\n"
        + "if (!bd || bd.width * bd.height <= MAX_IMAGE_UPLOAD_PIXELS) process.exit(4);\n"
        + "if (detectUploadedImageMime(bad) !== null) process.exit(5);\n"
        + "console.log('NODE_IMAGE_UTIL_OK');\n"
    )
    js_proc = subprocess.run(["node", "-e", snippet], cwd=REPO_ROOT, text=True, capture_output=True, timeout=10)
    assert js_proc.returncode == 0 and "NODE_IMAGE_UTIL_OK" in js_proc.stdout, (
        f"Node image util check failed: {js_proc.stderr} {js_proc.stdout}"
    )

    # Verify LiveDemoRunner + docs wiring
    runner_src = open(os.path.join(REPO_ROOT, "src/components/LiveDemoRunner.tsx"), encoding="utf-8").read()
    assert "_mfImageUpload: true" in runner_src
    assert "MAX_IMAGE_UPLOAD_BYTES = 4 * 1024 * 1024" in runner_src
    assert ".png,.jpg,.jpeg,.gif,.webp,image/*" in runner_src
    assert "Reading image file…" in runner_src

    docs_src = open(os.path.join(REPO_ROOT, "src/data/docsData.ts"), encoding="utf-8").read()
    assert "Image.open(image)" in docs_src
    assert "image.read_bytes()" in docs_src
    print("PASS modelflow_sdk parity, Image output round-trip, Node MIME/dimension helpers, UI & docs wiring")


def main():
    test_png_gif_webp_jpeg_bytes_api_and_cleanup()
    test_pillow_image_open_direct()
    test_sandbox_path_staging_cleanup_on_error_and_traversal()
    test_server_validation_limits_and_mocked_e2b()
    test_sdk_parity_image_output_roundtrip_and_wiring()
    print("\nIMAGE_UPLOAD_TESTS_COMPLETE")


if __name__ == "__main__":
    main()
