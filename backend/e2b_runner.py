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
import json
import os
import re
import time
import types
from typing import Any, Dict, List, Optional, Sequence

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
}

PACKAGE_IMPORT_MAP = {
    "scikit-learn": "sklearn",
    "pillow": "PIL",
}

PKG_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,40}$")
MAX_OUTPUT_CHARS = 16_000
MAX_PNG_COUNT = 4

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

    class Component:
        component_type = "text"
        def __init__(self, label=None, value=None, info=None, **kwargs):
            self.label = label or self.__class__.__name__
            self.value = value
            self.info = info
        def validate(self, raw):
            return self.value if raw is None else raw
        def process_output(self, result):
            return {"type": self.component_type, "label": self.label, "value": result}

    class Textbox(Component):
        component_type = "text"
        def __init__(self, label="Text", value="", placeholder="", lines=1, max_length=20000, info=None, **kw):
            super().__init__(label=label, value=value, info=info)
            self.max_length = int(max_length)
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
            self.choices = list(choices)
            super().__init__(label=label, value=value if value is not None else (self.choices[0] if self.choices else ""), info=info)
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

    class FileUpload(Component):
        component_type = "file_upload"
    class ImageUpload(Component):
        component_type = "image_upload"
    class AudioUpload(Component):
        component_type = "audio_upload"
    class DatePicker(Component):
        component_type = "date_picker"

    class Text(Component):
        component_type = "text"
        def process_output(self, result):
            return {"type": "text", "label": self.label, "value": "" if result is None else str(result)}

    class Image(Component):
        component_type = "image"
        def process_output(self, result):
            if isinstance(result, (bytes, bytearray)):
                return {"type": "image", "label": self.label, "value": "data:image/png;base64," + base64.b64encode(result).decode("ascii")}
            return {"type": "image", "label": self.label, "value": result if isinstance(result, dict) else str(result or "")}

    class Audio(Component):
        component_type = "audio"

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
            self.fn = fn
            self.inputs = list(inputs) if isinstance(inputs, (list, tuple)) else [inputs]
            if outputs is None:
                self.outputs = [Text(label="Output")]
            else:
                self.outputs = list(outputs) if isinstance(outputs, (list, tuple)) else [outputs]
            self.title = title or getattr(fn, "__name__", "Prediction").replace("_", " ").title()
            self.description = description or ""
            self.examples = examples or []
        def launch(self, *args, **kwargs):
            return None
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

    for cls in (Component, Textbox, Number, Slider, Dropdown, Radio, Checkbox, FileUpload, ImageUpload, AudioUpload, DatePicker, Text, Image, Audio, JSON, DataFrame, Label, Plot, Interface):
        setattr(mod, cls.__name__, cls)
    return mod

if "modelflow" not in sys.modules:
    sys.modules["modelflow"] = _build_modelflow_module()
_mf = sys.modules["modelflow"]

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

    _iface = None
    if _execution_mode != "script":
        for _val in _ns.values():
            if isinstance(_val, _mf.Interface):
                _iface = _val
                break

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
        _res = {"ok": True, "outputs": _outputs, "stdout": _stdout_buf.getvalue()[:16000], "stderr": _stderr_buf.getvalue()[:16000]}
    else:
        _txt = _stdout_buf.getvalue()[:16000]
        _res = {"ok": True, "outputs": [{"type": "text", "label": "Output", "value": _txt or "Code executed successfully (no output printed)."}], "stdout": _txt, "stderr": _stderr_buf.getvalue()[:16000]}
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


def _scrub_secret(text: str, api_key: str) -> str:
    if api_key and api_key in text:
        return text.replace(api_key, "[REDACTED]")
    return text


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

    from e2b_code_interpreter import Sandbox  # imported lazily for clean health checks

    safe_timeout = max(5, min(60, int(timeout_sec)))
    sandbox_ttl = max(30, min(120, safe_timeout + 30))
    safe_mode = "script" if (not is_public_demo and str(execution_mode).lower() == "script") else "interface"
    payload_b64 = base64.b64encode(
        json.dumps(
            {
                "code": code,
                "inputs": inputs,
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

        # Check package availability inside E2B and install only missing allowlisted packages
        if safe_packages:
            check_pairs = [(pkg, PACKAGE_IMPORT_MAP.get(pkg, pkg.replace("-", "_"))) for pkg in safe_packages]
            install_script = (
                "import importlib.util, subprocess, sys\n"
                f"_pairs = {repr(check_pairs)}\n"
                "_missing = [pkg for pkg, mod in _pairs if importlib.util.find_spec(mod) is None]\n"
                "if _missing:\n"
                "    subprocess.check_call([sys.executable, '-m', 'pip', 'install', '-q', '--no-input'] + _missing)\n"
            )
            install_exec = sandbox.run_code(install_script, timeout=min(45, sandbox_ttl - 5))
            if getattr(install_exec, "error", None) is not None:
                err_msg = _scrub_secret(str(getattr(install_exec.error, "value", "Dependency installation failed.")), api_key)
                return {
                    "ok": False,
                    "engine": "e2b",
                    "errorType": "DependencyInstallError",
                    "error": err_msg,
                    "durationMs": round((time.perf_counter() - start) * 1000, 2),
                }

        execution = sandbox.run_code(bootstrap_script, timeout=safe_timeout)
        result = _extract_result_from_execution(execution, api_key)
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
    """Create a real ephemeral E2B sandbox, run a harmless Python test, and clean it up."""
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
            timeout=max(30, safe_timeout + 15),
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
        return {
            "ok": True,
            "verified": True,
            "engine": "e2b",
            "durationMs": duration_ms,
        }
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

