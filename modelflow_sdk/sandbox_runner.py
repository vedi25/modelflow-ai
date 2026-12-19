"""Isolated Python execution runner for ModelFlow AI.

Executes user prediction functions (either wrapped in mf.Interface(...) or
standalone Python functions matched automatically to configured UI components)
with strict AST allowlisting, memory/CPU resource limits, disabled dangerous
builtins, input validation, and structured output formatting.
"""

import ast
import builtins
import io
import json
import os
import resource
import sys
import time
import traceback
from contextlib import redirect_stdout, redirect_stderr

SDK_DIR = os.path.dirname(os.path.abspath(__file__))
if SDK_DIR not in sys.path:
    sys.path.insert(0, SDK_DIR)

ALLOWED_MODULES = {
    "modelflow",
    "math",
    "statistics",
    "random",
    "re",
    "json",
    "datetime",
    "time",
    "collections",
    "itertools",
    "functools",
    "string",
    "textwrap",
    "decimal",
    "fractions",
    "hashlib",
    "base64",
    "csv",
    "typing",
    "dataclasses",
    "enum",
    "copy",
    # Optional ML libraries (allowed when actually installed in the runtime)
    "numpy",
    "pandas",
    "sklearn",
    "scipy",
    "joblib",
    "xgboost",
    "onnxruntime",
    "PIL",
}

BLOCKED_CALL_NAMES = {
    "eval",
    "exec",
    "compile",
    "open",
    "__import__",
    "input",
    "breakpoint",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
}

FALLBACK_FN_NAMES = ("predict", "inference", "run", "classify", "forecast")


def apply_resource_limits(cpu_seconds: int = 5, memory_mb: int = 256):
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    except Exception:
        pass
    try:
        mem = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
    except Exception:
        pass
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))
    except Exception:
        pass
    try:
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
    except Exception:
        pass


def validate_ast(code: str):
    tree = ast.parse(code, filename="user_script.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in ALLOWED_MODULES:
                    raise PermissionError(
                        f"Import '{root}' is not allowed in the isolated sandbox. "
                        f"Deploy the FastAPI backend locally to run arbitrary packages."
                    )
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                raise PermissionError("Relative imports are not allowed in the sandbox.")
            if node.module:
                root = node.module.split(".")[0]
                if root not in ALLOWED_MODULES:
                    raise PermissionError(
                        f"Import from '{root}' is not allowed in the isolated sandbox."
                    )
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                if node.attr not in ("__name__", "__doc__"):
                    raise PermissionError(
                        f"Access to dunder attribute '{node.attr}' is restricted."
                    )
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in BLOCKED_CALL_NAMES:
                raise PermissionError(
                    f"Builtin '{node.func.id}()' is disabled inside the isolated sandbox."
                )
    return tree


def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if level != 0 or root not in ALLOWED_MODULES:
        raise ImportError(
            f"Module '{name}' is blocked in the sandbox."
        )
    return __import__(name, globals, locals, fromlist, level)


def build_safe_builtins():
    safe_names = [
        "abs", "all", "any", "bool", "bytes", "callable", "chr", "complex",
        "dict", "divmod", "enumerate", "filter", "float", "format", "frozenset",
        "hasattr", "hash", "hex", "int", "isinstance", "issubclass", "iter",
        "len", "list", "map", "max", "min", "next", "object", "oct", "ord",
        "pow", "print", "range", "repr", "reversed", "round", "set", "slice",
        "sorted", "str", "sum", "tuple", "type", "zip",
        "Exception", "ValueError", "TypeError", "KeyError", "IndexError",
        "RuntimeError", "ZeroDivisionError", "AttributeError", "True", "False", "None",
    ]
    b = {name: getattr(builtins, name) for name in safe_names if hasattr(builtins, name)}
    b["__import__"] = safe_import
    return b


def build_input_component(mf, spec: dict, fallback_idx: int):
    ctype = str(spec.get("type") or "textbox").lower()
    label = str(spec.get("label") or f"Input {fallback_idx + 1}")
    default_val = spec.get("defaultValue")

    if ctype == "number":
        return mf.Number(
            label=label,
            value=default_val if default_val is not None else 0,
            minimum=spec.get("min"),
            maximum=spec.get("max"),
            step=spec.get("step") if spec.get("step") is not None else 1,
        )
    if ctype == "slider":
        return mf.Slider(
            minimum=spec.get("min") if spec.get("min") is not None else 0,
            maximum=spec.get("max") if spec.get("max") is not None else 100,
            value=default_val if default_val is not None else spec.get("min", 0),
            step=spec.get("step") if spec.get("step") is not None else 0.1,
            label=label,
        )
    if ctype == "dropdown":
        choices = spec.get("choices") or []
        return mf.Dropdown(choices=choices, value=default_val, label=label)
    if ctype == "checkbox":
        return mf.Checkbox(label=label, value=bool(default_val))
    if ctype == "radio":
        choices = spec.get("choices") or []
        return mf.Radio(choices=choices, value=default_val, label=label)
    if ctype == "file_upload":
        return mf.FileUpload(label=label, file_types=spec.get("fileTypes"))
    if ctype == "image_upload":
        return mf.ImageUpload(label=label)
    if ctype == "audio_upload":
        return mf.AudioUpload(label=label)
    if ctype == "date_picker":
        return mf.DatePicker(label=label, value=default_val)
    return mf.Textbox(
        label=label,
        value="" if default_val is None else str(default_val),
        placeholder=str(spec.get("placeholder") or ""),
        lines=int(spec.get("lines") or 1),
    )


def build_output_component(mf, spec: dict, fallback_idx: int):
    ctype = str(spec.get("type") or "text").lower()
    label = str(spec.get("label") or f"Output {fallback_idx + 1}")
    mapping = {
        "text": mf.Text,
        "textbox": mf.Text,
        "number": mf.Number,
        "image": mf.Image,
        "audio": mf.Audio,
        "json": mf.JSON,
        "dataframe": mf.DataFrame,
        "label": mf.Label,
        "plot": mf.Plot,
    }
    cls = mapping.get(ctype, mf.Text)
    return cls(label=label)


def make_model_loader(model_path: str | None):
    """Safe read-only loader restricted to the server-verified project artifact."""
    def load_model(path_override: str | None = None):
        target = model_path
        if path_override and path_override != model_path:
            raise PermissionError("load_model() can only load the project's attached model artifact.")
        if not target or not os.path.isfile(target):
            raise FileNotFoundError(
                "No model artifact attached to this project. Upload a .pkl, .joblib, .h5, .keras, or .onnx file in the Model File tab."
            )
        ext = os.path.splitext(target)[1].lower()
        if ext == ".joblib":
            import joblib
            return joblib.load(target)
        if ext == ".pkl":
            import pickle
            with open(target, "rb") as fh:
                return pickle.load(fh)
        if ext in (".h5", ".keras"):
            import tensorflow as tf
            return tf.keras.models.load_model(target)
        if ext == ".onnx":
            import onnxruntime as ort
            return ort.InferenceSession(target)
        raise ValueError(f"Unsupported model extension: {ext}")
    return load_model


def main():
    raw = sys.stdin.read()
    payload = json.loads(raw)
    cpu_sec = min(15, max(1, int(payload.get("timeoutSec") or 5)))
    mem_mb = min(1024, max(64, int(payload.get("memoryMb") or 256)))
    apply_resource_limits(cpu_seconds=cpu_sec, memory_mb=mem_mb)

    code = payload.get("code", "")
    input_values = payload.get("inputs", [])
    input_specs = payload.get("inputSpecs") or []
    output_specs = payload.get("outputSpecs") or []
    model_path = payload.get("modelPath") or None
    engine_name = str(payload.get("engine") or "python-sandbox")
    start = time.perf_counter()

    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()

    try:
        tree = validate_ast(code)
    except SyntaxError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "engine": engine_name,
                    "errorType": "SyntaxError",
                    "error": f"Line {exc.lineno}: {exc.msg}",
                    "line": exc.lineno,
                    "stdout": "",
                    "stderr": "",
                    "durationMs": round((time.perf_counter() - start) * 1000, 2),
                }
            )
        )
        return
    except PermissionError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "engine": engine_name,
                    "errorType": "SandboxPolicyError",
                    "error": str(exc),
                    "stdout": "",
                    "stderr": "",
                    "durationMs": round((time.perf_counter() - start) * 1000, 2),
                }
            )
        )
        return

    import modelflow as mf

    orig_launch = mf.Interface.launch

    def _sandbox_launch(self, *args, **kwargs):
        return None

    mf.Interface.launch = _sandbox_launch

    namespace = {
        "__builtins__": build_safe_builtins(),
        "__name__": "__main__",
        "MODEL_PATH": model_path,
        "load_model": make_model_loader(model_path),
    }

    try:
        compiled = compile(tree, filename="user_script.py", mode="exec")
        with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
            exec(compiled, namespace)
    except ModuleNotFoundError as exc:
        mf.Interface.launch = orig_launch
        print(
            json.dumps(
                {
                    "ok": False,
                    "engine": engine_name,
                    "errorType": "ModuleNotFoundError",
                    "error": (
                        f"{exc}. This third-party Python package is not installed in the "
                        "active execution environment. Deploy the included FastAPI backend "
                        "(backend/Dockerfile) or run locally via modelflow-sdk-1.0.0.zip."
                    ),
                    "stdout": stdout_buf.getvalue()[:4000],
                    "stderr": stderr_buf.getvalue()[:4000],
                    "durationMs": round((time.perf_counter() - start) * 1000, 2),
                }
            )
        )
        return
    except Exception as exc:
        mf.Interface.launch = orig_launch
        tb = traceback.format_exc(limit=5)
        line_no = None
        for frame in reversed(traceback.extract_tb(exc.__traceback__)):
            if frame.filename == "user_script.py":
                line_no = frame.lineno
                break
        print(
            json.dumps(
                {
                    "ok": False,
                    "engine": engine_name,
                    "errorType": type(exc).__name__,
                    "error": str(exc),
                    "line": line_no,
                    "traceback": tb,
                    "stdout": stdout_buf.getvalue()[:4000],
                    "stderr": stderr_buf.getvalue()[:4000],
                    "durationMs": round((time.perf_counter() - start) * 1000, 2),
                }
            )
        )
        return

    # 1. Prefer explicit mf.Interface(...) instance if user script defines one
    interface = None
    for val in namespace.values():
        if isinstance(val, mf.Interface):
            interface = val
            break

    # 2. Otherwise match configured UI components directly to the prediction function
    if interface is None:
        fn = None
        for name in FALLBACK_FN_NAMES:
            candidate = namespace.get(name)
            if callable(candidate):
                fn = candidate
                break
        if fn is None:
            for k, v in namespace.items():
                if not k.startswith("_") and callable(v) and getattr(v, "__module__", None) != "modelflow.components" and k != "load_model":
                    fn = v
                    break

        if callable(fn):
            if input_specs:
                in_comps = [build_input_component(mf, spec, idx) for idx, spec in enumerate(input_specs)]
            else:
                in_comps = [mf.Textbox(label=f"Input {idx + 1}") for idx in range(len(input_values))]

            if output_specs:
                out_comps = [build_output_component(mf, spec, idx) for idx, spec in enumerate(output_specs)]
            else:
                out_comps = [mf.Text(label="Output")]

            interface = mf.Interface(fn=fn, inputs=in_comps, outputs=out_comps)
        else:
            mf.Interface.launch = orig_launch
            print(
                json.dumps(
                    {
                        "ok": False,
                        "engine": engine_name,
                        "errorType": "InterfaceNotFound",
                        "error": "Define an `app = mf.Interface(...)` or a prediction function such as `def predict(...):`.",
                        "stdout": stdout_buf.getvalue()[:4000],
                        "stderr": stderr_buf.getvalue()[:4000],
                        "durationMs": round((time.perf_counter() - start) * 1000, 2),
                    }
                )
            )
            return

    with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
        result = interface.predict(input_values)

    mf.Interface.launch = orig_launch
    duration_ms = round((time.perf_counter() - start) * 1000, 2)
    result["engine"] = engine_name
    result["schema"] = interface.to_schema()
    result["stdout"] = stdout_buf.getvalue()[:4000]
    result["stderr"] = stderr_buf.getvalue()[:4000]
    result["durationMs"] = duration_ms
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
