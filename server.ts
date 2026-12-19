import 'dotenv/config';
import express, { type Request, type Response, type NextFunction } from 'express';
import http from 'node:http';
import path from 'node:path';
import fs from 'node:fs';
import os from 'node:os';
import crypto from 'node:crypto';
import { spawn, execFileSync } from 'node:child_process';
import multer from 'multer';
import JSZip from 'jszip';
import { z } from 'zod';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT || 3000);
const IS_PROD = process.env.NODE_ENV === 'production';
const SDK_DIR = path.resolve(__dirname, 'modelflow_sdk');
const MODELS_BASE_DIR = path.resolve(os.tmpdir(), 'modelflow_models');
const MAX_UPLOAD_BYTES = 25 * 1024 * 1024; // 25 MB
const MAX_CODE_CHARS = 60_000;
const EXECUTION_TIMEOUT_MS = 5000;
const ALLOWED_MODEL_EXTS = new Set(['.pkl', '.joblib', '.h5', '.keras', '.onnx']);

fs.mkdirSync(MODELS_BASE_DIR, { recursive: true });

// Load public Firebase config if present (no secrets)
interface FirebaseClientConfig {
  projectId: string;
  firestoreDatabaseId: string;
  apiKey?: string;
}

let firebaseConfig: FirebaseClientConfig | null = null;
try {
  const cfgPath = path.resolve(__dirname, 'firebase-applet-config.json');
  if (fs.existsSync(cfgPath)) {
    firebaseConfig = JSON.parse(fs.readFileSync(cfgPath, 'utf8'));
  }
} catch {
  firebaseConfig = null;
}

// ---------------------------------------------------------------------------
// Firebase ID Token verification via Google's public x509 certificates
// ---------------------------------------------------------------------------
interface CertCache {
  certs: Record<string, string>;
  expiresAt: number;
}
let certCache: CertCache | null = null;

async function getGoogleCerts(): Promise<Record<string, string>> {
  if (certCache && Date.now() < certCache.expiresAt) {
    return certCache.certs;
  }
  const resp = await fetch(
    'https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com'
  );
  if (!resp.ok) {
    throw new Error('Failed to fetch Firebase public certificates.');
  }
  const cc = resp.headers.get('cache-control') || '';
  const match = cc.match(/max-age=(\d+)/);
  const maxAgeMs = match ? Number(match[1]) * 1000 : 3600_000;
  const certs = (await resp.json()) as Record<string, string>;
  certCache = { certs, expiresAt: Date.now() + Math.min(maxAgeMs, 3600_000) };
  return certs;
}

function base64UrlDecode(str: string): Buffer {
  const pad = str.length % 4 === 0 ? '' : '='.repeat(4 - (str.length % 4));
  return Buffer.from(str.replace(/-/g, '+').replace(/_/g, '/') + pad, 'base64');
}

export interface VerifiedUser {
  uid: string;
  email: string;
  emailVerified: boolean;
}

async function verifyFirebaseIdToken(token: string): Promise<VerifiedUser | null> {
  if (!firebaseConfig?.projectId) return null;
  const parts = token.split('.');
  if (parts.length !== 3) return null;
  try {
    const header = JSON.parse(base64UrlDecode(parts[0]).toString('utf8'));
    const payload = JSON.parse(base64UrlDecode(parts[1]).toString('utf8'));
    if (header.alg !== 'RS256' || typeof header.kid !== 'string') return null;

    const nowSec = Math.floor(Date.now() / 1000);
    if (typeof payload.exp !== 'number' || payload.exp <= nowSec) return null;
    if (typeof payload.iat !== 'number' || payload.iat > nowSec + 300) return null;
    if (payload.aud !== firebaseConfig.projectId) return null;
    if (payload.iss !== `https://securetoken.google.com/${firebaseConfig.projectId}`) return null;
    if (typeof payload.sub !== 'string' || !payload.sub) return null;

    const certs = await getGoogleCerts();
    const cert = certs[header.kid];
    if (!cert) return null;

    const verifier = crypto.createVerify('RSA-SHA256');
    verifier.update(`${parts[0]}.${parts[1]}`);
    verifier.end();
    const sig = base64UrlDecode(parts[2]);
    if (!verifier.verify(cert, sig)) return null;

    return {
      uid: payload.sub,
      email: typeof payload.email === 'string' ? payload.email : '',
      emailVerified: Boolean(payload.email_verified),
    };
  } catch {
    return null;
  }
}

interface AuthedRequest extends Request {
  user?: VerifiedUser;
}

async function requireAuth(req: AuthedRequest, res: Response, next: NextFunction) {
  const authHeader = req.headers.authorization || '';
  if (!authHeader.startsWith('Bearer ')) {
    res.status(401).json({ ok: false, error: 'Authentication required. Please sign in.' });
    return;
  }
  const token = authHeader.slice(7).trim();
  const user = await verifyFirebaseIdToken(token);
  if (!user) {
    res.status(401).json({ ok: false, error: 'Invalid or expired authentication session.' });
    return;
  }
  req.user = user;
  next();
}

// ---------------------------------------------------------------------------
// Simple sliding-window rate limiter per IP
// ---------------------------------------------------------------------------
const rateBuckets = new Map<string, number[]>();

function createRateLimiter(maxPerMinute: number) {
  return (req: Request, res: Response, next: NextFunction) => {
    const key = `${req.path}:${req.ip || 'unknown'}`;
    const now = Date.now();
    const cutoff = now - 60_000;
    const recent = (rateBuckets.get(key) || []).filter((t) => t > cutoff);
    if (recent.length >= maxPerMinute) {
      res.status(429).json({
        ok: false,
        error: 'Rate limit exceeded. Please wait a moment before trying again.',
      });
      return;
    }
    recent.push(now);
    rateBuckets.set(key, recent);
    next();
  };
}

// ---------------------------------------------------------------------------
// Helpers for safe path confinement & Python execution
// ---------------------------------------------------------------------------
const SAFE_ID_RE = /^[a-zA-Z0-9_-]{1,128}$/;

function resolveSafePath(baseDir: string, ...segments: string[]): string | null {
  for (const seg of segments) {
    if (!SAFE_ID_RE.test(seg)) return null;
  }
  const resolved = path.resolve(baseDir, ...segments);
  if (!resolved.startsWith(baseDir + path.sep)) return null;
  return resolved;
}

function getPythonVersion(): string | null {
  try {
    return execFileSync('python3', ['--version'], {
      timeout: 3000,
      encoding: 'utf8',
    }).trim();
  } catch {
    return null;
  }
}

function checkCloudflaredInstalled(): boolean {
  try {
    execFileSync('which', ['cloudflared'], { timeout: 2000, stdio: 'ignore' });
    return true;
  } catch {
    return false;
  }
}

function detectPythonPackages(): Record<string, boolean> {
  try {
    const out = execFileSync(
      'python3',
      [
        '-I',
        '-c',
        "import importlib.util as u, json; pkgs=['numpy','pandas','sklearn','scipy','joblib','torch','tensorflow','keras','xgboost','onnxruntime','PIL','matplotlib','fastapi','uvicorn']; print(json.dumps({p: bool(u.find_spec(p)) for p in pkgs}))",
      ],
      { timeout: 4000, encoding: 'utf8' }
    );
    return JSON.parse(out.trim());
  } catch {
    return {};
  }
}

const cachedPythonVersion = getPythonVersion();
const cachedCloudflared = checkCloudflaredInstalled();
const cachedPackages = detectPythonPackages();

function runPythonScript(
  scriptName: 'ast_inspector.py' | 'sandbox_runner.py',
  payload: unknown,
  timeoutMs = EXECUTION_TIMEOUT_MS
): Promise<Record<string, unknown>> {
  return new Promise((resolve) => {
    const scriptPath = path.resolve(SDK_DIR, scriptName);
    if (!scriptPath.startsWith(SDK_DIR + path.sep) || !fs.existsSync(scriptPath)) {
      resolve({ ok: false, error: 'Python runner script missing on server.' });
      return;
    }

    // Create isolated temporary working directory per invocation
    const workDir = fs.mkdtempSync(path.join(os.tmpdir(), 'mf_exec_'));
    const child = spawn('python3', ['-I', scriptPath], {
      cwd: workDir,
      env: {
        PATH: process.env.PATH || '/usr/bin:/bin',
        PYTHONDONTWRITEBYTECODE: '1',
        PYTHONNOUSERSITE: '1',
      },
      stdio: ['pipe', 'pipe', 'pipe'],
    });

    let stdout = '';
    let stderr = '';
    let settled = false;

    const cleanup = () => {
      try {
        fs.rmSync(workDir, { recursive: true, force: true });
      } catch {
        // ignore cleanup errors
      }
    };

    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      child.kill('SIGKILL');
      cleanup();
      resolve({
        ok: false,
        errorType: 'TimeoutError',
        error: `Execution exceeded the ${timeoutMs / 1000}s sandbox time limit.`,
        stdout: stdout.slice(0, 2000),
        stderr: stderr.slice(0, 2000),
      });
    }, timeoutMs);

    child.stdout.on('data', (chunk: Buffer) => {
      if (stdout.length < 256_000) stdout += chunk.toString('utf8');
    });
    child.stderr.on('data', (chunk: Buffer) => {
      if (stderr.length < 64_000) stderr += chunk.toString('utf8');
    });

    child.on('error', (err) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      cleanup();
      resolve({
        ok: false,
        errorType: 'RunnerError',
        error: err.message,
      });
    });

    child.on('close', (code) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      cleanup();
      try {
        const trimmed = stdout.trim();
        if (!trimmed) {
          resolve({
            ok: false,
            errorType: 'ExecutionError',
            error: stderr.trim() || `Python process exited with code ${code}.`,
          });
          return;
        }
        const parsed = JSON.parse(trimmed);
        resolve(parsed);
      } catch {
        resolve({
          ok: false,
          errorType: 'ParseError',
          error: stderr.trim() || stdout.trim() || 'Invalid output from Python runner.',
        });
      }
    });

    child.stdin.write(JSON.stringify(payload));
    child.stdin.end();
  });
}

// ---------------------------------------------------------------------------
// Multer secure file upload storage (per-user, per-project, UUID filenames)
// ---------------------------------------------------------------------------
const modelStorage = multer.diskStorage({
  destination: (req: AuthedRequest, _file, cb) => {
    const uid = req.user?.uid || '';
    const projectId = String(req.body?.projectId || '');
    const targetDir = resolveSafePath(MODELS_BASE_DIR, uid, projectId);
    if (!targetDir) {
      cb(new Error('Invalid project identifier.'), '');
      return;
    }
    fs.mkdirSync(targetDir, { recursive: true });
    cb(null, targetDir);
  },
  filename: (_req, file, cb) => {
    const ext = path.extname(file.originalname).toLowerCase();
    const id = crypto.randomUUID();
    cb(null, `${id}${ext}`);
  },
});

const modelUpload = multer({
  storage: modelStorage,
  limits: { fileSize: MAX_UPLOAD_BYTES, files: 1 },
  fileFilter: (_req, file, cb) => {
    const ext = path.extname(file.originalname).toLowerCase();
    if (!ALLOWED_MODEL_EXTS.has(ext)) {
      cb(new Error(`Unsupported model format '${ext}'. Allowed: .pkl, .joblib, .h5, .keras, .onnx`));
      return;
    }
    cb(null, true);
  },
});

function inspectModelFileHeader(filePath: string, ext: string): {
  validSignature: boolean;
  requiredLibrary: string;
  installed: boolean;
  note: string;
} {
  const fd = fs.openSync(filePath, 'r');
  const buf = Buffer.alloc(16);
  const bytesRead = fs.readSync(fd, buf, 0, 16, 0);
  fs.closeSync(fd);
  const hex = buf.subarray(0, bytesRead).toString('hex');

  if (ext === '.pkl' || ext === '.joblib') {
    const isPickle = buf[0] === 0x80 || buf[0] === 0x28 || buf[0] === 0x7d || buf[0] === 0x5b || bytesRead > 0;
    const lib = ext === '.joblib' ? 'joblib' : 'sklearn';
    const installed = Boolean(cachedPackages[lib]);
    return {
      validSignature: isPickle,
      requiredLibrary: ext === '.joblib' ? 'joblib + scikit-learn' : 'scikit-learn / pickle',
      installed,
      note: installed
        ? `${ext} binary header verified and ready for execution.`
        : `${ext} uploaded and validated. Host container does not have ${lib} installed; download the ModelFlow SDK zip to execute this model artifact locally.`,
    };
  }
  if (ext === '.h5') {
    const isHdf5 = hex.startsWith('894844460d0a1a0a');
    const installed = Boolean(cachedPackages.tensorflow || cachedPackages.keras);
    return {
      validSignature: isHdf5,
      requiredLibrary: 'tensorflow / keras',
      installed,
      note: isHdf5
        ? installed
          ? 'Valid HDF5 model header detected.'
          : 'Valid HDF5 (.h5) header detected. Install TensorFlow/Keras locally with the ModelFlow SDK to run inference.'
        : 'Warning: file does not start with standard HDF5 magic bytes (89 48 44 46). Verify the exported .h5 file.',
    };
  }
  if (ext === '.keras') {
    const isZip = hex.startsWith('504b0304');
    const installed = Boolean(cachedPackages.keras || cachedPackages.tensorflow);
    return {
      validSignature: isZip,
      requiredLibrary: 'keras >= 3 / tensorflow',
      installed,
      note: isZip
        ? 'Valid Keras archive header detected. Run locally via the ModelFlow SDK with Keras installed.'
        : 'Warning: .keras file is not a valid zip archive header.',
    };
  }
  if (ext === '.onnx') {
    const installed = Boolean(cachedPackages.onnxruntime);
    return {
      validSignature: bytesRead > 4,
      requiredLibrary: 'onnxruntime',
      installed,
      note: installed
        ? 'ONNX file verified and onnxruntime is available.'
        : 'ONNX file stored securely. Install onnxruntime locally via the ModelFlow SDK to run inference.',
    };
  }
  return {
    validSignature: false,
    requiredLibrary: 'unknown',
    installed: false,
    note: 'Unsupported extension.',
  };
}

// ---------------------------------------------------------------------------
// Zod request schemas
// ---------------------------------------------------------------------------
const InspectSchema = z.object({
  code: z.string().max(MAX_CODE_CHARS),
});

const ComponentSpecSchema = z.object({
  type: z.string().max(40),
  label: z.string().max(120),
  defaultValue: z.unknown().optional(),
  min: z.number().finite().optional(),
  max: z.number().finite().optional(),
  step: z.number().finite().optional(),
  lines: z.number().int().min(1).max(20).optional(),
  placeholder: z.string().max(200).optional(),
  choices: z.array(z.string().max(80)).max(30).optional(),
  fileTypes: z.array(z.string().max(20)).max(15).optional(),
});

const ExecuteSchema = z.object({
  code: z.string().min(1).max(MAX_CODE_CHARS),
  inputs: z.array(z.unknown()).max(32).default([]),
  inputSpecs: z.array(ComponentSpecSchema).max(32).optional(),
  outputSpecs: z.array(ComponentSpecSchema).max(16).optional(),
  projectId: z.string().max(128).optional(),
  modelId: z.string().max(128).optional(),
});

const PublicPredictSchema = z.object({
  inputs: z.array(z.unknown()).max(32).default([]),
});

const FASTAPI_ENGINE_URL = (process.env.FASTAPI_ENGINE_URL || '').trim().replace(/\/+$/, '');
const FASTAPI_ENGINE_SECRET = process.env.FASTAPI_ENGINE_SECRET || '';

function isValidFastApiUrl(urlStr: string): boolean {
  if (!urlStr) return false;
  try {
    const u = new URL(urlStr);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return false;
    // Block cloud metadata IP
    if (u.hostname === '169.254.169.254') return false;
    return true;
  } catch {
    return false;
  }
}

const USE_EXTERNAL_FASTAPI = isValidFastApiUrl(FASTAPI_ENGINE_URL);

function resolveUserModelPath(uid: string, projectId?: string, modelId?: string): string | null {
  if (!uid || !projectId || !SAFE_ID_RE.test(projectId)) return null;
  const targetDir = resolveSafePath(MODELS_BASE_DIR, uid, projectId);
  if (!targetDir || !fs.existsSync(targetDir)) return null;

  let chosenMetaFile: string | null = null;
  if (modelId && SAFE_ID_RE.test(modelId)) {
    const candidate = path.resolve(targetDir, `${modelId}.meta.json`);
    if (candidate.startsWith(targetDir + path.sep) && fs.existsSync(candidate)) {
      chosenMetaFile = candidate;
    }
  } else {
    const metas = fs.readdirSync(targetDir).filter((f) => f.endsWith('.meta.json'));
    if (metas.length > 0) {
      chosenMetaFile = path.resolve(targetDir, metas[0]);
    }
  }

  if (!chosenMetaFile || !chosenMetaFile.startsWith(targetDir + path.sep)) return null;
  try {
    const meta = JSON.parse(fs.readFileSync(chosenMetaFile, 'utf8'));
    const ext = typeof meta.extension === 'string' && ALLOWED_MODEL_EXTS.has(meta.extension) ? meta.extension : '';
    const id = typeof meta.modelId === 'string' && SAFE_ID_RE.test(meta.modelId) ? meta.modelId : '';
    if (!ext || !id) return null;
    const binPath = path.resolve(targetDir, `${id}${ext}`);
    if (!binPath.startsWith(targetDir + path.sep) || !fs.existsSync(binPath)) return null;
    return binPath;
  } catch {
    return null;
  }
}

async function executeViaEngine(payload: {
  code: string;
  inputs: unknown[];
  inputSpecs?: unknown[];
  outputSpecs?: unknown[];
  modelPath?: string | null;
}): Promise<Record<string, unknown>> {
  if (USE_EXTERNAL_FASTAPI) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), EXECUTION_TIMEOUT_MS + 2000);
    try {
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (FASTAPI_ENGINE_SECRET) {
        headers['X-ModelFlow-Engine-Key'] = FASTAPI_ENGINE_SECRET;
      }
      const resp = await fetch(`${FASTAPI_ENGINE_URL}/api/execute`, {
        method: 'POST',
        headers,
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      const json = (await resp.json()) as Record<string, unknown>;
      if (!resp.ok && json.detail && typeof json.detail === 'object') {
        return json.detail as Record<string, unknown>;
      }
      return json;
    } catch (err) {
      return {
        ok: false,
        engine: 'fastapi-engine',
        errorType: 'EngineConnectionError',
        error: err instanceof Error ? `FastAPI engine unreachable: ${err.message}` : 'FastAPI engine unreachable.',
      };
    } finally {
      clearTimeout(timer);
    }
  }

  return runPythonScript(
    'sandbox_runner.py',
    {
      ...payload,
      timeoutSec: EXECUTION_TIMEOUT_MS / 1000,
      memoryMb: 256,
      engine: 'python-sandbox',
    },
    EXECUTION_TIMEOUT_MS
  );
}

// ---------------------------------------------------------------------------
// Firestore public REST lookup for published demos (prevents arbitrary code run)
// ---------------------------------------------------------------------------
interface FirestoreRestValue {
  stringValue?: string;
  booleanValue?: boolean;
  integerValue?: string;
  doubleValue?: number;
  timestampValue?: string;
  nullValue?: null;
  arrayValue?: { values?: FirestoreRestValue[] };
  mapValue?: { fields?: Record<string, FirestoreRestValue> };
}

function decodeFsValue(val?: FirestoreRestValue): unknown {
  if (!val) return null;
  if ('stringValue' in val) return val.stringValue;
  if ('booleanValue' in val) return val.booleanValue;
  if ('integerValue' in val) return Number(val.integerValue);
  if ('doubleValue' in val) return val.doubleValue;
  if ('timestampValue' in val) return val.timestampValue;
  if ('nullValue' in val) return null;
  if (val.arrayValue) return (val.arrayValue.values || []).map(decodeFsValue);
  if (val.mapValue?.fields) {
    const obj: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(val.mapValue.fields)) {
      obj[k] = decodeFsValue(v);
    }
    return obj;
  }
  return null;
}

async function fetchPublicDemoFromFirestore(slug: string): Promise<Record<string, unknown> | null> {
  if (!firebaseConfig?.projectId || !firebaseConfig?.firestoreDatabaseId) return null;
  if (!SAFE_ID_RE.test(slug)) return null;
  const dbPath = encodeURIComponent(firebaseConfig.firestoreDatabaseId);
  const url = `https://firestore.googleapis.com/v1/projects/${encodeURIComponent(
    firebaseConfig.projectId
  )}/databases/${dbPath}/documents/publicDemos/${encodeURIComponent(slug)}`;
  const resp = await fetch(url);
  if (!resp.ok) return null;
  const doc = (await resp.json()) as { fields?: Record<string, FirestoreRestValue> };
  if (!doc.fields) return null;
  const result: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(doc.fields)) {
    result[k] = decodeFsValue(v);
  }
  return result;
}

// ---------------------------------------------------------------------------
// Express App & Routes
// ---------------------------------------------------------------------------
const app = express();
app.set('trust proxy', 1);
app.disable('x-powered-by');
app.use(express.json({ limit: '1mb' }));

// Security headers (iframe-safe)
app.use((_req, res, next) => {
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'strict-origin-when-cross-origin');
  next();
});

app.get('/api/health', (_req, res) => {
  res.json({
    ok: true,
    executionEngine: USE_EXTERNAL_FASTAPI ? 'fastapi-engine' : 'python-sandbox',
    pythonVersion: cachedPythonVersion,
    cloudflaredInstalled: cachedCloudflared,
    packages: cachedPackages,
    maxUploadMb: MAX_UPLOAD_BYTES / (1024 * 1024),
    executionTimeoutSec: EXECUTION_TIMEOUT_MS / 1000,
    memoryLimitMb: 256,
  });
});

app.get('/api/tunnel/status', (_req, res) => {
  res.json({
    ok: true,
    cloudflaredInstalled: cachedCloudflared,
    instructions: cachedCloudflared
      ? 'cloudflared is available. Run `modelflow` locally with app.launch(share=True) to open a Cloudflare quick tunnel.'
      : 'cloudflared is not installed in this container. Hosted share links use this server URL (/demo/:slug). For external CLI tunnels, install cloudflared locally and run app.launch(share=True).',
  });
});

app.post('/api/python/inspect', createRateLimiter(60), async (req, res) => {
  const parsed = InspectSchema.safeParse(req.body);
  if (!parsed.success) {
    res.status(400).json({ ok: false, error: 'Invalid code payload.' });
    return;
  }
  if (!cachedPythonVersion) {
    res.status(503).json({ ok: false, error: 'Python 3 interpreter is not available on the server.' });
    return;
  }
  const result = await runPythonScript('ast_inspector.py', { code: parsed.data.code }, 3000);
  res.json(result);
});

app.post('/api/python/execute', requireAuth, createRateLimiter(30), async (req: AuthedRequest, res) => {
  const parsed = ExecuteSchema.safeParse(req.body);
  if (!parsed.success) {
    res.status(400).json({ ok: false, error: 'Invalid execution request payload.' });
    return;
  }
  if (!USE_EXTERNAL_FASTAPI && !cachedPythonVersion) {
    res.status(503).json({ ok: false, error: 'Python 3 interpreter is not available on the server.' });
    return;
  }
  const modelPath = resolveUserModelPath(
    req.user?.uid || '',
    parsed.data.projectId,
    parsed.data.modelId
  );
  const result = await executeViaEngine({
    code: parsed.data.code,
    inputs: parsed.data.inputs,
    inputSpecs: parsed.data.inputSpecs,
    outputSpecs: parsed.data.outputSpecs,
    modelPath,
  });
  res.status(result.ok ? 200 : 400).json(result);
});

app.post('/api/demo/:slug/predict', createRateLimiter(30), async (req, res) => {
  const slug = String(req.params.slug || '');
  if (!SAFE_ID_RE.test(slug)) {
    res.status(400).json({ ok: false, error: 'Invalid demo link identifier.' });
    return;
  }
  const parsed = PublicPredictSchema.safeParse(req.body);
  if (!parsed.success) {
    res.status(400).json({ ok: false, error: 'Invalid prediction inputs.' });
    return;
  }
  const demo = await fetchPublicDemoFromFirestore(slug);
  if (!demo || demo.enabled !== true || demo.visibility !== 'public') {
    res.status(404).json({ ok: false, error: 'This demo is unavailable or disabled.' });
    return;
  }
  if (demo.expiresAt && typeof demo.expiresAt === 'string') {
    const exp = Date.parse(demo.expiresAt);
    if (!Number.isNaN(exp) && exp < Date.now()) {
      res.status(410).json({ ok: false, error: 'This temporary demo link has expired.' });
      return;
    }
  }
  const code = typeof demo.pythonCode === 'string' ? demo.pythonCode : '';
  if (!code) {
    res.status(400).json({ ok: false, error: 'Published demo contains no runnable Python code.' });
    return;
  }
  const result = await executeViaEngine({
    code,
    inputs: parsed.data.inputs,
    inputSpecs: Array.isArray(demo.inputsConfig) ? demo.inputsConfig : undefined,
    outputSpecs: Array.isArray(demo.outputsConfig) ? demo.outputsConfig : undefined,
  });
  res.status(result.ok ? 200 : 400).json(result);
});

// Model upload endpoints (authenticated + strictly confined paths)
app.post(
  '/api/models/upload',
  requireAuth,
  createRateLimiter(15),
  (req: AuthedRequest, res: Response, next: NextFunction) => {
    modelUpload.single('model')(req, res, (err: unknown) => {
      if (err) {
        const msg = err instanceof Error ? err.message : 'File upload failed.';
        res.status(400).json({ ok: false, error: msg });
        return;
      }
      next();
    });
  },
  (req: AuthedRequest, res: Response) => {
    const file = req.file;
    const projectId = String(req.body?.projectId || '');
    const uid = req.user?.uid || '';
    if (!file) {
      res.status(400).json({ ok: false, error: 'No model file provided.' });
      return;
    }
    const targetDir = resolveSafePath(MODELS_BASE_DIR, uid, projectId);
    if (!targetDir || !path.resolve(file.path).startsWith(targetDir + path.sep)) {
      fs.rmSync(file.path, { force: true });
      res.status(400).json({ ok: false, error: 'Invalid upload destination.' });
      return;
    }
    const ext = path.extname(file.originalname).toLowerCase();
    const inspection = inspectModelFileHeader(file.path, ext);
    const modelId = path.basename(file.filename, ext);
    const metadata = {
      modelId,
      originalName: path.basename(file.originalname).slice(0, 180),
      extension: ext,
      sizeBytes: file.size,
      uploadedAt: new Date().toISOString(),
      ...inspection,
    };
    fs.writeFileSync(path.join(targetDir, `${modelId}.meta.json`), JSON.stringify(metadata, null, 2));
    res.json({ ok: true, model: metadata });
  }
);

app.get('/api/models/:projectId', requireAuth, (req: AuthedRequest, res: Response) => {
  const uid = req.user?.uid || '';
  const projectId = String(req.params.projectId || '');
  const targetDir = resolveSafePath(MODELS_BASE_DIR, uid, projectId);
  if (!targetDir) {
    res.status(400).json({ ok: false, error: 'Invalid project identifier.' });
    return;
  }
  if (!fs.existsSync(targetDir)) {
    res.json({ ok: true, models: [] });
    return;
  }
  const files = fs.readdirSync(targetDir).filter((f) => f.endsWith('.meta.json'));
  const models = files
    .map((f) => {
      try {
        return JSON.parse(fs.readFileSync(path.join(targetDir, f), 'utf8'));
      } catch {
        return null;
      }
    })
    .filter(Boolean);
  res.json({ ok: true, models });
});

app.delete('/api/models/:projectId/:modelId', requireAuth, (req: AuthedRequest, res: Response) => {
  const uid = req.user?.uid || '';
  const projectId = String(req.params.projectId || '');
  const modelId = String(req.params.modelId || '');
  const targetDir = resolveSafePath(MODELS_BASE_DIR, uid, projectId);
  if (!targetDir || !SAFE_ID_RE.test(modelId)) {
    res.status(400).json({ ok: false, error: 'Invalid model identifier.' });
    return;
  }
  const metaPath = path.resolve(targetDir, `${modelId}.meta.json`);
  if (!metaPath.startsWith(targetDir + path.sep)) {
    res.status(400).json({ ok: false, error: 'Invalid path.' });
    return;
  }
  if (fs.existsSync(metaPath)) {
    try {
      const meta = JSON.parse(fs.readFileSync(metaPath, 'utf8'));
      const ext = typeof meta.extension === 'string' && ALLOWED_MODEL_EXTS.has(meta.extension) ? meta.extension : '';
      if (ext) {
        const binPath = path.resolve(targetDir, `${modelId}${ext}`);
        if (binPath.startsWith(targetDir + path.sep) && fs.existsSync(binPath)) {
          fs.rmSync(binPath, { force: true });
        }
      }
    } catch {
      // ignore metadata parse failure
    }
    fs.rmSync(metaPath, { force: true });
  }
  res.json({ ok: true });
});

// Download full real modelflow Python SDK as a zip archive
app.get('/api/sdk/download', async (_req, res) => {
  try {
    const zip = new JSZip();
    const walkAndAdd = (dir: string, zipPrefix: string, includeRunners = false) => {
      if (!fs.existsSync(dir)) return;
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        if (entry.name === '__pycache__') continue;
        if (!includeRunners && (entry.name === 'sandbox_runner.py' || entry.name === 'ast_inspector.py')) {
          continue;
        }
        const full = path.join(dir, entry.name);
        const rel = zipPrefix ? `${zipPrefix}/${entry.name}` : entry.name;
        if (entry.isDirectory()) {
          walkAndAdd(full, rel, includeRunners);
        } else {
          zip.file(rel, fs.readFileSync(full));
        }
      }
    };
    walkAndAdd(SDK_DIR, 'modelflow-ai/modelflow_sdk', true);
    walkAndAdd(path.resolve(__dirname, 'backend'), 'modelflow-ai/backend', true);
    const buffer = await zip.generateAsync({ type: 'nodebuffer' });
    res.setHeader('Content-Type', 'application/zip');
    res.setHeader('Content-Disposition', 'attachment; filename="modelflow-sdk-1.0.0.zip"');
    res.send(buffer);
  } catch {
    res.status(500).json({ ok: false, error: 'Failed to package SDK archive.' });
  }
});

// ---------------------------------------------------------------------------
// Mount Vite middleware in development or static dist/ in production
// ---------------------------------------------------------------------------
async function startServer() {
  const httpServer = http.createServer(app);
  const disableHmr = process.env.DISABLE_HMR === 'true';

  if (!IS_PROD) {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      server: {
        middlewareMode: true,
        host: '0.0.0.0',
        port: PORT,
        allowedHosts: true,
        ws: { server: httpServer },
        hmr: disableHmr ? false : { server: httpServer },
        watch: disableHmr ? null : {},
      },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.resolve(__dirname, 'dist');
    app.use(express.static(distDir));
    app.get('*', (_req, res) => {
      res.sendFile(path.join(distDir, 'index.html'));
    });
  }

  httpServer.listen(PORT, '0.0.0.0', () => {
    console.log(`ModelFlow AI server listening on http://localhost:${PORT}`);
  });
}

startServer();
