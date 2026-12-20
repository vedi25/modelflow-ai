"""Automated tests for mf.Audio serialization, MIME detection, WAV metadata,
server-side sanitization, local SDK parity, non-audio regression, and frontend
audio player resolution.

Note:
- Runs the real embedded E2B bootstrapper locally in isolated python3 -I
  subprocesses and verifies server-side sanitization in backend/e2b_runner.py.
- Does NOT claim live cloud E2B audio playback is verified until the updated
  backend/ (v2.4.0) is deployed to Render and tested end-to-end in Live Preview.
"""

from __future__ import annotations

import base64
import io
import json
import os
import struct
import subprocess
import sys
import types
import wave

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend import e2b_runner  # noqa: E402


def _make_sample_wav(sample_rate: int = 22050, duration_sec: float = 0.25, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    num_frames = int(sample_rate * duration_sec)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<" + "h" * (num_frames * channels), *([0] * (num_frames * channels))))
    return buf.getvalue()


SAMPLE_MP3_ID3 = b"ID3\x03\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x00"
SAMPLE_MP3_SYNC = b"\xff\xfb\x90\x00\x00\x00\x00\x00"
SAMPLE_OGG = b"OggS\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00"
SAMPLE_FLAC = b"fLaC\x00\x00\x00\x22\x00\x00"
SAMPLE_M4A = b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00"
SAMPLE_WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01"
SAMPLE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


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


def test_wav_bytesio_serialization_and_metadata():
    code = """
import io, math, struct, wave
import modelflow as mf

def generate_tone():
    sample_rate = 22050
    duration = 0.5
    freq = 440.0
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = [int(16000 * math.sin(2 * math.pi * freq * i / sample_rate)) for i in range(int(sample_rate * duration))]
        wf.writeframes(struct.pack("<" + "h" * len(frames), *frames))
    return buf.getvalue()

app = mf.Interface(fn=generate_tone, inputs=[], outputs=mf.Audio(label="Generated Tone"))
"""
    res = _run_bootstrap(code)
    assert res["ok"] is True, res
    out = res["outputs"][0]
    assert out["type"] == "audio"
    assert out["label"] == "Generated Tone"
    assert isinstance(out["value"], str) and out["value"].startswith("data:audio/wav;base64,"), out
    assert not out["value"].startswith("b'RIFF")
    assert out["mimeType"] == "audio/wav"
    assert out["sampleRate"] == 22050
    assert out["channels"] == 1
    assert out["durationSec"] == 0.5
    assert isinstance(out["sizeBytes"], int) and out["sizeBytes"] > 20000
    decoded = base64.b64decode(out["value"].split(",", 1)[1])
    assert decoded[:4] == b"RIFF" and decoded[8:12] == b"WAVE"
    with wave.open(io.BytesIO(decoded), "rb") as wf:
        assert wf.getframerate() == 22050
        assert wf.getnchannels() == 1
    print("PASS WAV io.BytesIO().getvalue() serialized to playable base64 data URL with WAV metadata")
    return res


def test_file_like_bytearray_memoryview_and_formats():
    wav_b64 = base64.b64encode(_make_sample_wav(16000, 0.25, 2)).decode("ascii")
    mp3_id3_b64 = base64.b64encode(SAMPLE_MP3_ID3).decode("ascii")
    mp3_sync_b64 = base64.b64encode(SAMPLE_MP3_SYNC).decode("ascii")
    ogg_b64 = base64.b64encode(SAMPLE_OGG).decode("ascii")
    flac_b64 = base64.b64encode(SAMPLE_FLAC).decode("ascii")
    m4a_b64 = base64.b64encode(SAMPLE_M4A).decode("ascii")
    webm_b64 = base64.b64encode(SAMPLE_WEBM).decode("ascii")
    code = f"""
import base64, io
import modelflow as mf

def run_formats():
    wav = base64.b64decode("{wav_b64}")
    buf = io.BytesIO(wav)
    return (
        buf,
        bytearray(wav),
        memoryview(wav),
        base64.b64decode("{mp3_id3_b64}"),
        base64.b64decode("{mp3_sync_b64}"),
        base64.b64decode("{ogg_b64}"),
        base64.b64decode("{flac_b64}"),
        base64.b64decode("{m4a_b64}"),
        base64.b64decode("{webm_b64}"),
    )

app = mf.Interface(fn=run_formats, inputs=[], outputs=[mf.Audio(label=f"A{{i}}") for i in range(9)])
"""
    res = _run_bootstrap(code)
    assert res["ok"] is True, res
    outs = res["outputs"]
    assert outs[0]["mimeType"] == "audio/wav" and outs[0]["channels"] == 2 and outs[0]["durationSec"] == 0.25
    assert outs[1]["mimeType"] == "audio/wav" and outs[1]["sampleRate"] == 16000
    assert outs[2]["mimeType"] == "audio/wav" and outs[2]["sizeBytes"] > 0
    assert outs[3]["mimeType"] == "audio/mpeg"
    assert outs[4]["mimeType"] == "audio/mpeg"
    assert outs[5]["mimeType"] == "audio/ogg"
    assert outs[6]["mimeType"] == "audio/flac"
    assert outs[7]["mimeType"] == "audio/mp4"
    assert outs[8]["mimeType"] == "audio/webm"
    print("PASS BytesIO file-like object, bytearray, memoryview, and WAV/MP3/OGG/FLAC/M4A/WebM MIME detection")


def test_invalid_oversized_paths_and_sanitization():
    code = """
import io
import modelflow as mf

def run_bad():
    return (
        b"",
        b"NOT_AUDIO_DATA",
        b"RIFF" + b"\\x00" * (8 * 1024 * 1024 + 32),
        "/tmp/sandbox_secret.wav",
        "b'RIFF\\\\x00\\\\x00WAVEfmt '",
        "data:text/html;base64,PHNjcmlwdD4=",
        io.StringIO("not binary"),
        None,
    )

app = mf.Interface(fn=run_bad, inputs=[], outputs=[mf.Audio(label=f"Bad{{i}}") for i in range(8)])
"""
    res = _run_bootstrap(code)
    assert res["ok"] is True, res
    empty, bad_fmt, too_big, local_path, raw_repr, bad_url, text_stream, none_val = res["outputs"]
    assert empty["value"] is None and "empty" in empty["error"].lower()
    assert bad_fmt["value"] is None and "Unsupported audio format" in bad_fmt["error"]
    assert too_big["value"] is None and "8 MB" in too_big["error"]
    assert local_path["value"] is None and "/tmp/" not in local_path["error"]
    assert raw_repr["value"] is None and "RIFF" not in raw_repr["error"]
    assert bad_url["value"] is None and "html" not in json.dumps(bad_url).lower()
    assert text_stream["value"] is None and "binary mode" in text_stream["error"].lower()
    assert none_val["value"] is None and "No audio" in none_val["error"]

    # Direct server-side sanitization checks
    secret = "e2b_audio_secret_xyz"
    wav_b64 = base64.b64encode(_make_sample_wav(8000, 0.1, 1)).decode("ascii")
    nested = e2b_runner._sanitize_audio_output_item(
        {
            "type": "audio",
            "label": f"Clip {secret}",
            "value": {
                "dataUrl": f"data:audio/x-wav;base64,{wav_b64}",
                "mimeType": "audio/x-wav",
                "durationSec": 0.1,
                "sampleRate": 8000,
                "channels": 1,
                "sizeBytes": 1644,
            },
        },
        secret,
    )
    assert nested["value"] == f"data:audio/x-wav;base64,{wav_b64}"
    assert nested["mimeType"] == "audio/wav"
    assert nested["durationSec"] == 0.1 and nested["sampleRate"] == 8000 and nested["channels"] == 1
    assert secret not in json.dumps(nested)

    repr_item = e2b_runner._sanitize_audio_output_item(
        {"type": "audio", "label": "Old", "value": "b'RIFF1234WAVEfmt '"},
        secret,
    )
    assert repr_item["value"] is None and "RIFF" not in repr_item["error"]
    print("PASS empty, unsupported, oversized (>8MB), path, bytes-repr, text-stream, and secret sanitization guards")


def test_non_audio_outputs_regression():
    png_b64 = base64.b64encode(SAMPLE_PNG).decode("ascii")
    code = f"""
import base64
import modelflow as mf

def multi(name):
    return (
        f"Hello {{name}}",
        99,
        {{"ok": True}},
        {{"A": 0.8, "B": 0.2}},
        {{"columns": ["X"], "rows": [[1]]}},
        [1, 2, 3],
        base64.b64decode("{png_b64}"),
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
        mf.Image(label="I"),
    ],
)
"""
    res = _run_bootstrap(code, inputs=["Ada"])
    assert res["ok"] is True, res
    t, n, j, lbl, df, plt, img = res["outputs"]
    assert t["type"] == "text" and t["value"] == "Hello Ada"
    assert n["type"] == "number" and n["value"] == 99
    assert j["type"] == "json" and j["value"] == {"ok": True}
    assert lbl["type"] == "label" and lbl["value"]["label"] == "A"
    assert df["type"] == "dataframe" and df["value"]["columns"] == ["X"]
    assert plt["type"] == "plot" and len(plt["value"]["points"]) == 3
    assert img["type"] == "image" and img["value"].startswith("data:image/png;base64,")
    print("PASS Text, Number, JSON, Label, DataFrame, Plot, and Image outputs unchanged")


def test_local_sdk_audio_component():
    sdk_dir = os.path.join(REPO_ROOT, "modelflow_sdk")
    if sdk_dir not in sys.path:
        sys.path.insert(0, sdk_dir)
    from modelflow import components as mf_comp  # type: ignore

    comp = mf_comp.Audio(label="SDK Tone")
    wav = _make_sample_wav(22050, 0.2, 1)
    out = comp.process_output(wav)
    assert out["value"].startswith("data:audio/wav;base64,")
    assert out["mimeType"] == "audio/wav"
    assert out["sampleRate"] == 22050 and out["channels"] == 1 and out["durationSec"] == 0.2

    buf_out = comp.process_output(io.BytesIO(wav))
    assert buf_out["mimeType"] == "audio/wav"

    bad_out = comp.process_output(b"garbage")
    assert bad_out["value"] is None and "error" in bad_out

    path_out = comp.process_output("/tmp/secret.wav")
    assert path_out["value"] is None and "/tmp/" not in path_out["error"]
    print("PASS modelflow_sdk Audio.process_output parity verified")


def test_frontend_audio_resolver(serialized_wav_result):
    runner_src = open(os.path.join(REPO_ROOT, "src/components/LiveDemoRunner.tsx"), encoding="utf-8").read()
    assert "resolveAudioOutput" in runner_src
    assert "AudioOutputView" in runner_src
    assert "<audio" in runner_src
    assert 'data-testid="audio-output-container"' in runner_src
    assert 'data-testid="audio-output-metadata"' in runner_src
    assert 'data-testid="audio-output-error"' in runner_src
    assert "download=" in runner_src

    studio_src = open(os.path.join(REPO_ROOT, "src/components/StudioView.tsx"), encoding="utf-8").read()
    assert "resolveAudioOutput" in studio_src

    # Execute the exact resolveAudioOutput logic from LiveDemoRunner.tsx in Node
    start_shared = runner_src.index("const INTERNAL_FS_PATH_RE")
    end_shared = runner_src.index("export interface ResolvedImageOutput")
    shared_js = runner_src[start_shared:end_shared]

    start_aud = runner_src.index("const SAFE_AUDIO_DATA_URL_RE")
    end_aud = runner_src.index("function AudioOutputView(")
    aud_js = runner_src[start_aud:end_aud]

    # Strip TypeScript annotations cleanly
    aud_js = (
        aud_js
        .replace("const AUDIO_MIME_ALIASES: Record<string, string> = {", "const AUDIO_MIME_ALIASES = {")
        .replace("const AUDIO_EXT_BY_MIME: Record<string, string> = {", "const AUDIO_EXT_BY_MIME = {")
        .replace("export function isSafeAudioUrl(val: string): boolean {", "function isSafeAudioUrl(val) {")
        .replace("function formatAudioDuration(seconds?: number): string | null {", "function formatAudioDuration(seconds) {")
        .replace("export function resolveAudioOutput(item: ExecutionOutputItem): ResolvedAudioOutput {", "function resolveAudioOutput(item) {")
        .replace("let metaSource: Record<string, unknown> = item as unknown as Record<string, unknown>;", "let metaSource = item;")
        .replace("let candidate: string | null = null;", "let candidate = null;")
        .replace("const obj = rawVal as Record<string, unknown>;", "const obj = rawVal;")
        .replace("let src: string | null = null;", "let src = null;")
        .replace("let mimeFromUrl: string | undefined;", "let mimeFromUrl;")
    )
    iface_start = aud_js.index("export interface ResolvedAudioOutput")
    iface_end = aud_js.index("}", iface_start) + 1
    aud_js = aud_js[:iface_start] + aud_js[iface_end:]

    item_json = json.dumps(serialized_wav_result["outputs"][0])
    check_js = (
        shared_js
        + "\n"
        + aud_js
        + f"\nconst good = resolveAudioOutput({item_json});\n"
        + "if (!good.src || !good.src.startsWith('data:audio/wav;base64,')) process.exit(2);\n"
        + "if (good.mimeType !== 'audio/wav' || good.sampleRate !== 22050 || good.channels !== 1 || good.durationSec !== 0.5) process.exit(3);\n"
        + "const rawRepr = resolveAudioOutput({ type: 'audio', label: 'A', value: \"b'RIFF123WAVEfmt '\" });\n"
        + "if (rawRepr.src !== null || !rawRepr.error || rawRepr.error.includes('RIFF')) process.exit(4);\n"
        + "const localPath = resolveAudioOutput({ type: 'audio', label: 'A', value: '/tmp/audio.wav' });\n"
        + "if (localPath.src !== null || localPath.error.includes('/tmp/')) process.exit(5);\n"
        + "const badData = resolveAudioOutput({ type: 'audio', label: 'A', value: 'data:text/html;base64,PHNjcmlwdD4=' });\n"
        + "if (badData.src !== null) process.exit(6);\n"
        + "const nested = resolveAudioOutput({ type: 'audio', label: 'A', value: { dataUrl: good.src, mimeType: 'audio/x-wav', durationSec: 0.5 } });\n"
        + "if (!nested.src || nested.mimeType !== 'audio/wav') process.exit(7);\n"
        + "console.log('FRONTEND_AUDIO_RESOLVER_OK');\n"
    )
    proc = subprocess.run(["node", "-e", check_js], cwd=REPO_ROOT, text=True, capture_output=True, timeout=10)
    assert proc.returncode == 0 and "FRONTEND_AUDIO_RESOLVER_OK" in proc.stdout, (
        f"Frontend audio resolver check failed (rc={proc.returncode}): {proc.stderr} {proc.stdout}"
    )
    print("PASS frontend resolveAudioOutput renders WAV data URL + metadata and blocks raw bytes repr/paths/HTML")


def main():
    res = test_wav_bytesio_serialization_and_metadata()
    test_file_like_bytearray_memoryview_and_formats()
    test_invalid_oversized_paths_and_sanitization()
    test_non_audio_outputs_regression()
    test_local_sdk_audio_component()
    test_frontend_audio_resolver(res)
    print("\nAUDIO_RENDERING_TESTS_COMPLETE")


if __name__ == "__main__":
    main()
