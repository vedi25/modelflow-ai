"""Official E2B Code Interpreter runner for ModelFlow AI.

Creates a fresh, ephemeral E2B Firecracker microVM sandbox per execution,
executes real user Python code inside it (supporting NumPy, Pandas, Matplotlib,
Scikit-learn, standalone predict() functions, and modelflow.Interface apps),
captures stdout/stderr/errors/plots/structured outputs, and ALWAYS terminates
the sandbox in a finally block.

Security notes:
- E2B_API_KEY is read strictly on the FastAPI backend and is NEVER forwarded
  into sandbox code, environment variables, HTTP responses, or logs.
- Each request gets a brand-new sandbox so users can never access another
  user's files, memory, or state.
- Pickle/joblib loading is unconditionally blocked.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import re
import time
import types
from typing import Any, Dict, List, Optional, Sequence

RUNNER_VERSION = "2.8.0"
INTERFACE_METADATA_SUPPORTED = True
IMAGE_SERIALIZATION_SUPPORTED = True
AUDIO_SERIALIZATION_SUPPORTED = True
AUDIO_UPLOAD_BYTES_SUPPORTED = True
IMAGE_UPLOAD_BYTES_SUPPORTED = True
FILE_UPLOAD_BYTES_SUPPORTED = True
PDF_TEXT_EXTRACTION_SUPPORTED = True

ALLOWED_PACKAGES = {
    "numpy",
    "pandas",
    "matplotlib",
    "scikit-learn",
    "scipy",
    "seaborn",
    "pillow",
    "statsmodels",
    "sympy",
    "tabulate",
    "pypdf",
}

PACKAGE_IMPORT_MAP = {
    "scikit-learn": "sklearn",
    "pillow": "PIL",
    "pypdf": "pypdf",
}

PACKAGE_INSTALL_SPECS = {
    "pypdf": "pypdf>=5.0.0,<7.0.0",
}

DEFAULT_SANDBOX_PACKAGES: tuple[str, ...] = ("pypdf",)
_PYPDF_VERSION_MARKER = "__MODELFLOW_PYPDF_VERSION__:"
_PYPDF_CODE_RE = re.compile(r"\bpypdf\b")

PKG_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,40}$")
MAX_OUTPUT_CHARS = 16_000
MAX_PNG_COUNT = 4
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
ALLOWED_IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
IMAGE_EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}
SAFE_IMAGE_DATA_URL_RE = re.compile(
    r"^data:(image/(?:png|jpeg|jpg|gif|webp));base64,[A-Za-z0-9+/=]+$",
    re.IGNORECASE,
)
INTERNAL_PATH_RE = re.compile(r"^(?:/(?:tmp|var|home|root|app|usr|etc|opt|proc|sys|mnt|data)/|[A-Za-z]:\\)")
MAX_AUDIO_BYTES = 8 * 1024 * 1024
ALLOWED_AUDIO_MIME_TYPES = {
    "audio/wav",
    "audio/mpeg",
    "audio/ogg",
    "audio/flac",
    "audio/mp4",
    "audio/webm",
}
AUDIO_MIME_ALIASES = {
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/mp3": "audio/mpeg",
    "audio/x-m4a": "audio/mp4",
}
SAFE_AUDIO_DATA_URL_RE = re.compile(
    r"^data:(audio/(?:wav|x-wav|wave|mpeg|mp3|ogg|flac|mp4|x-m4a|webm));base64,[A-Za-z0-9+/=]+$",
    re.IGNORECASE,
)
RAW_BYTES_REPR_RE = re.compile(r"^[bB]['\"]")
ALLOWED_UPLOAD_AUDIO_MIME_TYPES = {
    "audio/wav",
    "audio/mpeg",
    "audio/mp4",
    "audio/ogg",
    "audio/flac",
}
AUDIO_EXT_BY_MIME = {
    "audio/wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/ogg": ".ogg",
    "audio/flac": ".flac",
}
MP4_AUDIO_BRANDS = (b"M4A ", b"M4B ", b"M4P ", b"mp41", b"mp42", b"isom", b"iso2", b"dash")
MAX_FILE_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
FILE_MIME_BY_EXT = {
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".json": "application/json",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".zip": "application/zip",
}
OOXML_REQUIRED_PREFIX = {
    ".docx": "word/",
    ".xlsx": "xl/",
    ".pptx": "ppt/",
}
ALLOWED_INPUT_TYPES = {
    "textbox",
    "number",
    "slider",
    "dropdown",
    "checkbox",
    "radio",
    "file_upload",
    "image_upload",
    "audio_upload",
    "date_picker",
}
ALLOWED_OUTPUT_TYPES = {
    "text",
    "number",
    "image",
    "audio",
    "json",
    "dataframe",
    "label",
    "plot",
}

# Self-contained bootstrapper executed strictly inside the isolated E2B microVM.
# Provides lightweight modelflow component compatibility so scripts written with
# `import modelflow as mf` work out-of-the-box alongside NumPy/Pandas/Matplotlib/Sklearn.
_E2B_BOOTSTRAP_TEMPLATE = r'''
import base64, contextlib, inspect, io, json, math, sys, traceback, types

_payload = json.loads(base64.b64decode("__PAYLOAD_B64__").decode("utf-8"))
_user_code = _payload.get("code", "")
_raw_inputs = _payload.get("inputs", [])
_input_specs = _payload.get("inputSpecs") or []
_output_specs = _payload.get("outputSpecs") or []
_execution_mode = str(_payload.get("executionMode") or "interface").lower()
_is_public_demo = bool(_payload.get("isPublicDemo", False))

def _to_json_safe(obj, _depth=0):
    if _depth > 8:
        return str(obj)
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    cls_mod = type(obj).__module__ or ""
    cls_name = type(obj).__name__
    if cls_mod.startswith("numpy"):
        if hasattr(obj, "tolist"):
            return _to_json_safe(obj.tolist(), _depth + 1)
        if hasattr(obj, "item"):
            return _to_json_safe(obj.item(), _depth + 1)
    if hasattr(obj, "to_dict") and hasattr(obj, "columns") and hasattr(obj, "values"):
        rows = obj.head(200).values.tolist() if hasattr(obj, "head") else obj.values.tolist()[:200]
        return {
            "columns": [str(c) for c in list(obj.columns)],
            "rows": _to_json_safe(rows, _depth + 1),
        }
    if isinstance(obj, dict):
        return {str(k): _to_json_safe(v, _depth + 1) for k, v in list(obj.items())[:200]}
    if isinstance(obj, (list, tuple)):
        return [_to_json_safe(v, _depth + 1) for v in list(obj)[:500]]
    if cls_name == "Decimal":
        return float(obj)
    return str(obj)

def _build_modelflow_module():
    mod = types.ModuleType("modelflow")
    _registry = {"created": [], "launched": []}
    mod._registry = _registry

    class Component:
        component_type = "text"
        def __init__(self, label=None, value=None, info=None, **kwargs):
            self.label = str(label if label is not None else self.__class__.__name__)[:120]
            self.value = value
            self.info = str(info)[:300] if info is not None else None
        def validate(self, raw):
            return self.value if raw is None else raw
        def process_output(self, result):
            return {"type": self.component_type, "label": self.label, "value": result}
        def to_spec(self, role="input", idx=0):
            ct = self.component_type
            if role == "output" and ct == "textbox":
                ct = "text"
            spec = {"id": f"{role}_{idx + 1}", "type": ct, "label": self.label}
            if self.info:
                spec["info"] = self.info
            if self.value is not None and isinstance(self.value, (str, int, float, bool)):
                spec["defaultValue"] = _to_json_safe(self.value)
            return spec

    class Textbox(Component):
        component_type = "textbox"
        def __init__(self, label="Text", value="", placeholder="", lines=1, max_length=20000, info=None, **kw):
            super().__init__(label=label, value=value, info=info)
            self.placeholder = str(placeholder or "")[:200]
            self.lines = max(1, min(20, int(lines)))
            self.max_length = max(1, int(max_length))
        def to_spec(self, role="input", idx=0):
            spec = super().to_spec(role=role, idx=idx)
            if role == "input":
                if self.placeholder:
                    spec["placeholder"] = self.placeholder
                if self.lines > 1:
                    spec["lines"] = self.lines
            return spec
        def validate(self, raw):
            text = "" if raw is None else str(raw)
            if len(text) > self.max_length:
                raise ValueError(f"{self.label}: text exceeds max length {self.max_length}.")
            return text
        def process_output(self, result):
            return {"type": "text", "label": self.label, "value": "" if result is None else str(result)}

    class Number(Component):
        component_type = "number"
        def __init__(self, label="Number", value=0, minimum=None, maximum=None, step=1, info=None, **kw):
            super().__init__(label=label, value=value, info=info)
            self.minimum = minimum
            self.maximum = maximum
            self.step = step
        def to_spec(self, role="input", idx=0):
            spec = super().to_spec(role=role, idx=idx)
            if role == "input":
                if self.minimum is not None: spec["min"] = float(self.minimum)
                if self.maximum is not None: spec["max"] = float(self.maximum)
                if self.step is not None: spec["step"] = float(self.step)
            return spec
        def validate(self, raw):
            val = float(self.value if raw is None or raw == "" else raw)
            if math.isnan(val) or math.isinf(val):
                raise ValueError(f"{self.label}: value must be finite.")
            if self.minimum is not None and val < self.minimum:
                raise ValueError(f"{self.label}: must be >= {self.minimum}.")
            if self.maximum is not None and val > self.maximum:
                raise ValueError(f"{self.label}: must be <= {self.maximum}.")
            return int(val) if val.is_integer() and float(self.step).is_integer() else val
        def process_output(self, result):
            try:
                num = float(result)
                return {"type": "number", "label": self.label, "value": str(result) if (math.isnan(num) or math.isinf(num)) else round(num, 6)}
            except Exception:
                return {"type": "number", "label": self.label, "value": str(result)}

    class Slider(Component):
        component_type = "slider"
        def __init__(self, minimum=0, maximum=100, value=None, step=0.1, label="Slider", info=None, **kw):
            super().__init__(label=label, value=minimum if value is None else value, info=info)
            self.minimum = float(minimum)
            self.maximum = float(maximum)
            self.step = float(step)
        def to_spec(self, role="input", idx=0):
            spec = super().to_spec(role=role, idx=idx)
            spec["min"] = self.minimum
            spec["max"] = self.maximum
            spec["step"] = self.step
            return spec
        def validate(self, raw):
            val = float(self.value if raw is None else raw)
            if math.isnan(val) or math.isinf(val):
                raise ValueError(f"{self.label}: value must be finite.")
            if val < self.minimum or val > self.maximum:
                raise ValueError(f"{self.label}: value {val} out of range [{self.minimum}, {self.maximum}].")
            return val

    class Dropdown(Component):
        component_type = "dropdown"
        def __init__(self, choices=(), value=None, label="Dropdown", info=None, **kw):
            self.choices = list(choices)[:30]
            super().__init__(label=label, value=value if value is not None else (self.choices[0] if self.choices else ""), info=info)
        def to_spec(self, role="input", idx=0):
            spec = super().to_spec(role=role, idx=idx)
            spec["choices"] = [str(c)[:80] for c in self.choices]
            return spec
        def validate(self, raw):
            val = self.value if raw is None else raw
            if self.choices and val not in self.choices:
                str_choices = [str(c) for c in self.choices]
                if str(val) in str_choices:
                    return self.choices[str_choices.index(str(val))]
                raise ValueError(f"{self.label}: invalid selection {val!r}.")
            return val

    class Radio(Dropdown):
        component_type = "radio"

    class Checkbox(Component):
        component_type = "checkbox"
        def __init__(self, label="Checkbox", value=False, info=None, **kw):
            super().__init__(label=label, value=bool(value), info=info)
        def validate(self, raw):
            if isinstance(raw, bool): return raw
            if isinstance(raw, str): return raw.strip().lower() in ("true", "1", "yes", "on")
            return bool(raw)

    class UploadedFile(dict):
        """Uploaded file object supporting metadata dict access, binary reads, and file-like APIs (zipfile, python-docx)."""
        def __init__(self, name, size, mime_type, raw_bytes, path=None, extension=None):
            ext = extension if extension is not None else (("." + name.rsplit(".", 1)[-1].lower()) if "." in name else "")
            super().__init__(
                name=name,
                size=size,
                type=mime_type,
                mime_type=mime_type,
            )
            self.name = name
            self.size = size
            self.type = mime_type
            self.mime_type = mime_type
            self.extension = ext
            self.path = path
            self.closed = False
            self._raw_bytes = raw_bytes
            self._stream = io.BytesIO(raw_bytes)
        def readable(self):
            return True
        def seekable(self):
            return True
        def writable(self):
            return False
        def flush(self):
            return None
        def read(self, size=-1):
            return self._stream.read(size)
        def seek(self, offset, whence=0):
            return self._stream.seek(offset, whence)
        def tell(self):
            return self._stream.tell()
        def read_bytes(self):
            return self._raw_bytes
        def getvalue(self):
            return self._raw_bytes
        def to_bytes(self):
            return self._raw_bytes
        @property
        def bytes(self):
            return self._raw_bytes
        @property
        def data(self):
            return self._raw_bytes
        def open(self):
            return io.BytesIO(self._raw_bytes)
        def to_file_obj(self):
            return io.BytesIO(self._raw_bytes)
        def __bytes__(self):
            return self._raw_bytes
        def __repr__(self):
            return f"UploadedFile(name={self.name!r}, size={self.size}, mime_type={self.mime_type!r})"

    class FileUpload(Component):
        component_type = "file_upload"
        def __init__(self, label="Upload File", file_types=None, info=None, **kw):
            super().__init__(label=label, value=None, info=info)
            self.file_types = [str(t)[:20] for t in (file_types or [])][:15]
        def to_spec(self, role="input", idx=0):
            spec = super().to_spec(role=role, idx=idx)
            if self.file_types:
                spec["fileTypes"] = self.file_types
            return spec
        def _check_allowed_ext(self, name):
            if not self.file_types:
                return
            ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
            allowed = {ft.strip().lower() for ft in self.file_types if isinstance(ft, str) and ft.strip()}
            allowed_exts = {ft if ft.startswith(".") else "." + ft for ft in allowed if "/" not in ft}
            if allowed_exts and ext not in allowed_exts:
                raise ValueError(f"{self.label}: unsupported file extension {ext or '(none)'}. Allowed: {sorted(allowed_exts)}")
        def validate(self, raw):
            if raw is None:
                return None
            if isinstance(raw, UploadedFile):
                self._check_allowed_ext(raw.name)
                return raw
            if isinstance(raw, (bytes, bytearray, memoryview)):
                raw_bytes = raw.tobytes() if isinstance(raw, memoryview) else bytes(raw)
                raise ValueError(f"{self.label}: raw bytes require a filename/extension. Pass a dict with name and dataBase64.")
            if isinstance(raw, dict):
                safe_name = _clean_upload_name(raw.get("name"), default="uploaded_file")
                self._check_allowed_ext(safe_name)
                sandbox_path = raw.get("sandboxPath")
                if (
                    isinstance(sandbox_path, str)
                    and sandbox_path.startswith("/tmp/mf_file_in_")
                    and ".." not in sandbox_path.split("/")
                ):
                    import os as _os
                    _norm_sp = _os.path.normpath(sandbox_path)
                    if not _norm_sp.startswith("/tmp/mf_file_in_") or not _os.path.isfile(_norm_sp) or _os.path.islink(_norm_sp):
                        raise ValueError(f"{self.label}: uploaded file is missing.")
                    with open(_norm_sp, "rb") as _f:
                        raw_bytes = _f.read(_MAX_FILE_UPLOAD_BYTES + 1)
                    return _build_uploaded_file(raw_bytes, safe_name, _norm_sp)
                b64_val = raw.get("dataBase64") or raw.get("dataUrl")
                if isinstance(b64_val, str) and b64_val.strip():
                    s = b64_val.strip()
                    if s.startswith("data:") and ";base64," in s:
                        s = s.split(";base64,", 1)[1]
                    if len(s) > int(_MAX_FILE_UPLOAD_BYTES * 1.4) + 128:
                        raise ValueError(f"{self.label}: file exceeds the 8 MB upload limit.")
                    try:
                        raw_bytes = base64.b64decode(s, validate=True)
                    except Exception:
                        raise ValueError(f"{self.label}: invalid base64 file payload.")
                    return _build_uploaded_file(raw_bytes, safe_name, None)
                raise ValueError(f"{self.label}: uploaded file content is missing. Please re-upload the file.")
            raise ValueError(f"{self.label}: unsupported file upload input type ({type(raw).__name__}).")
    class UploadedAudio(dict):
        """Uploaded audio file object with both metadata dict access and binary reading APIs."""
        def __init__(self, name, size, mime_type, raw_bytes, path=None):
            super().__init__(
                name=name,
                size=size,
                type=mime_type,
                mime_type=mime_type,
            )
            self.name = name
            self.size = size
            self.type = mime_type
            self.mime_type = mime_type
            self.path = path
            self._raw_bytes = raw_bytes
            self._stream = io.BytesIO(raw_bytes)
        def read(self, size=-1):
            return self._stream.read(size)
        def seek(self, offset, whence=0):
            return self._stream.seek(offset, whence)
        def tell(self):
            return self._stream.tell()
        def read_bytes(self):
            return self._raw_bytes
        def getvalue(self):
            return self._raw_bytes
        def to_bytes(self):
            return self._raw_bytes
        @property
        def bytes(self):
            return self._raw_bytes
        @property
        def data(self):
            return self._raw_bytes
        def open(self):
            return io.BytesIO(self._raw_bytes)
        def to_file_obj(self):
            return io.BytesIO(self._raw_bytes)
        def __bytes__(self):
            return self._raw_bytes
        def __repr__(self):
            return f"UploadedAudio(name={self.name!r}, size={self.size}, mime_type={self.mime_type!r})"

    class UploadedImage(dict):
        """Uploaded image file object compatible with both metadata dict access and PIL.Image.open()."""
        def __init__(self, name, size, mime_type, raw_bytes, path=None, width=None, height=None):
            meta = dict(
                name=name,
                size=size,
                type=mime_type,
                mime_type=mime_type,
            )
            if width is not None:
                meta["width"] = width
            if height is not None:
                meta["height"] = height
            super().__init__(**meta)
            self.name = name
            self.size = size
            self.type = mime_type
            self.mime_type = mime_type
            self.path = path
            self.width = width
            self.height = height
            self.closed = False
            self._raw_bytes = raw_bytes
            self._stream = io.BytesIO(raw_bytes)
        def readable(self):
            return True
        def seekable(self):
            return True
        def writable(self):
            return False
        def flush(self):
            return None
        def read(self, size=-1):
            return self._stream.read(size)
        def seek(self, offset, whence=0):
            return self._stream.seek(offset, whence)
        def tell(self):
            return self._stream.tell()
        def read_bytes(self):
            return self._raw_bytes
        def getvalue(self):
            return self._raw_bytes
        def to_bytes(self):
            return self._raw_bytes
        @property
        def bytes(self):
            return self._raw_bytes
        @property
        def data(self):
            return self._raw_bytes
        def open(self):
            return io.BytesIO(self._raw_bytes)
        def to_file_obj(self):
            return io.BytesIO(self._raw_bytes)
        def __bytes__(self):
            return self._raw_bytes
        def __repr__(self):
            dims = f", size_px={self.width}x{self.height}" if self.width and self.height else ""
            return f"UploadedImage(name={self.name!r}, size={self.size}, mime_type={self.mime_type!r}{dims})"

    class ImageUpload(Component):
        component_type = "image_upload"
        def validate(self, raw):
            if raw is None:
                return None
            if isinstance(raw, UploadedImage):
                return raw
            if isinstance(raw, (bytes, bytearray, memoryview)):
                raw_bytes = raw.tobytes() if isinstance(raw, memoryview) else bytes(raw)
                return _build_uploaded_image(raw_bytes, "uploaded_image", None)
            if isinstance(raw, dict):
                safe_name = _clean_upload_name(raw.get("name"), default="uploaded_image")
                sandbox_path = raw.get("sandboxPath")
                if (
                    isinstance(sandbox_path, str)
                    and sandbox_path.startswith("/tmp/mf_image_in_")
                    and ".." not in sandbox_path.split("/")
                ):
                    import os as _os
                    _norm_sp = _os.path.normpath(sandbox_path)
                    if not _norm_sp.startswith("/tmp/mf_image_in_") or not _os.path.isfile(_norm_sp) or _os.path.islink(_norm_sp):
                        raise ValueError(f"{self.label}: uploaded image file is missing.")
                    with open(_norm_sp, "rb") as _f:
                        raw_bytes = _f.read(_MAX_IMG_BYTES + 1)
                    return _build_uploaded_image(raw_bytes, safe_name, _norm_sp)
                b64_val = raw.get("dataBase64") or raw.get("dataUrl")
                if isinstance(b64_val, str) and b64_val.strip():
                    s = b64_val.strip()
                    if s.startswith("data:") and ";base64," in s:
                        s = s.split(";base64,", 1)[1]
                    if len(s) > int(_MAX_IMG_BYTES * 1.4) + 128:
                        raise ValueError(f"{self.label}: image file exceeds the 4 MB upload limit.")
                    try:
                        raw_bytes = base64.b64decode(s, validate=True)
                    except Exception:
                        raise ValueError(f"{self.label}: invalid base64 image payload.")
                    return _build_uploaded_image(raw_bytes, safe_name, None)
                raise ValueError(f"{self.label}: uploaded image content is missing. Please re-upload the image file.")
            raise ValueError(f"{self.label}: unsupported image upload input type ({type(raw).__name__}).")
    class AudioUpload(Component):
        component_type = "audio_upload"
        def validate(self, raw):
            if raw is None:
                return None
            if isinstance(raw, UploadedAudio):
                return raw
            if isinstance(raw, (bytes, bytearray, memoryview)):
                raw_bytes = raw.tobytes() if isinstance(raw, memoryview) else bytes(raw)
                return _build_uploaded_audio(raw_bytes, "upload", None)
            if isinstance(raw, dict):
                safe_name = _clean_upload_name(raw.get("name"))
                sandbox_path = raw.get("sandboxPath")
                if (
                    isinstance(sandbox_path, str)
                    and sandbox_path.startswith("/tmp/mf_audio_in_")
                    and ".." not in sandbox_path.split("/")
                ):
                    import os as _os
                    _norm_sp = _os.path.normpath(sandbox_path)
                    if not _norm_sp.startswith("/tmp/mf_audio_in_") or not _os.path.isfile(_norm_sp) or _os.path.islink(_norm_sp):
                        raise ValueError(f"{self.label}: uploaded audio file is missing.")
                    with open(_norm_sp, "rb") as _f:
                        raw_bytes = _f.read(_MAX_AUDIO_BYTES + 1)
                    return _build_uploaded_audio(raw_bytes, safe_name, _norm_sp)
                b64_val = raw.get("dataBase64") or raw.get("dataUrl")
                if isinstance(b64_val, str) and b64_val.strip():
                    s = b64_val.strip()
                    if s.startswith("data:") and ";base64," in s:
                        s = s.split(";base64,", 1)[1]
                    if len(s) > int(_MAX_AUDIO_BYTES * 1.4) + 128:
                        raise ValueError(f"{self.label}: audio file exceeds the 8 MB upload limit.")
                    try:
                        raw_bytes = base64.b64decode(s, validate=True)
                    except Exception:
                        raise ValueError(f"{self.label}: invalid base64 audio payload.")
                    return _build_uploaded_audio(raw_bytes, safe_name, None)
                raise ValueError(f"{self.label}: uploaded audio content is missing. Please re-upload the audio file.")
            raise ValueError(f"{self.label}: unsupported audio upload input type ({type(raw).__name__}).")
    class DatePicker(Component):
        component_type = "date_picker"

    class Text(Component):
        component_type = "text"
        def process_output(self, result):
            return {"type": "text", "label": self.label, "value": "" if result is None else str(result)}

    _MAX_IMG_BYTES = 4 * 1024 * 1024
    _MAX_IMG_PIXELS = 25_000_000
    _ALLOWED_IMG_MIMES = {"image/png", "image/jpeg", "image/gif", "image/webp"}

    def _is_pil_image(obj):
        mod_name = getattr(type(obj), "__module__", "") or ""
        if not mod_name.startswith("PIL"):
            return False
        sz = getattr(obj, "size", None)
        return (
            callable(getattr(obj, "save", None))
            and isinstance(sz, tuple)
            and len(sz) == 2
        )

    def _detect_bytes_mime(raw_bytes):
        if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if raw_bytes.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if raw_bytes.startswith((b"GIF87a", b"GIF89a")):
            return "image/gif"
        if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
            return "image/webp"
        return None

    def _is_safe_img_url(val):
        if not isinstance(val, str):
            return False
        s = val.strip()
        if s.startswith(("https://", "http://")):
            return True
        if s.startswith("data:image/"):
            semi = s.find(";base64,")
            if semi == -1:
                return False
            mime = s[5:semi].lower()
            if mime == "image/jpg":
                mime = "image/jpeg"
            return mime in _ALLOWED_IMG_MIMES
        return False

    def _serialize_pil_image(img, label):
        try:
            w, h = int(img.size[0]), int(img.size[1])
        except Exception:
            return {"type": "image", "label": label, "value": None, "error": "Invalid image dimensions."}
        if w <= 0 or h <= 0:
            return {"type": "image", "label": label, "value": None, "error": "Image must have positive width and height."}
        if w * h > _MAX_IMG_PIXELS:
            return {"type": "image", "label": label, "value": None, "error": f"Image dimensions ({w}x{h}) exceed the maximum supported size."}

        mode = str(getattr(img, "mode", "unknown"))[:20]
        target = img
        buf = io.BytesIO()
        try:
            if mode in ("CMYK", "YCbCr", "LAB", "HSV", "F", "I"):
                target = img.convert("RGB")
            target.save(buf, format="PNG")
        except Exception:
            # Retry once with RGBA/RGB conversion for uncommon Pillow modes
            try:
                conv_mode = "RGBA" if "A" in mode else "RGB"
                target = img.convert(conv_mode)
                buf = io.BytesIO()
                target.save(buf, format="PNG")
            except Exception as exc:
                return {
                    "type": "image",
                    "label": label,
                    "value": None,
                    "error": f"Unsupported image mode or format ({mode}): {type(exc).__name__}.",
                    "width": w,
                    "height": h,
                    "mode": mode,
                }

        raw_png = buf.getvalue()
        if not raw_png:
            return {"type": "image", "label": label, "value": None, "error": "Image serialization produced empty data."}
        if len(raw_png) > _MAX_IMG_BYTES:
            return {
                "type": "image",
                "label": label,
                "value": None,
                "error": f"Encoded image ({len(raw_png) // 1024} KB) exceeds the 4 MB limit. Resize the image and retry.",
                "width": w,
                "height": h,
                "mode": mode,
            }
        encoded = base64.b64encode(raw_png).decode("ascii")
        return {
            "type": "image",
            "label": label,
            "value": f"data:image/png;base64,{encoded}",
            "mimeType": "image/png",
            "width": w,
            "height": h,
            "mode": mode,
            "sizeBytes": len(raw_png),
        }

    class Image(Component):
        component_type = "image"
        def process_output(self, result):
            if result is None:
                return {"type": "image", "label": self.label, "value": None, "error": "No image returned."}
            if _is_pil_image(result):
                return _serialize_pil_image(result, self.label)
            if isinstance(result, (bytes, bytearray)):
                raw = bytes(result)
                mime = _detect_bytes_mime(raw)
                if mime is None:
                    return {"type": "image", "label": self.label, "value": None, "error": "Unsupported binary image format. Return a PIL Image or PNG/JPEG/GIF/WebP bytes."}
                if len(raw) > _MAX_IMG_BYTES:
                    return {"type": "image", "label": self.label, "value": None, "error": f"Encoded image ({len(raw) // 1024} KB) exceeds the 4 MB limit."}
                out = {
                    "type": "image",
                    "label": self.label,
                    "value": f"data:{mime};base64," + base64.b64encode(raw).decode("ascii"),
                    "mimeType": mime,
                    "sizeBytes": len(raw),
                }
                try:
                    from PIL import Image as _PILImage
                    with _PILImage.open(io.BytesIO(raw)) as _im:
                        out["width"] = int(_im.size[0])
                        out["height"] = int(_im.size[1])
                        out["mode"] = str(_im.mode)[:20]
                except Exception:
                    pass
                return out
            if isinstance(result, dict):
                candidate = result.get("dataUrl") or result.get("url") or result.get("value")
                if _is_safe_img_url(candidate):
                    out = {"type": "image", "label": self.label, "value": candidate.strip()}
                    for k in ("mimeType", "width", "height", "mode", "sizeBytes"):
                        if result.get(k) is not None:
                            out[k] = result[k]
                    return out
                if result.get("error"):
                    return {"type": "image", "label": self.label, "value": None, "error": str(result["error"])[:300]}
                return {"type": "image", "label": self.label, "value": None, "error": "Invalid image dictionary payload."}
            if isinstance(result, str):
                s = result.strip()
                if _is_safe_img_url(s):
                    out = {"type": "image", "label": self.label, "value": s}
                    if s.startswith("data:image/"):
                        mime = s[5:s.find(";base64,")].lower()
                        out["mimeType"] = "image/jpeg" if mime == "image/jpg" else mime
                    return out
                if s.startswith(("/tmp/", "/var/", "/home/", "/root/", "/app/", "/usr/", "/etc/", "/opt/")):
                    return {"type": "image", "label": self.label, "value": None, "error": "Local filesystem paths cannot be rendered directly. Return a PIL Image object or image bytes."}
                if s.startswith("<PIL."):
                    return {"type": "image", "label": self.label, "value": None, "error": "Unable to serialize PIL Image object."}
                return {"type": "image", "label": self.label, "value": None, "error": "Unsupported image output value. Return a PIL Image object, PNG/JPEG/GIF/WebP bytes, or an image URL."}
            return {"type": "image", "label": self.label, "value": None, "error": f"Unsupported image output type: {type(result).__name__}."}

    _MAX_AUDIO_BYTES = 8 * 1024 * 1024
    _ALLOWED_AUDIO_MIMES = {"audio/wav", "audio/mpeg", "audio/ogg", "audio/flac", "audio/mp4", "audio/webm"}
    _AUDIO_MIME_ALIASES = {
        "audio/x-wav": "audio/wav",
        "audio/wave": "audio/wav",
        "audio/mp3": "audio/mpeg",
        "audio/x-m4a": "audio/mp4",
    }
    _MP4_AUDIO_BRANDS = (b"M4A ", b"M4B ", b"M4P ", b"mp41", b"mp42", b"isom", b"iso2", b"dash")

    def _detect_audio_mime(raw_bytes):
        if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE":
            return "audio/wav"
        if raw_bytes.startswith(b"OggS"):
            return "audio/ogg"
        if raw_bytes.startswith(b"fLaC"):
            return "audio/flac"
        if raw_bytes.startswith(b"\x1a\x45\xdf\xa3"):
            return "audio/webm"
        if raw_bytes.startswith(b"ID3"):
            return "audio/mpeg"
        if len(raw_bytes) >= 4 and raw_bytes[0] == 0xFF and (raw_bytes[1] & 0xE0) == 0xE0:
            # Exclude reserved MPEG version (01) and reserved layer (00)
            ver = (raw_bytes[1] >> 3) & 0x03
            layer = (raw_bytes[1] >> 1) & 0x03
            if ver != 1 and layer != 0:
                return "audio/mpeg"
        if len(raw_bytes) >= 12 and raw_bytes[4:8] == b"ftyp" and raw_bytes[8:12] in _MP4_AUDIO_BRANDS:
            return "audio/mp4"
        return None

    def _normalize_audio_mime(raw_mime):
        if not isinstance(raw_mime, str):
            return None
        m = raw_mime.strip().lower()
        m = _AUDIO_MIME_ALIASES.get(m, m)
        return m if m in _ALLOWED_AUDIO_MIMES else None

    def _is_safe_audio_url(val):
        if not isinstance(val, str):
            return None
        s = val.strip()
        if s.startswith(("https://", "http://")):
            return None
        if s.startswith("data:audio/"):
            semi = s.find(";base64,")
            if semi == -1:
                return False
            return _normalize_audio_mime(s[5:semi])
        return False

    def _serialize_audio_bytes(raw_bytes, label):
        if not raw_bytes:
            return {"type": "audio", "label": label, "value": None, "error": "Audio output is empty."}
        if len(raw_bytes) > _MAX_AUDIO_BYTES:
            return {
                "type": "audio",
                "label": label,
                "value": None,
                "error": f"Encoded audio ({len(raw_bytes) // 1024} KB) exceeds the 8 MB limit.",
            }
        mime = _detect_audio_mime(raw_bytes)
        if mime is None:
            return {
                "type": "audio",
                "label": label,
                "value": None,
                "error": "Unsupported audio format. Return WAV, MP3, OGG, FLAC, MP4/M4A, or WebM audio bytes.",
            }
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        out = {
            "type": "audio",
            "label": label,
            "value": f"data:{mime};base64,{encoded}",
            "mimeType": mime,
            "sizeBytes": len(raw_bytes),
        }
        if mime == "audio/wav":
            try:
                import wave as _wave
                with _wave.open(io.BytesIO(raw_bytes), "rb") as _wf:
                    rate = int(_wf.getframerate())
                    frames = int(_wf.getnframes())
                    channels = int(_wf.getnchannels())
                    if rate > 0:
                        out["sampleRate"] = rate
                    if channels > 0:
                        out["channels"] = channels
                    if rate > 0 and frames >= 0:
                        dur = frames / float(rate)
                        if not (math.isnan(dur) or math.isinf(dur)):
                            out["durationSec"] = round(dur, 3)
            except Exception:
                pass
        return out

    class Audio(Component):
        component_type = "audio"
        def process_output(self, result):
            if result is None:
                return {"type": "audio", "label": self.label, "value": None, "error": "No audio returned."}
            if isinstance(result, memoryview):
                return _serialize_audio_bytes(result.tobytes(), self.label)
            if isinstance(result, (bytes, bytearray)):
                return _serialize_audio_bytes(bytes(result), self.label)
            if callable(getattr(result, "read", None)):
                try:
                    prev_pos = result.tell() if callable(getattr(result, "tell", None)) else None
                    if callable(getattr(result, "seek", None)):
                        result.seek(0)
                    chunk = result.read(_MAX_AUDIO_BYTES + 1)
                    if prev_pos is not None and callable(getattr(result, "seek", None)):
                        try:
                            result.seek(prev_pos)
                        except Exception:
                            pass
                    if not isinstance(chunk, (bytes, bytearray, memoryview)):
                        return {"type": "audio", "label": self.label, "value": None, "error": "Audio file object must be opened in binary mode."}
                    raw = bytes(chunk) if not isinstance(chunk, memoryview) else chunk.tobytes()
                    return _serialize_audio_bytes(raw, self.label)
                except Exception as exc:
                    return {"type": "audio", "label": self.label, "value": None, "error": f"Unable to read audio stream ({type(exc).__name__})."}
            if isinstance(result, dict):
                candidate = result.get("dataUrl") or result.get("url") or result.get("value")
                if isinstance(candidate, str):
                    s = candidate.strip()
                    if s.startswith(("https://", "http://")):
                        out = {"type": "audio", "label": self.label, "value": s}
                    else:
                        mime_from_url = _is_safe_audio_url(s)
                        if not mime_from_url:
                            return {"type": "audio", "label": self.label, "value": None, "error": "Invalid or unsupported audio URL."}
                        out = {"type": "audio", "label": self.label, "value": s, "mimeType": mime_from_url}
                    norm_mime = _normalize_audio_mime(result.get("mimeType"))
                    if norm_mime:
                        out["mimeType"] = norm_mime
                    for k in ("sizeBytes", "durationSec", "sampleRate", "channels"):
                        if result.get(k) is not None:
                            out[k] = result[k]
                    return out
                if result.get("error"):
                    return {"type": "audio", "label": self.label, "value": None, "error": str(result["error"])[:300]}
                return {"type": "audio", "label": self.label, "value": None, "error": "Invalid audio dictionary payload."}
            if isinstance(result, str):
                s = result.strip()
                if s.startswith(("https://", "http://")):
                    return {"type": "audio", "label": self.label, "value": s}
                mime_from_url = _is_safe_audio_url(s)
                if mime_from_url:
                    return {"type": "audio", "label": self.label, "value": s, "mimeType": mime_from_url}
                if s.startswith(("/tmp/", "/var/", "/home/", "/root/", "/app/", "/usr/", "/etc/", "/opt/")):
                    return {"type": "audio", "label": self.label, "value": None, "error": "Local filesystem paths cannot be rendered directly. Return audio bytes or a BytesIO object."}
                if len(s) >= 2 and s[0] in ("b", "B") and s[1] in ("'", '"'):
                    return {"type": "audio", "label": self.label, "value": None, "error": "Unable to play serialized raw bytes text. Return bytes directly from your function."}
                return {"type": "audio", "label": self.label, "value": None, "error": "Unsupported audio output value. Return WAV/MP3/OGG/FLAC/MP4/WebM bytes, a BytesIO buffer, or an audio URL."}
            return {"type": "audio", "label": self.label, "value": None, "error": f"Unsupported audio output type: {type(result).__name__}."}

    class JSON(Component):
        component_type = "json"
        def process_output(self, result):
            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except Exception:
                    result = {"value": result}
            return {"type": "json", "label": self.label, "value": result}

    class DataFrame(Component):
        component_type = "dataframe"
        def process_output(self, result):
            if hasattr(result, "to_dict") and hasattr(result, "columns") and hasattr(result, "values"):
                rows = result.head(200).values.tolist() if hasattr(result, "head") else result.values.tolist()[:200]
                return {"type": "dataframe", "label": self.label, "value": {"columns": [str(c) for c in list(result.columns)], "rows": _to_json_safe(rows)}}
            if isinstance(result, dict) and "columns" in result and "rows" in result:
                return {"type": "dataframe", "label": self.label, "value": _to_json_safe(result)}
            if isinstance(result, list) and result and isinstance(result[0], dict):
                cols = list(result[0].keys())
                return {"type": "dataframe", "label": self.label, "value": {"columns": [str(c) for c in cols], "rows": _to_json_safe([[r.get(c) for c in cols] for r in result[:200]])}}
            if isinstance(result, list):
                return {"type": "dataframe", "label": self.label, "value": {"columns": ["Value"], "rows": _to_json_safe([[x] for x in result[:200]])}}
            return {"type": "dataframe", "label": self.label, "value": {"columns": ["Result"], "rows": [[str(result)]]}}

    class Label(Component):
        component_type = "label"
        def process_output(self, result):
            if isinstance(result, dict):
                confs = {}
                for k, v in result.items():
                    try: confs[str(k)] = round(float(v), 4)
                    except Exception: pass
                top = max(confs, key=confs.get) if confs else str(result)
                return {"type": "label", "label": self.label, "value": {"label": top, "confidences": confs}}
            return {"type": "label", "label": self.label, "value": {"label": str(result), "confidences": {}}}

    class Plot(Component):
        component_type = "plot"
        def process_output(self, result):
            if isinstance(result, dict):
                return {"type": "plot", "label": self.label, "value": result}
            if isinstance(result, list):
                return {"type": "plot", "label": self.label, "value": {"chartType": "bar", "title": self.label, "points": [{"label": str(i+1), "value": float(v)} for i, v in enumerate(result)]}}
            return {"type": "plot", "label": self.label, "value": {"raw": str(result)}}

    class Interface:
        def __init__(self, fn, inputs, outputs=None, title=None, description=None, examples=None):
            if not callable(fn):
                raise TypeError("fn must be a callable Python function.")
            self.fn = fn
            self.inputs = list(inputs) if isinstance(inputs, (list, tuple)) else [inputs]
            if outputs is None:
                self.outputs = [Text(label="Output")]
            else:
                self.outputs = list(outputs) if isinstance(outputs, (list, tuple)) else [outputs]
            raw_name = getattr(fn, "__name__", "") or ""
            default_title = "Interactive App" if raw_name in ("", "<lambda>") else raw_name.replace("_", " ").title()
            self.title = str(title if title is not None else default_title)[:200]
            self.description = str(description if description is not None else (getattr(fn, "__doc__", "") or "").strip())[:500]
            self.examples = _to_json_safe([list(r) for r in (examples or [])][:20])
            self.launched = False
            _registry["created"].append(self)
        def to_spec(self):
            return {
                "title": self.title,
                "description": self.description,
                "launched": bool(self.launched),
                "inputs": [c.to_spec(role="input", idx=i) for i, c in enumerate(self.inputs[:32])],
                "outputs": [c.to_spec(role="output", idx=i) for i, c in enumerate(self.outputs[:16])],
                "examples": self.examples,
            }
        def launch(self, *args, **kwargs):
            self.launched = True
            _registry["launched"].append(self)
            return self.to_spec()
        def predict(self, raw_inputs):
            sig = inspect.signature(self.fn)
            params = list(sig.parameters.values())
            kwargs = {}
            for idx, comp in enumerate(self.inputs):
                val = raw_inputs[idx] if idx < len(raw_inputs) else None
                validated = comp.validate(val)
                if idx < len(params):
                    kwargs[params[idx].name] = validated
            raw_res = self.fn(**kwargs)
            if len(self.outputs) == 1:
                outs = [self.outputs[0].process_output(raw_res)]
            else:
                if not isinstance(raw_res, (list, tuple)) or len(raw_res) != len(self.outputs):
                    raise ValueError(f"Expected {len(self.outputs)} output values as tuple/list.")
                outs = [c.process_output(v) for c, v in zip(self.outputs, raw_res)]
            return outs

    def _clean_upload_name(raw_name, default="uploaded_audio"):
        s = str(raw_name or default).replace("\\", "/").split("/")[-1]
        s = "".join(ch for ch in s if ord(ch) >= 32 and ord(ch) != 127).strip()
        return (s or default)[:120]

    def _parse_image_dims(raw_bytes, mime):
        import struct as _struct
        n = len(raw_bytes)
        if mime == "image/png":
            if n < 24 or raw_bytes[12:16] != b"IHDR":
                return None
            return _struct.unpack(">II", raw_bytes[16:24])
        if mime == "image/gif":
            if n < 10:
                return None
            return _struct.unpack("<HH", raw_bytes[6:10])
        if mime == "image/webp":
            if n < 30:
                return None
            chunk = raw_bytes[12:16]
            if chunk == b"VP8X":
                w = 1 + int.from_bytes(raw_bytes[24:27], "little")
                h = 1 + int.from_bytes(raw_bytes[27:30], "little")
                return (w, h)
            if chunk == b"VP8 " and raw_bytes[23:26] == b"\x9d\x01\x2a":
                w = _struct.unpack("<H", raw_bytes[26:28])[0] & 0x3FFF
                h = _struct.unpack("<H", raw_bytes[28:30])[0] & 0x3FFF
                return (w, h)
            if chunk == b"VP8L" and raw_bytes[20] == 0x2F:
                bits = _struct.unpack("<I", raw_bytes[21:25])[0]
                return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
            return None
        if mime == "image/jpeg":
            i = 2
            while i < n - 1:
                if raw_bytes[i] != 0xFF:
                    i += 1
                    continue
                while i < n and raw_bytes[i] == 0xFF:
                    i += 1
                if i >= n:
                    break
                marker = raw_bytes[i]
                i += 1
                if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                    continue
                if i + 2 > n:
                    break
                seg_len = _struct.unpack(">H", raw_bytes[i:i + 2])[0]
                if seg_len < 2 or i + seg_len > n:
                    break
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    if i + 7 <= n:
                        h, w = _struct.unpack(">HH", raw_bytes[i + 3:i + 7])
                        return (w, h)
                    return None
                i += seg_len
        return None

    _temp_image_dirs = []
    def _build_uploaded_image(raw_bytes, safe_name, existing_path):
        if not raw_bytes:
            raise ValueError("Uploaded image file is empty.")
        if len(raw_bytes) > _MAX_IMG_BYTES:
            raise ValueError(f"Image file ({len(raw_bytes) // 1024} KB) exceeds the 4 MB upload limit.")
        detected = _detect_bytes_mime(raw_bytes)
        if detected not in _ALLOWED_IMG_MIMES:
            raise ValueError("Unsupported image format. Please upload a valid PNG, JPEG, GIF, or WebP file.")
        dims = _parse_image_dims(raw_bytes, detected)
        w, h = (None, None)
        if dims is not None:
            w, h = int(dims[0]), int(dims[1])
            if w <= 0 or h <= 0:
                raise ValueError("Uploaded image has invalid dimensions.")
            if w * h > _MAX_IMG_PIXELS:
                raise ValueError(f"Image dimensions ({w}x{h}) exceed the 25 megapixel upload limit.")
        final_path = existing_path
        if final_path is None:
            import os as _os, tempfile as _tf
            _ext_map = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}
            _td = _tf.mkdtemp(prefix="mf_image_in_")
            _temp_image_dirs.append(_td)
            final_path = _os.path.join(_td, "input" + _ext_map.get(detected, ".bin"))
            _fd = _os.open(final_path, _os.O_WRONLY | _os.O_CREAT | _os.O_TRUNC, 0o600)
            with _os.fdopen(_fd, "wb") as _tmp_f:
                _tmp_f.write(raw_bytes)
        return UploadedImage(
            name=safe_name,
            size=len(raw_bytes),
            mime_type=detected,
            raw_bytes=raw_bytes,
            path=final_path,
            width=w,
            height=h,
        )

    _temp_audio_dirs = []
    def _build_uploaded_audio(raw_bytes, safe_name, existing_path):
        if not raw_bytes:
            raise ValueError("Uploaded audio file is empty.")
        if len(raw_bytes) > _MAX_AUDIO_BYTES:
            raise ValueError(f"Audio file ({len(raw_bytes) // 1024} KB) exceeds the 8 MB upload limit.")
        detected = _detect_audio_mime(raw_bytes)
        if detected not in ("audio/wav", "audio/mpeg", "audio/mp4", "audio/ogg", "audio/flac"):
            raise ValueError("Unsupported audio format. Please upload a valid WAV, MP3, M4A, OGG, or FLAC file.")
        final_path = existing_path
        if final_path is None:
            import os as _os, tempfile as _tf
            _ext_map = {"audio/wav": ".wav", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/ogg": ".ogg", "audio/flac": ".flac"}
            _td = _tf.mkdtemp(prefix="mf_audio_in_")
            _temp_audio_dirs.append(_td)
            final_path = _os.path.join(_td, "input" + _ext_map.get(detected, ".bin"))
            _fd = _os.open(final_path, _os.O_WRONLY | _os.O_CREAT | _os.O_TRUNC, 0o600)
            with _os.fdopen(_fd, "wb") as _tmp_f:
                _tmp_f.write(raw_bytes)
        return UploadedAudio(
            name=safe_name,
            size=len(raw_bytes),
            mime_type=detected,
            raw_bytes=raw_bytes,
            path=final_path,
        )

    _MAX_FILE_UPLOAD_BYTES = 8 * 1024 * 1024
    _FILE_MIME_BY_EXT = {
        ".txt": "text/plain",
        ".csv": "text/csv",
        ".json": "application/json",
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".zip": "application/zip",
    }
    _OOXML_PREFIX = {".docx": "word/", ".xlsx": "xl/", ".pptx": "ppt/"}

    def _validate_uploaded_file_content(raw_bytes, safe_name):
        if not raw_bytes:
            raise ValueError("Uploaded file is empty.")
        if len(raw_bytes) > _MAX_FILE_UPLOAD_BYTES:
            raise ValueError(f"File ({len(raw_bytes) // 1024} KB) exceeds the 8 MB upload limit.")
        ext = ("." + safe_name.rsplit(".", 1)[-1].lower()) if "." in safe_name else ""
        if ext not in _FILE_MIME_BY_EXT:
            raise ValueError(
                f"Unsupported file type '{ext or '(none)'}'. Supported: TXT, CSV, JSON, PDF, DOCX, XLSX, PPTX, and ZIP."
            )
        if ext in (".txt", ".csv", ".json"):
            if b"\x00" in raw_bytes:
                raise ValueError(f"Invalid {ext.upper()[1:]} file: binary content is not allowed.")
            try:
                text_val = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ValueError(f"Invalid {ext.upper()[1:]} file: content must be valid UTF-8 text.")
            if ext == ".json":
                try:
                    json.loads(text_val)
                except Exception:
                    raise ValueError("Invalid JSON file: content could not be parsed as JSON.")
            return _FILE_MIME_BY_EXT[ext], ext
        if ext == ".pdf":
            if not raw_bytes.startswith(b"%PDF-"):
                raise ValueError("Invalid PDF file: missing %PDF- header signature.")
            return _FILE_MIME_BY_EXT[ext], ext
        if ext in (".zip", ".docx", ".xlsx", ".pptx"):
            if not raw_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
                raise ValueError(f"Invalid {ext.upper()[1:]} file: missing ZIP archive signature.")
            import zipfile as _zipfile
            try:
                with _zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as _zf:
                    infos = _zf.infolist()
                    if len(infos) > 5000:
                        raise ValueError("Archive exceeds the maximum allowed entry count (5,000).")
                    total_uncomp = sum(max(0, int(zi.file_size)) for zi in infos)
                    if total_uncomp > 100 * 1024 * 1024:
                        raise ValueError("Archive uncompressed size exceeds the 100 MB safety limit.")
                    names = set(_zf.namelist())
            except ValueError:
                raise
            except Exception:
                raise ValueError(f"Invalid {ext.upper()[1:]} file: archive is corrupt or unreadable.")
            if ext in _OOXML_PREFIX:
                req_prefix = _OOXML_PREFIX[ext]
                if "[Content_Types].xml" not in names or not any(nm.startswith(req_prefix) for nm in names):
                    raise ValueError(f"Invalid {ext.upper()[1:]} file: missing required Office Open XML structure.")
            return _FILE_MIME_BY_EXT[ext], ext
        raise ValueError("Unsupported file type.")

    _temp_file_dirs = []
    def _build_uploaded_file(raw_bytes, safe_name, existing_path):
        detected_mime, ext = _validate_uploaded_file_content(raw_bytes, safe_name)
        final_path = existing_path
        if final_path is None:
            import os as _os, tempfile as _tf
            _td = _tf.mkdtemp(prefix="mf_file_in_")
            _temp_file_dirs.append(_td)
            final_path = _os.path.join(_td, "input" + ext)
            _fd = _os.open(final_path, _os.O_WRONLY | _os.O_CREAT | _os.O_TRUNC, 0o600)
            with _os.fdopen(_fd, "wb") as _tmp_f:
                _tmp_f.write(raw_bytes)
        return UploadedFile(
            name=safe_name,
            size=len(raw_bytes),
            mime_type=detected_mime,
            raw_bytes=raw_bytes,
            path=final_path,
            extension=ext,
        )

    for cls in (Component, Textbox, Number, Slider, Dropdown, Radio, Checkbox, FileUpload, UploadedFile, ImageUpload, UploadedImage, AudioUpload, UploadedAudio, DatePicker, Text, Image, Audio, JSON, DataFrame, Label, Plot, Interface):
        setattr(mod, cls.__name__, cls)
    mod._temp_audio_dirs = _temp_audio_dirs
    mod._temp_image_dirs = _temp_image_dirs
    mod._temp_file_dirs = _temp_file_dirs
    return mod

_mf = _build_modelflow_module()
sys.modules["modelflow"] = _mf

def _build_in(spec, idx):
    t = str(spec.get("type") or "textbox").lower()
    lbl = str(spec.get("label") or f"Input {idx + 1}")
    dv = spec.get("defaultValue")
    if t == "number": return _mf.Number(label=lbl, value=0 if dv is None else dv, minimum=spec.get("min"), maximum=spec.get("max"), step=1 if spec.get("step") is None else spec.get("step"))
    if t == "slider": return _mf.Slider(minimum=0 if spec.get("min") is None else spec.get("min"), maximum=100 if spec.get("max") is None else spec.get("max"), value=dv, step=0.1 if spec.get("step") is None else spec.get("step"), label=lbl)
    if t == "dropdown": return _mf.Dropdown(choices=spec.get("choices") or [], value=dv, label=lbl)
    if t == "radio": return _mf.Radio(choices=spec.get("choices") or [], value=dv, label=lbl)
    if t == "checkbox": return _mf.Checkbox(label=lbl, value=bool(dv))
    if t == "date_picker": return _mf.DatePicker(label=lbl, value=dv)
    if t == "file_upload": return _mf.FileUpload(label=lbl)
    if t == "image_upload": return _mf.ImageUpload(label=lbl)
    if t == "audio_upload": return _mf.AudioUpload(label=lbl)
    return _mf.Textbox(label=lbl, value="" if dv is None else str(dv))

def _build_out(spec, idx):
    t = str(spec.get("type") or "text").lower()
    lbl = str(spec.get("label") or f"Output {idx + 1}")
    mp = {"text": _mf.Text, "textbox": _mf.Text, "number": _mf.Number, "image": _mf.Image, "audio": _mf.Audio, "json": _mf.JSON, "dataframe": _mf.DataFrame, "label": _mf.Label, "plot": _mf.Plot}
    return mp.get(t, _mf.Text)(label=lbl)

def _disabled_load_model(*args, **kwargs):
    if _is_public_demo:
        raise PermissionError("Model artifact loading is disabled for public demos.")
    raise PermissionError("Pickle/joblib and host-local model loading are disabled in the E2B sandbox.")

_ns = {
    "__name__": "__main__",
    "MODEL_PATH": None,
    "load_model": _disabled_load_model,
}
_stdout_buf = io.StringIO()
_stderr_buf = io.StringIO()
_marker = "__MODELFLOW_RESULT_JSON__"

try:
    _compiled = compile(_user_code, "user_script.py", "exec")
    with contextlib.redirect_stdout(_stdout_buf), contextlib.redirect_stderr(_stderr_buf):
        exec(_compiled, _ns)

    _reg = getattr(_mf, "_registry", {"created": [], "launched": []})
    _registered_iface = None
    if _reg.get("launched"):
        _registered_iface = _reg["launched"][-1]
    elif _reg.get("created"):
        _registered_iface = _reg["created"][-1]
    else:
        for _val in _ns.values():
            if isinstance(_val, _mf.Interface):
                _registered_iface = _val
                break

    _iface_spec = _registered_iface.to_spec() if _registered_iface is not None else None

    _iface = None
    if _execution_mode != "script":
        _iface = _registered_iface
        if _iface is None:
            _fn = None
            for _name in ("predict", "inference", "run", "classify", "forecast"):
                _cand = _ns.get(_name)
                if callable(_cand):
                    _fn = _cand
                    break
            if _fn is not None:
                _in_comps = [_build_in(s, i) for i, s in enumerate(_input_specs)] if _input_specs else [_mf.Textbox(label=f"Input {i+1}") for i in range(len(_raw_inputs))]
                _out_comps = [_build_out(s, i) for i, s in enumerate(_output_specs)] if _output_specs else [_mf.Text(label="Output")]
                _iface = _mf.Interface(fn=_fn, inputs=_in_comps, outputs=_out_comps)

    if _iface is not None:
        with contextlib.redirect_stdout(_stdout_buf), contextlib.redirect_stderr(_stderr_buf):
            _outputs = _iface.predict(_raw_inputs)
        _res = {
            "ok": True,
            "outputs": _outputs,
            "interface": _iface_spec,
            "stdout": _stdout_buf.getvalue()[:16000],
            "stderr": _stderr_buf.getvalue()[:16000],
        }
    else:
        _txt = _stdout_buf.getvalue()[:16000]
        _default_msg = (
            f"Interface ready ({len(_iface_spec['inputs'])} input(s), {len(_iface_spec['outputs'])} output(s)). Use Live Preview below to run predictions."
            if _iface_spec is not None
            else "Code executed successfully (no output printed)."
        )
        _res = {
            "ok": True,
            "outputs": [{"type": "text", "label": "Output", "value": _txt or _default_msg}],
            "interface": _iface_spec,
            "stdout": _txt,
            "stderr": _stderr_buf.getvalue()[:16000],
        }
except SyntaxError as _exc:
    _res = {"ok": False, "errorType": "SyntaxError", "error": f"Line {_exc.lineno}: {_exc.msg}", "line": _exc.lineno, "stdout": _stdout_buf.getvalue()[:16000], "stderr": _stderr_buf.getvalue()[:16000]}
except Exception as _exc:
    _line = None
    for _fr in reversed(traceback.extract_tb(_exc.__traceback__)):
        if _fr.filename == "user_script.py":
            _line = _fr.lineno
            break
    _tb_lines = [f"  Line {f.lineno} in {f.name}: {f.line or ''}" for f in traceback.extract_tb(_exc.__traceback__) if f.filename == "user_script.py"]
    _tb = ("Traceback (user script):\n" + "\n".join(_tb_lines[-6:]) + f"\n{type(_exc).__name__}: {_exc}") if _tb_lines else f"{type(_exc).__name__}: {_exc}"
    _res = {"ok": False, "errorType": type(_exc).__name__, "error": str(_exc), "line": _line, "traceback": _tb, "stdout": _stdout_buf.getvalue()[:16000], "stderr": _stderr_buf.getvalue()[:16000]}

finally:
    import os as _os, shutil as _shutil
    _SAFE_PREFIXES = ("/tmp/mf_audio_in_", "/tmp/mf_image_in_", "/tmp/mf_file_in_")
    for _item in _raw_inputs:
        if isinstance(_item, dict):
            _sp = _item.get("sandboxPath")
            if isinstance(_sp, str) and _sp.startswith(_SAFE_PREFIXES) and ".." not in _sp.split("/"):
                _td_parent = _os.path.normpath(_os.path.dirname(_sp))
                if _td_parent.startswith(_SAFE_PREFIXES):
                    _shutil.rmtree(_td_parent, ignore_errors=True)
    for _attr, _pref in (("_temp_audio_dirs", "/tmp/mf_audio_in_"), ("_temp_image_dirs", "/tmp/mf_image_in_"), ("_temp_file_dirs", "/tmp/mf_file_in_")):
        for _td in getattr(_mf, _attr, []):
            if isinstance(_td, str) and _td.startswith(_pref) and ".." not in _td.split("/"):
                _shutil.rmtree(_os.path.normpath(_td), ignore_errors=True)

print(_marker + json.dumps(_to_json_safe(_res), default=str, allow_nan=False))
'''

_RESULT_MARKER = "__MODELFLOW_RESULT_JSON__"


def is_e2b_sdk_installed() -> bool:
    return bool(importlib.util.find_spec("e2b_code_interpreter"))


def is_e2b_api_key_configured() -> bool:
    return bool(os.environ.get("E2B_API_KEY", "").strip())


def validate_requested_packages(packages: Optional[Sequence[str]]) -> List[str]:
    if not packages:
        return []
    validated: List[str] = []
    for raw in packages:
        pkg = str(raw).strip().lower()
        if not pkg:
            continue
        if not PKG_NAME_RE.match(pkg) or pkg not in ALLOWED_PACKAGES:
            raise ValueError(
                f"Package '{raw}' is not permitted. Allowed packages: {', '.join(sorted(ALLOWED_PACKAGES))}."
            )
        if pkg not in validated:
            validated.append(pkg)
        if len(validated) > 8:
            raise ValueError("A maximum of 8 optional packages can be installed per execution.")
    return validated


def _execution_requires_pypdf(
    code: str,
    safe_packages: Sequence[str],
    staged_files: Sequence[Dict[str, Any]],
) -> bool:
    if "pypdf" in safe_packages:
        return True
    if any(str(f.get("extension") or "").lower() == ".pdf" for f in staged_files):
        return True
    return bool(_PYPDF_CODE_RE.search(code or ""))


def _build_package_install_script(
    packages: Sequence[str],
    check_pypdf_version: bool = True,
) -> str:
    """Build an allowlisted pip check/install snippet executed inside a fresh E2B sandbox."""
    validated: List[tuple[str, str, str]] = []
    seen = set()
    for raw in packages:
        pkg = str(raw).strip().lower()
        if pkg in seen:
            continue
        if pkg not in ALLOWED_PACKAGES:
            raise ValueError(f"Package '{raw}' is not permitted.")
        seen.add(pkg)
        mod = PACKAGE_IMPORT_MAP.get(pkg, pkg.replace("-", "_"))
        spec = PACKAGE_INSTALL_SPECS.get(pkg, pkg)
        validated.append((pkg, mod, spec))

    lines = [
        "import importlib.util, subprocess, sys",
        f"_pairs = {repr(validated)}",
        "_missing = [spec for _, mod, spec in _pairs if importlib.util.find_spec(mod) is None]",
        "if _missing:",
        "    subprocess.check_call([sys.executable, '-m', 'pip', 'install', '-q', '--no-input', '--disable-pip-version-check'] + _missing)",
    ]
    if check_pypdf_version:
        lines.extend(
            [
                "if importlib.util.find_spec('pypdf') is not None:",
                "    import pypdf as _mf_pypdf",
                f"    print({repr(_PYPDF_VERSION_MARKER)} + str(getattr(_mf_pypdf, '__version__', 'unknown')))",
            ]
        )
    return "\n".join(lines) + "\n"


def _extract_pypdf_version_from_execution(execution: Any) -> Optional[str]:
    logs = getattr(execution, "logs", None)
    raw_out = getattr(logs, "stdout", None) or [] if logs is not None else []
    text = "".join(str(line) for line in raw_out)
    text_attr = getattr(execution, "text", None)
    if text_attr:
        text = f"{text}\n{text_attr}"
    for line in text.splitlines():
        if _PYPDF_VERSION_MARKER in line:
            ver = line.split(_PYPDF_VERSION_MARKER, 1)[1].strip()
            if ver:
                return ver[:40]
    return None


def detect_audio_mime_from_bytes(raw_bytes: bytes) -> Optional[str]:
    """Identify supported audio MIME type strictly from binary magic bytes."""
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE":
        return "audio/wav"
    if raw_bytes.startswith(b"OggS"):
        return "audio/ogg"
    if raw_bytes.startswith(b"fLaC"):
        return "audio/flac"
    if raw_bytes.startswith(b"ID3"):
        return "audio/mpeg"
    if len(raw_bytes) >= 4 and raw_bytes[0] == 0xFF and (raw_bytes[1] & 0xE0) == 0xE0:
        ver = (raw_bytes[1] >> 3) & 0x03
        layer = (raw_bytes[1] >> 1) & 0x03
        if ver != 1 and layer != 0:
            return "audio/mpeg"
    if len(raw_bytes) >= 12 and raw_bytes[4:8] == b"ftyp" and raw_bytes[8:12] in MP4_AUDIO_BRANDS:
        return "audio/mp4"
    return None


def _sanitize_upload_filename(raw_name: Any) -> str:
    base = str(raw_name or "uploaded_audio").replace("\\", "/").split("/")[-1]
    cleaned = "".join(ch for ch in base if ord(ch) >= 32 and ord(ch) != 127).strip()
    return (cleaned or "uploaded_audio")[:120]


def validate_and_stage_audio_inputs(
    inputs: Sequence[Any],
    input_specs: Optional[Sequence[Dict[str, Any]]] = None,
) -> tuple[List[Any], List[Dict[str, Any]]]:
    """Validate uploaded audio bytes server-side without trusting client metadata.

    Returns (sanitized_inputs, staged_files) where staged_files hold raw bytes
    to be written into ephemeral E2B sandbox temp paths via sandbox.files.write().
    """
    import uuid

    specs = list(input_specs or [])
    sanitized: List[Any] = []
    staged_files: List[Dict[str, Any]] = []
    request_tag = uuid.uuid4().hex[:12]

    for idx, item in enumerate(inputs):
        spec_type = ""
        if idx < len(specs) and isinstance(specs[idx], dict):
            spec_type = str(specs[idx].get("type") or "").strip().lower()
        is_audio_slot = spec_type == "audio_upload"
        has_audio_marker = isinstance(item, dict) and (
            item.get("_mfAudioUpload") is True
            or (
                "dataBase64" in item
                and item.get("_mfImageUpload") is not True
                and item.get("_mfFileUpload") is not True
                and spec_type not in ("image_upload", "file_upload")
            )
            or (isinstance(item.get("dataUrl"), str) and item["dataUrl"].strip().lower().startswith("data:audio/"))
        )
        if not (is_audio_slot or has_audio_marker):
            sanitized.append(item)
            continue

        if item is None:
            sanitized.append(None)
            continue
        if not isinstance(item, dict):
            raise ValueError(f"Input {idx + 1}: invalid audio upload payload.")

        b64_raw = item.get("dataBase64")
        if not isinstance(b64_raw, str) or not b64_raw.strip():
            data_url = item.get("dataUrl")
            if isinstance(data_url, str) and ";base64," in data_url:
                b64_raw = data_url.split(";base64,", 1)[1]
            else:
                raise ValueError(f"Input {idx + 1}: uploaded audio content is missing. Please re-upload the file.")

        b64_clean = b64_raw.strip()
        if len(b64_clean) > int(MAX_AUDIO_BYTES * 1.4) + 128:
            raise ValueError(f"Input {idx + 1}: audio file exceeds the 8 MB upload limit.")
        try:
            raw_bytes = base64.b64decode(b64_clean, validate=True)
        except Exception as exc:
            raise ValueError(f"Input {idx + 1}: invalid base64 audio data.") from exc

        if not raw_bytes:
            raise ValueError(f"Input {idx + 1}: uploaded audio file is empty.")
        if len(raw_bytes) > MAX_AUDIO_BYTES:
            raise ValueError(f"Input {idx + 1}: audio file ({len(raw_bytes) // 1024} KB) exceeds the 8 MB upload limit.")

        detected_mime = detect_audio_mime_from_bytes(raw_bytes)
        if detected_mime not in ALLOWED_UPLOAD_AUDIO_MIME_TYPES:
            raise ValueError(
                f"Input {idx + 1}: unsupported audio format. Please upload a valid WAV, MP3, M4A, OGG, or FLAC file."
            )

        safe_name = _sanitize_upload_filename(item.get("name"))
        ext = AUDIO_EXT_BY_MIME.get(detected_mime, ".bin")
        sandbox_path = f"/tmp/mf_audio_in_{request_tag}/input_{idx}{ext}"
        staged_files.append(
            {
                "index": idx,
                "sandboxPath": sandbox_path,
                "rawBytes": raw_bytes,
                "name": safe_name,
                "mimeType": detected_mime,
                "size": len(raw_bytes),
            }
        )
        sanitized.append(
            {
                "_mfAudioUpload": True,
                "name": safe_name,
                "size": len(raw_bytes),
                "type": detected_mime,
                "mimeType": detected_mime,
                "sandboxPath": sandbox_path,
            }
        )

    return sanitized, staged_files


def detect_image_mime_from_bytes(raw_bytes: bytes) -> Optional[str]:
    """Identify supported image MIME type strictly from binary magic bytes."""
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    return None


def parse_image_dimensions(raw_bytes: bytes, mime_type: str) -> Optional[tuple[int, int]]:
    """Parse (width, height) from PNG/JPEG/GIF/WebP headers without decoding full pixel buffers."""
    import struct

    n = len(raw_bytes)
    if mime_type == "image/png":
        if n < 24 or raw_bytes[12:16] != b"IHDR":
            return None
        w, h = struct.unpack(">II", raw_bytes[16:24])
        return (int(w), int(h))
    if mime_type == "image/gif":
        if n < 10:
            return None
        w, h = struct.unpack("<HH", raw_bytes[6:10])
        return (int(w), int(h))
    if mime_type == "image/webp":
        if n < 30:
            return None
        chunk = raw_bytes[12:16]
        if chunk == b"VP8X":
            w = 1 + int.from_bytes(raw_bytes[24:27], "little")
            h = 1 + int.from_bytes(raw_bytes[27:30], "little")
            return (w, h)
        if chunk == b"VP8 " and raw_bytes[23:26] == b"\x9d\x01\x2a":
            w = struct.unpack("<H", raw_bytes[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", raw_bytes[28:30])[0] & 0x3FFF
            return (int(w), int(h))
        if chunk == b"VP8L" and raw_bytes[20] == 0x2F:
            bits = struct.unpack("<I", raw_bytes[21:25])[0]
            return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
        return None
    if mime_type == "image/jpeg":
        i = 2
        while i < n - 1:
            if raw_bytes[i] != 0xFF:
                i += 1
                continue
            while i < n and raw_bytes[i] == 0xFF:
                i += 1
            if i >= n:
                break
            marker = raw_bytes[i]
            i += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if i + 2 > n:
                break
            seg_len = struct.unpack(">H", raw_bytes[i:i + 2])[0]
            if seg_len < 2 or i + seg_len > n:
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 7 <= n:
                    h, w = struct.unpack(">HH", raw_bytes[i + 3:i + 7])
                    return (int(w), int(h))
                return None
            i += seg_len
    return None


def validate_and_stage_image_inputs(
    inputs: Sequence[Any],
    input_specs: Optional[Sequence[Dict[str, Any]]] = None,
) -> tuple[List[Any], List[Dict[str, Any]]]:
    """Validate uploaded image bytes server-side (magic bytes, size & pixel caps) without trusting client metadata."""
    import uuid

    specs = list(input_specs or [])
    sanitized: List[Any] = []
    staged_files: List[Dict[str, Any]] = []
    request_tag = uuid.uuid4().hex[:12]

    for idx, item in enumerate(inputs):
        spec_type = ""
        if idx < len(specs) and isinstance(specs[idx], dict):
            spec_type = str(specs[idx].get("type") or "").strip().lower()
        is_image_slot = spec_type == "image_upload"
        has_image_marker = isinstance(item, dict) and (
            item.get("_mfImageUpload") is True
            or (
                spec_type != "file_upload"
                and item.get("_mfFileUpload") is not True
                and isinstance(item.get("dataUrl"), str)
                and item["dataUrl"].strip().lower().startswith("data:image/")
            )
        )
        if not (is_image_slot or has_image_marker):
            sanitized.append(item)
            continue

        if item is None:
            sanitized.append(None)
            continue
        if not isinstance(item, dict):
            raise ValueError(f"Input {idx + 1}: invalid image upload payload.")

        b64_raw = item.get("dataBase64")
        if not isinstance(b64_raw, str) or not b64_raw.strip():
            data_url = item.get("dataUrl")
            if isinstance(data_url, str) and ";base64," in data_url:
                b64_raw = data_url.split(";base64,", 1)[1]
            else:
                raise ValueError(f"Input {idx + 1}: uploaded image content is missing. Please re-upload the image file.")

        b64_clean = b64_raw.strip()
        if len(b64_clean) > int(MAX_IMAGE_BYTES * 1.4) + 128:
            raise ValueError(f"Input {idx + 1}: image file exceeds the 4 MB upload limit.")
        try:
            raw_bytes = base64.b64decode(b64_clean, validate=True)
        except Exception as exc:
            raise ValueError(f"Input {idx + 1}: invalid base64 image data.") from exc

        if not raw_bytes:
            raise ValueError(f"Input {idx + 1}: uploaded image file is empty.")
        if len(raw_bytes) > MAX_IMAGE_BYTES:
            raise ValueError(f"Input {idx + 1}: image file ({len(raw_bytes) // 1024} KB) exceeds the 4 MB upload limit.")

        detected_mime = detect_image_mime_from_bytes(raw_bytes)
        if detected_mime not in ALLOWED_IMAGE_MIME_TYPES:
            raise ValueError(
                f"Input {idx + 1}: unsupported image format. Please upload a valid PNG, JPEG, GIF, or WebP file."
            )

        dims = parse_image_dimensions(raw_bytes, detected_mime)
        width: Optional[int] = None
        height: Optional[int] = None
        if dims is not None:
            width, height = dims
            if width <= 0 or height <= 0:
                raise ValueError(f"Input {idx + 1}: uploaded image has invalid dimensions.")
            if width * height > MAX_IMAGE_PIXELS:
                raise ValueError(
                    f"Input {idx + 1}: image dimensions ({width}x{height}) exceed the 25 megapixel upload limit."
                )

        safe_name = _sanitize_upload_filename(item.get("name"))
        if safe_name == "uploaded_audio":
            safe_name = "uploaded_image"
        ext = IMAGE_EXT_BY_MIME.get(detected_mime, ".bin")
        sandbox_path = f"/tmp/mf_image_in_{request_tag}/input_{idx}{ext}"
        staged_entry: Dict[str, Any] = {
            "index": idx,
            "sandboxPath": sandbox_path,
            "rawBytes": raw_bytes,
            "name": safe_name,
            "mimeType": detected_mime,
            "size": len(raw_bytes),
        }
        if width is not None and height is not None:
            staged_entry["width"] = width
            staged_entry["height"] = height
        staged_files.append(staged_entry)

        meta_item: Dict[str, Any] = {
            "_mfImageUpload": True,
            "name": safe_name,
            "size": len(raw_bytes),
            "type": detected_mime,
            "mimeType": detected_mime,
            "sandboxPath": sandbox_path,
        }
        if width is not None and height is not None:
            meta_item["width"] = width
            meta_item["height"] = height
        sanitized.append(meta_item)

    return sanitized, staged_files


def detect_and_validate_file_content(raw_bytes: bytes, safe_name: str) -> tuple[str, str]:
    """Validate uploaded file bytes against its extension without trusting client MIME metadata."""
    import zipfile

    if not raw_bytes:
        raise ValueError("Uploaded file is empty.")
    if len(raw_bytes) > MAX_FILE_UPLOAD_BYTES:
        raise ValueError(f"File ({len(raw_bytes) // 1024} KB) exceeds the 8 MB upload limit.")

    ext = ("." + safe_name.rsplit(".", 1)[-1].lower()) if "." in safe_name else ""
    if ext not in FILE_MIME_BY_EXT:
        raise ValueError(
            f"Unsupported file type '{ext or '(none)'}'. Supported: TXT, CSV, JSON, PDF, DOCX, XLSX, PPTX, and ZIP."
        )

    if ext in (".txt", ".csv", ".json"):
        if b"\x00" in raw_bytes:
            raise ValueError(f"Invalid {ext.upper()[1:]} file: binary content is not allowed.")
        try:
            text_val = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Invalid {ext.upper()[1:]} file: content must be valid UTF-8 text.") from exc
        if ext == ".json":
            try:
                json.loads(text_val)
            except Exception as exc:
                raise ValueError("Invalid JSON file: content could not be parsed as JSON.") from exc
        return FILE_MIME_BY_EXT[ext], ext

    if ext == ".pdf":
        if not raw_bytes.startswith(b"%PDF-"):
            raise ValueError("Invalid PDF file: missing %PDF- header signature.")
        return FILE_MIME_BY_EXT[ext], ext

    if ext in (".zip", ".docx", ".xlsx", ".pptx"):
        if not raw_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
            raise ValueError(f"Invalid {ext.upper()[1:]} file: missing ZIP archive signature.")
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                infos = zf.infolist()
                if len(infos) > MAX_ZIP_ENTRIES:
                    raise ValueError(f"Archive exceeds the maximum allowed entry count ({MAX_ZIP_ENTRIES}).")
                total_uncomp = sum(max(0, int(zi.file_size)) for zi in infos)
                if total_uncomp > MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise ValueError("Archive uncompressed size exceeds the 100 MB safety limit.")
                names = set(zf.namelist())
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Invalid {ext.upper()[1:]} file: archive is corrupt or unreadable.") from exc
        if ext in OOXML_REQUIRED_PREFIX:
            req_prefix = OOXML_REQUIRED_PREFIX[ext]
            if "[Content_Types].xml" not in names or not any(nm.startswith(req_prefix) for nm in names):
                raise ValueError(f"Invalid {ext.upper()[1:]} file: missing required Office Open XML structure.")
        return FILE_MIME_BY_EXT[ext], ext

    raise ValueError("Unsupported file type.")


def validate_and_stage_file_inputs(
    inputs: Sequence[Any],
    input_specs: Optional[Sequence[Dict[str, Any]]] = None,
) -> tuple[List[Any], List[Dict[str, Any]]]:
    """Validate uploaded file bytes server-side without trusting client metadata."""
    import uuid

    specs = list(input_specs or [])
    sanitized: List[Any] = []
    staged_files: List[Dict[str, Any]] = []
    request_tag = uuid.uuid4().hex[:12]

    for idx, item in enumerate(inputs):
        spec_type = ""
        if idx < len(specs) and isinstance(specs[idx], dict):
            spec_type = str(specs[idx].get("type") or "").strip().lower()
        is_file_slot = spec_type == "file_upload"
        has_file_marker = isinstance(item, dict) and item.get("_mfFileUpload") is True
        if not (is_file_slot or has_file_marker):
            sanitized.append(item)
            continue

        if item is None:
            sanitized.append(None)
            continue
        if not isinstance(item, dict):
            raise ValueError(f"Input {idx + 1}: invalid file upload payload.")

        b64_raw = item.get("dataBase64")
        if not isinstance(b64_raw, str) or not b64_raw.strip():
            data_url = item.get("dataUrl")
            if isinstance(data_url, str) and ";base64," in data_url:
                b64_raw = data_url.split(";base64,", 1)[1]
            else:
                raise ValueError(f"Input {idx + 1}: uploaded file content is missing. Please re-upload the file.")

        b64_clean = b64_raw.strip()
        if len(b64_clean) > int(MAX_FILE_UPLOAD_BYTES * 1.4) + 128:
            raise ValueError(f"Input {idx + 1}: file exceeds the 8 MB upload limit.")
        try:
            raw_bytes = base64.b64decode(b64_clean, validate=True)
        except Exception as exc:
            raise ValueError(f"Input {idx + 1}: invalid base64 file data.") from exc

        safe_name = _sanitize_upload_filename(item.get("name"))
        if safe_name == "uploaded_audio":
            safe_name = "uploaded_file"

        # Enforce component-declared fileTypes filter when present
        if idx < len(specs) and isinstance(specs[idx], dict) and specs[idx].get("fileTypes"):
            allowed_raw = [str(ft).strip().lower() for ft in specs[idx]["fileTypes"] if str(ft).strip()]
            allowed_exts = {ft if ft.startswith(".") else "." + ft for ft in allowed_raw if "/" not in ft}
            cand_ext = ("." + safe_name.rsplit(".", 1)[-1].lower()) if "." in safe_name else ""
            if allowed_exts and cand_ext not in allowed_exts:
                raise ValueError(
                    f"Input {idx + 1}: file extension '{cand_ext or '(none)'}' is not allowed. Allowed: {', '.join(sorted(allowed_exts))}."
                )

        try:
            detected_mime, ext = detect_and_validate_file_content(raw_bytes, safe_name)
        except ValueError as exc:
            raise ValueError(f"Input {idx + 1}: {exc}") from exc

        sandbox_path = f"/tmp/mf_file_in_{request_tag}/input_{idx}{ext}"
        staged_files.append(
            {
                "index": idx,
                "sandboxPath": sandbox_path,
                "rawBytes": raw_bytes,
                "name": safe_name,
                "mimeType": detected_mime,
                "extension": ext,
                "size": len(raw_bytes),
            }
        )
        sanitized.append(
            {
                "_mfFileUpload": True,
                "name": safe_name,
                "size": len(raw_bytes),
                "type": detected_mime,
                "mimeType": detected_mime,
                "extension": ext,
                "sandboxPath": sandbox_path,
            }
        )

    return sanitized, staged_files


def _scrub_secret(text: str, api_key: str) -> str:
    if api_key and api_key in text:
        return text.replace(api_key, "[REDACTED]")
    return text


def _sanitize_component_spec(raw: Any, role: str, idx: int, api_key: str) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    allowed = ALLOWED_INPUT_TYPES if role == "input" else ALLOWED_OUTPUT_TYPES
    raw_type = str(raw.get("type") or "").strip().lower()
    if role == "output" and raw_type == "textbox":
        raw_type = "text"
    if raw_type not in allowed:
        return None
    label = _scrub_secret(str(raw.get("label") or f"{role.title()} {idx + 1}"), api_key)[:120]
    spec: Dict[str, Any] = {
        "id": f"{role}_{idx + 1}",
        "type": raw_type,
        "label": label,
    }
    if isinstance(raw.get("placeholder"), str):
        spec["placeholder"] = _scrub_secret(raw["placeholder"], api_key)[:200]
    if isinstance(raw.get("info"), str):
        spec["info"] = _scrub_secret(raw["info"], api_key)[:300]
    dv = raw.get("defaultValue")
    if isinstance(dv, (bool, int, float)):
        spec["defaultValue"] = dv
    elif isinstance(dv, str):
        spec["defaultValue"] = _scrub_secret(dv, api_key)[:1000]
    for num_key in ("min", "max", "step"):
        val = raw.get(num_key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            spec[num_key] = float(val)
    if isinstance(raw.get("lines"), int) and not isinstance(raw.get("lines"), bool):
        spec["lines"] = max(1, min(20, raw["lines"]))
    if isinstance(raw.get("choices"), list):
        spec["choices"] = [_scrub_secret(str(c), api_key)[:80] for c in raw["choices"][:30]]
    if isinstance(raw.get("fileTypes"), list):
        spec["fileTypes"] = [str(ft)[:20] for ft in raw["fileTypes"][:15]]
    return spec


def _sanitize_interface_metadata(raw: Any, api_key: str) -> Optional[Dict[str, Any]]:
    """Validate and bound interface metadata returned from E2B before forwarding to the client."""
    if not isinstance(raw, dict):
        return None
    raw_inputs = raw.get("inputs")
    raw_outputs = raw.get("outputs")
    if not isinstance(raw_inputs, list) or not isinstance(raw_outputs, list):
        return None
    inputs = []
    for idx, item in enumerate(raw_inputs[:32]):
        cleaned = _sanitize_component_spec(item, "input", idx, api_key)
        if cleaned is not None:
            inputs.append(cleaned)
    outputs = []
    for idx, item in enumerate(raw_outputs[:16]):
        cleaned = _sanitize_component_spec(item, "output", idx, api_key)
        if cleaned is not None:
            outputs.append(cleaned)
    if not inputs and not outputs:
        return None
    title = _scrub_secret(str(raw.get("title") or "Interactive App"), api_key)[:200]
    description = _scrub_secret(str(raw.get("description") or ""), api_key)[:500]
    return {
        "title": title,
        "description": description,
        "launched": bool(raw.get("launched", False)),
        "inputs": inputs,
        "outputs": outputs,
    }


def _sanitize_image_output_item(item: Dict[str, Any], api_key: str) -> Dict[str, Any]:
    """Validate image output payload and metadata before forwarding to clients."""
    label = _scrub_secret(str(item.get("label") or "Image"), api_key)[:120]
    raw_val = item.get("value")
    meta_source: Dict[str, Any] = item
    src: Optional[str] = None

    if isinstance(raw_val, dict):
        meta_source = {**item, **raw_val}
        cand = raw_val.get("dataUrl") or raw_val.get("url") or raw_val.get("value")
        if isinstance(cand, str):
            src = cand.strip()
    elif isinstance(raw_val, str):
        src = raw_val.strip()

    safe_src: Optional[str] = None
    mime_from_url: Optional[str] = None
    error_msg: Optional[str] = None

    if isinstance(meta_source.get("error"), str) and meta_source["error"].strip():
        error_msg = _scrub_secret(meta_source["error"].strip(), api_key)[:300]

    if src:
        m = SAFE_IMAGE_DATA_URL_RE.match(src)
        if m:
            if len(src) <= int(MAX_IMAGE_BYTES * 1.4) + 128:
                safe_src = src
                mime_from_url = m.group(1).lower()
                if mime_from_url == "image/jpg":
                    mime_from_url = "image/jpeg"
            else:
                error_msg = "Encoded image exceeds the 4 MB transfer limit."
        elif src.startswith(("https://", "http://")):
            safe_src = _scrub_secret(src, api_key)
        elif INTERNAL_PATH_RE.match(src):
            error_msg = "Local filesystem paths cannot be rendered directly. Return a PIL Image object or image bytes."
        elif src.startswith("<PIL."):
            error_msg = "Image could not be serialized from the Python PIL object."
        elif not error_msg:
            error_msg = "Unsupported image output format."

    cleaned: Dict[str, Any] = {
        "type": "image",
        "label": label,
        "value": safe_src,
    }
    raw_mime = meta_source.get("mimeType") or mime_from_url
    if isinstance(raw_mime, str):
        norm_mime = raw_mime.strip().lower()
        if norm_mime == "image/jpg":
            norm_mime = "image/jpeg"
        if norm_mime in ALLOWED_IMAGE_MIME_TYPES:
            cleaned["mimeType"] = norm_mime
    for dim_key in ("width", "height", "sizeBytes"):
        val = meta_source.get(dim_key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            cleaned[dim_key] = val
    raw_mode = meta_source.get("mode")
    if isinstance(raw_mode, str) and raw_mode.strip():
        cleaned["mode"] = _scrub_secret(raw_mode.strip(), api_key)[:20]
    if safe_src is None:
        cleaned["error"] = error_msg or "No renderable image returned."
    return cleaned


def _sanitize_audio_output_item(item: Dict[str, Any], api_key: str) -> Dict[str, Any]:
    """Validate audio output payload and metadata before forwarding to clients."""
    label = _scrub_secret(str(item.get("label") or "Audio"), api_key)[:120]
    raw_val = item.get("value")
    meta_source: Dict[str, Any] = item
    src: Optional[str] = None

    if isinstance(raw_val, dict):
        meta_source = {**item, **raw_val}
        cand = raw_val.get("dataUrl") or raw_val.get("url") or raw_val.get("value")
        if isinstance(cand, str):
            src = cand.strip()
    elif isinstance(raw_val, str):
        src = raw_val.strip()

    safe_src: Optional[str] = None
    mime_from_url: Optional[str] = None
    error_msg: Optional[str] = None

    if isinstance(meta_source.get("error"), str) and meta_source["error"].strip():
        error_msg = _scrub_secret(meta_source["error"].strip(), api_key)[:300]

    if src:
        m = SAFE_AUDIO_DATA_URL_RE.match(src)
        if m:
            if len(src) <= int(MAX_AUDIO_BYTES * 1.4) + 128:
                safe_src = src
                raw_m = m.group(1).lower()
                mime_from_url = AUDIO_MIME_ALIASES.get(raw_m, raw_m)
            else:
                error_msg = "Encoded audio exceeds the 8 MB transfer limit."
        elif src.startswith(("https://", "http://")):
            safe_src = _scrub_secret(src, api_key)
        elif INTERNAL_PATH_RE.match(src):
            error_msg = "Local filesystem paths cannot be rendered directly. Return audio bytes or a BytesIO buffer."
        elif RAW_BYTES_REPR_RE.match(src):
            error_msg = "Audio could not be serialized from Python bytes."
        elif not error_msg:
            error_msg = "Unsupported audio output format."

    cleaned: Dict[str, Any] = {
        "type": "audio",
        "label": label,
        "value": safe_src,
    }
    raw_mime = meta_source.get("mimeType") or mime_from_url
    if isinstance(raw_mime, str):
        norm_mime = raw_mime.strip().lower()
        norm_mime = AUDIO_MIME_ALIASES.get(norm_mime, norm_mime)
        if norm_mime in ALLOWED_AUDIO_MIME_TYPES:
            cleaned["mimeType"] = norm_mime
    for int_key in ("sizeBytes", "sampleRate", "channels"):
        val = meta_source.get(int_key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            if int_key in ("sampleRate", "channels") and val == 0:
                continue
            cleaned[int_key] = val
    dur_val = meta_source.get("durationSec")
    if isinstance(dur_val, (int, float)) and not isinstance(dur_val, bool):
        dur_f = float(dur_val)
        if dur_f >= 0 and dur_f < 86400:
            cleaned["durationSec"] = round(dur_f, 3)
    if safe_src is None:
        cleaned["error"] = error_msg or "No playable audio returned."
    return cleaned


def _sanitize_output_items(outputs: Any, api_key: str) -> List[Dict[str, Any]]:
    if not isinstance(outputs, list):
        return []
    result: List[Dict[str, Any]] = []
    for item in outputs[:32]:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type") or "").strip().lower()
        if item_type == "image":
            result.append(_sanitize_image_output_item(item, api_key))
        elif item_type == "audio":
            result.append(_sanitize_audio_output_item(item, api_key))
        else:
            copied = dict(item)
            if isinstance(copied.get("label"), str):
                copied["label"] = _scrub_secret(copied["label"], api_key)[:120]
            if isinstance(copied.get("error"), str):
                copied["error"] = _scrub_secret(copied["error"], api_key)[:300]
            result.append(copied)
    return result


def _extract_result_from_execution(execution: Any, api_key: str) -> Dict[str, Any]:
    """Parse E2B Execution object into ModelFlow's structured response format."""
    stdout_parts: List[str] = []
    stderr_parts: List[str] = []
    png_outputs: List[Dict[str, Any]] = []

    logs = getattr(execution, "logs", None)
    if logs is not None:
        raw_out = getattr(logs, "stdout", None) or []
        raw_err = getattr(logs, "stderr", None) or []
        stdout_parts.extend(str(line) for line in raw_out)
        stderr_parts.extend(str(line) for line in raw_err)

    for res in getattr(execution, "results", None) or []:
        png_b64 = getattr(res, "png", None)
        if png_b64 and len(png_outputs) < MAX_PNG_COUNT:
            png_outputs.append(
                {
                    "type": "image",
                    "label": f"Plot {len(png_outputs) + 1}",
                    "value": f"data:image/png;base64,{png_b64}",
                }
            )

    full_stdout = _scrub_secret("".join(stdout_parts), api_key)
    full_stderr = _scrub_secret("".join(stderr_parts), api_key)

    exec_err = getattr(execution, "error", None)
    if exec_err is not None:
        err_name = str(getattr(exec_err, "name", "ExecutionError"))
        err_val = _scrub_secret(str(getattr(exec_err, "value", "Execution failed.")), api_key)
        err_tb = _scrub_secret(str(getattr(exec_err, "traceback", "")), api_key)[:4000]
        is_timeout = "timeout" in err_name.lower() or "timeout" in err_val.lower()
        return {
            "ok": False,
            "engine": "e2b",
            "errorType": "TimeoutError" if is_timeout else err_name,
            "error": err_val,
            "traceback": err_tb,
            "stdout": full_stdout[:MAX_OUTPUT_CHARS],
            "stderr": full_stderr[:MAX_OUTPUT_CHARS],
        }

    # Locate our JSON marker emitted by the bootstrapper
    parsed: Optional[Dict[str, Any]] = None
    clean_stdout_lines: List[str] = []
    for line in full_stdout.splitlines():
        if _RESULT_MARKER in line:
            _, json_part = line.split(_RESULT_MARKER, 1)
            try:
                parsed = json.loads(json_part.strip())
                continue
            except json.JSONDecodeError:
                pass
        clean_stdout_lines.append(line)

    if parsed is not None:
        parsed["engine"] = "e2b"
        if "interface" in parsed:
            sanitized_iface = _sanitize_interface_metadata(parsed.get("interface"), api_key)
            if sanitized_iface is not None:
                parsed["interface"] = sanitized_iface
            else:
                parsed.pop("interface", None)
        if "outputs" in parsed:
            parsed["outputs"] = _sanitize_output_items(parsed.get("outputs"), api_key)
        if png_outputs:
            outputs = list(parsed.get("outputs") or [])
            outputs.extend(png_outputs)
            parsed["outputs"] = outputs
        if clean_stdout_lines and not parsed.get("stdout"):
            parsed["stdout"] = "\n".join(clean_stdout_lines)[:MAX_OUTPUT_CHARS]
        if full_stderr and not parsed.get("stderr"):
            parsed["stderr"] = full_stderr[:MAX_OUTPUT_CHARS]
        if isinstance(parsed.get("error"), str):
            parsed["error"] = _scrub_secret(parsed["error"], api_key)
        if isinstance(parsed.get("traceback"), str):
            parsed["traceback"] = _scrub_secret(parsed["traceback"], api_key)
        return parsed

    text_val = getattr(execution, "text", None)
    outputs = list(png_outputs)
    if text_val or full_stdout:
        outputs.insert(
            0,
            {
                "type": "text",
                "label": "Output",
                "value": _scrub_secret(str(text_val or full_stdout), api_key)[:MAX_OUTPUT_CHARS],
            },
        )
    return {
        "ok": True,
        "engine": "e2b",
        "outputs": outputs,
        "stdout": full_stdout[:MAX_OUTPUT_CHARS],
        "stderr": full_stderr[:MAX_OUTPUT_CHARS],
    }


def execute_in_e2b(
    code: str,
    inputs: List[Any],
    input_specs: List[Dict[str, Any]],
    output_specs: List[Dict[str, Any]],
    timeout_sec: int,
    is_public_demo: bool = False,
    packages: Optional[Sequence[str]] = None,
    user_scope: Optional[str] = None,
    execution_mode: str = "interface",
) -> Dict[str, Any]:
    """Execute Python code inside a brand-new ephemeral E2B microVM sandbox."""
    api_key = os.environ.get("E2B_API_KEY", "").strip()
    if not api_key:
        return {
            "ok": False,
            "engine": "e2b",
            "errorType": "E2BNotConfigured",
            "error": "E2B_API_KEY is not configured on the backend server.",
        }

    if not is_e2b_sdk_installed():
        return {
            "ok": False,
            "engine": "e2b",
            "errorType": "E2BSDKMissing",
            "error": "The official e2b-code-interpreter SDK is not installed on the backend.",
        }

    try:
        safe_packages = validate_requested_packages(packages)
    except ValueError as exc:
        return {
            "ok": False,
            "engine": "e2b",
            "errorType": "ValidationError",
            "error": str(exc),
        }

    try:
        sanitized_inputs, staged_audio = validate_and_stage_audio_inputs(inputs, input_specs)
        sanitized_inputs, staged_images = validate_and_stage_image_inputs(sanitized_inputs, input_specs)
        sanitized_inputs, staged_files = validate_and_stage_file_inputs(sanitized_inputs, input_specs)
    except ValueError as exc:
        return {
            "ok": False,
            "engine": "e2b",
            "errorType": "ValidationError",
            "error": str(exc),
        }

    from e2b_code_interpreter import Sandbox  # imported lazily for clean health checks

    safe_timeout = max(5, min(60, int(timeout_sec)))
    sandbox_ttl = max(30, min(120, safe_timeout + 30))
    safe_mode = "script" if (not is_public_demo and str(execution_mode).lower() == "script") else "interface"
    payload_b64 = base64.b64encode(
        json.dumps(
            {
                "code": code,
                "inputs": sanitized_inputs,
                "inputSpecs": input_specs,
                "outputSpecs": output_specs,
                "executionMode": safe_mode,
                "isPublicDemo": is_public_demo,
            }
        ).encode("utf-8")
    ).decode("ascii")
    bootstrap_script = _E2B_BOOTSTRAP_TEMPLATE.replace("__PAYLOAD_B64__", payload_b64)

    start = time.perf_counter()
    sandbox = None
    cleaned_up = False
    try:
        sandbox = Sandbox.create(
            api_key=api_key,
            timeout=sandbox_ttl,
            metadata={
                "app": "modelflow-ai",
                "mode": "ephemeral",
                "scope": "public" if is_public_demo else (user_scope or "authenticated")[:64],
            },
        )

        # Transfer verified uploaded audio, image, and document files directly into the ephemeral sandbox (never logged)
        for af in staged_audio:
            sandbox.files.write(af["sandboxPath"], af["rawBytes"])
        for imf in staged_images:
            sandbox.files.write(imf["sandboxPath"], imf["rawBytes"])
        for ff in staged_files:
            sandbox.files.write(ff["sandboxPath"], ff["rawBytes"])

        # Ensure default sandbox packages (pypdf) and any explicitly requested allowlisted packages
        # are installed inside this fresh E2B sandbox (never relying solely on the Render container).
        required_packages = list(safe_packages)
        requires_pypdf = _execution_requires_pypdf(code, safe_packages, staged_files)
        if requires_pypdf and "pypdf" not in required_packages:
            required_packages.append("pypdf")
        default_only_packages = [pkg for pkg in DEFAULT_SANDBOX_PACKAGES if pkg not in required_packages]
        install_packages = required_packages + default_only_packages

        pypdf_available: Optional[bool] = None
        pypdf_version: Optional[str] = None
        if install_packages:
            install_script = _build_package_install_script(install_packages, check_pypdf_version=True)
            install_exec = sandbox.run_code(install_script, timeout=min(45, max(15, sandbox_ttl - 5)))
            install_err = getattr(install_exec, "error", None)
            if install_err is not None:
                if required_packages:
                    err_msg = _scrub_secret(str(getattr(install_err, "value", "Dependency installation failed.")), api_key)
                    return {
                        "ok": False,
                        "engine": "e2b",
                        "errorType": "DependencyInstallError",
                        "error": err_msg,
                        "pypdfAvailable": False if requires_pypdf else None,
                        "durationMs": round((time.perf_counter() - start) * 1000, 2),
                    }
                pypdf_available = False
            else:
                pypdf_version = _extract_pypdf_version_from_execution(install_exec)
                if pypdf_version is not None:
                    pypdf_available = True
                elif requires_pypdf:
                    return {
                        "ok": False,
                        "engine": "e2b",
                        "errorType": "DependencyInstallError",
                        "error": "pypdf could not be imported inside the E2B sandbox after installation.",
                        "pypdfAvailable": False,
                        "durationMs": round((time.perf_counter() - start) * 1000, 2),
                    }

        execution = sandbox.run_code(bootstrap_script, timeout=safe_timeout)
        result = _extract_result_from_execution(execution, api_key)
        if pypdf_available is not None:
            result["pypdfAvailable"] = pypdf_available
        if pypdf_version is not None:
            result["pypdfVersion"] = pypdf_version
        result["durationMs"] = round((time.perf_counter() - start) * 1000, 2)
        return result
    except Exception as exc:
        err_name = type(exc).__name__
        err_msg = _scrub_secret(str(exc), api_key)
        is_timeout = "timeout" in err_name.lower() or "timeout" in err_msg.lower()
        return {
            "ok": False,
            "engine": "e2b",
            "errorType": "TimeoutError" if is_timeout else "E2BServiceError",
            "error": (
                f"Execution timed out after {safe_timeout}s inside the E2B sandbox."
                if is_timeout
                else f"E2B sandbox execution failed ({err_name}): {err_msg}"
            ),
            "durationMs": round((time.perf_counter() - start) * 1000, 2),
        }
    finally:
        if sandbox is not None:
            try:
                sandbox.kill()
                cleaned_up = True
            except Exception:
                cleaned_up = False
        _ = cleaned_up


def run_e2b_health_probe(timeout_sec: int = 15) -> Dict[str, Any]:
    """Create a real ephemeral E2B sandbox, run a harmless Python test, verify pypdf, and clean it up."""
    api_key = os.environ.get("E2B_API_KEY", "").strip()
    if not api_key:
        return {
            "ok": False,
            "verified": False,
            "engine": "e2b",
            "errorType": "E2BNotConfigured",
            "error": "E2B_API_KEY is not configured on the backend server.",
        }

    if not is_e2b_sdk_installed():
        return {
            "ok": False,
            "verified": False,
            "engine": "e2b",
            "errorType": "E2BSDKMissing",
            "error": "The official e2b-code-interpreter SDK is not installed on the backend.",
        }

    from e2b_code_interpreter import Sandbox

    safe_timeout = max(5, min(30, int(timeout_sec)))
    start = time.perf_counter()
    sandbox = None
    try:
        sandbox = Sandbox.create(
            api_key=api_key,
            timeout=max(45, safe_timeout + 30),
            metadata={"app": "modelflow-ai", "mode": "health-probe"},
        )
        execution = sandbox.run_code("print(2 + 2)", timeout=safe_timeout)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        exec_err = getattr(execution, "error", None)
        if exec_err is not None:
            err_msg = _scrub_secret(str(getattr(exec_err, "value", "Health probe failed.")), api_key)
            return {
                "ok": False,
                "verified": False,
                "engine": "e2b",
                "errorType": "E2BProbeError",
                "error": err_msg[:300],
                "durationMs": duration_ms,
            }
        logs = getattr(execution, "logs", None)
        stdout = "".join(str(x) for x in (getattr(logs, "stdout", None) or []))
        text = str(getattr(execution, "text", None) or "")
        if "4" not in stdout and "4" not in text:
            return {
                "ok": False,
                "verified": False,
                "engine": "e2b",
                "errorType": "E2BProbeError",
                "error": "E2B sandbox probe returned unexpected output.",
                "durationMs": duration_ms,
            }

        # Verify default PDF library (pypdf) inside this fresh E2B sandbox
        pypdf_available = False
        pypdf_version: Optional[str] = None
        pypdf_error: Optional[str] = None
        try:
            pypdf_script = _build_package_install_script(DEFAULT_SANDBOX_PACKAGES, check_pypdf_version=True)
            pypdf_exec = sandbox.run_code(pypdf_script, timeout=min(25, max(15, safe_timeout)))
            pypdf_err = getattr(pypdf_exec, "error", None)
            if pypdf_err is not None:
                pypdf_error = _scrub_secret(str(getattr(pypdf_err, "value", "pypdf installation failed.")), api_key)[:300]
            else:
                pypdf_version = _extract_pypdf_version_from_execution(pypdf_exec)
                pypdf_available = pypdf_version is not None
                if not pypdf_available:
                    pypdf_error = "pypdf could not be imported inside the fresh E2B sandbox."
        except Exception as pypdf_exc:
            pypdf_error = _scrub_secret(f"{type(pypdf_exc).__name__}: {pypdf_exc}", api_key)[:300]

        probe_result: Dict[str, Any] = {
            "ok": True,
            "verified": True,
            "engine": "e2b",
            "durationMs": round((time.perf_counter() - start) * 1000, 2),
            "pypdfAvailable": pypdf_available,
            "pypdfVersion": pypdf_version,
        }
        if pypdf_error:
            probe_result["pypdfError"] = pypdf_error
        return probe_result
    except Exception as exc:
        err_name = type(exc).__name__
        err_msg = _scrub_secret(str(exc), api_key)
        is_timeout = "timeout" in err_name.lower() or "timeout" in err_msg.lower()
        return {
            "ok": False,
            "verified": False,
            "engine": "e2b",
            "errorType": "TimeoutError" if is_timeout else "E2BServiceError",
            "error": (
                f"E2B sandbox health probe timed out after {safe_timeout}s."
                if is_timeout
                else f"E2B sandbox health probe failed ({err_name}): {err_msg}"
            )[:300],
            "durationMs": round((time.perf_counter() - start) * 1000, 2),
        }
    finally:
        if sandbox is not None:
            try:
                sandbox.kill()
            except Exception:
                pass

