"""Automatic Python function signature inspection and input binding."""

from __future__ import annotations

import inspect
from typing import Any, Callable, Dict, List, Sequence, Tuple

from .components import Component


def inspect_function(fn: Callable[..., Any]) -> Dict[str, Any]:
    """Read function name, docstring, parameters, defaults, and annotations."""
    sig = inspect.signature(fn)
    params: List[Dict[str, Any]] = []
    for name, param in sig.parameters.items():
        if param.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue
        annotation = (
            None
            if param.annotation is inspect.Parameter.empty
            else getattr(param.annotation, "__name__", str(param.annotation))
        )
        has_default = param.default is not inspect.Parameter.empty
        params.append(
            {
                "name": name,
                "annotation": annotation,
                "hasDefault": has_default,
                "default": param.default if has_default else None,
            }
        )
    return {
        "name": getattr(fn, "__name__", "predict"),
        "doc": inspect.getdoc(fn) or "",
        "parameters": params,
    }


def match_inputs_to_signature(
    fn: Callable[..., Any],
    components: Sequence[Component],
    raw_values: Sequence[Any],
) -> Tuple[List[Any], Dict[str, Any]]:
    """Validate inputs via components and bind them to the target function."""
    meta = inspect_function(fn)
    params = meta["parameters"]

    if len(components) > len(params):
        raise ValueError(
            f"Interface defines {len(components)} input components, "
            f"but function '{meta['name']}' accepts only {len(params)} parameter(s): "
            f"{[p['name'] for p in params]}."
        )

    validated: List[Any] = []
    for idx, comp in enumerate(components):
        raw = raw_values[idx] if idx < len(raw_values) else comp.value
        validated.append(comp.validate(raw))

    kwargs: Dict[str, Any] = {}
    for idx, param in enumerate(params):
        if idx < len(validated):
            kwargs[param["name"]] = validated[idx]
        elif not param["hasDefault"]:
            raise ValueError(
                f"Missing input component for required parameter '{param['name']}'."
            )

    return validated, kwargs
