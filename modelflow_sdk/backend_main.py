"""Standalone FastAPI runner wrapping any modelflow script."""

from fastapi import FastAPI
import modelflow as mf
from modelflow.server import create_app


def predict(text: str = "Hello ModelFlow", confidence: float = 0.85):
    return f"Processed: {text} (confidence={confidence:.2f})"


interface = mf.Interface(
    fn=predict,
    inputs=[
        mf.Textbox(label="Enter text", value="Hello ModelFlow"),
        mf.Slider(0, 1, value=0.85, step=0.05, label="Confidence"),
    ],
    outputs=mf.Text(label="Prediction"),
    title="ModelFlow FastAPI Runner",
)

app: FastAPI = create_app(interface)
