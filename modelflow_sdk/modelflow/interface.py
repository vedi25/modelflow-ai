"""Core Interface class for defining and launching ModelFlow web apps."""

from __future__ import annotations

import traceback
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from .components import Component, Text
from .inspector import inspect_function, match_inputs_to_signature


class Interface:
    """Wrap a Python prediction function into a validated web interface."""

    def __init__(
        self,
        fn: Callable[..., Any],
        inputs: Union[Component, Sequence[Component]],
        outputs: Union[Component, Sequence[Component], None] = None,
        title: Optional[str] = None,
        description: Optional[str] = None,
        examples: Optional[Sequence[Sequence[Any]]] = None,
    ) -> None:
        if not callable(fn):
            raise TypeError("fn must be a callable Python function.")
        self.fn = fn
        self.inputs: List[Component] = (
            list(inputs) if isinstance(inputs, (list, tuple)) else [inputs]
        )
        if outputs is None:
            self.outputs: List[Component] = [Text(label="Output")]
        else:
            self.outputs = (
                list(outputs) if isinstance(outputs, (list, tuple)) else [outputs]
            )
        self.fn_meta = inspect_function(fn)
        self.title = title or self.fn_meta["name"].replace("_", " ").title()
        self.description = description or self.fn_meta["doc"]
        self.examples = [list(row) for row in (examples or [])]

    def to_schema(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "description": self.description,
            "function": self.fn_meta,
            "inputs": [comp.to_schema() for comp in self.inputs],
            "outputs": [comp.to_schema() for comp in self.outputs],
            "examples": self.examples,
        }

    def predict(self, raw_inputs: Sequence[Any]) -> Dict[str, Any]:
        """Validate inputs, execute prediction function, and format outputs."""
        try:
            _, kwargs = match_inputs_to_signature(self.fn, self.inputs, raw_inputs)
            raw_result = self.fn(**kwargs)
            if len(self.outputs) == 1:
                formatted = [self.outputs[0].process_output(raw_result)]
            else:
                if not isinstance(raw_result, (list, tuple)):
                    raise ValueError(
                        f"Expected {len(self.outputs)} return values as a tuple/list, "
                        f"got {type(raw_result).__name__}."
                    )
                if len(raw_result) != len(self.outputs):
                    raise ValueError(
                        f"Expected {len(self.outputs)} outputs, function returned {len(raw_result)}."
                    )
                formatted = [
                    comp.process_output(val)
                    for comp, val in zip(self.outputs, raw_result)
                ]
            return {"ok": True, "outputs": formatted}
        except Exception as exc:
            return {
                "ok": False,
                "error": str(exc),
                "errorType": type(exc).__name__,
                "traceback": traceback.format_exc(limit=4),
            }

    def launch(
        self,
        host: str = "127.0.0.1",
        port: int = 7860,
        share: bool = False,
        open_tunnel_cmd: str = "cloudflared",
    ) -> None:
        """Start a local FastAPI server and optionally open a Cloudflare Tunnel."""
        from .server import create_app
        from .tunnel import start_cloudflare_tunnel

        try:
            import uvicorn
        except ImportError as exc:
            raise RuntimeError(
                "To launch locally with FastAPI, install server extras: "
                "pip install fastapi uvicorn"
            ) from exc

        app = create_app(self)
        tunnel_proc = None
        if share:
            tunnel_proc, public_url = start_cloudflare_tunnel(
                port=port, binary=open_tunnel_cmd
            )
            if public_url:
                print(f"Public Cloudflare Tunnel URL: {public_url}")
            else:
                print(
                    "Note: cloudflared is not installed. Serving locally at "
                    f"http://{host}:{port}. Install cloudflared to create a public URL."
                )

        print(f"ModelFlow AI running locally at http://{host}:{port}")
        try:
            uvicorn.run(app, host=host, port=port)
        finally:
            if tunnel_proc is not None:
                tunnel_proc.terminate()
