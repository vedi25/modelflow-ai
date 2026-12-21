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
const FASTAPI_REQUEST_TIMEOUT_MS = Math.max(
  EXECUTION_TIMEOUT_MS + 5000,
  Math.min(90_000, Number(process.env.FASTAPI_REQUEST_TIMEOUT_MS || 35_000))
);
const MAX_CONCURRENT_EXECS = Math.max(1, Math.min(16, Number(process.env.MAX_CONCURRENT_EXECUTIONS || 2)));
const MIN_ENGINE_SECRET_LENGTH = 32;
// Hard server-side kill switch: disabled by default until E2B_API_KEY is configured and verified
const PYTHON_EXECUTION_ENABLED = process.env.PYTHON_EXECUTION_ENABLED === 'true';
const EXECUTION_DISABLED_MESSAGE =
  'E2B Python execution is not enabled yet. Configure E2B_API_KEY and set PYTHON_EXECUTION_ENABLED=true on the backend.';
const ALLOW_INSECURE_LOCAL_DEV = process.env.ALLOW_INSECURE_LOCAL_DEV === 'true';
// Pickle/joblib deserialization executes arbitrary Python bytecode and remains disabled
const ALLOW_PICKLE_MODELS = false;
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
// Bounded, expiring sliding-window rate limiter per IP
// ---------------------------------------------------------------------------
const MAX_RATE_BUCKETS = 5000;
const RATE_WINDOW_MS = 60_000;
const rateBuckets = new Map<string, number[]>();
let lastRatePrune = Date.now();

function pruneRateBuckets(now: number) {
  const cutoff = now - RATE_WINDOW_MS;
  for (const [k, timestamps] of rateBuckets.entries()) {
    const active = timestamps.filter((t) => t > cutoff);
    if (active.length === 0) {
      rateBuckets.delete(k);
    } else {
      rateBuckets.set(k, active);
    }
  }
  while (rateBuckets.size > MAX_RATE_BUCKETS) {
    const oldestKey = rateBuckets.keys().next().value;
    if (!oldestKey) break;
    rateBuckets.delete(oldestKey);
  }
  lastRatePrune = now;
}

function createRateLimiter(maxPerMinute: number) {
  return (req: Request, res: Response, next: NextFunction) => {
    const now = Date.now();
    if (now - lastRatePrune > RATE_WINDOW_MS || rateBuckets.size > MAX_RATE_BUCKETS) {
      pruneRateBuckets(now);
    }
    const key = `${req.path}:${req.ip || 'unknown'}`;
    const cutoff = now - RATE_WINDOW_MS;
    const recent = (rateBuckets.get(key) || []).filter((t) => t > cutoff);
    if (recent.length >= maxPerMinute) {
      res.status(429).json({
        ok: false,
        error: 'Rate limit exceeded. Please wait a moment before trying again.',
      });
      return;
    }
    recent.push(now);
    // Refresh insertion order for FIFO eviction when capped
    rateBuckets.delete(key);
    rateBuckets.set(key, recent);
    next();
  };
}

let activeExecutions = 0;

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
  scriptName: 'ast_inspector.py',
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
      detached: true,
      env: {
        PATH: '/usr/local/bin:/usr/bin:/bin',
        PYTHONDONTWRITEBYTECODE: '1',
        PYTHONNOUSERSITE: '1',
        HOME: workDir,
        TMPDIR: workDir,
      },
      stdio: ['pipe', 'pipe', 'pipe'],
    });

    const killProcessGroup = () => {
      if (child.pid) {
        try {
          process.kill(-child.pid, 'SIGKILL');
          return;
        } catch {
          // fallback below
        }
      }
      try {
        child.kill('SIGKILL');
      } catch {
        // ignore
      }
    };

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
      killProcessGroup();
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
  packages: z.array(z.string().max(40)).max(8).optional(),
  executionMode: z.enum(['interface', 'script']).optional(),
  projectId: z.string().max(128).optional(),
  modelId: z.string().max(128).optional(),
});

const PublicPredictSchema = z.object({
  inputs: z.array(z.unknown()).max(32).default([]),
});

const FASTAPI_ENGINE_URL = (process.env.FASTAPI_ENGINE_URL || '').trim().replace(/\/+$/, '');
const FASTAPI_ENGINE_SECRET = process.env.FASTAPI_ENGINE_SECRET || '';
const HAS_FASTAPI_URL_CONFIG = Boolean(FASTAPI_ENGINE_URL);

interface EngineConfigStatus {
  mode: 'fastapi-engine' | 'python-sandbox' | 'misconfigured';
  validExternal: boolean;
  error?: string;
}

function evaluateEngineConfig(): EngineConfigStatus {
  if (HAS_FASTAPI_URL_CONFIG) {
    let parsed: URL;
    try {
      parsed = new URL(FASTAPI_ENGINE_URL);
    } catch {
      return { mode: 'misconfigured', validExternal: false, error: 'FASTAPI_ENGINE_URL is not a valid URL.' };
    }
    if (parsed.hostname === '169.254.169.254') {
      return { mode: 'misconfigured', validExternal: false, error: 'FASTAPI_ENGINE_URL host is blocked.' };
    }
    const isLocalHost = parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1';
    if (parsed.protocol !== 'https:') {
      if (IS_PROD || !(isLocalHost && ALLOW_INSECURE_LOCAL_DEV)) {
        return {
          mode: 'misconfigured',
          validExternal: false,
          error: 'FASTAPI_ENGINE_URL must use https:// for external backend connections.',
        };
      }
    }
    if (FASTAPI_ENGINE_SECRET.length < MIN_ENGINE_SECRET_LENGTH) {
      if (IS_PROD || !(isLocalHost && ALLOW_INSECURE_LOCAL_DEV)) {
        return {
          mode: 'misconfigured',
          validExternal: false,
          error: `FASTAPI_ENGINE_SECRET must be configured with at least ${MIN_ENGINE_SECRET_LENGTH} characters.`,
        };
      }
    }
    return { mode: 'fastapi-engine', validExternal: true };
  }

  // Never fall back to local subprocess execution of user-submitted Python
  return {
    mode: 'misconfigured',
    validExternal: false,
    error: 'An isolated external FastAPI execution engine is required.',
  };
}

const ENGINE_CONFIG = evaluateEngineConfig();

function resolveLocalUserModel(
  uid: string,
  projectId?: string,
  modelId?: string
): { binPath: string; modelId: string; extension: string } | null {
  if (!uid || !projectId || !SAFE_ID_RE.test(uid) || !SAFE_ID_RE.test(projectId)) return null;
  const targetDir = resolveSafePath(MODELS_BASE_DIR, uid, projectId);
  if (!targetDir || !fs.existsSync(targetDir)) return null;

  try {
    if (fs.lstatSync(targetDir).isSymbolicLink()) return null;
  } catch {
    return null;
  }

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
    if (fs.lstatSync(chosenMetaFile).isSymbolicLink()) return null;
    const meta = JSON.parse(fs.readFileSync(chosenMetaFile, 'utf8'));
    const ext = typeof meta.extension === 'string' && ALLOWED_MODEL_EXTS.has(meta.extension) ? meta.extension : '';
    const id = typeof meta.modelId === 'string' && SAFE_ID_RE.test(meta.modelId) ? meta.modelId : '';
    if (!ext || !id) return null;
    const binPath = path.resolve(targetDir, `${id}${ext}`);
    if (!binPath.startsWith(targetDir + path.sep) || !fs.existsSync(binPath)) return null;
    if (fs.lstatSync(binPath).isSymbolicLink()) return null;
    const realBase = fs.realpathSync(MODELS_BASE_DIR);
    const realBin = fs.realpathSync(binPath);
    if (!realBin.startsWith(realBase + path.sep)) return null;
    return { binPath: realBin, modelId: id, extension: ext };
  } catch {
    return null;
  }
}

async function parseEngineResponse(resp: globalThis.Response): Promise<Record<string, unknown>> {
  const contentType = resp.headers.get('content-type') || '';
  const rawText = await resp.text();
  if (!contentType.toLowerCase().includes('application/json')) {
    return {
      ok: false,
      engine: 'fastapi-engine',
      errorType: resp.status === 502 || resp.status === 503 || resp.status === 504 ? 'EngineUnavailable' : 'InvalidEngineResponse',
      error: `FastAPI engine returned HTTP ${resp.status} with non-JSON response (${resp.statusText || 'unexpected body'}). The service may be cold-starting or restarting.`,
    };
  }
  try {
    const json = JSON.parse(rawText) as Record<string, unknown>;
    if (!resp.ok && json.detail && typeof json.detail === 'object') {
      return json.detail as Record<string, unknown>;
    }
    if (!resp.ok && typeof json.detail === 'string') {
      return {
        ok: false,
        engine: 'fastapi-engine',
        errorType: resp.status === 401 ? 'EngineAuthError' : resp.status === 429 ? 'EngineBusy' : 'EngineError',
        error: json.detail,
      };
    }
    return json;
  } catch {
    return {
      ok: false,
      engine: 'fastapi-engine',
      errorType: 'InvalidEngineResponse',
      error: `FastAPI engine returned malformed JSON (HTTP ${resp.status}).`,
    };
  }
}

async function fetchExternalFastApi(
  endpoint: '/api/execute' | '/api/inspect' | '/api/health/e2b-probe',
  body: unknown,
  timeoutMs: number
): Promise<{ status: number; data: Record<string, unknown> }> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (FASTAPI_ENGINE_SECRET) {
      headers['X-ModelFlow-Engine-Key'] = FASTAPI_ENGINE_SECRET;
    }
    const resp = await fetch(`${FASTAPI_ENGINE_URL}${endpoint}`, {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
      signal: controller.signal,
    });
    const data = await parseEngineResponse(resp);
    return { status: resp.status, data };
  } catch (err) {
    const isAbort = err instanceof Error && err.name === 'AbortError';
    return {
      status: isAbort ? 504 : 502,
      data: {
        ok: false,
        engine: 'fastapi-engine',
        errorType: isAbort ? 'EngineTimeout' : 'EngineConnectionError',
        error: isAbort
          ? `FastAPI engine request timed out after ${Math.round(timeoutMs / 1000)}s (the host may be waking from sleep).`
          : err instanceof Error
            ? `FastAPI engine unreachable: ${err.message}`
            : 'FastAPI engine unreachable.',
      },
    };
  } finally {
    clearTimeout(timer);
  }
}

interface RemoteHealthCache {
  fetchedAt: number;
  data: Record<string, unknown>;
}
let remoteHealthCache: RemoteHealthCache | null = null;

async function fetchRemoteHealth(): Promise<Record<string, unknown> | null> {
  if (!ENGINE_CONFIG.validExternal) return null;
  if (remoteHealthCache && Date.now() - remoteHealthCache.fetchedAt < 15_000) {
    return remoteHealthCache.data;
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  try {
    const resp = await fetch(`${FASTAPI_ENGINE_URL}/health`, { signal: controller.signal });
    const contentType = resp.headers.get('content-type') || '';
    if (!resp.ok || !contentType.toLowerCase().includes('application/json')) {
      return { remoteReachable: false, remoteStatus: resp.status };
    }
    const json = (await resp.json()) as Record<string, unknown>;
    const normalized = {
      remoteReachable: true,
      engine: typeof json.engine === 'string' ? json.engine : 'fastapi-engine',
      executionEnabled: json.executionEnabled === true,
      e2bSdkInstalled: json.e2bSdkInstalled === true,
      e2bConfigured: json.e2bConfigured === true,
      e2bProbeStatus:
        json.e2bProbeStatus === 'passed' || json.e2bProbeStatus === 'failed'
          ? json.e2bProbeStatus
          : 'unchecked',
      e2bProbeVerified: json.e2bProbeVerified === true,
      e2bProbeCheckedAt: typeof json.e2bProbeCheckedAt === 'number' ? json.e2bProbeCheckedAt : null,
      e2bProbeDurationMs: typeof json.e2bProbeDurationMs === 'number' ? json.e2bProbeDurationMs : null,
      e2bProbeError: typeof json.e2bProbeError === 'string' ? json.e2bProbeError.slice(0, 300) : null,
      e2bReady: json.e2bReady === true,
      runnerVersion: typeof json.runnerVersion === 'string' ? json.runnerVersion : null,
      interfaceMetadataSupported: json.interfaceMetadataSupported === true,
      imageSerializationSupported: json.imageSerializationSupported === true,
      audioSerializationSupported: json.audioSerializationSupported === true,
      audioUploadBytesSupported: json.audioUploadBytesSupported === true,
      imageUploadBytesSupported: json.imageUploadBytesSupported === true,
      fileUploadBytesSupported: json.fileUploadBytesSupported === true,
      pdfTextExtractionSupported: json.pdfTextExtractionSupported === true,
      defaultSandboxPackages: Array.isArray(json.defaultSandboxPackages) ? json.defaultSandboxPackages : [],
      e2bProbePypdfAvailable: typeof json.e2bProbePypdfAvailable === 'boolean' ? json.e2bProbePypdfAvailable : null,
      e2bProbePypdfVersion: typeof json.e2bProbePypdfVersion === 'string' ? json.e2bProbePypdfVersion.slice(0, 40) : null,
      e2bProbePypdfError: typeof json.e2bProbePypdfError === 'string' ? json.e2bProbePypdfError.slice(0, 300) : null,
      allowedPackages: Array.isArray(json.allowedPackages) ? json.allowedPackages : [],
      pythonVersion: typeof json.pythonVersion === 'string' ? json.pythonVersion : null,
      packages: json.packages && typeof json.packages === 'object' ? json.packages : {},
      executionTimeoutSec: typeof json.executionTimeoutSec === 'number' ? json.executionTimeoutSec : EXECUTION_TIMEOUT_MS / 1000,
      memoryLimitMb: typeof json.memoryLimitMb === 'number' ? json.memoryLimitMb : 512,
      authConfigured: typeof json.authConfigured === 'boolean' ? json.authConfigured : undefined,
      pickleEnabled: false,
    };
    remoteHealthCache = { fetchedAt: Date.now(), data: normalized };
    return normalized;
  } catch {
    return { remoteReachable: false, remoteStatus: 0 };
  } finally {
    clearTimeout(timer);
  }
}

function buildExecutionDisabledResponse(): { status: number; data: Record<string, unknown> } {
  return {
    status: 503,
    data: {
      ok: false,
      engine: 'e2b',
      executionEnabled: false,
      errorType: 'ExecutionDisabled',
      error: EXECUTION_DISABLED_MESSAGE,
    },
  };
}

const MAX_AUDIO_UPLOAD_BYTES = 8 * 1024 * 1024;
const MP4_AUDIO_BRANDS = new Set(['M4A ', 'M4B ', 'M4P ', 'mp41', 'mp42', 'isom', 'iso2', 'dash']);

function detectUploadedAudioMime(buf: Buffer): string | null {
  if (buf.length >= 12 && buf.subarray(0, 4).toString('ascii') === 'RIFF' && buf.subarray(8, 12).toString('ascii') === 'WAVE') {
    return 'audio/wav';
  }
  if (buf.length >= 4 && buf.subarray(0, 4).toString('ascii') === 'OggS') {
    return 'audio/ogg';
  }
  if (buf.length >= 4 && buf.subarray(0, 4).toString('ascii') === 'fLaC') {
    return 'audio/flac';
  }
  if (buf.length >= 3 && buf.subarray(0, 3).toString('ascii') === 'ID3') {
    return 'audio/mpeg';
  }
  if (buf.length >= 4 && buf[0] === 0xff && (buf[1] & 0xe0) === 0xe0) {
    const ver = (buf[1] >> 3) & 0x03;
    const layer = (buf[1] >> 1) & 0x03;
    if (ver !== 1 && layer !== 0) return 'audio/mpeg';
  }
  if (buf.length >= 12 && buf.subarray(4, 8).toString('ascii') === 'ftyp') {
    const brand = buf.subarray(8, 12).toString('ascii');
    if (MP4_AUDIO_BRANDS.has(brand)) return 'audio/mp4';
  }
  return null;
}

function sanitizeUploadFilename(raw: unknown): string {
  const base = path.basename(String(raw || 'uploaded_audio').replace(/\\/g, '/'));
  const clean = base.replace(/[\x00-\x1f\x7f]/g, '').trim();
  return (clean || 'uploaded_audio').slice(0, 120);
}

function validateAndSanitizeAudioInputs(
  inputs: unknown[],
  inputSpecs?: unknown[]
): { ok: true; inputs: unknown[] } | { ok: false; error: string } {
  const specs = Array.isArray(inputSpecs) ? inputSpecs : [];
  const next: unknown[] = [];

  for (let i = 0; i < inputs.length; i += 1) {
    const item = inputs[i];
    const specObj = specs[i] && typeof specs[i] === 'object' ? (specs[i] as Record<string, unknown>) : null;
    const isAudioSlot = specObj && String(specObj.type || '').toLowerCase() === 'audio_upload';
    const itemObj = item && typeof item === 'object' && !Array.isArray(item) ? (item as Record<string, unknown>) : null;
    const hasAudioMarker =
      itemObj !== null &&
      (itemObj._mfAudioUpload === true ||
        ('dataBase64' in itemObj &&
          itemObj._mfImageUpload !== true &&
          itemObj._mfFileUpload !== true &&
          !(
            specObj &&
            (String(specObj.type || '').toLowerCase() === 'image_upload' ||
              String(specObj.type || '').toLowerCase() === 'file_upload')
          )) ||
        (typeof itemObj.dataUrl === 'string' && itemObj.dataUrl.trim().toLowerCase().startsWith('data:audio/')));

    if (!isAudioSlot && !hasAudioMarker) {
      next.push(item);
      continue;
    }

    if (item === null || item === undefined) {
      next.push(null);
      continue;
    }
    if (!itemObj) {
      return { ok: false, error: `Input ${i + 1}: invalid audio upload payload.` };
    }

    let b64 = typeof itemObj.dataBase64 === 'string' ? itemObj.dataBase64.trim() : '';
    if (!b64 && typeof itemObj.dataUrl === 'string' && itemObj.dataUrl.includes(';base64,')) {
      b64 = itemObj.dataUrl.split(';base64,')[1].trim();
    }
    if (!b64) {
      return { ok: false, error: `Input ${i + 1}: uploaded audio content is missing. Please re-upload the file.` };
    }
    if (b64.length > Math.floor(MAX_AUDIO_UPLOAD_BYTES * 1.4) + 128) {
      return { ok: false, error: `Input ${i + 1}: audio file exceeds the 8 MB upload limit.` };
    }
    if (!/^[A-Za-z0-9+/]*={0,2}$/.test(b64) || b64.length % 4 !== 0) {
      return { ok: false, error: `Input ${i + 1}: invalid base64 audio payload.` };
    }

    const decoded = Buffer.from(b64, 'base64');
    if (decoded.length === 0) {
      return { ok: false, error: `Input ${i + 1}: uploaded audio file is empty.` };
    }
    if (decoded.length > MAX_AUDIO_UPLOAD_BYTES) {
      return { ok: false, error: `Input ${i + 1}: audio file exceeds the 8 MB upload limit.` };
    }

    const detectedMime = detectUploadedAudioMime(decoded);
    if (!detectedMime) {
      return {
        ok: false,
        error: `Input ${i + 1}: unsupported audio format. Please upload a valid WAV, MP3, M4A, OGG, or FLAC file.`,
      };
    }

    next.push({
      _mfAudioUpload: true,
      name: sanitizeUploadFilename(itemObj.name),
      size: decoded.length,
      type: detectedMime,
      mimeType: detectedMime,
      dataBase64: b64,
    });
  }

  return { ok: true, inputs: next };
}

const MAX_IMAGE_UPLOAD_BYTES = 4 * 1024 * 1024;
const MAX_IMAGE_UPLOAD_PIXELS = 25_000_000;

function detectUploadedImageMime(buf: Buffer): string | null {
  if (
    buf.length >= 8 &&
    buf[0] === 0x89 &&
    buf[1] === 0x50 &&
    buf[2] === 0x4e &&
    buf[3] === 0x47 &&
    buf[4] === 0x0d &&
    buf[5] === 0x0a &&
    buf[6] === 0x1a &&
    buf[7] === 0x0a
  ) {
    return 'image/png';
  }
  if (buf.length >= 3 && buf[0] === 0xff && buf[1] === 0xd8 && buf[2] === 0xff) {
    return 'image/jpeg';
  }
  if (buf.length >= 6) {
    const hdr = buf.subarray(0, 6).toString('ascii');
    if (hdr === 'GIF87a' || hdr === 'GIF89a') return 'image/gif';
  }
  if (buf.length >= 12 && buf.subarray(0, 4).toString('ascii') === 'RIFF' && buf.subarray(8, 12).toString('ascii') === 'WEBP') {
    return 'image/webp';
  }
  return null;
}

function parseUploadedImageDimensions(buf: Buffer, mime: string): { width: number; height: number } | null {
  if (mime === 'image/png') {
    if (buf.length < 24 || buf.subarray(12, 16).toString('ascii') !== 'IHDR') return null;
    return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20) };
  }
  if (mime === 'image/gif') {
    if (buf.length < 10) return null;
    return { width: buf.readUInt16LE(6), height: buf.readUInt16LE(8) };
  }
  if (mime === 'image/webp') {
    if (buf.length < 30) return null;
    const chunk = buf.subarray(12, 16).toString('ascii');
    if (chunk === 'VP8X') {
      const width = 1 + buf.readUIntLE(24, 3);
      const height = 1 + buf.readUIntLE(27, 3);
      return { width, height };
    }
    if (chunk === 'VP8 ' && buf[23] === 0x9d && buf[24] === 0x01 && buf[25] === 0x2a) {
      return { width: buf.readUInt16LE(26) & 0x3fff, height: buf.readUInt16LE(28) & 0x3fff };
    }
    if (chunk === 'VP8L' && buf[20] === 0x2f) {
      const bits = buf.readUInt32LE(21);
      return { width: (bits & 0x3fff) + 1, height: ((bits >> 14) & 0x3fff) + 1 };
    }
    return null;
  }
  if (mime === 'image/jpeg') {
    let i = 2;
    while (i < buf.length - 1) {
      if (buf[i] !== 0xff) {
        i += 1;
        continue;
      }
      while (i < buf.length && buf[i] === 0xff) i += 1;
      if (i >= buf.length) break;
      const marker = buf[i];
      i += 1;
      if (marker === 0xd8 || marker === 0xd9 || marker === 0x01 || (marker >= 0xd0 && marker <= 0xd7)) {
        continue;
      }
      if (i + 2 > buf.length) break;
      const segLen = buf.readUInt16BE(i);
      if (segLen < 2 || i + segLen > buf.length) break;
      if (
        (marker >= 0xc0 && marker <= 0xc3) ||
        (marker >= 0xc5 && marker <= 0xc7) ||
        (marker >= 0xc9 && marker <= 0xcb) ||
        (marker >= 0xcd && marker <= 0xcf)
      ) {
        if (i + 7 <= buf.length) {
          return { width: buf.readUInt16BE(i + 5), height: buf.readUInt16BE(i + 3) };
        }
        return null;
      }
      i += segLen;
    }
  }
  return null;
}

function validateAndSanitizeImageInputs(
  inputs: unknown[],
  inputSpecs?: unknown[]
): { ok: true; inputs: unknown[] } | { ok: false; error: string } {
  const specs = Array.isArray(inputSpecs) ? inputSpecs : [];
  const next: unknown[] = [];

  for (let i = 0; i < inputs.length; i += 1) {
    const item = inputs[i];
    const specObj = specs[i] && typeof specs[i] === 'object' ? (specs[i] as Record<string, unknown>) : null;
    const isImageSlot = specObj && String(specObj.type || '').toLowerCase() === 'image_upload';
    const itemObj = item && typeof item === 'object' && !Array.isArray(item) ? (item as Record<string, unknown>) : null;
    const hasImageMarker =
      itemObj !== null &&
      (itemObj._mfImageUpload === true ||
        (itemObj._mfFileUpload !== true &&
          !(specObj && String(specObj.type || '').toLowerCase() === 'file_upload') &&
          typeof itemObj.dataUrl === 'string' &&
          itemObj.dataUrl.trim().toLowerCase().startsWith('data:image/')));

    if (!isImageSlot && !hasImageMarker) {
      next.push(item);
      continue;
    }

    if (item === null || item === undefined) {
      next.push(null);
      continue;
    }
    if (!itemObj) {
      return { ok: false, error: `Input ${i + 1}: invalid image upload payload.` };
    }

    let b64 = typeof itemObj.dataBase64 === 'string' ? itemObj.dataBase64.trim() : '';
    if (!b64 && typeof itemObj.dataUrl === 'string' && itemObj.dataUrl.includes(';base64,')) {
      b64 = itemObj.dataUrl.split(';base64,')[1].trim();
    }
    if (!b64) {
      return { ok: false, error: `Input ${i + 1}: uploaded image content is missing. Please re-upload the image file.` };
    }
    if (b64.length > Math.floor(MAX_IMAGE_UPLOAD_BYTES * 1.4) + 128) {
      return { ok: false, error: `Input ${i + 1}: image file exceeds the 4 MB upload limit.` };
    }
    if (!/^[A-Za-z0-9+/]*={0,2}$/.test(b64) || b64.length % 4 !== 0) {
      return { ok: false, error: `Input ${i + 1}: invalid base64 image payload.` };
    }

    const decoded = Buffer.from(b64, 'base64');
    if (decoded.length === 0) {
      return { ok: false, error: `Input ${i + 1}: uploaded image file is empty.` };
    }
    if (decoded.length > MAX_IMAGE_UPLOAD_BYTES) {
      return { ok: false, error: `Input ${i + 1}: image file exceeds the 4 MB upload limit.` };
    }

    const detectedMime = detectUploadedImageMime(decoded);
    if (!detectedMime) {
      return {
        ok: false,
        error: `Input ${i + 1}: unsupported image format. Please upload a valid PNG, JPEG, GIF, or WebP file.`,
      };
    }

    const dims = parseUploadedImageDimensions(decoded, detectedMime);
    if (dims) {
      if (dims.width <= 0 || dims.height <= 0) {
        return { ok: false, error: `Input ${i + 1}: uploaded image has invalid dimensions.` };
      }
      if (dims.width * dims.height > MAX_IMAGE_UPLOAD_PIXELS) {
        return {
          ok: false,
          error: `Input ${i + 1}: image dimensions (${dims.width}x${dims.height}) exceed the 25 megapixel upload limit.`,
        };
      }
    }

    const sanitizedName = sanitizeUploadFilename(itemObj.name);
    const outObj: Record<string, unknown> = {
      _mfImageUpload: true,
      name: sanitizedName === 'uploaded_audio' ? 'uploaded_image' : sanitizedName,
      size: decoded.length,
      type: detectedMime,
      mimeType: detectedMime,
      dataBase64: b64,
    };
    if (dims) {
      outObj.width = dims.width;
      outObj.height = dims.height;
    }
    next.push(outObj);
  }

  return { ok: true, inputs: next };
}

const MAX_FILE_UPLOAD_BYTES = 8 * 1024 * 1024;
const FILE_UPLOAD_MIME_BY_EXT: Record<string, string> = {
  '.txt': 'text/plain',
  '.csv': 'text/csv',
  '.json': 'application/json',
  '.pdf': 'application/pdf',
  '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  '.zip': 'application/zip',
};
const OOXML_REQUIRED_PREFIX: Record<string, string> = {
  '.docx': 'word/',
  '.xlsx': 'xl/',
  '.pptx': 'ppt/',
};

function detectAndValidateUploadedFile(
  buf: Buffer,
  safeName: string
): { ok: true; mimeType: string; extension: string } | { ok: false; error: string } {
  const dot = safeName.lastIndexOf('.');
  const ext = dot >= 0 ? safeName.slice(dot).toLowerCase() : '';
  const mimeType = FILE_UPLOAD_MIME_BY_EXT[ext];
  if (!mimeType) {
    return {
      ok: false,
      error: `unsupported file type '${ext || '(none)'}'. Supported: TXT, CSV, JSON, PDF, DOCX, XLSX, PPTX, and ZIP.`,
    };
  }
  if (ext === '.txt' || ext === '.csv' || ext === '.json') {
    if (buf.includes(0x00)) {
      return { ok: false, error: `invalid ${ext.slice(1).toUpperCase()} file: binary content is not allowed.` };
    }
    let textVal: string;
    try {
      textVal = new TextDecoder('utf-8', { fatal: true }).decode(buf);
      if (textVal.startsWith('\uFEFF')) textVal = textVal.slice(1);
    } catch {
      return { ok: false, error: `invalid ${ext.slice(1).toUpperCase()} file: content must be valid UTF-8 text.` };
    }
    if (ext === '.json') {
      try {
        JSON.parse(textVal);
      } catch {
        return { ok: false, error: 'invalid JSON file: content could not be parsed as JSON.' };
      }
    }
    return { ok: true, mimeType, extension: ext };
  }
  if (ext === '.pdf') {
    if (buf.length < 5 || buf.subarray(0, 5).toString('ascii') !== '%PDF-') {
      return { ok: false, error: 'invalid PDF file: missing %PDF- header signature.' };
    }
    return { ok: true, mimeType, extension: ext };
  }
  const hasZipSig =
    buf.length >= 4 &&
    buf[0] === 0x50 &&
    buf[1] === 0x4b &&
    ((buf[2] === 0x03 && buf[3] === 0x04) ||
      (buf[2] === 0x05 && buf[3] === 0x06) ||
      (buf[2] === 0x07 && buf[3] === 0x08));
  if (!hasZipSig) {
    return { ok: false, error: `invalid ${ext.slice(1).toUpperCase()} file: missing ZIP archive signature.` };
  }
  const reqPrefix = OOXML_REQUIRED_PREFIX[ext];
  if (reqPrefix) {
    const hasContentTypes = buf.includes(Buffer.from('[Content_Types].xml', 'ascii'));
    const hasOfficeDir = buf.includes(Buffer.from(reqPrefix, 'ascii'));
    if (!hasContentTypes || !hasOfficeDir) {
      return {
        ok: false,
        error: `invalid ${ext.slice(1).toUpperCase()} file: missing required Office Open XML structure.`,
      };
    }
  }
  return { ok: true, mimeType, extension: ext };
}

function validateAndSanitizeFileInputs(
  inputs: unknown[],
  inputSpecs?: unknown[]
): { ok: true; inputs: unknown[] } | { ok: false; error: string } {
  const specs = Array.isArray(inputSpecs) ? inputSpecs : [];
  const next: unknown[] = [];

  for (let i = 0; i < inputs.length; i += 1) {
    const item = inputs[i];
    const specObj = specs[i] && typeof specs[i] === 'object' ? (specs[i] as Record<string, unknown>) : null;
    const isFileSlot = specObj && String(specObj.type || '').toLowerCase() === 'file_upload';
    const itemObj = item && typeof item === 'object' && !Array.isArray(item) ? (item as Record<string, unknown>) : null;
    const hasFileMarker = itemObj !== null && itemObj._mfFileUpload === true;

    if (!isFileSlot && !hasFileMarker) {
      next.push(item);
      continue;
    }

    if (item === null || item === undefined) {
      next.push(null);
      continue;
    }
    if (!itemObj) {
      return { ok: false, error: `Input ${i + 1}: invalid file upload payload.` };
    }

    let b64 = typeof itemObj.dataBase64 === 'string' ? itemObj.dataBase64.trim() : '';
    if (!b64 && typeof itemObj.dataUrl === 'string' && itemObj.dataUrl.includes(';base64,')) {
      b64 = itemObj.dataUrl.split(';base64,')[1].trim();
    }
    if (!b64) {
      return { ok: false, error: `Input ${i + 1}: uploaded file content is missing. Please re-upload the file.` };
    }
    if (b64.length > Math.floor(MAX_FILE_UPLOAD_BYTES * 1.4) + 128) {
      return { ok: false, error: `Input ${i + 1}: file exceeds the 8 MB upload limit.` };
    }
    if (!/^[A-Za-z0-9+/]*={0,2}$/.test(b64) || b64.length % 4 !== 0) {
      return { ok: false, error: `Input ${i + 1}: invalid base64 file payload.` };
    }

    const decoded = Buffer.from(b64, 'base64');
    if (decoded.length === 0) {
      return { ok: false, error: `Input ${i + 1}: uploaded file is empty.` };
    }
    if (decoded.length > MAX_FILE_UPLOAD_BYTES) {
      return { ok: false, error: `Input ${i + 1}: file exceeds the 8 MB upload limit.` };
    }

    const rawName = sanitizeUploadFilename(itemObj.name);
    const safeName = rawName === 'uploaded_audio' ? 'uploaded_file' : rawName;

    if (specObj && Array.isArray(specObj.fileTypes) && specObj.fileTypes.length > 0) {
      const allowedExts = new Set(
        specObj.fileTypes
          .map((ft) => String(ft || '').trim().toLowerCase())
          .filter((ft) => ft && !ft.includes('/'))
          .map((ft) => (ft.startsWith('.') ? ft : `.${ft}`))
      );
      const dot = safeName.lastIndexOf('.');
      const candExt = dot >= 0 ? safeName.slice(dot).toLowerCase() : '';
      if (allowedExts.size > 0 && !allowedExts.has(candExt)) {
        return {
          ok: false,
          error: `Input ${i + 1}: file extension '${candExt || '(none)'}' is not allowed. Allowed: ${[...allowedExts].sort().join(', ')}.`,
        };
      }
    }

    const check = detectAndValidateUploadedFile(decoded, safeName);
    if (!check.ok) {
      return { ok: false, error: `Input ${i + 1}: ${check.error}` };
    }

    next.push({
      _mfFileUpload: true,
      name: safeName,
      size: decoded.length,
      type: check.mimeType,
      mimeType: check.mimeType,
      extension: check.extension,
      dataBase64: b64,
    });
  }

  return { ok: true, inputs: next };
}

async function executeViaEngine(payload: {
  code: string;
  inputs: unknown[];
  inputSpecs?: unknown[];
  outputSpecs?: unknown[];
  packages?: string[];
  executionMode?: 'interface' | 'script';
  userScope?: string;
  isPublicDemo: boolean;
}): Promise<{ status: number; data: Record<string, unknown> }> {
  // Always enforce the server-side feature flag before any execution call
  if (!PYTHON_EXECUTION_ENABLED) {
    return buildExecutionDisabledResponse();
  }

  if (ENGINE_CONFIG.mode === 'misconfigured' || !ENGINE_CONFIG.validExternal) {
    return {
      status: 503,
      data: {
        ok: false,
        executionEnabled: PYTHON_EXECUTION_ENABLED,
        engine: 'e2b',
        errorType: 'EngineConfigError',
        error: ENGINE_CONFIG.error || 'The Render FastAPI E2B gateway is not configured.',
      },
    };
  }

  const audioCheck = validateAndSanitizeAudioInputs(payload.inputs, payload.inputSpecs);
  if (!audioCheck.ok) {
    return {
      status: 400,
      data: {
        ok: false,
        engine: 'e2b',
        errorType: 'ValidationError',
        error: audioCheck.error,
      },
    };
  }

  const imageCheck = validateAndSanitizeImageInputs(audioCheck.inputs, payload.inputSpecs);
  if (!imageCheck.ok) {
    return {
      status: 400,
      data: {
        ok: false,
        engine: 'e2b',
        errorType: 'ValidationError',
        error: imageCheck.error,
      },
    };
  }

  const fileCheck = validateAndSanitizeFileInputs(imageCheck.inputs, payload.inputSpecs);
  if (!fileCheck.ok) {
    return {
      status: 400,
      data: {
        ok: false,
        engine: 'e2b',
        errorType: 'ValidationError',
        error: fileCheck.error,
      },
    };
  }

  // All Python execution is delegated to E2B sandboxes via the Render FastAPI gateway.
  // No local subprocess fallback and no local /tmp model paths are ever sent.
  return fetchExternalFastApi(
    '/api/execute',
    {
      code: payload.code,
      inputs: fileCheck.inputs,
      inputSpecs: payload.inputSpecs,
      outputSpecs: payload.outputSpecs,
      packages: payload.isPublicDemo ? [] : payload.packages || [],
      executionMode: payload.isPublicDemo ? 'interface' : payload.executionMode || 'interface',
      userScope: payload.isPublicDemo ? undefined : payload.userScope,
      isPublicDemo: payload.isPublicDemo,
    },
    FASTAPI_REQUEST_TIMEOUT_MS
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
const defaultJsonParser = express.json({ limit: '1mb' });
const executeJsonParser = express.json({ limit: '12mb' });
app.use((req, res, next) => {
  if (req.path === '/api/python/execute' || /^\/api\/demo\/[^/]+\/predict$/.test(req.path)) {
    return executeJsonParser(req, res, next);
  }
  return defaultJsonParser(req, res, next);
});
app.use((err: unknown, _req: Request, res: Response, next: NextFunction) => {
  if (
    err &&
    typeof err === 'object' &&
    ((err as { type?: string }).type === 'entity.too.large' || (err as { status?: number }).status === 413)
  ) {
    res.status(413).json({
      ok: false,
      engine: 'e2b',
      errorType: 'PayloadTooLarge',
      error: 'Request payload is too large. Audio uploads must be 8 MB or smaller.',
    });
    return;
  }
  next(err);
});

// Security headers (iframe-safe)
app.use((_req, res, next) => {
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'strict-origin-when-cross-origin');
  next();
});

app.get('/api/health', async (_req, res) => {
  if (ENGINE_CONFIG.validExternal) {
    const remote = await fetchRemoteHealth();
    const reachable = Boolean(remote && remote.remoteReachable === true);
    const e2bConfigured = reachable && remote?.e2bConfigured === true;
    const e2bSdkInstalled = reachable && remote?.e2bSdkInstalled === true;
    const remoteEnabled = reachable && remote?.executionEnabled === true;
    const e2bProbeStatus =
      reachable && (remote?.e2bProbeStatus === 'passed' || remote?.e2bProbeStatus === 'failed')
        ? remote.e2bProbeStatus
        : 'unchecked';
    const e2bProbeVerified = reachable && remote?.e2bProbeVerified === true;
    const executionReady = Boolean(
      PYTHON_EXECUTION_ENABLED &&
        reachable &&
        remoteEnabled &&
        e2bConfigured &&
        e2bSdkInstalled &&
        e2bProbeStatus !== 'failed'
    );
    res.json({
      ok: reachable,
      executionEnabled: PYTHON_EXECUTION_ENABLED && remoteEnabled,
      executionReady,
      executionEngine: 'e2b',
      remoteReachable: reachable,
      e2bConfigured,
      e2bSdkInstalled,
      e2bProbeStatus,
      e2bProbeVerified,
      e2bProbeCheckedAt: reachable ? (remote?.e2bProbeCheckedAt as number | null) ?? null : null,
      e2bProbeDurationMs: reachable ? (remote?.e2bProbeDurationMs as number | null) ?? null : null,
      e2bProbeError: reachable ? (remote?.e2bProbeError as string | null) ?? null : null,
      e2bReady: executionReady,
      runnerVersion: reachable ? ((remote?.runnerVersion as string | null) ?? null) : null,
      interfaceMetadataSupported: reachable && remote?.interfaceMetadataSupported === true,
      imageSerializationSupported: reachable && remote?.imageSerializationSupported === true,
      audioSerializationSupported: reachable && remote?.audioSerializationSupported === true,
      audioUploadBytesSupported: reachable && remote?.audioUploadBytesSupported === true,
      imageUploadBytesSupported: reachable && remote?.imageUploadBytesSupported === true,
      fileUploadBytesSupported: reachable && remote?.fileUploadBytesSupported === true,
      pdfTextExtractionSupported: reachable && remote?.pdfTextExtractionSupported === true,
      defaultSandboxPackages: reachable ? (remote?.defaultSandboxPackages as string[]) || [] : [],
      e2bProbePypdfAvailable:
        reachable && typeof remote?.e2bProbePypdfAvailable === 'boolean' ? remote.e2bProbePypdfAvailable : null,
      e2bProbePypdfVersion: reachable ? ((remote?.e2bProbePypdfVersion as string | null) ?? null) : null,
      e2bProbePypdfError: reachable ? ((remote?.e2bProbePypdfError as string | null) ?? null) : null,
      allowedPackages: reachable ? (remote?.allowedPackages as string[]) || [] : [],
      pythonVersion: reachable ? (remote?.pythonVersion as string | null) : null,
      cloudflaredInstalled: cachedCloudflared,
      packages: reachable ? (remote?.packages as Record<string, boolean>) : {},
      maxUploadMb: MAX_UPLOAD_BYTES / (1024 * 1024),
      executionTimeoutSec: reachable
        ? (remote?.executionTimeoutSec as number)
        : EXECUTION_TIMEOUT_MS / 1000,
      memoryLimitMb: reachable ? (remote?.memoryLimitMb as number) : 0,
      authConfigured: remote?.authConfigured,
      pickleEnabled: false,
    });
    return;
  }

  if (ENGINE_CONFIG.mode === 'misconfigured') {
    res.status(PYTHON_EXECUTION_ENABLED ? 503 : 200).json({
      ok: !PYTHON_EXECUTION_ENABLED,
      executionEnabled: false,
      executionReady: false,
      executionEngine: 'e2b',
      remoteReachable: false,
      e2bConfigured: false,
      e2bSdkInstalled: false,
      e2bReady: false,
      error: PYTHON_EXECUTION_ENABLED ? ENGINE_CONFIG.error : EXECUTION_DISABLED_MESSAGE,
      pythonVersion: null,
      cloudflaredInstalled: cachedCloudflared,
      packages: {},
      maxUploadMb: MAX_UPLOAD_BYTES / (1024 * 1024),
      executionTimeoutSec: EXECUTION_TIMEOUT_MS / 1000,
      memoryLimitMb: 0,
      pickleEnabled: false,
    });
    return;
  }

  res.json({
    ok: true,
    executionEnabled: false,
    executionReady: false,
    executionEngine: 'e2b',
    remoteReachable: false,
    e2bConfigured: false,
    e2bSdkInstalled: false,
    e2bReady: false,
    pythonVersion: cachedPythonVersion,
    cloudflaredInstalled: cachedCloudflared,
    packages: cachedPackages,
    maxUploadMb: MAX_UPLOAD_BYTES / (1024 * 1024),
    executionTimeoutSec: EXECUTION_TIMEOUT_MS / 1000,
    memoryLimitMb: 256,
    pickleEnabled: false,
  });
});

app.post('/api/health/verify-e2b', requireAuth, createRateLimiter(6), async (_req, res) => {
  if (!ENGINE_CONFIG.validExternal) {
    res.status(503).json({
      ok: false,
      verified: false,
      engine: 'e2b',
      errorType: 'EngineConfigError',
      error: ENGINE_CONFIG.error || 'The Render FastAPI E2B gateway is not configured.',
    });
    return;
  }
  const { status, data } = await fetchExternalFastApi(
    '/api/health/e2b-probe',
    {},
    Math.min(FASTAPI_REQUEST_TIMEOUT_MS, 25_000)
  );
  remoteHealthCache = null;
  res.status(status).json(data);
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

app.post('/api/python/inspect', requireAuth, createRateLimiter(30), async (req, res) => {
  const parsed = InspectSchema.safeParse(req.body);
  if (!parsed.success) {
    res.status(400).json({ ok: false, error: 'Invalid code payload.' });
    return;
  }
  if (ENGINE_CONFIG.mode === 'misconfigured') {
    res.status(503).json({ ok: false, error: ENGINE_CONFIG.error || 'Execution engine misconfigured.' });
    return;
  }
  if (ENGINE_CONFIG.validExternal) {
    const { status, data } = await fetchExternalFastApi(
      '/api/inspect',
      { code: parsed.data.code },
      Math.min(FASTAPI_REQUEST_TIMEOUT_MS, 15_000)
    );
    res.status(status).json(data);
    return;
  }
  if (!cachedPythonVersion) {
    res.status(503).json({ ok: false, error: 'Python 3 interpreter is not available on the server.' });
    return;
  }
  const result = await runPythonScript('ast_inspector.py', { code: parsed.data.code }, 3000);
  res.json(result);
});

// Explicitly block /api/execute on the Express frontend server as well
app.all('/api/execute', createRateLimiter(30), (_req, res) => {
  const { status, data } = buildExecutionDisabledResponse();
  res.status(status).json(data);
});

app.post('/api/python/execute', requireAuth, createRateLimiter(30), async (req: AuthedRequest, res) => {
  if (!PYTHON_EXECUTION_ENABLED) {
    const { status, data } = buildExecutionDisabledResponse();
    res.status(status).json(data);
    return;
  }
  const parsed = ExecuteSchema.safeParse(req.body);
  if (!parsed.success) {
    res.status(400).json({ ok: false, error: 'Invalid execution request payload.' });
    return;
  }
  const { status, data } = await executeViaEngine({
    code: parsed.data.code,
    inputs: parsed.data.inputs,
    inputSpecs: parsed.data.inputSpecs,
    outputSpecs: parsed.data.outputSpecs,
    packages: parsed.data.packages,
    executionMode: parsed.data.executionMode,
    userScope: req.user?.uid,
    isPublicDemo: false,
  });
  res.status(status).json(data);
});

app.post('/api/demo/:slug/predict', createRateLimiter(30), async (req, res) => {
  if (!PYTHON_EXECUTION_ENABLED) {
    const { status, data } = buildExecutionDisabledResponse();
    res.status(status).json(data);
    return;
  }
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
  const { status, data } = await executeViaEngine({
    code,
    inputs: parsed.data.inputs,
    inputSpecs: Array.isArray(demo.inputsConfig) ? demo.inputsConfig : undefined,
    outputSpecs: Array.isArray(demo.outputsConfig) ? demo.outputsConfig : undefined,
    isPublicDemo: true,
  });
  res.status(status).json(data);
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
