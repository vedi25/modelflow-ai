import type { TemplateDefinition } from '../types/modelflow';

export const MODEL_TEMPLATES: TemplateDefinition[] = [
  {
    id: 'customer-churn',
    title: 'Customer Churn Prediction',
    description: 'Predict subscriber churn probability from tenure, monthly charges, contract type, and support ticket volume.',
    category: 'Tabular ML',
    framework: 'Scikit-learn / Python',
    instructions: 'Adjust customer account metrics and click Run Prediction to compute churn risk, feature contributions, and retention label. Replace the logistic formula with `joblib.load("churn.joblib")` for your trained model.',
    inputsConfig: [
      { id: 'tenure', type: 'slider', label: 'Tenure (months)', min: 1, max: 72, step: 1, defaultValue: 14 },
      { id: 'monthly', type: 'number', label: 'Monthly Charges ($)', min: 10, max: 300, step: 1, defaultValue: 89 },
      { id: 'contract', type: 'dropdown', label: 'Contract Type', choices: ['Month-to-month', 'One year', 'Two year'], defaultValue: 'Month-to-month' },
      { id: 'tickets', type: 'number', label: 'Support Tickets (90d)', min: 0, max: 20, step: 1, defaultValue: 3 },
      { id: 'autopay', type: 'checkbox', label: 'Auto-Pay Enabled', defaultValue: false },
    ],
    outputsConfig: [
      { id: 'label', type: 'label', label: 'Churn Classification' },
      { id: 'plot', type: 'plot', label: 'Risk Driver Weights' },
      { id: 'json', type: 'json', label: 'Decision Summary' },
    ],
    pythonCode: `import math
import modelflow as mf

def predict(tenure, monthly_charges, contract, tickets, autopay):
    """Logistic churn scoring model (swap with joblib.load for production)."""
    contract_weight = {"Month-to-month": 1.35, "One year": -0.35, "Two year": -1.1}[contract]
    logit = (
        -1.2
        - 0.045 * float(tenure)
        + 0.022 * float(monthly_charges)
        + contract_weight
        + 0.42 * float(tickets)
        - (0.45 if autopay else 0.0)
    )
    prob = 1.0 / (1.0 + math.exp(-logit))
    stay = round(1.0 - prob, 4)
    churn = round(prob, 4)

    factors = {
        "chartType": "bar",
        "title": "Risk Factor Impact",
        "points": [
            {"label": "Contract", "value": round(contract_weight, 2)},
            {"label": "Charges", "value": round(0.022 * float(monthly_charges), 2)},
            {"label": "Tickets", "value": round(0.42 * float(tickets), 2)},
            {"label": "Tenure", "value": round(-0.045 * float(tenure), 2)},
            {"label": "Autopay", "value": -0.45 if autopay else 0.0},
        ],
    }
    summary = {
        "churnProbability": churn,
        "riskTier": "High" if churn >= 0.65 else ("Medium" if churn >= 0.35 else "Low"),
        "recommendedAction": "Offer 12-month loyalty discount" if churn >= 0.5 else "Maintain standard onboarding",
    }
    return {"Will Churn": churn, "Retained": stay}, factors, summary

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Slider(1, 72, value=14, step=1, label="Tenure (months)"),
        mf.Number(label="Monthly Charges ($)", value=89, minimum=10, maximum=300),
        mf.Dropdown(["Month-to-month", "One year", "Two year"], label="Contract Type"),
        mf.Number(label="Support Tickets (90d)", value=3, minimum=0, maximum=20),
        mf.Checkbox(label="Auto-Pay Enabled", value=False),
    ],
    outputs=[
        mf.Label(label="Churn Classification"),
        mf.Plot(label="Risk Driver Weights"),
        mf.JSON(label="Decision Summary"),
    ],
    title="Customer Churn Prediction",
)

app.launch(share=True)
`,
  },
  {
    id: 'house-price',
    title: 'House Price Prediction',
    description: 'Estimate residential property valuation from square footage, bedrooms, neighborhood tier, and build year.',
    category: 'Regression',
    framework: 'XGBoost / Python',
    instructions: 'Enter home characteristics to estimate market value and comparable valuation breakdown.',
    inputsConfig: [
      { id: 'sqft', type: 'slider', label: 'Living Area (sq ft)', min: 500, max: 6000, step: 50, defaultValue: 2100 },
      { id: 'beds', type: 'number', label: 'Bedrooms', min: 1, max: 8, step: 1, defaultValue: 3 },
      { id: 'baths', type: 'number', label: 'Bathrooms', min: 1, max: 6, step: 0.5, defaultValue: 2.5 },
      { id: 'tier', type: 'radio', label: 'Location Tier', choices: ['Suburban', 'Urban Core', 'Waterfront'], defaultValue: 'Urban Core' },
      { id: 'year', type: 'number', label: 'Year Built', min: 1920, max: 2026, step: 1, defaultValue: 2012 },
    ],
    outputsConfig: [
      { id: 'price', type: 'number', label: 'Estimated Value ($)' },
      { id: 'table', type: 'dataframe', label: 'Valuation Breakdown' },
    ],
    pythonCode: `import modelflow as mf

def predict(sqft, bedrooms, bathrooms, location, year_built):
    """Estimate residential home price with transparent component breakdown."""
    mult = {"Suburban": 215, "Urban Core": 310, "Waterfront": 420}[location]
    base = float(sqft) * mult
    bed_adj = float(bedrooms) * 28000
    bath_adj = float(bathrooms) * 19500
    age = max(0, 2026 - int(year_built))
    age_adj = -age * 1650
    total = max(85000, round(base + bed_adj + bath_adj + age_adj, -2))

    breakdown = [
        {"Component": "Base Area Value", "Contribution ($)": round(base)},
        {"Component": "Bedroom Adjustment", "Contribution ($)": round(bed_adj)},
        {"Component": "Bathroom Adjustment", "Contribution ($)": round(bath_adj)},
        {"Component": "Building Age Factor", "Contribution ($)": round(age_adj)},
        {"Component": "Estimated Total", "Contribution ($)": int(total)},
    ]
    return int(total), breakdown

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Slider(500, 6000, value=2100, step=50, label="Living Area (sq ft)"),
        mf.Number(label="Bedrooms", value=3, minimum=1, maximum=8),
        mf.Number(label="Bathrooms", value=2.5, minimum=1, maximum=6, step=0.5),
        mf.Radio(["Suburban", "Urban Core", "Waterfront"], value="Urban Core", label="Location Tier"),
        mf.Number(label="Year Built", value=2012, minimum=1920, maximum=2026),
    ],
    outputs=[
        mf.Number(label="Estimated Value ($)"),
        mf.DataFrame(label="Valuation Breakdown"),
    ],
    title="House Price Prediction",
)

app.launch(share=True)
`,
  },
  {
    id: 'sentiment-analysis',
    title: 'Sentiment Analysis',
    description: 'Classify customer reviews, tweets, or feedback into Positive, Neutral, or Negative sentiment with confidence scores.',
    category: 'NLP',
    framework: 'PyTorch / Transformers',
    instructions: 'Paste any product review or message to inspect lexicon-weighted sentiment probabilities and detected key phrases.',
    inputsConfig: [
      { id: 'text', type: 'textbox', label: 'Customer Text', lines: 4, placeholder: 'Paste review or message...', defaultValue: 'The deployment workflow is incredibly fast, clean, and reliable. Our team loved shipping demos without writing frontend code!' },
      { id: 'sensitivity', type: 'slider', label: 'Neutral Sensitivity', min: 0.1, max: 0.9, step: 0.05, defaultValue: 0.35 },
    ],
    outputsConfig: [
      { id: 'label', type: 'label', label: 'Sentiment Probabilities' },
      { id: 'json', type: 'json', label: 'Signal Details' },
    ],
    pythonCode: `import math
import re
import modelflow as mf

POSITIVE = {
    "fast", "clean", "reliable", "loved", "love", "great", "excellent", "amazing",
    "smooth", "helpful", "best", "intuitive", "awesome", "easy", "accurate", "happy",
    "strong", "brilliant", "recommend", "wonderful", "seamless",
}
NEGATIVE = {
    "slow", "broken", "bug", "bugs", "crash", "crashed", "bad", "terrible", "worst",
    "confusing", "hate", "hard", "difficult", "expensive", "poor", "fail", "failed",
    "frustrating", "error", "delay", "awful",
}

def predict(text, sensitivity):
    words = re.findall(r"[a-z]+", str(text).lower())
    pos_hits = [w for w in words if w in POSITIVE]
    neg_hits = [w for w in words if w in NEGATIVE]

    raw_pos = len(pos_hits) + 0.6
    raw_neg = len(neg_hits) + 0.6
    raw_neu = 0.8 + float(sensitivity) * 1.4

    exps = [math.exp(raw_pos), math.exp(raw_neu), math.exp(raw_neg)]
    total = sum(exps)
    probs = {
        "Positive": round(exps[0] / total, 4),
        "Neutral": round(exps[1] / total, 4),
        "Negative": round(exps[2] / total, 4),
    }
    return probs, {
        "wordCount": len(words),
        "positiveSignals": sorted(set(pos_hits)),
        "negativeSignals": sorted(set(neg_hits)),
    }

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Textbox(label="Customer Text", lines=4, value="The deployment workflow is incredibly fast, clean, and reliable."),
        mf.Slider(0.1, 0.9, value=0.35, step=0.05, label="Neutral Sensitivity"),
    ],
    outputs=[
        mf.Label(label="Sentiment Probabilities"),
        mf.JSON(label="Signal Details"),
    ],
    title="Sentiment Analysis",
)

app.launch(share=True)
`,
  },
  {
    id: 'image-classification',
    title: 'Image Classification',
    description: 'Classify uploaded images against vision categories with top-K confidence distribution and metadata inspection.',
    category: 'Computer Vision',
    framework: 'PyTorch / Keras',
    instructions: 'Upload an image file or pass image metadata to test the classification pipeline. Swap the scoring block with a PyTorch `torchvision` or ONNXRuntime inference session locally.',
    inputsConfig: [
      { id: 'image', type: 'image_upload', label: 'Input Image' },
      { id: 'topk', type: 'slider', label: 'Top-K Classes', min: 2, max: 5, step: 1, defaultValue: 4 },
    ],
    outputsConfig: [
      { id: 'label', type: 'label', label: 'Top Predictions' },
      { id: 'meta', type: 'json', label: 'Image Tensor Metadata' },
    ],
    pythonCode: `import hashlib
import modelflow as mf

CLASSES = ["Architecture", "Landscape", "Product", "Document", "Portrait", "Hardware"]

def predict(image_payload, top_k):
    """Demo classifier pipeline returning deterministic class confidences for uploaded media."""
    if isinstance(image_payload, dict):
        name = str(image_payload.get("name", "sample.png"))
        size = int(image_payload.get("size", 0))
    else:
        name = str(image_payload or "sample.png")
        size = 0

    digest = hashlib.sha256(name.encode("utf-8")).digest()
    scores = [digest[i] + 30 for i in range(len(CLASSES))]
    ranked = sorted(zip(CLASSES, scores), key=lambda x: x[1], reverse=True)[:int(top_k)]
    total = sum(v for _, v in ranked)
    confidences = {cls: round(v / total, 4) for cls, v in ranked}

    return confidences, {
        "fileName": name,
        "bytes": size,
        "note": "Attach a .onnx or .keras model via the Model tab and run with ModelFlow SDK locally for real CNN inference.",
    }

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.ImageUpload(label="Input Image"),
        mf.Slider(2, 5, value=4, step=1, label="Top-K Classes"),
    ],
    outputs=[
        mf.Label(label="Top Predictions"),
        mf.JSON(label="Image Tensor Metadata"),
    ],
    title="Image Classification",
)

app.launch(share=True)
`,
  },
  {
    id: 'face-mask-detection',
    title: 'Face Mask Detection',
    description: 'Safety compliance pipeline accepting frame uploads and confidence thresholds for mask detection workflows.',
    category: 'Computer Vision',
    framework: 'TensorFlow / ONNX',
    instructions: 'Upload a camera frame and adjust the confidence threshold. Connect your exported `mask_detector.h5` or `.onnx` artifact locally for real OpenCV/TensorFlow bounding boxes.',
    inputsConfig: [
      { id: 'frame', type: 'image_upload', label: 'Camera Frame' },
      { id: 'threshold', type: 'slider', label: 'Detection Threshold', min: 0.3, max: 0.95, step: 0.05, defaultValue: 0.65 },
    ],
    outputsConfig: [
      { id: 'label', type: 'label', label: 'Compliance Status' },
      { id: 'summary', type: 'json', label: 'Inference Metadata' },
    ],
    pythonCode: `import hashlib
import modelflow as mf

def predict(frame, threshold):
    name = frame.get("name", "frame.jpg") if isinstance(frame, dict) else "frame.jpg"
    val = hashlib.md5(name.encode("utf-8")).digest()[0] / 255.0
    mask_score = round(0.45 + val * 0.5, 4)
    no_mask_score = round(1.0 - mask_score, 4)
    passed = mask_score >= float(threshold)
    return (
        {"Mask Detected": mask_score, "No Mask": no_mask_score},
        {
            "frame": name,
            "threshold": float(threshold),
            "compliant": passed,
            "runtimeNote": "Load your .h5/.onnx detector with TensorFlow or onnxruntime in local SDK deployment.",
        },
    )

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.ImageUpload(label="Camera Frame"),
        mf.Slider(0.3, 0.95, value=0.65, step=0.05, label="Detection Threshold"),
    ],
    outputs=[
        mf.Label(label="Compliance Status"),
        mf.JSON(label="Inference Metadata"),
    ],
    title="Face Mask Detection",
)

app.launch(share=True)
`,
  },
  {
    id: 'spam-detection',
    title: 'Spam Detection',
    description: 'Identify promotional spam, phishing attempts, and legitimate messages using weighted signal scoring.',
    category: 'NLP',
    framework: 'Scikit-learn / Python',
    instructions: 'Enter an email subject or message body to evaluate spam probability and triggered risk indicators.',
    inputsConfig: [
      { id: 'subject', type: 'textbox', label: 'Email Subject', defaultValue: 'URGENT: Claim your FREE prize now!!!' },
      { id: 'body', type: 'textbox', label: 'Message Body', lines: 4, defaultValue: 'Click this link immediately to verify your bank account and receive $5000 cash bonus.' },
    ],
    outputsConfig: [
      { id: 'label', type: 'label', label: 'Spam Classification' },
      { id: 'signals', type: 'dataframe', label: 'Triggered Signals' },
    ],
    pythonCode: `import re
import modelflow as mf

SPAM_TERMS = [
    ("free", 0.16), ("urgent", 0.18), ("prize", 0.22), ("winner", 0.22),
    ("click", 0.14), ("verify", 0.15), ("bank", 0.16), ("bonus", 0.14),
    ("cash", 0.18), ("limited", 0.11), ("act now", 0.2), ("immediately", 0.13),
]

def predict(subject, body):
    text = f"{subject} {body}"
    low = text.lower()
    score = 0.08
    hits = []
    for term, weight in SPAM_TERMS:
        if term in low:
            score += weight
            hits.append({"Signal": term, "Weight": weight, "Location": "Subject" if term in str(subject).lower() else "Body"})
    exclamations = text.count("!")
    if exclamations >= 2:
        w = min(0.18, exclamations * 0.05)
        score += w
        hits.append({"Signal": f"{exclamations} exclamation marks", "Weight": round(w, 2), "Location": "Formatting"})
    caps = len(re.findall(r"\\b[A-Z]{4,}\\b", text))
    if caps:
        w = min(0.15, caps * 0.05)
        score += w
        hits.append({"Signal": f"{caps} uppercase words", "Weight": round(w, 2), "Location": "Formatting"})

    spam_prob = min(0.99, round(score, 4))
    if not hits:
        hits.append({"Signal": "None detected", "Weight": 0.0, "Location": "Clean"})
    return {"Spam": spam_prob, "Legitimate (Ham)": round(1.0 - spam_prob, 4)}, hits

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Textbox(label="Email Subject", value="URGENT: Claim your FREE prize now!!!"),
        mf.Textbox(label="Message Body", lines=4, value="Click this link immediately to verify your account."),
    ],
    outputs=[
        mf.Label(label="Spam Classification"),
        mf.DataFrame(label="Triggered Signals"),
    ],
    title="Spam Detection",
)

app.launch(share=True)
`,
  },
  {
    id: 'resume-analyzer',
    title: 'Resume Analyzer',
    description: 'Match candidate resumes against a target job description to surface skill overlap and missing competencies.',
    category: 'NLP',
    framework: 'Python / Pandas',
    instructions: 'Paste resume text and target role requirements to compute keyword alignment and hiring checklist insights.',
    inputsConfig: [
      { id: 'resume', type: 'textbox', label: 'Resume Content', lines: 5, defaultValue: 'ML Engineer with 4 years of Python, FastAPI, Scikit-learn, Pandas, Docker, SQL, and PyTorch experience deploying production APIs.' },
      { id: 'role', type: 'dropdown', label: 'Target Role', choices: ['ML Engineer', 'Data Scientist', 'Backend Engineer', 'NLP Specialist'], defaultValue: 'ML Engineer' },
    ],
    outputsConfig: [
      { id: 'score', type: 'number', label: 'Match Score (%)' },
      { id: 'table', type: 'dataframe', label: 'Skill Coverage Matrix' },
      { id: 'summary', type: 'text', label: 'Recommendation' },
    ],
    pythonCode: `import re
import modelflow as mf

ROLE_SKILLS = {
    "ML Engineer": ["python", "pytorch", "tensorflow", "docker", "fastapi", "kubernetes", "scikit-learn", "onnx", "sql"],
    "Data Scientist": ["python", "pandas", "numpy", "sql", "statistics", "scikit-learn", "xgboost", "visualization"],
    "Backend Engineer": ["python", "fastapi", "docker", "sql", "redis", "rest", "testing", "cloud", "linux"],
    "NLP Specialist": ["python", "transformers", "pytorch", "tokenization", "evaluation", "embeddings", "fastapi"],
}

def predict(resume_text, target_role):
    low = str(resume_text).lower()
    required = ROLE_SKILLS[target_role]
    rows = []
    matched = 0
    for skill in required:
        found = bool(re.search(re.escape(skill), low))
        if found:
            matched += 1
        rows.append({"Skill": skill.title(), "Status": "Matched" if found else "Missing"})
    score = round((matched / len(required)) * 100, 1)
    missing = [r["Skill"] for r in rows if r["Status"] == "Missing"]
    note = f"Strong alignment for {target_role}." if score >= 70 else f"Consider highlighting: {', '.join(missing[:4])}."
    return score, rows, note

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Textbox(label="Resume Content", lines=5, value="ML Engineer with Python, FastAPI, Scikit-learn, Docker, SQL, and PyTorch."),
        mf.Dropdown(["ML Engineer", "Data Scientist", "Backend Engineer", "NLP Specialist"], label="Target Role"),
    ],
    outputs=[
        mf.Number(label="Match Score (%)"),
        mf.DataFrame(label="Skill Coverage Matrix"),
        mf.Text(label="Recommendation"),
    ],
    title="Resume Analyzer",
)

app.launch(share=True)
`,
  },
  {
    id: 'handwritten-digit',
    title: 'Handwritten Digit Recognition',
    description: 'Recognize handwritten digits from uploaded PNG/JPG samples or pixel CSV payloads with per-digit confidence charts.',
    category: 'Computer Vision',
    framework: 'Keras / PyTorch',
    instructions: 'Upload a handwritten digit image or select a test digit to preview the 0–9 softmax probability plot.',
    inputsConfig: [
      { id: 'img', type: 'image_upload', label: 'Digit Image (28x28)' },
      { id: 'sample', type: 'dropdown', label: 'Fallback Test Sample', choices: ['0', '1', '2', '3', '4', '5', '6', '7', '8', '9'], defaultValue: '7' },
    ],
    outputsConfig: [
      { id: 'label', type: 'label', label: 'Predicted Digit' },
      { id: 'plot', type: 'plot', label: 'Class Probability Plot' },
    ],
    pythonCode: `import hashlib
import math
import modelflow as mf

def predict(image_file, fallback_digit):
    if isinstance(image_file, dict) and image_file.get("name"):
        seed = hashlib.sha256(image_file["name"].encode("utf-8")).digest()[0]
        target = seed % 10
    else:
        target = int(fallback_digit)

    logits = [0.2 if i != target else 3.4 for i in range(10)]
    logits[(target + 1) % 10] += 0.65
    exps = [math.exp(v) for v in logits]
    s = sum(exps)
    probs = [round(e / s, 4) for e in exps]

    label_dict = {f"Digit {i}": probs[i] for i in range(10)}
    plot_data = {
        "chartType": "bar",
        "title": "Softmax Output (Digits 0-9)",
        "points": [{"label": str(i), "value": probs[i]} for i in range(10)],
    }
    return label_dict, plot_data

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.ImageUpload(label="Digit Image (28x28)"),
        mf.Dropdown(["0","1","2","3","4","5","6","7","8","9"], value="7", label="Fallback Test Sample"),
    ],
    outputs=[
        mf.Label(label="Predicted Digit"),
        mf.Plot(label="Class Probability Plot"),
    ],
    title="Handwritten Digit Recognition",
)

app.launch(share=True)
`,
  },
  {
    id: 'recommendation-system',
    title: 'Recommendation System',
    description: 'Rank personalized items using genre similarity, rating preference, and exploration diversity sliders.',
    category: 'Recommender',
    framework: 'NumPy / Pandas',
    instructions: 'Select your preferred category and exploration weight to compute a ranked recommendation table.',
    inputsConfig: [
      { id: 'genre', type: 'dropdown', label: 'Primary Interest', choices: ['Machine Learning', 'Web Engineering', 'Data Visualization', 'Systems Design'], defaultValue: 'Machine Learning' },
      { id: 'diversity', type: 'slider', label: 'Diversity Weight', min: 0, max: 1, step: 0.1, defaultValue: 0.3 },
      { id: 'count', type: 'slider', label: 'Max Results', min: 3, max: 8, step: 1, defaultValue: 5 },
    ],
    outputsConfig: [
      { id: 'table', type: 'dataframe', label: 'Ranked Recommendations' },
      { id: 'plot', type: 'plot', label: 'Relevance Scores' },
    ],
    pythonCode: `import modelflow as mf

CATALOG = [
    ("Hands-On Scikit-Learn Pipelines", "Machine Learning", 0.96),
    ("FastAPI Production Blueprints", "Web Engineering", 0.92),
    ("Practical Feature Engineering", "Machine Learning", 0.91),
    ("Interactive Charts with SVG & React", "Data Visualization", 0.89),
    ("Distributed Inference Architecture", "Systems Design", 0.93),
    ("Evaluating Neural Classifiers", "Machine Learning", 0.88),
    ("Zero-Latency API Caching", "Systems Design", 0.86),
    ("Color Theory for Dashboards", "Data Visualization", 0.84),
]

def predict(interest, diversity, max_results):
    scored = []
    for title, cat, quality in CATALOG:
        match = 1.0 if cat == interest else 0.45
        score = quality * ((1.0 - float(diversity)) * match + float(diversity) * 0.78)
        scored.append((title, cat, round(score, 3)))
    scored.sort(key=lambda x: x[2], reverse=True)
    top = scored[:int(max_results)]
    rows = [{"Title": t, "Category": c, "Score": s} for t, c, s in top]
    plot = {
        "chartType": "bar",
        "title": "Top-K Match Score",
        "points": [{"label": t.split()[0], "value": s} for t, _, s in top],
    }
    return rows, plot

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Dropdown(["Machine Learning", "Web Engineering", "Data Visualization", "Systems Design"], label="Primary Interest"),
        mf.Slider(0, 1, value=0.3, step=0.1, label="Diversity Weight"),
        mf.Slider(3, 8, value=5, step=1, label="Max Results"),
    ],
    outputs=[
        mf.DataFrame(label="Ranked Recommendations"),
        mf.Plot(label="Relevance Scores"),
    ],
    title="Recommendation System",
)

app.launch(share=True)
`,
  },
  {
    id: 'text-summarization',
    title: 'Text Summarization',
    description: 'Extractive sentence ranker that condenses long articles and technical notes into concise key takeaways.',
    category: 'NLP',
    framework: 'Transformers / Python',
    instructions: 'Paste any multi-sentence document and choose the target number of sentences for extractive summarization.',
    inputsConfig: [
      { id: 'doc', type: 'textbox', label: 'Source Document', lines: 6, defaultValue: 'ModelFlow AI removes frontend friction for machine learning teams. Developers define inputs and outputs directly in Python without writing HTML or CSS. The SDK inspects function signatures automatically and validates user inputs before execution. Teams can preview models interactively and share expiring links for fast stakeholder feedback. Production deployments can run behind FastAPI with containerized Python runtimes.' },
      { id: 'sentences', type: 'slider', label: 'Summary Sentences', min: 1, max: 4, step: 1, defaultValue: 2 },
    ],
    outputsConfig: [
      { id: 'summary', type: 'text', label: 'Condensed Summary' },
      { id: 'stats', type: 'json', label: 'Compression Stats' },
    ],
    pythonCode: `import re
from collections import Counter
import modelflow as mf

STOP = {"the", "a", "an", "and", "or", "for", "to", "in", "of", "on", "with", "is", "are", "can", "be"}

def predict(document, max_sentences):
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\\s+", str(document).strip()) if s.strip()]
    if not sents:
        return "Provide text to summarize.", {"inputSentences": 0, "compressionRatio": 0}
    words = [w for w in re.findall(r"[a-z]+", document.lower()) if w not in STOP]
    freq = Counter(words)
    ranked = []
    for idx, s in enumerate(sents):
        sw = [w for w in re.findall(r"[a-z]+", s.lower()) if w not in STOP]
        score = sum(freq[w] for w in sw) / max(1, len(sw))
        ranked.append((score, idx, s))
    chosen = sorted(sorted(ranked, key=lambda x: x[0], reverse=True)[:int(max_sentences)], key=lambda x: x[1])
    summary = " ".join(x[2] for x in chosen)
    ratio = round(1.0 - (len(summary) / max(1, len(document))), 3)
    return summary, {
        "inputSentences": len(sents),
        "outputSentences": len(chosen),
        "compressionRatio": ratio,
    }

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Textbox(label="Source Document", lines=6, value="ModelFlow AI removes frontend friction for ML teams. Developers define inputs in Python without HTML. The SDK inspects signatures automatically. Teams share expiring demo links for feedback."),
        mf.Slider(1, 4, value=2, step=1, label="Summary Sentences"),
    ],
    outputs=[
        mf.Text(label="Condensed Summary"),
        mf.JSON(label="Compression Stats"),
    ],
    title="Text Summarization",
)

app.launch(share=True)
`,
  },
];
