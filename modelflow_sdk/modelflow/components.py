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


class FileUpload(Component):
    component_type = "file_upload"
    direction = "input"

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

    def validate(self, raw_value: Any) -> Any:
        if raw_value is None:
            return None
        if isinstance(raw_value, dict):
            name = str(raw_value.get("name", "uploaded_file"))
            if self.file_types:
                ext = ("." + name.rsplit(".", 1)[-1]).lower() if "." in name else ""
                allowed = {ft.lower() for ft in self.file_types}
                if ext and ext not in allowed:
                    raise ValueError(
                        f"{self.label}: unsupported file type {ext}. Allowed: {sorted(allowed)}"
                    )
            return raw_value
        return {"name": str(raw_value), "size": 0, "content": ""}


class ImageUpload(Component):
    component_type = "image_upload"
    direction = "input"

    def __init__(
        self,
        label: str = "Upload Image",
        info: Optional[str] = None,
    ) -> None:
        super().__init__(label=label, info=info, value=None)

    def validate(self, raw_value: Any) -> Any:
        return raw_value


class AudioUpload(Component):
    component_type = "audio_upload"
    direction = "input"

    def __init__(
        self,
        label: str = "Upload Audio",
        info: Optional[str] = None,
    ) -> None:
        super().__init__(label=label, info=info, value=None)

    def validate(self, raw_value: Any) -> Any:
        return raw_value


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

    def process_output(self, result: Any) -> Dict[str, Any]:
        if isinstance(result, dict):
            return {"type": "image", "label": self.label, "value": result}
        if isinstance(result, (bytes, bytearray)):
            encoded = base64.b64encode(result).decode("ascii")
            return {
                "type": "image",
                "label": self.label,
                "value": f"data:image/png;base64,{encoded}",
            }
        return {"type": "image", "label": self.label, "value": str(result or "")}


class Audio(Component):
    component_type = "audio"
    direction = "output"

    def process_output(self, result: Any) -> Dict[str, Any]:
        if isinstance(result, dict):
            return {"type": "audio", "label": self.label, "value": result}
        if isinstance(result, (bytes, bytearray)):
            encoded = base64.b64encode(result).decode("ascii")
            return {
                "type": "audio",
                "label": self.label,
                "value": f"data:audio/wav;base64,{encoded}",
            }
        return {"type": "audio", "label": self.label, "value": str(result or "")}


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
