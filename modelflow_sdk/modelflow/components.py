"""UI component definitions for the ModelFlow Python SDK.

Includes all 10 input components and 8 output components with automatic
schema serialization, runtime validation, and output formatting.
"""

from __future__ import annotations

import base64
import json
import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Union


class Component:
    """Base class for all ModelFlow input and output components."""

    component_type: str = "base"
    direction: str = "both"

    def __init__(
        self,
        label: Optional[str] = None,
        info: Optional[str] = None,
        value: Any = None,
    ) -> None:
        self.label = label or self.__class__.__name__
        self.info = info
        self.value = value

    def to_schema(self) -> Dict[str, Any]:
        return {
            "type": self.component_type,
            "direction": self.direction,
            "label": self.label,
            "info": self.info,
            "default": self.value,
        }

    def validate(self, raw_value: Any) -> Any:
        return raw_value

    def process_output(self, result: Any) -> Dict[str, Any]:
        return {"type": self.component_type, "label": self.label, "value": result}


# ---------------------------------------------------------------------------
# Input Components (10)
# ---------------------------------------------------------------------------


class Textbox(Component):
    component_type = "textbox"

    def __init__(
        self,
        label: str = "Text",
        placeholder: str = "",
        lines: int = 1,
        value: str = "",
        max_length: int = 20000,
        info: Optional[str] = None,
    ) -> None:
        super().__init__(label=label, info=info, value=value)
        self.placeholder = placeholder
        self.lines = max(1, int(lines))
        self.max_length = max(1, int(max_length))

    def to_schema(self) -> Dict[str, Any]:
        schema = super().to_schema()
        schema.update(
            {
                "placeholder": self.placeholder,
                "lines": self.lines,
                "maxLength": self.max_length,
            }
        )
        return schema

    def validate(self, raw_value: Any) -> str:
        if raw_value is None:
            return str(self.value or "")
        text = str(raw_value)
        if len(text) > self.max_length:
            raise ValueError(
                f"{self.label}: text exceeds maximum length of {self.max_length} characters."
            )
        return text

    def process_output(self, result: Any) -> Dict[str, Any]:
        return {
            "type": "text",
            "label": self.label,
            "value": "" if result is None else str(result),
        }


class Number(Component):
    component_type = "number"

    def __init__(
        self,
        label: str = "Number",
        value: Optional[float] = 0,
        minimum: Optional[float] = None,
        maximum: Optional[float] = None,
        step: float = 1,
        info: Optional[str] = None,
    ) -> None:
        super().__init__(label=label, info=info, value=value)
        self.minimum = minimum
        self.maximum = maximum
        self.step = step

    def to_schema(self) -> Dict[str, Any]:
        schema = super().to_schema()
        schema.update(
            {
                "min": self.minimum,
                "max": self.maximum,
                "step": self.step,
            }
        )
        return schema

    def validate(self, raw_value: Any) -> float:
        if raw_value is None or raw_value == "":
            val = float(self.value or 0)
        else:
            try:
                val = float(raw_value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{self.label}: expected a valid number.") from exc
        if math.isnan(val) or math.isinf(val):
            raise ValueError(f"{self.label}: value must be finite.")
        if self.minimum is not None and val < self.minimum:
            raise ValueError(f"{self.label}: must be >= {self.minimum}.")
        if self.maximum is not None and val > self.maximum:
            raise ValueError(f"{self.label}: must be <= {self.maximum}.")
        return int(val) if val.is_integer() and float(self.step).is_integer() else val

    def process_output(self, result: Any) -> Dict[str, Any]:
        try:
            num = float(result)
            if math.isnan(num) or math.isinf(num):
                num_val: Any = str(result)
            else:
                num_val = round(num, 6)
        except (TypeError, ValueError):
            num_val = str(result)
        return {"type": "number", "label": self.label, "value": num_val}


class Slider(Component):
    component_type = "slider"
    direction = "input"

    def __init__(
        self,
        minimum: float = 0,
        maximum: float = 100,
        value: Optional[float] = None,
        step: float = 0.1,
        label: str = "Slider",
        info: Optional[str] = None,
    ) -> None:
        default = minimum if value is None else value
        super().__init__(label=label, info=info, value=default)
        self.minimum = float(minimum)
        self.maximum = float(maximum)
        self.step = float(step)
        if self.maximum < self.minimum:
            raise ValueError(f"{self.label}: maximum must be >= minimum.")

    def to_schema(self) -> Dict[str, Any]:
        schema = super().to_schema()
        schema.update(
            {
                "min": self.minimum,
                "max": self.maximum,
                "step": self.step,
            }
        )
        return schema

    def validate(self, raw_value: Any) -> float:
        try:
            val = float(self.value if raw_value is None else raw_value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{self.label}: expected a numeric slider value.") from exc
        if math.isnan(val) or math.isinf(val):
            raise ValueError(f"{self.label}: slider value must be finite.")
        if val < self.minimum or val > self.maximum:
            raise ValueError(
                f"{self.label}: value {val} out of range [{self.minimum}, {self.maximum}]."
            )
        return val


class Dropdown(Component):
    component_type = "dropdown"
    direction = "input"

    def __init__(
        self,
        choices: Sequence[Any],
        value: Any = None,
        label: str = "Dropdown",
        info: Optional[str] = None,
    ) -> None:
        self.choices = list(choices)
        default = value if value is not None else (self.choices[0] if self.choices else "")
        super().__init__(label=label, info=info, value=default)

    def to_schema(self) -> Dict[str, Any]:
        schema = super().to_schema()
        schema.update({"choices": self.choices})
        return schema

    def validate(self, raw_value: Any) -> Any:
        val = self.value if raw_value is None else raw_value
        if self.choices and val not in self.choices:
            str_choices = [str(c) for c in self.choices]
            if str(val) in str_choices:
                return self.choices[str_choices.index(str(val))]
            raise ValueError(
                f"{self.label}: invalid selection {val!r}. Allowed: {self.choices}"
            )
        return val


class Checkbox(Component):
    component_type = "checkbox"
    direction = "input"

    def __init__(
        self,
        label: str = "Checkbox",
        value: bool = False,
        info: Optional[str] = None,
    ) -> None:
        super().__init__(label=label, info=info, value=bool(value))

    def validate(self, raw_value: Any) -> bool:
        if isinstance(raw_value, bool):
            return raw_value
        if isinstance(raw_value, str):
            return raw_value.strip().lower() in ("true", "1", "yes", "on")
        return bool(raw_value)


class Radio(Component):
    component_type = "radio"
    direction = "input"

    def __init__(
        self,
        choices: Sequence[Any],
        value: Any = None,
        label: str = "Radio",
        info: Optional[str] = None,
    ) -> None:
        self.choices = list(choices)
        default = value if value is not None else (self.choices[0] if self.choices else "")
        super().__init__(label=label, info=info, value=default)

    def to_schema(self) -> Dict[str, Any]:
        schema = super().to_schema()
        schema.update({"choices": self.choices})
        return schema

    def validate(self, raw_value: Any) -> Any:
        val = self.value if raw_value is None else raw_value
        if self.choices and val not in self.choices:
            str_choices = [str(c) for c in self.choices]
            if str(val) in str_choices:
                return self.choices[str_choices.index(str(val))]
            raise ValueError(
                f"{self.label}: invalid option {val!r}. Allowed: {self.choices}"
            )
        return val


class UploadedFile(dict):
    """Uploaded file object supporting metadata dict access, binary reads, and file-like APIs (zipfile, python-docx)."""

    def __init__(
        self,
        name: str,
        size: int,
        mime_type: str,
        raw_bytes: bytes,
        path: Optional[str] = None,
        extension: Optional[str] = None,
    ) -> None:
        import io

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

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    def flush(self) -> None:
        return None

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._stream.seek(offset, whence)

    def tell(self) -> int:
        return self._stream.tell()

    def read_bytes(self) -> bytes:
        return self._raw_bytes

    def getvalue(self) -> bytes:
        return self._raw_bytes

    def to_bytes(self) -> bytes:
        return self._raw_bytes

    @property
    def bytes(self) -> bytes:
        return self._raw_bytes

    @property
    def data(self) -> bytes:
        return self._raw_bytes

    def open(self):
        import io

        return io.BytesIO(self._raw_bytes)

    def to_file_obj(self):
        import io

        return io.BytesIO(self._raw_bytes)

    def __bytes__(self) -> bytes:
        return self._raw_bytes

    def __repr__(self) -> str:
        return f"UploadedFile(name={self.name!r}, size={self.size}, mime_type={self.mime_type!r})"


class FileUpload(Component):
    component_type = "file_upload"
    direction = "input"
    MAX_FILE_BYTES = 8 * 1024 * 1024
    MAX_ZIP_ENTRIES = 5000
    MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
    MIME_BY_EXT = {
        ".txt": "text/plain",
        ".csv": "text/csv",
        ".json": "application/json",
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".zip": "application/zip",
    }
    OOXML_PREFIX = {".docx": "word/", ".xlsx": "xl/", ".pptx": "ppt/"}

    def __init__(
        self,
        label: str = "Upload File",
        file_types: Optional[Sequence[str]] = None,
        info: Optional[str] = None,
    ) -> None:
        super().__init__(label=label, info=info, value=None)
        self.file_types = list(file_types) if file_types else []

    def to_schema(self) -> Dict[str, Any]:
        schema = super().to_schema()
        schema.update({"fileTypes": self.file_types})
        return schema

    @staticmethod
    def _clean_name(raw_name: Any) -> str:
        s = str(raw_name or "uploaded_file").replace("\\", "/").split("/")[-1]
        s = "".join(ch for ch in s if ord(ch) >= 32 and ord(ch) != 127).strip()
        return (s or "uploaded_file")[:120]

    def _check_allowed_ext(self, name: str) -> None:
        if not self.file_types:
            return
        ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
        allowed = {ft.strip().lower() for ft in self.file_types if isinstance(ft, str) and ft.strip()}
        allowed_exts = {ft if ft.startswith(".") else "." + ft for ft in allowed if "/" not in ft}
        if allowed_exts and ext not in allowed_exts:
            raise ValueError(
                f"{self.label}: unsupported file type {ext or '(none)'}. Allowed: {sorted(allowed_exts)}"
            )

    def _from_bytes(self, raw_bytes: bytes, safe_name: str, path: Optional[str] = None) -> UploadedFile:
        import io
        import zipfile

        self._check_allowed_ext(safe_name)
        if not raw_bytes:
            raise ValueError(f"{self.label}: uploaded file is empty.")
        if len(raw_bytes) > self.MAX_FILE_BYTES:
            raise ValueError(f"{self.label}: file ({len(raw_bytes) // 1024} KB) exceeds the 8 MB upload limit.")
        ext = ("." + safe_name.rsplit(".", 1)[-1].lower()) if "." in safe_name else ""
        if ext not in self.MIME_BY_EXT:
            raise ValueError(
                f"{self.label}: unsupported file type '{ext or '(none)'}'. Supported: TXT, CSV, JSON, PDF, DOCX, XLSX, PPTX, and ZIP."
            )
        if ext in (".txt", ".csv", ".json"):
            if b"\x00" in raw_bytes:
                raise ValueError(f"{self.label}: binary content is not allowed for {ext.upper()[1:]} files.")
            try:
                text_val = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ValueError(f"{self.label}: file must be valid UTF-8 text.") from exc
            if ext == ".json":
                try:
                    json.loads(text_val)
                except Exception as exc:
                    raise ValueError(f"{self.label}: content could not be parsed as JSON.") from exc
            return UploadedFile(safe_name, len(raw_bytes), self.MIME_BY_EXT[ext], raw_bytes, path=path, extension=ext)
        if ext == ".pdf":
            if not raw_bytes.startswith(b"%PDF-"):
                raise ValueError(f"{self.label}: invalid PDF header signature.")
            return UploadedFile(safe_name, len(raw_bytes), self.MIME_BY_EXT[ext], raw_bytes, path=path, extension=ext)
        if not raw_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
            raise ValueError(f"{self.label}: missing ZIP archive signature.")
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                infos = zf.infolist()
                if len(infos) > self.MAX_ZIP_ENTRIES:
                    raise ValueError(f"{self.label}: archive exceeds maximum allowed entry count.")
                total_uncomp = sum(max(0, int(zi.file_size)) for zi in infos)
                if total_uncomp > self.MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise ValueError(f"{self.label}: archive uncompressed size exceeds the 100 MB safety limit.")
                names = set(zf.namelist())
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"{self.label}: archive is corrupt or unreadable.") from exc
        if ext in self.OOXML_PREFIX:
            req_prefix = self.OOXML_PREFIX[ext]
            if "[Content_Types].xml" not in names or not any(nm.startswith(req_prefix) for nm in names):
                raise ValueError(f"{self.label}: missing required Office Open XML structure.")
        return UploadedFile(safe_name, len(raw_bytes), self.MIME_BY_EXT[ext], raw_bytes, path=path, extension=ext)

    def validate(self, raw_value: Any) -> Optional[UploadedFile]:
        if raw_value is None:
            return None
        if isinstance(raw_value, UploadedFile):
            self._check_allowed_ext(raw_value.name)
            return raw_value
        if isinstance(raw_value, (bytes, bytearray, memoryview)):
            raise ValueError(f"{self.label}: raw bytes require a filename/extension. Pass a dict with name and dataBase64.")
        if callable(getattr(raw_value, "read", None)):
            chunk = raw_value.read(self.MAX_FILE_BYTES + 1)
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise ValueError(f"{self.label}: file object must be opened in binary mode.")
            raw_bytes = chunk.tobytes() if isinstance(chunk, memoryview) else bytes(chunk)
            return self._from_bytes(raw_bytes, self._clean_name(getattr(raw_value, "name", "uploaded_file")))
        if isinstance(raw_value, dict):
            safe_name = self._clean_name(raw_value.get("name"))
            b64_val = raw_value.get("dataBase64") or raw_value.get("dataUrl")
            if isinstance(b64_val, str) and b64_val.strip():
                s = b64_val.strip()
                if s.startswith("data:") and ";base64," in s:
                    s = s.split(";base64,", 1)[1]
                if len(s) > int(self.MAX_FILE_BYTES * 1.4) + 128:
                    raise ValueError(f"{self.label}: file exceeds the 8 MB upload limit.")
                try:
                    raw_bytes = base64.b64decode(s, validate=True)
                except Exception as exc:
                    raise ValueError(f"{self.label}: invalid base64 file payload.") from exc
                return self._from_bytes(raw_bytes, safe_name)
            raise ValueError(f"{self.label}: uploaded file content is missing. Please re-upload the file.")
        raise ValueError(f"{self.label}: unsupported file upload input type ({type(raw_value).__name__}).")


class UploadedImage(dict):
    """Uploaded image file object supporting metadata dict access, binary reads, and PIL.Image.open()."""

    def __init__(
        self,
        name: str,
        size: int,
        mime_type: str,
        raw_bytes: bytes,
        path: Optional[str] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
    ) -> None:
        import io

        meta: Dict[str, Any] = dict(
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

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    def flush(self) -> None:
        return None

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._stream.seek(offset, whence)

    def tell(self) -> int:
        return self._stream.tell()

    def read_bytes(self) -> bytes:
        return self._raw_bytes

    def getvalue(self) -> bytes:
        return self._raw_bytes

    def to_bytes(self) -> bytes:
        return self._raw_bytes

    @property
    def bytes(self) -> bytes:
        return self._raw_bytes

    @property
    def data(self) -> bytes:
        return self._raw_bytes

    def open(self):
        import io

        return io.BytesIO(self._raw_bytes)

    def to_file_obj(self):
        import io

        return io.BytesIO(self._raw_bytes)

    def __bytes__(self) -> bytes:
        return self._raw_bytes

    def __repr__(self) -> str:
        dims = f", size_px={self.width}x{self.height}" if self.width and self.height else ""
        return f"UploadedImage(name={self.name!r}, size={self.size}, mime_type={self.mime_type!r}{dims})"


class ImageUpload(Component):
    component_type = "image_upload"
    direction = "input"
    MAX_IMAGE_BYTES = 4 * 1024 * 1024
    MAX_IMAGE_PIXELS = 25_000_000
    ALLOWED_MIME_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}

    def __init__(
        self,
        label: str = "Upload Image",
        info: Optional[str] = None,
    ) -> None:
        super().__init__(label=label, info=info, value=None)

    @staticmethod
    def _clean_name(raw_name: Any) -> str:
        s = str(raw_name or "uploaded_image").replace("\\", "/").split("/")[-1]
        s = "".join(ch for ch in s if ord(ch) >= 32 and ord(ch) != 127).strip()
        return (s or "uploaded_image")[:120]

    @staticmethod
    def _parse_dimensions(raw_bytes: bytes, mime: str) -> Optional[tuple[int, int]]:
        import struct

        n = len(raw_bytes)
        if mime == "image/png" and n >= 24 and raw_bytes[12:16] == b"IHDR":
            w, h = struct.unpack(">II", raw_bytes[16:24])
            return (int(w), int(h))
        if mime == "image/gif" and n >= 10:
            w, h = struct.unpack("<HH", raw_bytes[6:10])
            return (int(w), int(h))
        if mime == "image/webp" and n >= 30:
            chunk = raw_bytes[12:16]
            if chunk == b"VP8X":
                return (
                    1 + int.from_bytes(raw_bytes[24:27], "little"),
                    1 + int.from_bytes(raw_bytes[27:30], "little"),
                )
            if chunk == b"VP8 " and raw_bytes[23:26] == b"\x9d\x01\x2a":
                return (
                    int(struct.unpack("<H", raw_bytes[26:28])[0] & 0x3FFF),
                    int(struct.unpack("<H", raw_bytes[28:30])[0] & 0x3FFF),
                )
            if chunk == b"VP8L" and raw_bytes[20] == 0x2F:
                bits = struct.unpack("<I", raw_bytes[21:25])[0]
                return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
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

    def _from_bytes(self, raw_bytes: bytes, safe_name: str, path: Optional[str] = None) -> UploadedImage:
        if not raw_bytes:
            raise ValueError(f"{self.label}: uploaded image file is empty.")
        if len(raw_bytes) > self.MAX_IMAGE_BYTES:
            raise ValueError(f"{self.label}: image file ({len(raw_bytes) // 1024} KB) exceeds the 4 MB upload limit.")
        detected = Image._detect_bytes_mime(raw_bytes)
        if detected not in self.ALLOWED_MIME_TYPES:
            raise ValueError(
                f"{self.label}: unsupported image format. Please upload a valid PNG, JPEG, GIF, or WebP file."
            )
        dims = self._parse_dimensions(raw_bytes, detected)
        w, h = (None, None)
        if dims is not None:
            w, h = dims
            if w <= 0 or h <= 0:
                raise ValueError(f"{self.label}: uploaded image has invalid dimensions.")
            if w * h > self.MAX_IMAGE_PIXELS:
                raise ValueError(f"{self.label}: image dimensions ({w}x{h}) exceed the 25 megapixel upload limit.")
        return UploadedImage(
            name=safe_name,
            size=len(raw_bytes),
            mime_type=detected,
            raw_bytes=raw_bytes,
            path=path,
            width=w,
            height=h,
        )

    def validate(self, raw_value: Any) -> Optional[UploadedImage]:
        if raw_value is None:
            return None
        if isinstance(raw_value, UploadedImage):
            return raw_value
        if isinstance(raw_value, (bytes, bytearray, memoryview)):
            raw_bytes = raw_value.tobytes() if isinstance(raw_value, memoryview) else bytes(raw_value)
            return self._from_bytes(raw_bytes, "uploaded_image")
        if callable(getattr(raw_value, "read", None)):
            chunk = raw_value.read(self.MAX_IMAGE_BYTES + 1)
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise ValueError(f"{self.label}: image file object must be opened in binary mode.")
            raw_bytes = chunk.tobytes() if isinstance(chunk, memoryview) else bytes(chunk)
            return self._from_bytes(raw_bytes, self._clean_name(getattr(raw_value, "name", "uploaded_image")))
        if isinstance(raw_value, dict):
            safe_name = self._clean_name(raw_value.get("name"))
            b64_val = raw_value.get("dataBase64") or raw_value.get("dataUrl")
            if isinstance(b64_val, str) and b64_val.strip():
                s = b64_val.strip()
                if s.startswith("data:") and ";base64," in s:
                    s = s.split(";base64,", 1)[1]
                if len(s) > int(self.MAX_IMAGE_BYTES * 1.4) + 128:
                    raise ValueError(f"{self.label}: image file exceeds the 4 MB upload limit.")
                try:
                    raw_bytes = base64.b64decode(s, validate=True)
                except Exception as exc:
                    raise ValueError(f"{self.label}: invalid base64 image payload.") from exc
                return self._from_bytes(raw_bytes, safe_name)
            raise ValueError(f"{self.label}: uploaded image content is missing. Please re-upload the image file.")
        raise ValueError(f"{self.label}: unsupported image upload input type ({type(raw_value).__name__}).")


class UploadedAudio(dict):
    """Uploaded audio file object supporting both metadata dict access and binary reads."""

    def __init__(
        self,
        name: str,
        size: int,
        mime_type: str,
        raw_bytes: bytes,
        path: Optional[str] = None,
    ) -> None:
        import io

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

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._stream.seek(offset, whence)

    def tell(self) -> int:
        return self._stream.tell()

    def read_bytes(self) -> bytes:
        return self._raw_bytes

    def getvalue(self) -> bytes:
        return self._raw_bytes

    def to_bytes(self) -> bytes:
        return self._raw_bytes

    @property
    def bytes(self) -> bytes:
        return self._raw_bytes

    @property
    def data(self) -> bytes:
        return self._raw_bytes

    def open(self):
        import io

        return io.BytesIO(self._raw_bytes)

    def to_file_obj(self):
        import io

        return io.BytesIO(self._raw_bytes)

    def __bytes__(self) -> bytes:
        return self._raw_bytes

    def __repr__(self) -> str:
        return f"UploadedAudio(name={self.name!r}, size={self.size}, mime_type={self.mime_type!r})"


class AudioUpload(Component):
    component_type = "audio_upload"
    direction = "input"
    MAX_AUDIO_BYTES = 8 * 1024 * 1024
    ALLOWED_MIME_TYPES = {
        "audio/wav",
        "audio/mpeg",
        "audio/mp4",
        "audio/ogg",
        "audio/flac",
    }

    def __init__(
        self,
        label: str = "Upload Audio",
        info: Optional[str] = None,
    ) -> None:
        super().__init__(label=label, info=info, value=None)

    @staticmethod
    def _clean_name(raw_name: Any) -> str:
        s = str(raw_name or "uploaded_audio").replace("\\", "/").split("/")[-1]
        s = "".join(ch for ch in s if ord(ch) >= 32 and ord(ch) != 127).strip()
        return (s or "uploaded_audio")[:120]

    def _from_bytes(self, raw_bytes: bytes, safe_name: str, path: Optional[str] = None) -> UploadedAudio:
        if not raw_bytes:
            raise ValueError(f"{self.label}: uploaded audio file is empty.")
        if len(raw_bytes) > self.MAX_AUDIO_BYTES:
            raise ValueError(f"{self.label}: audio file ({len(raw_bytes) // 1024} KB) exceeds the 8 MB upload limit.")
        detected = Audio._detect_audio_mime(raw_bytes)
        if detected not in self.ALLOWED_MIME_TYPES:
            raise ValueError(
                f"{self.label}: unsupported audio format. Please upload a valid WAV, MP3, M4A, OGG, or FLAC file."
            )
        return UploadedAudio(
            name=safe_name,
            size=len(raw_bytes),
            mime_type=detected,
            raw_bytes=raw_bytes,
            path=path,
        )

    def validate(self, raw_value: Any) -> Optional[UploadedAudio]:
        if raw_value is None:
            return None
        if isinstance(raw_value, UploadedAudio):
            return raw_value
        if isinstance(raw_value, (bytes, bytearray, memoryview)):
            raw_bytes = raw_value.tobytes() if isinstance(raw_value, memoryview) else bytes(raw_value)
            return self._from_bytes(raw_bytes, "upload")
        if callable(getattr(raw_value, "read", None)):
            chunk = raw_value.read(self.MAX_AUDIO_BYTES + 1)
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise ValueError(f"{self.label}: audio file object must be opened in binary mode.")
            raw_bytes = chunk.tobytes() if isinstance(chunk, memoryview) else bytes(chunk)
            return self._from_bytes(raw_bytes, self._clean_name(getattr(raw_value, "name", "upload")))
        if isinstance(raw_value, dict):
            safe_name = self._clean_name(raw_value.get("name"))
            b64_val = raw_value.get("dataBase64") or raw_value.get("dataUrl")
            if isinstance(b64_val, str) and b64_val.strip():
                s = b64_val.strip()
                if s.startswith("data:") and ";base64," in s:
                    s = s.split(";base64,", 1)[1]
                if len(s) > int(self.MAX_AUDIO_BYTES * 1.4) + 128:
                    raise ValueError(f"{self.label}: audio file exceeds the 8 MB upload limit.")
                try:
                    raw_bytes = base64.b64decode(s, validate=True)
                except Exception as exc:
                    raise ValueError(f"{self.label}: invalid base64 audio payload.") from exc
                return self._from_bytes(raw_bytes, safe_name)
            raise ValueError(f"{self.label}: uploaded audio content is missing. Please re-upload the audio file.")
        raise ValueError(f"{self.label}: unsupported audio upload input type ({type(raw_value).__name__}).")


class DatePicker(Component):
    component_type = "date_picker"
    direction = "input"

    def __init__(
        self,
        label: str = "Select Date",
        value: Optional[str] = None,
        info: Optional[str] = None,
    ) -> None:
        super().__init__(label=label, info=info, value=value or date.today().isoformat())

    def validate(self, raw_value: Any) -> str:
        val = str(raw_value or self.value or date.today().isoformat()).strip()
        try:
            date.fromisoformat(val[:10])
        except ValueError as exc:
            raise ValueError(f"{self.label}: expected ISO date format YYYY-MM-DD.") from exc
        return val[:10]


# ---------------------------------------------------------------------------
# Output Components (8)
# ---------------------------------------------------------------------------


class Text(Component):
    component_type = "text"
    direction = "output"

    def process_output(self, result: Any) -> Dict[str, Any]:
        return {
            "type": "text",
            "label": self.label,
            "value": "" if result is None else str(result),
        }


class Image(Component):
    component_type = "image"
    direction = "output"
    MAX_IMAGE_BYTES = 4 * 1024 * 1024
    MAX_IMAGE_PIXELS = 25_000_000
    ALLOWED_MIME_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}

    @staticmethod
    def _is_pil_image(obj: Any) -> bool:
        mod_name = getattr(type(obj), "__module__", "") or ""
        if not mod_name.startswith("PIL"):
            return False
        sz = getattr(obj, "size", None)
        return callable(getattr(obj, "save", None)) and isinstance(sz, tuple) and len(sz) == 2

    @staticmethod
    def _detect_bytes_mime(raw: bytes) -> Optional[str]:
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if raw.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if raw.startswith((b"GIF87a", b"GIF89a")):
            return "image/gif"
        if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            return "image/webp"
        return None

    def _is_safe_url(self, val: Any) -> bool:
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
            return mime in self.ALLOWED_MIME_TYPES
        return False

    def process_output(self, result: Any) -> Dict[str, Any]:
        if result is None:
            return {"type": "image", "label": self.label, "value": None, "error": "No image returned."}
        if self._is_pil_image(result):
            import io
            try:
                w, h = int(result.size[0]), int(result.size[1])
            except Exception:
                return {"type": "image", "label": self.label, "value": None, "error": "Invalid image dimensions."}
            if w <= 0 or h <= 0:
                return {"type": "image", "label": self.label, "value": None, "error": "Image must have positive width and height."}
            if w * h > self.MAX_IMAGE_PIXELS:
                return {"type": "image", "label": self.label, "value": None, "error": f"Image dimensions ({w}x{h}) exceed the maximum supported size."}
            mode = str(getattr(result, "mode", "unknown"))[:20]
            target = result
            buf = io.BytesIO()
            try:
                if mode in ("CMYK", "YCbCr", "LAB", "HSV", "F", "I"):
                    target = result.convert("RGB")
                target.save(buf, format="PNG")
            except Exception:
                try:
                    conv_mode = "RGBA" if "A" in mode else "RGB"
                    target = result.convert(conv_mode)
                    buf = io.BytesIO()
                    target.save(buf, format="PNG")
                except Exception as exc:
                    return {
                        "type": "image",
                        "label": self.label,
                        "value": None,
                        "error": f"Unsupported image mode or format ({mode}): {type(exc).__name__}.",
                        "width": w,
                        "height": h,
                        "mode": mode,
                    }
            raw_png = buf.getvalue()
            if not raw_png:
                return {"type": "image", "label": self.label, "value": None, "error": "Image serialization produced empty data."}
            if len(raw_png) > self.MAX_IMAGE_BYTES:
                return {
                    "type": "image",
                    "label": self.label,
                    "value": None,
                    "error": f"Encoded image ({len(raw_png) // 1024} KB) exceeds the 4 MB limit.",
                    "width": w,
                    "height": h,
                    "mode": mode,
                }
            encoded = base64.b64encode(raw_png).decode("ascii")
            return {
                "type": "image",
                "label": self.label,
                "value": f"data:image/png;base64,{encoded}",
                "mimeType": "image/png",
                "width": w,
                "height": h,
                "mode": mode,
                "sizeBytes": len(raw_png),
            }
        if isinstance(result, (bytes, bytearray)):
            raw = bytes(result)
            mime = self._detect_bytes_mime(raw)
            if mime is None:
                return {"type": "image", "label": self.label, "value": None, "error": "Unsupported binary image format. Return a PIL Image or PNG/JPEG/GIF/WebP bytes."}
            if len(raw) > self.MAX_IMAGE_BYTES:
                return {"type": "image", "label": self.label, "value": None, "error": f"Encoded image ({len(raw) // 1024} KB) exceeds the 4 MB limit."}
            encoded = base64.b64encode(raw).decode("ascii")
            return {
                "type": "image",
                "label": self.label,
                "value": f"data:{mime};base64,{encoded}",
                "mimeType": mime,
                "sizeBytes": len(raw),
            }
        if isinstance(result, dict):
            candidate = result.get("dataUrl") or result.get("url") or result.get("value")
            if self._is_safe_url(candidate):
                out: Dict[str, Any] = {"type": "image", "label": self.label, "value": candidate.strip()}
                for k in ("mimeType", "width", "height", "mode", "sizeBytes"):
                    if result.get(k) is not None:
                        out[k] = result[k]
                return out
            if result.get("error"):
                return {"type": "image", "label": self.label, "value": None, "error": str(result["error"])[:300]}
            return {"type": "image", "label": self.label, "value": None, "error": "Invalid image dictionary payload."}
        if isinstance(result, str):
            s = result.strip()
            if self._is_safe_url(s):
                out = {"type": "image", "label": self.label, "value": s}
                if s.startswith("data:image/"):
                    mime = s[5:s.find(";base64,")].lower()
                    out["mimeType"] = "image/jpeg" if mime == "image/jpg" else mime
                return out
            if s.startswith(("/tmp/", "/var/", "/home/", "/root/", "/app/", "/usr/", "/etc/", "/opt/")):
                return {"type": "image", "label": self.label, "value": None, "error": "Local filesystem paths cannot be rendered directly."}
            if s.startswith("<PIL."):
                return {"type": "image", "label": self.label, "value": None, "error": "Unable to serialize PIL Image object."}
            return {"type": "image", "label": self.label, "value": None, "error": "Unsupported image output value."}
        return {"type": "image", "label": self.label, "value": None, "error": f"Unsupported image output type: {type(result).__name__}."}


class Audio(Component):
    component_type = "audio"
    direction = "output"
    MAX_AUDIO_BYTES = 8 * 1024 * 1024
    ALLOWED_MIME_TYPES = {
        "audio/wav",
        "audio/mpeg",
        "audio/ogg",
        "audio/flac",
        "audio/mp4",
        "audio/webm",
    }
    MIME_ALIASES = {
        "audio/x-wav": "audio/wav",
        "audio/wave": "audio/wav",
        "audio/mp3": "audio/mpeg",
        "audio/x-m4a": "audio/mp4",
    }
    MP4_AUDIO_BRANDS = (b"M4A ", b"M4B ", b"M4P ", b"mp41", b"mp42", b"isom", b"iso2", b"dash")

    @classmethod
    def _detect_audio_mime(cls, raw: bytes) -> Optional[str]:
        if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
            return "audio/wav"
        if raw.startswith(b"OggS"):
            return "audio/ogg"
        if raw.startswith(b"fLaC"):
            return "audio/flac"
        if raw.startswith(b"\x1a\x45\xdf\xa3"):
            return "audio/webm"
        if raw.startswith(b"ID3"):
            return "audio/mpeg"
        if len(raw) >= 4 and raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0:
            ver = (raw[1] >> 3) & 0x03
            layer = (raw[1] >> 1) & 0x03
            if ver != 1 and layer != 0:
                return "audio/mpeg"
        if len(raw) >= 12 and raw[4:8] == b"ftyp" and raw[8:12] in cls.MP4_AUDIO_BRANDS:
            return "audio/mp4"
        return None

    @classmethod
    def _normalize_mime(cls, raw_mime: Any) -> Optional[str]:
        if not isinstance(raw_mime, str):
            return None
        m = raw_mime.strip().lower()
        m = cls.MIME_ALIASES.get(m, m)
        return m if m in cls.ALLOWED_MIME_TYPES else None

    def _serialize_bytes(self, raw: bytes) -> Dict[str, Any]:
        import io
        import math
        import wave

        if not raw:
            return {"type": "audio", "label": self.label, "value": None, "error": "Audio output is empty."}
        if len(raw) > self.MAX_AUDIO_BYTES:
            return {
                "type": "audio",
                "label": self.label,
                "value": None,
                "error": f"Encoded audio ({len(raw) // 1024} KB) exceeds the 8 MB limit.",
            }
        mime = self._detect_audio_mime(raw)
        if mime is None:
            return {
                "type": "audio",
                "label": self.label,
                "value": None,
                "error": "Unsupported audio format. Return WAV, MP3, OGG, FLAC, MP4/M4A, or WebM audio bytes.",
            }
        encoded = base64.b64encode(raw).decode("ascii")
        out: Dict[str, Any] = {
            "type": "audio",
            "label": self.label,
            "value": f"data:{mime};base64,{encoded}",
            "mimeType": mime,
            "sizeBytes": len(raw),
        }
        if mime == "audio/wav":
            try:
                with wave.open(io.BytesIO(raw), "rb") as wf:
                    rate = int(wf.getframerate())
                    frames = int(wf.getnframes())
                    channels = int(wf.getnchannels())
                    if rate > 0:
                        out["sampleRate"] = rate
                    if channels > 0:
                        out["channels"] = channels
                    if rate > 0 and frames >= 0:
                        dur = frames / float(rate)
                        if math.isfinite(dur):
                            out["durationSec"] = round(dur, 3)
            except Exception:
                pass
        return out

    def process_output(self, result: Any) -> Dict[str, Any]:
        if result is None:
            return {"type": "audio", "label": self.label, "value": None, "error": "No audio returned."}
        if isinstance(result, memoryview):
            return self._serialize_bytes(result.tobytes())
        if isinstance(result, (bytes, bytearray)):
            return self._serialize_bytes(bytes(result))
        if callable(getattr(result, "read", None)):
            try:
                prev_pos = result.tell() if callable(getattr(result, "tell", None)) else None
                if callable(getattr(result, "seek", None)):
                    result.seek(0)
                chunk = result.read(self.MAX_AUDIO_BYTES + 1)
                if prev_pos is not None and callable(getattr(result, "seek", None)):
                    try:
                        result.seek(prev_pos)
                    except Exception:
                        pass
                if not isinstance(chunk, (bytes, bytearray, memoryview)):
                    return {"type": "audio", "label": self.label, "value": None, "error": "Audio file object must be opened in binary mode."}
                raw = bytes(chunk) if not isinstance(chunk, memoryview) else chunk.tobytes()
                return self._serialize_bytes(raw)
            except Exception as exc:
                return {"type": "audio", "label": self.label, "value": None, "error": f"Unable to read audio stream ({type(exc).__name__})."}
        if isinstance(result, dict):
            candidate = result.get("dataUrl") or result.get("url") or result.get("value")
            if isinstance(candidate, str):
                s = candidate.strip()
                if s.startswith(("https://", "http://")):
                    out: Dict[str, Any] = {"type": "audio", "label": self.label, "value": s}
                elif s.startswith("data:audio/") and ";base64," in s:
                    mime_from_url = self._normalize_mime(s[5:s.find(";base64,")])
                    if not mime_from_url:
                        return {"type": "audio", "label": self.label, "value": None, "error": "Unsupported audio data URL MIME type."}
                    out = {"type": "audio", "label": self.label, "value": s, "mimeType": mime_from_url}
                else:
                    return {"type": "audio", "label": self.label, "value": None, "error": "Invalid or unsupported audio URL."}
                norm_mime = self._normalize_mime(result.get("mimeType"))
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
            if s.startswith("data:audio/") and ";base64," in s:
                mime_from_url = self._normalize_mime(s[5:s.find(";base64,")])
                if mime_from_url:
                    return {"type": "audio", "label": self.label, "value": s, "mimeType": mime_from_url}
            if s.startswith(("/tmp/", "/var/", "/home/", "/root/", "/app/", "/usr/", "/etc/", "/opt/")):
                return {"type": "audio", "label": self.label, "value": None, "error": "Local filesystem paths cannot be rendered directly."}
            if len(s) >= 2 and s[0] in ("b", "B") and s[1] in ("'", '"'):
                return {"type": "audio", "label": self.label, "value": None, "error": "Unable to play serialized raw bytes text."}
            return {"type": "audio", "label": self.label, "value": None, "error": "Unsupported audio output value."}
        return {"type": "audio", "label": self.label, "value": None, "error": f"Unsupported audio output type: {type(result).__name__}."}


class JSON(Component):
    component_type = "json"
    direction = "output"

    def process_output(self, result: Any) -> Dict[str, Any]:
        if isinstance(result, str):
            try:
                parsed = json.loads(result)
            except ValueError:
                parsed = {"value": result}
        else:
            parsed = result
        return {"type": "json", "label": self.label, "value": parsed}


class DataFrame(Component):
    component_type = "dataframe"
    direction = "output"

    def process_output(self, result: Any) -> Dict[str, Any]:
        # Handle pandas DataFrame if installed
        if hasattr(result, "to_dict") and hasattr(result, "columns"):
            return {
                "type": "dataframe",
                "label": self.label,
                "value": {
                    "columns": [str(c) for c in list(result.columns)],
                    "rows": result.values.tolist(),
                },
            }
        if isinstance(result, dict) and "columns" in result and "rows" in result:
            return {"type": "dataframe", "label": self.label, "value": result}
        if isinstance(result, list) and result and isinstance(result[0], dict):
            cols = list(result[0].keys())
            rows = [[row.get(c) for c in cols] for row in result]
            return {
                "type": "dataframe",
                "label": self.label,
                "value": {"columns": cols, "rows": rows},
            }
        if isinstance(result, list):
            return {
                "type": "dataframe",
                "label": self.label,
                "value": {
                    "columns": ["Value"],
                    "rows": [[item] for item in result],
                },
            }
        return {
            "type": "dataframe",
            "label": self.label,
            "value": {"columns": ["Result"], "rows": [[str(result)]]},
        }


class Label(Component):
    component_type = "label"
    direction = "output"

    def process_output(self, result: Any) -> Dict[str, Any]:
        if isinstance(result, dict):
            confidences = {}
            for key, val in result.items():
                try:
                    confidences[str(key)] = round(float(val), 4)
                except (TypeError, ValueError):
                    continue
            top_label = max(confidences, key=confidences.get) if confidences else str(result)
            return {
                "type": "label",
                "label": self.label,
                "value": {"label": top_label, "confidences": confidences},
            }
        return {
            "type": "label",
            "label": self.label,
            "value": {"label": str(result), "confidences": {}},
        }


class Plot(Component):
    component_type = "plot"
    direction = "output"

    def process_output(self, result: Any) -> Dict[str, Any]:
        if isinstance(result, dict):
            return {"type": "plot", "label": self.label, "value": result}
        if isinstance(result, str) and (
            result.lstrip().startswith("<svg") or result.startswith("data:image/")
        ):
            return {"type": "plot", "label": self.label, "value": {"svg": result}}
        if isinstance(result, list):
            return {
                "type": "plot",
                "label": self.label,
                "value": {
                    "chartType": "bar",
                    "title": self.label,
                    "points": [
                        {"label": str(i + 1), "value": float(v)}
                        for i, v in enumerate(result)
                    ],
                },
            }
        return {"type": "plot", "label": self.label, "value": {"raw": str(result)}}
