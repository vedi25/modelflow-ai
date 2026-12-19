# modelflow Python SDK

Build, deploy, and share interactive machine learning web demos using pure Python.

## Quick Install

```bash
pip install -e ".[server]"
# Optional ML stacks
pip install -e ".[ml]"
```

## Example

```python
import modelflow as mf

def predict(text, temperature):
    return f"Prediction: {text} (temp={temperature})"

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Textbox(label="Enter text"),
        mf.Slider(0, 1, value=0.7, label="Temperature"),
    ],
    outputs=mf.Textbox(label="Prediction"),
    title="Text Demo",
)

app.launch(share=True)
```

## Public Sharing

When `share=True`, `modelflow` launches a real **Cloudflare Quick Tunnel** if `cloudflared` is installed on your PATH. It never generates fake public URLs.

Install `cloudflared`: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
