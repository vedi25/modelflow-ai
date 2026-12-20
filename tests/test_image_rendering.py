"""Automated tests for mf.Image PIL serialization, server-side sanitization,
non-image output regression, and frontend image resolution/rendering.

Note:
- Runs the real embedded E2B bootstrapper locally in isolated python3 -I
  subprocesses and verifies server-side sanitization in backend/e2b_runner.py.
- Uses a minimal PIL-protocol image fixture when Pillow is not installed in the
  preview container (and runs real PIL.Image.new() if Pillow IS installed).
- Does NOT claim live cloud E2B execution was verified without running it on
  the deployed Render backend with E2B_API_KEY and user auth.
"""

from __future__ import annotations

import base64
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

# Minimal valid 1x1 RGB PNG bytes
SAMPLE_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
SAMPLE_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
SAMPLE_GIF_BYTES = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
SAMPLE_WEBP_BYTES = b"RIFF\x14\x00\x00\x00WEBPVP8 \x08\x00\x00\x00\x00\x00\x00\x00"


def _run_bootstrap(code: str, inputs=None, execution_mode: str = "interface"):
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
    proc = subprocess.run([sys.executable, "-I", "-c", script], text=True, capture_output=True, timeout=15)
    assert proc.returncode == 0, f"Bootstrap failed: {proc.stderr}"
    fake_exec = types.SimpleNamespace(
        logs=types.SimpleNamespace(stdout=[proc.stdout], stderr=[proc.stderr]),
        results=[],
        error=None,
        text=None,
    )
    return e2b_runner._extract_result_from_execution(fake_exec, "")


def test_pil_image_serialization_and_metadata():
    # Stub PIL.Image.Image protocol when Pillow is absent in the preview container
    if importlib.util.find_spec("PIL"):
        code = """
import modelflow as mf
from PIL import Image

def make_img():
    return Image.new("RGB", (500, 300), color=(99, 102, 241))

app = mf.Interface(fn=make_img, inputs=[], outputs=mf.Image(label="Generated Image"))
"""
    else:
        png_b64 = base64.b64encode(SAMPLE_PNG_BYTES).decode("ascii")
        code = f"""
import base64, sys, types
import modelflow as mf

pil_mod = types.ModuleType("PIL.Image")
class Image:
    __module__ = "PIL.Image"
    def __init__(self, mode="RGB", size=(500, 300)):
        self.mode = mode
        self.size = size
    def save(self, buf, format="PNG"):
        if format != "PNG":
            raise ValueError("Unsupported format")
        buf.write(base64.b64decode("{png_b64}"))
    def convert(self, new_mode):
        return Image(mode=new_mode, size=self.size)
pil_mod.Image = Image
sys.modules["PIL.Image"] = pil_mod

def make_img():
    return Image("RGB", (500, 300))

app = mf.Interface(fn=make_img, inputs=[], outputs=mf.Image(label="Generated Image"))
"""
    res = _run_bootstrap(code)
    assert res["ok"] is True, res
    out = res["outputs"][0]
    assert out["type"] == "image"
    assert out["label"] == "Generated Image"
    assert isinstance(out["value"], str) and out["value"].startswith("data:image/png;base64,"), out
    assert "<PIL." not in out["value"]
    assert out["mimeType"] == "image/png"
    assert out["width"] == 500
    assert out["height"] == 300
    assert out["mode"] == "RGB"
    assert isinstance(out["sizeBytes"], int) and out["sizeBytes"] > 0
    # Verify decoded bytes are valid PNG
    decoded = base64.b64decode(out["value"].split(",", 1)[1])
    assert decoded.startswith(b"\x89PNG\r\n\x1a\n")
    label_kind = "real Pillow" if importlib.util.find_spec("PIL") else "PIL-protocol stub"
    print(f"PASS PIL Image serialized to base64 PNG with metadata ({label_kind})")
    return res


def test_pil_mode_conversion_and_error_handling():
    png_b64 = base64.b64encode(SAMPLE_PNG_BYTES).decode("ascii")
    code = f"""
import base64, sys, types
import modelflow as mf

pil_mod = types.ModuleType("PIL.Image")
class CmykImage:
    __module__ = "PIL.Image"
    mode = "CMYK"
    size = (64, 48)
    def save(self, buf, format="PNG"):
        raise OSError("cannot write mode CMYK as PNG")
    def convert(self, new_mode):
        assert new_mode == "RGB"
        return RgbImage()
class RgbImage:
    __module__ = "PIL.Image"
    mode = "RGB"
    size = (64, 48)
    def save(self, buf, format="PNG"):
        buf.write(base64.b64decode("{png_b64}"))
class BrokenImage:
    __module__ = "PIL.Image"
    mode = "CUSTOM"
    size = (10, 10)
    def save(self, buf, format="PNG"):
        raise ValueError("unsupported")
    def convert(self, new_mode):
        raise ValueError("cannot convert")
class HugeImage:
    __module__ = "PIL.Image"
    mode = "RGB"
    size = (10000, 10000)
    def save(self, buf, format="PNG"):
        pass

def run_cases():
    return CmykImage(), BrokenImage(), HugeImage()

app = mf.Interface(
    fn=run_cases,
    inputs=[],
    outputs=[mf.Image(label="Converted"), mf.Image(label="Broken"), mf.Image(label="Huge")],
)
"""
    res = _run_bootstrap(code)
    assert res["ok"] is True, res
    conv, broken, huge = res["outputs"]
    assert conv["value"].startswith("data:image/png;base64,")
    assert conv["width"] == 64 and conv["height"] == 48 and conv["mimeType"] == "image/png"
    assert broken["value"] is None and "Unsupported image mode" in broken["error"]
    assert "<PIL." not in json.dumps(broken)
    assert huge["value"] is None and "exceed the maximum supported size" in huge["error"]
    print("PASS PIL mode conversion fallback, broken mode error, and pixel limit guard")


def test_bytes_paths_and_security_sanitization():
    png_b64 = base64.b64encode(SAMPLE_PNG_BYTES).decode("ascii")
    jpg_b64 = base64.b64encode(SAMPLE_JPEG_BYTES).decode("ascii")
    gif_b64 = base64.b64encode(SAMPLE_GIF_BYTES).decode("ascii")
    webp_b64 = base64.b64encode(SAMPLE_WEBP_BYTES).decode("ascii")
    code = f"""
import base64
import modelflow as mf

def cases():
    return (
        base64.b64decode("{png_b64}"),
        base64.b64decode("{jpg_b64}"),
        base64.b64decode("{gif_b64}"),
        base64.b64decode("{webp_b64}"),
        b"NOT_AN_IMAGE",
        "/tmp/internal_secret.png",
        "data:image/svg+xml;base64,PHN2Zy8+",
        "<PIL.Image.Image image mode=RGB size=500x300 at 0x7f1234>",
    )

app = mf.Interface(fn=cases, inputs=[], outputs=[mf.Image(label=f"Img {{i}}") for i in range(8)])
"""
    res = _run_bootstrap(code)
    assert res["ok"] is True, res
    outs = res["outputs"]
    assert outs[0]["mimeType"] == "image/png" and outs[0]["value"].startswith("data:image/png;base64,")
    assert outs[1]["mimeType"] == "image/jpeg" and outs[1]["value"].startswith("data:image/jpeg;base64,")
    assert outs[2]["mimeType"] == "image/gif" and outs[2]["value"].startswith("data:image/gif;base64,")
    assert outs[3]["mimeType"] == "image/webp" and outs[3]["value"].startswith("data:image/webp;base64,")
    assert outs[4]["value"] is None and "Unsupported binary image format" in outs[4]["error"]
    assert outs[5]["value"] is None and "/tmp/" not in outs[5]["error"]
    assert outs[6]["value"] is None and "svg" not in json.dumps(outs[6]).lower()
    assert outs[7]["value"] is None and "0x7f1234" not in json.dumps(outs[7])

    # Server-side sanitization check directly (defense-in-depth)
    secret = "e2b_super_secret_token_999"
    bad_item = e2b_runner._sanitize_image_output_item(
        {
            "type": "image",
            "label": f"Out {secret}",
            "value": "<PIL.Image.Image image mode=RGB size=500x300 at 0xdeadbeef>",
            "mode": f"RGB_{secret}",
        },
        secret,
    )
    assert bad_item["value"] is None
    assert secret not in json.dumps(bad_item)
    assert "0xdeadbeef" not in json.dumps(bad_item)

    svg_item = e2b_runner._sanitize_image_output_item(
        {"type": "image", "label": "SVG", "value": "data:image/svg+xml;base64,PHN2Zz4="},
        secret,
    )
    assert svg_item["value"] is None

    nested_item = e2b_runner._sanitize_image_output_item(
        {
            "type": "image",
            "label": "Nested",
            "value": {
                "dataUrl": f"data:image/png;base64,{png_b64}",
                "mimeType": "image/png",
                "width": 500,
                "height": 300,
                "mode": "RGB",
                "sizeBytes": len(SAMPLE_PNG_BYTES),
            },
        },
        secret,
    )
    assert nested_item["value"] == f"data:image/png;base64,{png_b64}"
    assert nested_item["width"] == 500 and nested_item["height"] == 300
    print("PASS bytes MIME detection, path/PIL-repr/SVG rejection, secret scrubbing, and nested dict normalization")


def test_non_image_outputs_regression():
    code = """
import modelflow as mf

def multi(name):
    return (
        f"Hello {name}",
        42.5,
        {"ok": True, "name": name},
        {"Positive": 0.91, "Negative": 0.09},
        {"columns": ["A", "B"], "rows": [[1, 2]]},
        [10, 20, 30],
    )

app = mf.Interface(
    fn=multi,
    inputs=mf.Textbox(label="Name"),
    outputs=[
        mf.Text(label="T"),
        mf.Number(label="N"),
        mf.JSON(label="J"),
        mf.Label(label="L"),
        mf.DataFrame(label="D"),
        mf.Plot(label="P"),
    ],
)
"""
    res = _run_bootstrap(code, inputs=["Ada"])
    assert res["ok"] is True, res
    t, n, j, lbl, df, plt = res["outputs"]
    assert t == {"type": "text", "label": "T", "value": "Hello Ada"}
    assert n == {"type": "number", "label": "N", "value": 42.5}
    assert j == {"type": "json", "label": "J", "value": {"ok": True, "name": "Ada"}}
    assert lbl["type"] == "label" and lbl["value"]["label"] == "Positive"
    assert df == {"type": "dataframe", "label": "D", "value": {"columns": ["A", "B"], "rows": [[1, 2]]}}
    assert plt["type"] == "plot" and len(plt["value"]["points"]) == 3
    print("PASS Text, Number, JSON, Label, DataFrame, and Plot outputs unchanged")


def test_local_sdk_image_component():
    sdk_dir = os.path.join(REPO_ROOT, "modelflow_sdk")
    if sdk_dir not in sys.path:
        sys.path.insert(0, sdk_dir)
    from modelflow import components as mf_comp  # type: ignore

    img_comp = mf_comp.Image(label="SDK Image")
    # Minimal PIL-protocol object
    fake_pil_mod = types.ModuleType("PIL.Image")

    class _FakeImg:
        __module__ = "PIL.Image"
        mode = "RGB"
        size = (120, 80)

        def save(self, buf, format="PNG"):
            buf.write(SAMPLE_PNG_BYTES)

        def convert(self, m):
            return self

    fake_pil_mod.Image = _FakeImg
    out = img_comp.process_output(_FakeImg())
    assert out["value"].startswith("data:image/png;base64,")
    assert out["mimeType"] == "image/png" and out["width"] == 120 and out["height"] == 80
    path_out = img_comp.process_output("/tmp/secret.png")
    assert path_out["value"] is None and "error" in path_out
    print("PASS modelflow_sdk Image.process_output handles PIL Image and rejects local paths")


def test_frontend_image_resolver(serialized_result):
    runner_src = open(os.path.join(REPO_ROOT, "src/components/LiveDemoRunner.tsx"), encoding="utf-8").read()
    assert "resolveImageOutput" in runner_src
    assert "ImageOutputView" in runner_src
    assert "data-testid=\"image-output-container\"" in runner_src
    assert "data-testid=\"image-output-metadata\"" in runner_src
    assert "data-testid=\"image-output-error\"" in runner_src
    assert "<img" in runner_src

    studio_src = open(os.path.join(REPO_ROOT, "src/components/StudioView.tsx"), encoding="utf-8").read()
    assert "resolveImageOutput" in studio_src

    # Execute the exact resolveImageOutput logic from LiveDemoRunner.tsx in Node
    start = runner_src.index("const SAFE_IMAGE_DATA_URL_RE")
    end = runner_src.index("function ImageOutputView(")
    js_src = (
        runner_src[start:end]
        .replace("export interface ResolvedImageOutput {", "/*")
        .replace("export function isSafeImageUrl(val: string): boolean {", "function isSafeImageUrl(val) {")
        .replace("function formatImageBytes(bytes?: number): string | null {", "function formatImageBytes(bytes) {")
        .replace("export function resolveImageOutput(item: ExecutionOutputItem): ResolvedImageOutput {", "function resolveImageOutput(item) {")
        .replace("let metaSource: Record<string, unknown> = item as unknown as Record<string, unknown>;", "let metaSource = item;")
        .replace("let candidate: string | null = null;", "let candidate = null;")
        .replace("const obj = rawVal as Record<string, unknown>;", "const obj = rawVal;")
        .replace("let src: string | null = null;", "let src = null;")
        .replace("let mimeFromUrl: string | undefined;", "let mimeFromUrl;")
    )
    # Remove interface block cleanly
    iface_start = js_src.index("/*")
    iface_end = js_src.index("}", iface_start) + 1
    js_src = js_src[:iface_start] + js_src[iface_end:]

    item_json = json.dumps(serialized_result["outputs"][0])
    check_js = (
        js_src
        + f"\nconst good = resolveImageOutput({item_json});\n"
        + "if (!good.src || !good.src.startsWith('data:image/png;base64,')) process.exit(2);\n"
        + "if (good.mimeType !== 'image/png' || good.width !== 500 || good.height !== 300 || good.mode !== 'RGB') process.exit(3);\n"
        + "const pilRepr = resolveImageOutput({ type: 'image', label: 'X', value: '<PIL.Image.Image image mode=RGB size=500x300 at 0x123>' });\n"
        + "if (pilRepr.src !== null || !pilRepr.error || pilRepr.error.includes('0x123')) process.exit(4);\n"
        + "const svg = resolveImageOutput({ type: 'image', label: 'X', value: 'data:image/svg+xml;base64,PHN2Zz4=' });\n"
        + "if (svg.src !== null) process.exit(5);\n"
        + "const localPath = resolveImageOutput({ type: 'image', label: 'X', value: '/tmp/foo.png' });\n"
        + "if (localPath.src !== null || localPath.error.includes('/tmp/')) process.exit(6);\n"
        + "const nested = resolveImageOutput({ type: 'image', label: 'N', value: { dataUrl: good.src, mimeType: 'image/png', width: 500, height: 300 } });\n"
        + "if (!nested.src || nested.width !== 500) process.exit(7);\n"
        + "console.log('FRONTEND_IMAGE_RESOLVER_OK');\n"
    )
    proc = subprocess.run(["node", "-e", check_js], cwd=REPO_ROOT, text=True, capture_output=True, timeout=10)
    assert proc.returncode == 0 and "FRONTEND_IMAGE_RESOLVER_OK" in proc.stdout, (
        f"Frontend image resolver check failed (rc={proc.returncode}): {proc.stderr} {proc.stdout}"
    )
    print("PASS frontend resolveImageOutput renders PIL data URL + metadata and blocks raw repr/SVG/local paths")


def main():
    res = test_pil_image_serialization_and_metadata()
    test_pil_mode_conversion_and_error_handling()
    test_bytes_paths_and_security_sanitization()
    test_non_image_outputs_regression()
    test_local_sdk_image_component()
    test_frontend_image_resolver(res)
    print("\nIMAGE_RENDERING_TESTS_COMPLETE")


if __name__ == "__main__":
    main()
