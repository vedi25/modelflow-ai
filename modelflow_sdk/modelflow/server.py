"""FastAPI server factory for serving any modelflow.Interface instance."""

from __future__ import annotations

from typing import Any, Dict, List

from .interface import Interface


def create_app(interface: Interface):
    """Build a FastAPI app exposing schema, prediction REST, and WebSocket routes."""
    try:
        from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
        from fastapi.middleware.cors import CORSMiddleware
        from pydantic import BaseModel
    except ImportError as exc:
        raise RuntimeError(
            "FastAPI extras not installed. Run: pip install fastapi uvicorn"
        ) from exc

    class PredictRequest(BaseModel):
        inputs: List[Any]

    app = FastAPI(title=interface.title, description=interface.description)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Authorization"],
    )

    @app.get("/health")
    def health() -> Dict[str, str]:
        return {"status": "ok", "title": interface.title}

    @app.get("/api/schema")
    def schema() -> Dict[str, Any]:
        return interface.to_schema()

    @app.post("/api/predict")
    def predict(payload: PredictRequest) -> Dict[str, Any]:
        result = interface.predict(payload.inputs)
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result)
        return result

    @app.websocket("/ws/predict")
    async def ws_predict(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            while True:
                data = await websocket.receive_json()
                inputs = data.get("inputs", [])
                await websocket.send_json(interface.predict(inputs))
        except WebSocketDisconnect:
            return

    return app
