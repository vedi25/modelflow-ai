"""ModelFlow AI Python SDK.

Build, deploy, and share interactive machine learning web applications
without writing HTML, CSS, or JavaScript.
"""

from .components import (
    Audio,
    AudioUpload,
    Checkbox,
    Component,
    DataFrame,
    DatePicker,
    Dropdown,
    FileUpload,
    Image,
    ImageUpload,
    JSON,
    Label,
    Number,
    Plot,
    Radio,
    Slider,
    Text,
    Textbox,
    UploadedAudio,
    UploadedFile,
    UploadedImage,
)
from .inspector import inspect_function, match_inputs_to_signature
from .interface import Interface

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "Interface",
    "Component",
    # Inputs
    "Textbox",
    "Number",
    "Slider",
    "Dropdown",
    "Checkbox",
    "Radio",
    "FileUpload",
    "ImageUpload",
    "AudioUpload",
    "UploadedAudio",
    "UploadedFile",
    "UploadedImage",
    "DatePicker",
    # Outputs
    "Text",
    "Image",
    "Audio",
    "JSON",
    "DataFrame",
    "Label",
    "Plot",
    # Utilities
    "inspect_function",
    "match_inputs_to_signature",
]
