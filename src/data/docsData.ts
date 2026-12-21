export interface DocSection {
  id: string;
  title: string;
  summary: string;
  paragraphs: string[];
  code?: string;
}

export const DOC_SECTIONS: DocSection[] = [
  {
    id: 'installation',
    title: 'Installation',
    summary: 'Install the modelflow Python SDK in your local or containerized ML environment.',
    paragraphs: [
      'Download the modelflow-sdk-1.0.0.zip package directly from ModelFlow AI, extract it, and install with pip. The core library uses only the Python 3.9+ standard library so it stays lightweight.',
      'Add the [server] extra to launch a local FastAPI REST and WebSocket server, and the [ml] extra for NumPy, Pandas, Scikit-learn, XGBoost, and ONNXRuntime.',
    ],
    code: `# Extract modelflow-sdk-1.0.0.zip, then install:
pip install -e "./modelflow-ai[server]"

# Optional ML frameworks:
pip install -e "./modelflow-ai[ml]"

# Verify installation
python -c "import modelflow as mf; print(mf.__version__)"`,
  },
  {
    id: 'getting-started',
    title: 'Getting Started',
    summary: 'Turn any Python prediction function into an interactive web interface in under 15 lines.',
    paragraphs: [
      'The core workflow is simple: write a Python function, declare your input and output components using modelflow, wrap them with mf.Interface(...), and call app.launch().',
      'ModelFlow automatically inspects your function signature using Python’s inspect module, validates incoming values, executes the function, and renders structured output components.',
    ],
    code: `import modelflow as mf

def predict(text, temperature):
    return f"Prediction: {text} (temperature={temperature:.2f})"

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Textbox(label="Enter text"),
        mf.Slider(0, 1, value=0.7, step=0.05, label="Temperature"),
    ],
    outputs=mf.Textbox(label="Prediction"),
    title="My First Demo",
)

app.launch(share=True)`,
  },
  {
    id: 'input-components',
    title: 'Input Components',
    summary: 'All 10 built-in input components with automatic validation and default binding.',
    paragraphs: [
      'Every input component matches positionally to your prediction function arguments and enforces type and boundary validation before execution.',
      'Supported inputs: Textbox, Number, Slider, Dropdown, Checkbox, Radio, FileUpload, ImageUpload, AudioUpload, and DatePicker.',
    ],
    code: `inputs = [
    mf.Textbox(label="Prompt", placeholder="Enter text", lines=3),
    mf.Number(label="Batch Size", value=16, minimum=1, maximum=128),
    mf.Slider(0.0, 1.0, value=0.5, step=0.05, label="Threshold"),
    mf.Dropdown(["Fast", "Accurate"], label="Mode"),
    mf.Checkbox(label="Normalize Features", value=True),
    mf.Radio(["CSV", "JSON"], value="JSON", label="Format"),
    mf.FileUpload(label="Dataset", file_types=[".csv", ".json"]),
    mf.ImageUpload(label="Input Image"),
    mf.AudioUpload(label="Audio Clip"),
    mf.DatePicker(label="Reference Date"),
]`,
  },
  {
    id: 'audio-upload',
    title: 'Reading Uploaded Audio (mf.AudioUpload)',
    summary: 'Access actual uploaded audio bytes, file-like streams, and server-verified metadata inside Python.',
    paragraphs: [
      'When a user uploads an audio file via mf.AudioUpload, ModelFlow validates the binary magic bytes and size (max 8 MB) on the server without trusting client-supplied metadata, transfers the file securely into the isolated E2B sandbox, and removes the temporary file immediately after execution.',
      'Your Python function receives an UploadedAudio object that works both as a metadata dictionary (audio["name"], audio["size"], audio["mime_type"]) and as a readable binary source (audio.read_bytes(), audio.open(), audio.read(), bytes(audio), or audio.path). Supported formats: WAV, MP3, M4A/MP4 audio, OGG, and FLAC.',
    ],
    code: `import modelflow as mf

def inspect_audio(audio):
    data = audio.read_bytes()          # Full audio bytes
    # Or stream it: with audio.open() as f: header = f.read(4)
    return (
        f"Filename: {audio.name}\\n"
        f"File size: {audio.size} bytes\\n"
        f"MIME type: {audio.mime_type}\\n"
        f"Bytes read: {len(data)}\\n"
        f"First 4 bytes (hex): {data[:4].hex()}"
    )

app = mf.Interface(
    fn=inspect_audio,
    inputs=mf.AudioUpload(label="Upload Audio"),
    outputs=mf.Text(label="Audio Info"),
)
app.launch()`,
  },
  {
    id: 'image-upload',
    title: 'Reading Uploaded Images (mf.ImageUpload)',
    summary: 'Open uploaded images directly with Pillow or read actual image bytes and verified metadata in Python.',
    paragraphs: [
      'When a user uploads an image via mf.ImageUpload, ModelFlow validates the binary magic bytes, file size (max 4 MB), and pixel dimensions (max 25 megapixels) on the server, transfers the file securely into the isolated E2B sandbox, and removes the temporary file immediately after execution.',
      'Your Python function receives an UploadedImage object that works directly with Pillow via Image.open(image), as a metadata dictionary (image["name"], image["size"], image["type"], image["mime_type"]), and as a binary source (image.read_bytes(), image.open(), image.read(), bytes(image), or image.path). Supported formats: PNG, JPEG, GIF, and WebP.',
    ],
    code: `from PIL import Image
import modelflow as mf

def inspect_image(image):
    data = image.read_bytes()
    with Image.open(image) as img:
        return {
            "filename": image.name,
            "bytes": len(data),
            "width": img.width,
            "height": img.height,
            "mode": img.mode,
            "top_left_pixel": img.getpixel((0, 0)),
        }

app = mf.Interface(
    fn=inspect_image,
    inputs=mf.ImageUpload(label="Upload Image"),
    outputs=mf.JSON(label="Image Info"),
)
app.launch()`,
  },
  {
    id: 'file-upload',
    title: 'Reading Uploaded Files (mf.FileUpload)',
    summary: 'Access actual uploaded file bytes, PDF text (pypdf), ZIP/DOCX contents, and server-verified metadata inside Python.',
    paragraphs: [
      'When a user uploads a file via mf.FileUpload, ModelFlow validates the file extension, content signature/structure (UTF-8, JSON, %PDF-, ZIP/OOXML), and size (max 8 MB to fit the 12 MB JSON request limit) on the server, stages the bytes securely into ephemeral E2B storage via sandbox.files.write(), and removes the temp file after execution.',
      'Your Python function receives an UploadedFile object supporting metadata dict keys (file["name"], file["size"], file["type"], file["mime_type"]) and binary/file-like APIs (file.read_bytes(), file.open(), file.read(), bytes(file), and file.path). Supported formats: TXT, CSV, JSON, PDF, DOCX, XLSX, PPTX, and ZIP. Every fresh E2B sandbox ensures pypdf is available so you can extract PDF text with pypdf.PdfReader(io.BytesIO(data)).',
    ],
    code: `import io
import zipfile
import pypdf
import modelflow as mf

def inspect_file(file):
    data = file.read_bytes()
    info = {
        "filename": file.name,
        "mime_type": file.mime_type,
        "bytes": len(data),
    }
    if file.name.lower().endswith(".pdf"):
        reader = pypdf.PdfReader(io.BytesIO(data))
        info["pages"] = len(reader.pages)
        info["text"] = "\\n".join((p.extract_text() or "") for p in reader.pages)[:4000]
    elif file.name.lower().endswith(".docx"):
        with zipfile.ZipFile(file) as zf:
            info["entries"] = len(zf.namelist())
            info["has_document_xml"] = "word/document.xml" in zf.namelist()
    return info

app = mf.Interface(
    fn=inspect_file,
    inputs=mf.FileUpload(label="Upload Document", file_types=[".docx", ".pdf", ".txt", ".csv", ".json", ".xlsx", ".pptx", ".zip"]),
    outputs=mf.JSON(label="File Info"),
)
app.launch()`,
  },
  {
    id: 'output-components',
    title: 'Output Components',
    summary: 'Render predictions using all 8 structured output formats.',
    paragraphs: [
      'Return a single value for a single output component, or return a tuple matching the order of your outputs list.',
      'Supported outputs: Text, Number, Image, Audio, JSON, DataFrame, Label (with confidence scores), and Plot (chart series or SVG).',
    ],
    code: `outputs = [
    mf.Text(label="Summary"),
    mf.Number(label="Estimated Value"),
    mf.Image(label="Preview"),
    mf.Audio(label="Synthesized Audio"),
    mf.JSON(label="Metadata"),
    mf.DataFrame(label="Breakdown Table"),
    mf.Label(label="Class Probabilities"),
    mf.Plot(label="Feature Importance"),
]`,
  },
  {
    id: 'connecting-models',
    title: 'Connecting ML Models',
    summary: 'Integrate Scikit-learn, PyTorch, TensorFlow, Keras, XGBoost, and ONNX models.',
    paragraphs: [
      'Load your trained model once at module scope so each prediction request stays fast. Never execute arbitrary untrusted models directly in a browser.',
      'For the hosted studio sandbox (Python 3.11 standard library), download the SDK zip and Docker template to run heavy native ML runtimes on your own server or GPU machine.',
    ],
    code: `import joblib
import modelflow as mf

model = joblib.load("churn_model.joblib")

def predict(tenure, monthly_charges):
    prob = float(model.predict_proba([[tenure, monthly_charges]])[0][1])
    return {"Churn": round(prob, 4), "Retain": round(1 - prob, 4)}

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Slider(1, 72, value=12, label="Tenure"),
        mf.Number(label="Monthly Charges", value=69.99),
    ],
    outputs=mf.Label(label="Prediction"),
)

app.launch()`,
  },
  {
    id: 'uploading-models',
    title: 'Uploading Model Files',
    summary: 'Supported binary artifact formats and server-side validation rules.',
    paragraphs: [
      'ModelFlow AI accepts .pkl, .joblib, .h5, .keras, and .onnx files up to 25 MB per upload. Files are validated by extension and magic header bytes, renamed with UUIDs, and stored inside an isolated per-user project directory.',
      'The inspector automatically checks whether the matching Python runtime library is installed in the host container and flags when local SDK execution is needed.',
    ],
  },
  {
    id: 'sharing-demos',
    title: 'Launching & Sharing Public Demos',
    summary: 'Distinguish hosted ModelFlow share pages from local Cloudflare Tunnels.',
    paragraphs: [
      'Hosted share links generated inside ModelFlow AI (/demo/{slug}) are live, database-backed application pages served directly by this application server. You can toggle public access, set expiration dates, choose temporary or permanent modes, and monitor visitor analytics.',
      'When running locally on your own workstation with app.launch(share=True), the Python SDK invokes Cloudflare Tunnel (cloudflared) if installed to issue a genuine *.trycloudflare.com URL. ModelFlow never fabricates fake public URLs.',
    ],
    code: `# Local terminal with cloudflared installed:
cloudflared tunnel --url http://127.0.0.1:7860

# Or automatically via the Python SDK:
app.launch(host="127.0.0.1", port=7860, share=True)`,
  },
  {
    id: 'troubleshooting',
    title: 'Troubleshooting',
    summary: 'Common setup checks for authentication, imports, and execution limits.',
    paragraphs: [
      'ModuleNotFoundError in sandbox: Third-party native libraries like PyTorch or TensorFlow are not pre-installed in the hosted preview container. Download the SDK package and run locally or inside the included Dockerfile.',
      'TimeoutError / SandboxPolicyError: Hosted preview executions enforce a 5-second CPU timeout, 256 MB memory cap, and import allowlist blocking os, subprocess, socket, and filesystem access.',
      'Email/Password Sign-in disabled: Google Sign-in is enabled automatically. To use Email/Password registration, enable the Email/Password provider inside Firebase Console -> Authentication -> Sign-in method.',
    ],
  },
];

export interface ApiEndpointDoc {
  method: 'GET' | 'POST' | 'DELETE';
  path: string;
  auth: string;
  description: string;
  exampleBody?: string;
  exampleResponse: string;
}

export const API_ENDPOINTS: ApiEndpointDoc[] = [
  {
    method: 'GET',
    path: '/api/health',
    auth: 'Public',
    description: 'Returns server Python version, installed ML libraries, cloudflared availability, and sandbox resource limits.',
    exampleResponse: `{
  "ok": true,
  "pythonVersion": "Python 3.11.2",
  "cloudflaredInstalled": false,
  "maxUploadMb": 25,
  "executionTimeoutSec": 5,
  "memoryLimitMb": 256
}`,
  },
  {
    method: 'POST',
    path: '/api/python/inspect',
    auth: 'Public (Rate limited)',
    description: 'Statically parses Python source code using the AST module (no code execution) to return function parameters, defaults, imports, and mf.Interface schemas.',
    exampleBody: `{
  "code": "def predict(text, temp=0.5):\\n    return text"
}`,
    exampleResponse: `{
  "ok": true,
  "imports": [],
  "functions": [
    { "name": "predict", "line": 1, "parameters": [{ "name": "text" }, { "name": "temp", "default": 0.5 }] }
  ]
}`,
  },
  {
    method: 'POST',
    path: '/api/python/execute',
    auth: 'Bearer Firebase ID Token',
    description: 'Executes Python code using the isolated Python 3.11 modelflow sandbox with AST import allowlisting, 5s timeout, and 256 MB memory cap.',
    exampleBody: `{
  "code": "import modelflow as mf\\n...",
  "inputs": ["Hello AI", 0.7]
}`,
    exampleResponse: `{
  "ok": true,
  "outputs": [{ "type": "text", "label": "Prediction", "value": "Hello AI" }],
  "durationMs": 42.1
}`,
  },
  {
    method: 'POST',
    path: '/api/demo/:slug/predict',
    auth: 'Public (Enabled demos only)',
    description: 'Fetches the published demo snapshot directly from Firestore and runs prediction against its stored Python code (callers cannot supply arbitrary code).',
    exampleBody: `{
  "inputs": ["Fast and reliable", 0.35]
}`,
    exampleResponse: `{
  "ok": true,
  "outputs": [{ "type": "label", "label": "Sentiment", "value": { "label": "Positive", "confidences": { "Positive": 0.78 } } }]
}`,
  },
  {
    method: 'POST',
    path: '/api/models/upload',
    auth: 'Bearer Firebase ID Token',
    description: 'Multipart upload for .pkl, .joblib, .h5, .keras, or .onnx artifacts (max 25 MB). Validates magic bytes and stores securely per user/project.',
    exampleResponse: `{
  "ok": true,
  "model": {
    "modelId": "8a3c...",
    "originalName": "churn.joblib",
    "extension": ".joblib",
    "validSignature": true
  }
}`,
  },
  {
    method: 'GET',
    path: '/api/sdk/download',
    auth: 'Public',
    description: 'Streams modelflow-sdk-1.0.0.zip containing the complete Python SDK, FastAPI runner, Cloudflare Tunnel wrapper, pyproject.toml, and Dockerfile.',
    exampleResponse: 'application/zip binary download (modelflow-sdk-1.0.0.zip)',
  },
];
