"""Safe Python AST inspector — never executes user code."""

import ast
import json
import sys


def extract_components(node):
    """Best-effort extraction of mf.* component specs from AST."""
    if node is None:
        return []
    elts = node.elts if isinstance(node, (ast.List, ast.Tuple)) else [node]
    result = []
    for item in elts:
        if not isinstance(item, ast.Call):
            continue
        func_name = ""
        if isinstance(item.func, ast.Attribute):
            func_name = item.func.attr
        elif isinstance(item.func, ast.Name):
            func_name = item.func.id
        kwargs = {}
        for kw in item.keywords:
            if kw.arg is None:
                continue
            try:
                kwargs[kw.arg] = ast.literal_eval(kw.value)
            except Exception:
                pass
        args = []
        for a in item.args:
            try:
                args.append(ast.literal_eval(a))
            except Exception:
                pass
        result.append({"component": func_name, "args": args, "kwargs": kwargs})
    return result


def main():
    raw = sys.stdin.read()
    payload = json.loads(raw)
    code = payload.get("code", "")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"SyntaxError on line {exc.lineno}: {exc.msg}",
                    "line": exc.lineno,
                }
            )
        )
        return

    functions = []
    interface_info = None
    imports = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module.split(".")[0])

    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            params = []
            defaults_offset = len(node.args.args) - len(node.args.defaults)
            for idx, arg in enumerate(node.args.args):
                has_default = idx >= defaults_offset
                default_val = None
                if has_default:
                    try:
                        default_val = ast.literal_eval(
                            node.args.defaults[idx - defaults_offset]
                        )
                    except Exception:
                        default_val = None
                annotation = ast.unparse(arg.annotation) if arg.annotation else None
                params.append(
                    {
                        "name": arg.arg,
                        "annotation": annotation,
                        "hasDefault": has_default,
                        "default": default_val,
                    }
                )
            functions.append(
                {
                    "name": node.name,
                    "line": node.lineno,
                    "doc": ast.get_docstring(node) or "",
                    "parameters": params,
                }
            )

        # Look for app = mf.Interface(...)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            call = node.value
            call_name = (
                call.func.attr
                if isinstance(call.func, ast.Attribute)
                else (call.func.id if isinstance(call.func, ast.Name) else "")
            )
            if call_name == "Interface":
                fn_name = None
                inputs = []
                outputs = []
                title = None
                description = None
                for kw in call.keywords:
                    if kw.arg == "fn" and isinstance(kw.value, ast.Name):
                        fn_name = kw.value.id
                    elif kw.arg == "inputs":
                        inputs = extract_components(kw.value)
                    elif kw.arg == "outputs":
                        outputs = extract_components(kw.value)
                    elif kw.arg == "title":
                        try:
                            title = ast.literal_eval(kw.value)
                        except Exception:
                            pass
                    elif kw.arg == "description":
                        try:
                            description = ast.literal_eval(kw.value)
                        except Exception:
                            pass
                if call.args and not fn_name and isinstance(call.args[0], ast.Name):
                    fn_name = call.args[0].id
                interface_info = {
                    "fnName": fn_name,
                    "inputs": inputs,
                    "outputs": outputs,
                    "title": title,
                    "description": description,
                }

    print(
        json.dumps(
            {
                "ok": True,
                "imports": sorted(set(imports)),
                "functions": functions,
                "interface": interface_info,
            }
        )
    )


if __name__ == "__main__":
    main()
