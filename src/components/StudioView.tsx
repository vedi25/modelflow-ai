import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  ArrowDown,
  ArrowUp,
  Check,
  Clock,
  Copy,
  Download,
  ExternalLink,
  FileCode2,
  Globe,
  History,
  Layers,
  Plus,
  Save,
  ScanSearch,
  Share2,
  Trash2,
  Upload,
} from 'lucide-react';
import { PythonCodeEditor } from './PythonCodeEditor';
import { LiveDemoRunner, resolveAudioOutput, resolveImageOutput } from './LiveDemoRunner';
import { getAuthBearerHeader } from '../lib/firebase';
import { executePythonCode } from '../services/executionService';
import {
  createRevision,
  generateSlug,
  listDemoVisits,
  listRevisions,
  publishDemoSnapshot,
  updateProjectContent,
  updateProjectModelMeta,
} from '../services/firestoreService';
import { useAuth } from '../contexts/AuthContext';
import type {
  ComponentConfig,
  DemoVisitEvent,
  ExecutionInterfaceSpec,
  ExecutionResult,
  InputComponentType,
  OutputComponentType,
  ProjectRecord,
  ProjectRevision,
  ServerHealthInfo,
  UploadedModelInfo,
} from '../types/modelflow';

const INPUT_TYPES: Array<{ value: InputComponentType; label: string; sdkName: string }> = [
  { value: 'textbox', label: 'Textbox', sdkName: 'mf.Textbox' },
  { value: 'number', label: 'Number', sdkName: 'mf.Number' },
  { value: 'slider', label: 'Slider', sdkName: 'mf.Slider' },
  { value: 'dropdown', label: 'Dropdown', sdkName: 'mf.Dropdown' },
  { value: 'checkbox', label: 'Checkbox', sdkName: 'mf.Checkbox' },
  { value: 'radio', label: 'Radio', sdkName: 'mf.Radio' },
  { value: 'file_upload', label: 'File Upload', sdkName: 'mf.FileUpload' },
  { value: 'image_upload', label: 'Image Upload', sdkName: 'mf.ImageUpload' },
  { value: 'audio_upload', label: 'Audio Upload', sdkName: 'mf.AudioUpload' },
  { value: 'date_picker', label: 'Date Picker', sdkName: 'mf.DatePicker' },
];

const OUTPUT_TYPES: Array<{ value: OutputComponentType; label: string; sdkName: string }> = [
  { value: 'text', label: 'Text', sdkName: 'mf.Text' },
  { value: 'number', label: 'Number', sdkName: 'mf.Number' },
  { value: 'image', label: 'Image', sdkName: 'mf.Image' },
  { value: 'audio', label: 'Audio', sdkName: 'mf.Audio' },
  { value: 'json', label: 'JSON', sdkName: 'mf.JSON' },
  { value: 'dataframe', label: 'DataFrame', sdkName: 'mf.DataFrame' },
  { value: 'label', label: 'Label', sdkName: 'mf.Label' },
  { value: 'plot', label: 'Plot', sdkName: 'mf.Plot' },
];

const ALLOWED_INPUT_TYPE_SET = new Set<string>(INPUT_TYPES.map((t) => t.value));
const ALLOWED_OUTPUT_TYPE_SET = new Set<string>(OUTPUT_TYPES.map((t) => t.value));

function sanitizeInterfaceSpec(raw?: ExecutionInterfaceSpec | null): ExecutionInterfaceSpec | null {
  if (!raw || !Array.isArray(raw.inputs) || !Array.isArray(raw.outputs)) return null;
  const inputs: ComponentConfig[] = [];
  raw.inputs.slice(0, 32).forEach((item, idx) => {
    if (!item || typeof item !== 'object') return;
    const t = String(item.type || '').toLowerCase();
    if (!ALLOWED_INPUT_TYPE_SET.has(t)) return;
    inputs.push({
      id: typeof item.id === 'string' && item.id ? item.id : `in_${idx + 1}`,
      type: t as InputComponentType,
      label: typeof item.label === 'string' && item.label ? item.label.slice(0, 120) : `Input ${idx + 1}`,
      placeholder: typeof item.placeholder === 'string' ? item.placeholder.slice(0, 200) : undefined,
      info: typeof item.info === 'string' ? item.info.slice(0, 300) : undefined,
      defaultValue:
        typeof item.defaultValue === 'string' ||
        typeof item.defaultValue === 'number' ||
        typeof item.defaultValue === 'boolean'
          ? item.defaultValue
          : undefined,
      min: typeof item.min === 'number' && Number.isFinite(item.min) ? item.min : undefined,
      max: typeof item.max === 'number' && Number.isFinite(item.max) ? item.max : undefined,
      step: typeof item.step === 'number' && Number.isFinite(item.step) ? item.step : undefined,
      lines: typeof item.lines === 'number' && Number.isFinite(item.lines) ? Math.max(1, Math.min(20, Math.round(item.lines))) : undefined,
      choices: Array.isArray(item.choices) ? item.choices.slice(0, 30).map((c) => String(c).slice(0, 80)) : undefined,
      fileTypes: Array.isArray(item.fileTypes) ? item.fileTypes.slice(0, 15).map((f) => String(f).slice(0, 20)) : undefined,
    });
  });

  const outputs: ComponentConfig[] = [];
  raw.outputs.slice(0, 16).forEach((item, idx) => {
    if (!item || typeof item !== 'object') return;
    let t = String(item.type || '').toLowerCase();
    if (t === 'textbox') t = 'text';
    if (!ALLOWED_OUTPUT_TYPE_SET.has(t)) return;
    outputs.push({
      id: typeof item.id === 'string' && item.id ? item.id : `out_${idx + 1}`,
      type: t as OutputComponentType,
      label: typeof item.label === 'string' && item.label ? item.label.slice(0, 120) : `Output ${idx + 1}`,
    });
  });

  if (inputs.length === 0 && outputs.length === 0) return null;
  return {
    title: typeof raw.title === 'string' ? raw.title.slice(0, 200) : undefined,
    description: typeof raw.description === 'string' ? raw.description.slice(0, 500) : undefined,
    launched: Boolean(raw.launched),
    inputs,
    outputs,
  };
}

type StudioTab = 'code' | 'components' | 'model' | 'share' | 'history';

interface StudioViewProps {
  project: ProjectRecord;
  health: ServerHealthInfo | null;
  onRefreshHealth?: () => Promise<void> | void;
  onProjectUpdated: (updated: ProjectRecord) => void;
  onOpenPublicDemo: (slug: string) => void;
}

export function StudioView({
  project,
  health,
  onRefreshHealth,
  onProjectUpdated,
  onOpenPublicDemo,
}: StudioViewProps) {
  const { user, profile } = useAuth();
  const [tab, setTab] = useState<StudioTab>('code');
  const [name, setName] = useState(project.name);
  const [description, setDescription] = useState(project.description);
  const [category, setCategory] = useState(project.category);
  const [framework, setFramework] = useState(project.framework);
  const [pythonCode, setPythonCode] = useState(project.pythonCode);
  const [inputsConfig, setInputsConfig] = useState<ComponentConfig[]>(project.inputsConfig);
  const [outputsConfig, setOutputsConfig] = useState<ComponentConfig[]>(project.outputsConfig);

  const [saving, setSaving] = useState(false);
  const [saveNotice, setSaveNotice] = useState('');
  const [inspectReport, setInspectReport] = useState<string>('');
  const [running, setRunning] = useState(false);
  const [execResult, setExecResult] = useState<ExecutionResult | null>(null);
  const [runningEditor, setRunningEditor] = useState(false);
  const [editorResult, setEditorResult] = useState<ExecutionResult | null>(null);
  const [launchedInterface, setLaunchedInterface] = useState<ExecutionInterfaceSpec | null>(null);
  const [verifyingE2B, setVerifyingE2B] = useState(false);
  const [verifyNotice, setVerifyNotice] = useState('');

  // Model uploads
  const [models, setModels] = useState<UploadedModelInfo[]>([]);
  const [uploadingModel, setUploadingModel] = useState(false);
  const [modelNotice, setModelNotice] = useState('');

  // Share & deploy
  const [slug, setSlug] = useState(project.publicSlug || generateSlug(project.name));
  const [enabled, setEnabled] = useState(project.isPublished);
  const [visibility, setVisibility] = useState<'public' | 'private'>('public');
  const [shareMode, setShareMode] = useState<'temporary' | 'permanent'>('temporary');
  const [expiresAt, setExpiresAt] = useState(() =>
    new Date(Date.now() + 72 * 3600 * 1000).toISOString().slice(0, 16)
  );
  const [publishing, setPublishing] = useState(false);
  const [shareNotice, setShareNotice] = useState('');
  const [copiedUrl, setCopiedUrl] = useState(false);
  const [visits, setVisits] = useState<DemoVisitEvent[]>([]);

  // History
  const [revisions, setRevisions] = useState<ProjectRevision[]>([]);

  useEffect(() => {
    setName(project.name);
    setDescription(project.description);
    setCategory(project.category);
    setFramework(project.framework);
    setPythonCode(project.pythonCode);
    setInputsConfig(project.inputsConfig);
    setOutputsConfig(project.outputsConfig);
    setSlug(project.publicSlug || generateSlug(project.name));
    setEnabled(project.isPublished);
    setExecResult(null);
    setEditorResult(null);
    setLaunchedInterface(null);
    setInspectReport('');
    setSaveNotice('');
    setShareNotice('');
  }, [project.id]);

  useEffect(() => {
    if (tab === 'model') {
      loadModels();
    } else if (tab === 'history') {
      listRevisions(project.id).then(setRevisions).catch(() => {});
    } else if (tab === 'share' && project.publicSlug) {
      listDemoVisits(project.publicSlug).then(setVisits).catch(() => {});
    }
  }, [tab, project.id, project.publicSlug]);

  const loadModels = async () => {
    try {
      const headers = await getAuthBearerHeader();
      const resp = await fetch(`/api/models/${encodeURIComponent(project.id)}`, { headers });
      const data = await resp.json();
      if (data.ok) setModels(data.models || []);
    } catch {
      // ignore
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setSaveNotice('');
    try {
      const nextStatus = project.isPublished ? 'published' : 'preview';
      await updateProjectContent(project.id, {
        name,
        description,
        category,
        framework,
        pythonCode,
        inputsConfig,
        outputsConfig,
        status: nextStatus,
      });
      if (user) {
        await createRevision(user.uid, project.id, `Saved edits (${new Date().toLocaleTimeString()})`, pythonCode);
      }
      onProjectUpdated({
        ...project,
        name,
        description,
        category,
        framework,
        pythonCode,
        inputsConfig,
        outputsConfig,
        status: nextStatus,
        updatedAt: new Date(),
      });
      setSaveNotice('Saved to Firestore');
      setTimeout(() => setSaveNotice(''), 2500);
    } catch (err) {
      setSaveNotice(err instanceof Error ? err.message : 'Save failed.');
    } finally {
      setSaving(false);
    }
  };

  const handleInspect = async () => {
    setInspectReport('Inspecting Python AST...');
    try {
      const authHeaders = await getAuthBearerHeader();
      const resp = await fetch('/api/python/inspect', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...authHeaders,
        },
        body: JSON.stringify({ code: pythonCode }),
      });
      const data = await resp.json();
      if (!data.ok) {
        setInspectReport(`Error: ${data.error}`);
        return;
      }
      const fnNames = (data.functions || []).map(
        (f: { name: string; parameters: Array<{ name: string }> }) =>
          `${f.name}(${f.parameters.map((p) => p.name).join(', ')})`
      );
      const iface = data.interface;
      const parts = [
        `Functions: ${fnNames.length ? fnNames.join(', ') : 'none detected'}`,
        `Imports: ${(data.imports || []).length ? data.imports.join(', ') : 'stdlib only'}`,
        iface
          ? `Interface bound to '${iface.fnName || '?'}' with ${iface.inputs?.length || 0} input(s) & ${iface.outputs?.length || 0} output(s).`
          : 'No mf.Interface(...) assignment found yet.',
      ];
      setInspectReport(parts.join(' · '));
    } catch {
      setInspectReport('Unable to inspect Python syntax right now.');
    }
  };

  const getExecutionDisabledReason = (): string => {
    if (!health) return 'Checking E2B sandbox backend status...';
    if (health.remoteReachable === false) {
      return 'The execution backend is currently unreachable or waking up. E2B execution will unlock once it responds healthy.';
    }
    if (!health.e2bSdkInstalled || !health.e2bConfigured) {
      return 'E2B sandbox is not yet configured on the deployed Render backend. Redeploy backend/ with E2B_API_KEY configured.';
    }
    if (health.e2bProbeStatus === 'failed') {
      return `E2B health probe failed: ${health.e2bProbeError || 'Unable to create a sandbox right now.'}`;
    }
    return 'E2B Python execution is currently disabled on the backend. Set PYTHON_EXECUTION_ENABLED=true once E2B verification passes.';
  };

  const handleRunEditorCode = async () => {
    if (health?.executionReady !== true) {
      setEditorResult({
        ok: false,
        engine: 'e2b',
        errorType: 'ExecutionUnavailable',
        error: getExecutionDisabledReason(),
      });
      return;
    }
    if (!pythonCode.trim()) {
      setEditorResult({
        ok: false,
        engine: 'e2b',
        errorType: 'ValidationError',
        error: 'Enter Python source code in the editor before clicking Run Code.',
      });
      return;
    }
    setRunningEditor(true);
    setEditorResult(null);
    try {
      const data = await executePythonCode({
        code: pythonCode,
        inputs: [],
        projectId: project.id,
        executionMode: 'script',
      });
      setEditorResult(data);
      if (data.ok && data.interface) {
        const cleanIface = sanitizeInterfaceSpec(data.interface);
        if (cleanIface) {
          setLaunchedInterface(cleanIface);
          setInputsConfig(cleanIface.inputs);
          setOutputsConfig(cleanIface.outputs);
          setExecResult(null);
        }
      }
    } finally {
      setRunningEditor(false);
    }
  };

  const handleRunPrediction = async (inputValues: unknown[]): Promise<ExecutionResult> => {
    setRunning(true);
    setExecResult(null);
    try {
      const data = await executePythonCode({
        code: pythonCode,
        inputs: inputValues,
        projectId: project.id,
        inputSpecs: inputsConfig,
        outputSpecs: outputsConfig,
        executionMode: 'interface',
      });
      setExecResult(data);
      return data;
    } finally {
      setRunning(false);
    }
  };

  const handleVerifyE2B = async () => {
    setVerifyingE2B(true);
    setVerifyNotice('');
    try {
      const authHeaders = await getAuthBearerHeader();
      const resp = await fetch('/api/health/verify-e2b', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...authHeaders,
        },
      });
      const rawText = await resp.text();
      let data: { ok?: boolean; verified?: boolean; durationMs?: number; error?: string } = {};
      try {
        data = JSON.parse(rawText);
      } catch {
        data = { ok: false, error: `Unexpected HTTP ${resp.status} response from backend.` };
      }
      if (resp.ok && data.ok && data.verified) {
        setVerifyNotice(`E2B sandbox smoke-test passed (${Math.round(data.durationMs || 0)} ms).`);
      } else {
        setVerifyNotice(data.error || 'E2B sandbox verification failed.');
      }
      await onRefreshHealth?.();
    } catch {
      setVerifyNotice('Unable to reach backend to verify E2B sandbox.');
    } finally {
      setVerifyingE2B(false);
    }
  };

  const addInput = () => {
    setInputsConfig((prev) => [
      ...prev,
      {
        id: `in_${Date.now()}`,
        type: 'textbox',
        label: `Input ${prev.length + 1}`,
        placeholder: 'Enter value...',
      },
    ]);
  };

  const addOutput = () => {
    setOutputsConfig((prev) => [
      ...prev,
      { id: `out_${Date.now()}`, type: 'text', label: `Output ${prev.length + 1}` },
    ]);
  };

  const moveItem = (
    list: ComponentConfig[],
    setter: React.Dispatch<React.SetStateAction<ComponentConfig[]>>,
    idx: number,
    dir: -1 | 1
  ) => {
    const target = idx + dir;
    if (target < 0 || target >= list.length) return;
    const copy = [...list];
    const [item] = copy.splice(idx, 1);
    copy.splice(target, 0, item);
    setter(copy);
  };

  const generatePythonFromComponents = () => {
    const paramNames = inputsConfig.map((c, i) => {
      const clean = c.label.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
      return clean || `arg_${i + 1}`;
    });
    const inLines = inputsConfig.map((c) => {
      if (c.type === 'slider') return `        mf.Slider(${c.min ?? 0}, ${c.max ?? 1}, value=${c.defaultValue ?? c.min ?? 0}, step=${c.step ?? 0.1}, label="${c.label}")`;
      if (c.type === 'number') return `        mf.Number(label="${c.label}", value=${c.defaultValue ?? 0})`;
      if (c.type === 'dropdown') return `        mf.Dropdown(${JSON.stringify(c.choices || ['Option A', 'Option B'])}, label="${c.label}")`;
      if (c.type === 'radio') return `        mf.Radio(${JSON.stringify(c.choices || ['Option A', 'Option B'])}, label="${c.label}")`;
      if (c.type === 'checkbox') return `        mf.Checkbox(label="${c.label}", value=${c.defaultValue ? 'True' : 'False'})`;
      if (c.type === 'image_upload') return `        mf.ImageUpload(label="${c.label}")`;
      if (c.type === 'audio_upload') return `        mf.AudioUpload(label="${c.label}")`;
      if (c.type === 'file_upload') return `        mf.FileUpload(label="${c.label}")`;
      if (c.type === 'date_picker') return `        mf.DatePicker(label="${c.label}")`;
      return `        mf.Textbox(label="${c.label}", lines=${c.lines ?? 1})`;
    });
    const outLines = outputsConfig.map((o) => {
      const map: Record<string, string> = {
        text: 'Text',
        number: 'Number',
        image: 'Image',
        audio: 'Audio',
        json: 'JSON',
        dataframe: 'DataFrame',
        label: 'Label',
        plot: 'Plot',
      };
      return `        mf.${map[o.type] || 'Text'}(label="${o.label}")`;
    });
    const retExpr =
      outputsConfig.length <= 1
        ? `f"Prediction from: {', '.join(str(x) for x in [${paramNames.join(', ')}])}"`
        : `(${outputsConfig.map((o) => `f"${o.label}: OK"`).join(', ')})`;

    const generated = `import modelflow as mf

def predict(${paramNames.join(', ')}):
    return ${retExpr}

app = mf.Interface(
    fn=predict,
    inputs=[
${inLines.join(',\n')}
    ],
    outputs=[
${outLines.join(',\n')}
    ],
    title="${name}",
)

app.launch(share=True)
`;
    setPythonCode(generated);
    setTab('code');
  };

  const handleModelUpload = async (file: File | null) => {
    if (!file) return;
    setUploadingModel(true);
    setModelNotice('');
    try {
      const formData = new FormData();
      formData.append('projectId', project.id);
      formData.append('model', file);
      const authHeaders = await getAuthBearerHeader();
      const resp = await fetch('/api/models/upload', {
        method: 'POST',
        headers: authHeaders,
        body: formData,
      });
      const data = await resp.json();
      if (!data.ok) {
        setModelNotice(data.error || 'Upload rejected.');
        return;
      }
      await updateProjectModelMeta(project.id, data.model);
      onProjectUpdated({
        ...project,
        modelFileName: data.model.originalName,
        modelFileSize: data.model.sizeBytes,
        modelFileExt: data.model.extension,
      });
      setModelNotice(`Uploaded ${data.model.originalName}: ${data.model.note}`);
      await loadModels();
    } catch (err) {
      setModelNotice(err instanceof Error ? err.message : 'Model upload failed.');
    } finally {
      setUploadingModel(false);
    }
  };

  const handleDeleteModel = async (modelId: string) => {
    try {
      const authHeaders = await getAuthBearerHeader();
      await fetch(`/api/models/${encodeURIComponent(project.id)}/${encodeURIComponent(modelId)}`, {
        method: 'DELETE',
        headers: authHeaders,
      });
      await loadModels();
    } catch {
      // ignore
    }
  };

  const handlePublish = async () => {
    if (!user) return;
    setPublishing(true);
    setShareNotice('');
    try {
      const cleanSlug = slug
        .toLowerCase()
        .replace(/[^a-z0-9_-]+/g, '-')
        .replace(/^-+|-+$/g, '')
        .slice(0, 64);
      if (cleanSlug.length < 3) {
        setShareNotice('Slug must be at least 3 characters (letters, numbers, hyphens).');
        setPublishing(false);
        return;
      }
      const nextProject: ProjectRecord = {
        ...project,
        name,
        description,
        category,
        framework,
        pythonCode,
        inputsConfig,
        outputsConfig,
      };
      // Save latest code first
      await updateProjectContent(project.id, {
        name,
        description,
        category,
        framework,
        pythonCode,
        inputsConfig,
        outputsConfig,
        status: enabled ? 'published' : 'disabled',
      });
      await publishDemoSnapshot(
        user.uid,
        profile?.displayName || user.displayName || 'Developer',
        nextProject,
        {
          slug: cleanSlug,
          enabled,
          visibility,
          shareMode,
          expiresAt: shareMode === 'temporary' && expiresAt ? new Date(expiresAt).toISOString() : '',
        }
      );
      setSlug(cleanSlug);
      onProjectUpdated({
        ...nextProject,
        publicSlug: cleanSlug,
        isPublished: enabled && visibility === 'public',
        status: enabled ? 'published' : 'disabled',
        updatedAt: new Date(),
      });
      setShareNotice(
        enabled && visibility === 'public'
          ? 'Demo published! Anyone with the live URL below can run it.'
          : 'Share settings updated. Public access is currently restricted.'
      );
    } catch (err) {
      setShareNotice(err instanceof Error ? err.message : 'Publishing failed.');
    } finally {
      setPublishing(false);
    }
  };

  const liveShareUrl = `${window.location.origin}/demo/${slug}`;

  const copyShareUrl = async () => {
    try {
      await navigator.clipboard.writeText(liveShareUrl);
      setCopiedUrl(true);
      setTimeout(() => setCopiedUrl(false), 1800);
    } catch {
      // ignore
    }
  };

  return (
    <div className="space-y-6">
      {/* Top Studio Metadata Bar */}
      <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 space-y-4">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="flex-1 grid grid-cols-1 md:grid-cols-2 gap-3">
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Project title"
              aria-label="Project title"
              className="h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 font-display font-semibold text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
            <input
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Short description of what this model predicts..."
              aria-label="Project description"
              className="h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <a
              href="/api/sdk/download"
              className="inline-flex items-center gap-1.5 h-10 px-3.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-xs font-medium transition-colors whitespace-nowrap"
            >
              <Download className="w-3.5 h-3.5" />
              Download SDK
            </a>
            <button
              type="button"
              onClick={handleInspect}
              className="inline-flex items-center gap-1.5 h-10 px-3.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-xs font-medium transition-colors whitespace-nowrap"
            >
              <ScanSearch className="w-3.5 h-3.5" />
              Inspect Code
            </button>
            <button
              type="button"
              onClick={handleSave}
              disabled={saving}
              className="inline-flex items-center gap-1.5 h-10 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors disabled:opacity-60 whitespace-nowrap"
            >
              <Save className="w-3.5 h-3.5" />
              {saving ? 'Saving...' : 'Save Project'}
            </button>
          </div>
        </div>

        {(saveNotice || inspectReport) && (
          <div className="text-xs text-slate-600 dark:text-slate-400 flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-200 dark:border-slate-800">
            <span>{inspectReport || ''}</span>
            {saveNotice && <span className="text-emerald-600 dark:text-emerald-400 font-medium">{saveNotice}</span>}
          </div>
        )}
      </div>

      {/* Studio Navigation Tabs */}
      <div className="flex flex-wrap items-center gap-1 p-1 rounded-lg bg-slate-200/70 dark:bg-slate-900 border border-slate-200 dark:border-slate-800 w-fit">
        {[
          { id: 'code', label: 'Python Code', icon: FileCode2 },
          { id: 'components', label: 'Components', icon: Layers },
          { id: 'model', label: 'Model File', icon: Upload },
          { id: 'share', label: 'Share & Deploy', icon: Share2 },
          { id: 'history', label: 'History', icon: History },
        ].map((t) => {
          const Icon = t.icon;
          const active = tab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id as StudioTab)}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium transition-colors whitespace-nowrap ${
                active
                  ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-white shadow-sm'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {t.label}
            </button>
          );
        })}
      </div>

      {/* E2B execution readiness status notice */}
      {health?.executionReady !== true && (
        <div
          role="status"
          className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-800 dark:text-amber-300 flex flex-wrap items-center justify-between gap-3"
        >
          <div className="space-y-1 min-w-0">
            <p>
              {!health
                ? 'Checking E2B sandbox backend status...'
                : health.remoteReachable === false
                ? 'The execution backend is currently unreachable or waking up. E2B execution will unlock once it responds healthy.'
                : !health.e2bSdkInstalled || !health.e2bConfigured
                ? 'E2B sandbox is not yet configured on the deployed Render backend. Push the updated backend/ code to GitHub, redeploy Render, and ensure E2B_API_KEY is set.'
                : health.e2bProbeStatus === 'failed'
                ? `E2B health probe failed: ${health.e2bProbeError || 'Unable to create a sandbox right now.'}`
                : 'E2B Python execution is currently disabled on the backend. Set PYTHON_EXECUTION_ENABLED=true once E2B verification passes.'}
            </p>
            {verifyNotice && <p className="font-medium">{verifyNotice}</p>}
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {onRefreshHealth && (
              <button
                type="button"
                onClick={() => onRefreshHealth()}
                className="px-2.5 py-1 rounded border border-amber-500/40 hover:bg-amber-500/15 text-[11px] font-medium transition-colors"
              >
                Refresh Status
              </button>
            )}
            <button
              type="button"
              onClick={handleVerifyE2B}
              disabled={verifyingE2B}
              className="px-2.5 py-1 rounded bg-amber-600 hover:bg-amber-500 text-white text-[11px] font-medium transition-colors disabled:opacity-60"
            >
              {verifyingE2B ? 'Verifying…' : 'Verify E2B'}
            </button>
          </div>
        </div>
      )}

      {/* Active Studio Panel */}
      {tab === 'code' && (
        <div className="space-y-3">
          <PythonCodeEditor
            value={pythonCode}
            onChange={setPythonCode}
            errorLine={editorResult?.line ?? execResult?.line}
            heightClass="h-[380px]"
            onRun={handleRunEditorCode}
            running={runningEditor}
            executionDisabled={health?.executionReady !== true}
            disabledReason={getExecutionDisabledReason()}
          />

          {(runningEditor || editorResult) && (
            <div
              data-testid="editor-output-panel"
              className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] overflow-hidden"
            >
              <div className="px-4 py-2.5 border-b border-slate-200 dark:border-slate-800 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-xs font-semibold text-slate-700 dark:text-slate-300">
                    Python Editor Output
                  </span>
                  {runningEditor && (
                    <span className="text-[11px] font-medium text-indigo-600 dark:text-indigo-400">
                      Running in E2B…
                    </span>
                  )}
                  {!runningEditor && editorResult?.ok && (
                    <span className="text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
                      Succeeded
                    </span>
                  )}
                  {!runningEditor && editorResult && !editorResult.ok && (
                    <span className="text-[11px] font-medium text-rose-600 dark:text-rose-400">
                      {editorResult.errorType === 'TimeoutError' || editorResult.errorType === 'EngineTimeout'
                        ? 'Timed Out'
                        : editorResult.errorType === 'SyntaxError'
                        ? 'Syntax Error'
                        : 'Failed'}
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-2.5">
                  {editorResult && (
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-mono text-slate-500 tabular-nums">
                      <span>{editorResult.engine === 'e2b' ? 'E2B Sandbox' : editorResult.engine || 'Engine'}</span>
                      {editorResult.durationMs !== undefined && (
                        <>
                          <span aria-hidden="true">·</span>
                          <Clock className="w-3 h-3" />
                          {editorResult.durationMs.toFixed(0)} ms
                        </>
                      )}
                    </span>
                  )}
                  {!runningEditor && editorResult && (
                    <button
                      type="button"
                      onClick={() => setEditorResult(null)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-200 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-[11px] text-slate-600 dark:text-slate-300 transition-colors"
                    >
                      <Trash2 className="w-3 h-3" />
                      Clear
                    </button>
                  )}
                </div>
              </div>

              <div className="p-4 space-y-3">
                {runningEditor && (
                  <div className="space-y-2 animate-pulse">
                    <div className="h-3.5 w-32 rounded bg-slate-200 dark:bg-slate-800" />
                    <div className="h-14 w-full rounded-lg bg-slate-200 dark:bg-slate-800" />
                  </div>
                )}

                {!runningEditor && editorResult && !editorResult.ok && (
                  <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-3.5 space-y-2">
                    <div className="flex items-center gap-2 text-rose-600 dark:text-rose-400 text-xs font-semibold">
                      <AlertCircle className="w-4 h-4 shrink-0" />
                      <span>
                        {editorResult.errorType || 'Execution Error'}
                        {editorResult.line ? ` (line ${editorResult.line})` : ''}
                      </span>
                    </div>
                    <p className="text-xs text-rose-700 dark:text-rose-300 break-words">
                      {editorResult.error}
                    </p>
                    {editorResult.traceback && (
                      <pre className="p-2.5 rounded bg-slate-950/90 text-rose-200 text-[11px] font-mono overflow-x-auto">
                        {editorResult.traceback}
                      </pre>
                    )}
                    {editorResult.stderr && (
                      <pre className="p-2.5 rounded bg-[#0D1117] text-amber-200 text-[11px] font-mono overflow-x-auto">
                        {editorResult.stderr}
                      </pre>
                    )}
                  </div>
                )}

                {!runningEditor && editorResult?.ok && (
                  <div className="space-y-3">
                    <pre className="rounded-lg bg-[#0D1117] text-slate-200 p-3 text-xs font-mono overflow-x-auto whitespace-pre-wrap leading-relaxed">
                      {editorResult.stdout ||
                        (editorResult.outputs?.[0]?.value !== undefined
                          ? typeof editorResult.outputs[0].value === 'string'
                            ? editorResult.outputs[0].value
                            : JSON.stringify(editorResult.outputs[0].value, null, 2)
                          : 'Code executed successfully (no output printed).')}
                    </pre>
                    {!editorResult.interface &&
                      /\b(?:mf|modelflow)\.Interface\s*\(/.test(pythonCode) && (
                        <div
                          data-testid="missing-interface-metadata-notice"
                          className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-800 dark:text-amber-200 flex items-start gap-2"
                        >
                          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-amber-600 dark:text-amber-400" />
                          <span>
                            {health?.interfaceMetadataSupported === true
                              ? 'Your script executed without returning interface metadata. Ensure mf.Interface(...) is called without raising an exception.'
                              : 'The connected execution backend did not return interface metadata (missing interfaceMetadataSupported on /health). Push and redeploy the latest backend/e2b_runner.py and backend/main.py to Render to enable automatic Live Preview rendering.'}
                          </span>
                        </div>
                      )}
                    {(editorResult.outputs || [])
                      .filter((o) => o.type === 'image')
                      .map((img, i) => {
                        const resolved = resolveImageOutput(img);
                        if (!resolved.src) return null;
                        const meta = [
                          resolved.mimeType ? resolved.mimeType.replace('image/', '').toUpperCase() : null,
                          resolved.width && resolved.height ? `${resolved.width} × ${resolved.height}` : null,
                          resolved.mode || null,
                        ]
                          .filter(Boolean)
                          .join(' · ');
                        return (
                          <div
                            key={i}
                            className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-100 dark:bg-slate-900 overflow-hidden"
                          >
                            <div className="p-2">
                              <img
                                src={resolved.src}
                                alt={img.label || `Plot ${i + 1}`}
                                referrerPolicy="no-referrer"
                                className="max-h-72 rounded-md mx-auto object-contain"
                              />
                            </div>
                            {meta && (
                              <div className="px-3 py-1.5 border-t border-slate-200 dark:border-slate-800 bg-white/70 dark:bg-slate-950/50 text-[11px] font-mono text-slate-500 dark:text-slate-400 tabular-nums">
                                {meta}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    {(editorResult.outputs || [])
                      .filter((o) => o.type === 'audio')
                      .map((aud, i) => {
                        const resolved = resolveAudioOutput(aud);
                        if (!resolved.src) return null;
                        const meta = [
                          resolved.mimeType ? resolved.mimeType.replace('audio/', '').toUpperCase() : null,
                          resolved.durationSec !== undefined ? `${resolved.durationSec.toFixed(1)}s` : null,
                          resolved.sampleRate ? `${resolved.sampleRate.toLocaleString()} Hz` : null,
                        ]
                          .filter(Boolean)
                          .join(' · ');
                        return (
                          <div
                            key={i}
                            className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/70 overflow-hidden"
                          >
                            <div className="p-3">
                              <audio controls preload="metadata" className="w-full" aria-label={aud.label || `Audio ${i + 1}`}>
                                <source src={resolved.src} type={resolved.mimeType || undefined} />
                              </audio>
                            </div>
                            {meta && (
                              <div className="px-3 py-1.5 border-t border-slate-200 dark:border-slate-800 bg-white/70 dark:bg-slate-950/50 text-[11px] font-mono text-slate-500 dark:text-slate-400 tabular-nums">
                                {meta}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    {editorResult.stderr && (
                      <div className="space-y-1">
                        <div className="text-[11px] font-mono text-amber-600 dark:text-amber-400">stderr</div>
                        <pre className="rounded-lg bg-[#0D1117] text-amber-200 p-3 text-xs font-mono overflow-x-auto">
                          {editorResult.stderr}
                        </pre>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {tab === 'components' && (
        <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="font-display text-base font-semibold">Interface Component Builder</h3>
              <p className="text-xs text-slate-500">
                Configure any of the 10 input and 8 output components, then sync directly to Python SDK code.
              </p>
            </div>
            <button
              type="button"
              onClick={generatePythonFromComponents}
              className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors whitespace-nowrap"
            >
              Generate Python Code
            </button>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {/* Inputs Config */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-700 dark:text-slate-300">
                  Input Components ({inputsConfig.length})
                </span>
                <button
                  type="button"
                  onClick={addInput}
                  className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 dark:text-indigo-400 hover:underline"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Add Input
                </button>
              </div>
              <div className="space-y-2.5">
                {inputsConfig.map((comp, idx) => (
                  <div
                    key={comp.id}
                    className="p-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/60 space-y-2"
                  >
                    <div className="flex items-center gap-2">
                      <select
                        value={comp.type}
                        onChange={(e) => {
                          const next = [...inputsConfig];
                          next[idx] = { ...comp, type: e.target.value as InputComponentType };
                          setInputsConfig(next);
                        }}
                        className="h-8 px-2 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-mono"
                      >
                        {INPUT_TYPES.map((t) => (
                          <option key={t.value} value={t.value}>{t.label}</option>
                        ))}
                      </select>
                      <input
                        type="text"
                        value={comp.label}
                        onChange={(e) => {
                          const next = [...inputsConfig];
                          next[idx] = { ...comp, label: e.target.value };
                          setInputsConfig(next);
                        }}
                        className="flex-1 h-8 px-2.5 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
                        placeholder="Label"
                      />
                      <button type="button" onClick={() => moveItem(inputsConfig, setInputsConfig, idx, -1)} className="p-1 text-slate-400 hover:text-slate-900 dark:hover:text-white" aria-label="Move up">
                        <ArrowUp className="w-3.5 h-3.5" />
                      </button>
                      <button type="button" onClick={() => moveItem(inputsConfig, setInputsConfig, idx, 1)} className="p-1 text-slate-400 hover:text-slate-900 dark:hover:text-white" aria-label="Move down">
                        <ArrowDown className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setInputsConfig((p) => p.filter((_, i) => i !== idx))}
                        className="p-1 text-slate-400 hover:text-rose-500"
                        aria-label="Remove input"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                    {(comp.type === 'dropdown' || comp.type === 'radio') && (
                      <input
                        type="text"
                        value={(comp.choices || []).join(', ')}
                        onChange={(e) => {
                          const next = [...inputsConfig];
                          next[idx] = {
                            ...comp,
                            choices: e.target.value.split(',').map((s) => s.trim()).filter(Boolean),
                          };
                          setInputsConfig(next);
                        }}
                        placeholder="Comma-separated choices"
                        className="w-full h-8 px-2.5 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
                      />
                    )}
                    {comp.type === 'slider' && (
                      <div className="grid grid-cols-3 gap-2">
                        <input
                          type="number"
                          value={comp.min ?? 0}
                          onChange={(e) => {
                            const next = [...inputsConfig];
                            next[idx] = { ...comp, min: Number(e.target.value) };
                            setInputsConfig(next);
                          }}
                          className="h-8 px-2 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-mono"
                          placeholder="Min"
                        />
                        <input
                          type="number"
                          value={comp.max ?? 1}
                          onChange={(e) => {
                            const next = [...inputsConfig];
                            next[idx] = { ...comp, max: Number(e.target.value) };
                            setInputsConfig(next);
                          }}
                          className="h-8 px-2 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-mono"
                          placeholder="Max"
                        />
                        <input
                          type="number"
                          step="0.05"
                          value={comp.step ?? 0.1}
                          onChange={(e) => {
                            const next = [...inputsConfig];
                            next[idx] = { ...comp, step: Number(e.target.value) };
                            setInputsConfig(next);
                          }}
                          className="h-8 px-2 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-mono"
                          placeholder="Step"
                        />
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>

            {/* Outputs Config */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-700 dark:text-slate-300">
                  Output Components ({outputsConfig.length})
                </span>
                <button
                  type="button"
                  onClick={addOutput}
                  className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 dark:text-indigo-400 hover:underline"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Add Output
                </button>
              </div>
              <div className="space-y-2.5">
                {outputsConfig.map((comp, idx) => (
                  <div
                    key={comp.id}
                    className="p-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/60 flex items-center gap-2"
                  >
                    <select
                      value={comp.type}
                      onChange={(e) => {
                        const next = [...outputsConfig];
                        next[idx] = { ...comp, type: e.target.value as OutputComponentType };
                        setOutputsConfig(next);
                      }}
                      className="h-8 px-2 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs font-mono"
                    >
                      {OUTPUT_TYPES.map((t) => (
                        <option key={t.value} value={t.value}>{t.label}</option>
                      ))}
                    </select>
                    <input
                      type="text"
                      value={comp.label}
                      onChange={(e) => {
                        const next = [...outputsConfig];
                        next[idx] = { ...comp, label: e.target.value };
                        setOutputsConfig(next);
                      }}
                      className="flex-1 h-8 px-2.5 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-xs"
                      placeholder="Label"
                    />
                    <button
                      type="button"
                      onClick={() => setOutputsConfig((p) => p.filter((_, i) => i !== idx))}
                      className="p-1 text-slate-400 hover:text-rose-500"
                      aria-label="Remove output"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {tab === 'model' && (
        <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 space-y-5">
          <div className="space-y-1">
            <h3 className="font-display text-base font-semibold">Upload & Connect ML Model Artifact</h3>
            <p className="text-xs text-slate-500">
              Supports <span className="font-mono">.pkl, .joblib, .h5, .keras, .onnx</span> up to {health?.maxUploadMb || 25} MB. Artifacts are stored in an isolated per-user server directory and never executed in the browser.
            </p>
          </div>

          <label className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900/50 hover:border-indigo-500 p-8 cursor-pointer transition-colors text-center">
            <Upload className="w-6 h-6 text-indigo-500" />
            <span className="text-sm font-medium text-slate-800 dark:text-slate-200">
              {uploadingModel ? 'Validating & uploading...' : 'Select a trained model file'}
            </span>
            <span className="text-xs text-slate-500">
              Header magic bytes and extension are verified server-side.
            </span>
            <input
              type="file"
              accept=".pkl,.joblib,.h5,.keras,.onnx"
              className="sr-only"
              disabled={uploadingModel}
              onChange={(e) => handleModelUpload(e.target.files?.[0] || null)}
            />
          </label>

          {modelNotice && (
            <div className="rounded-lg border border-indigo-500/30 bg-indigo-500/10 p-3.5 text-xs text-indigo-800 dark:text-indigo-200 leading-relaxed">
              {modelNotice}
            </div>
          )}

          {models.length > 0 && (
            <div className="space-y-2">
              <div className="text-xs font-semibold text-slate-600 dark:text-slate-400">Uploaded Artifacts</div>
              <div className="divide-y divide-slate-200 dark:divide-slate-800 rounded-lg border border-slate-200 dark:border-slate-800">
                {models.map((m) => (
                  <div key={m.modelId} className="p-3.5 flex items-start justify-between gap-3">
                    <div className="space-y-1 min-w-0">
                      <p className="text-sm font-medium font-mono truncate">{m.originalName}</p>
                      <p className="text-xs text-slate-500 tabular-nums">
                        {(m.sizeBytes / 1024).toFixed(1)} KB · Requires {m.requiredLibrary} ·{' '}
                        {m.installed ? 'Runtime available' : 'Local SDK runtime required'}
                      </p>
                      <p className="text-xs text-slate-600 dark:text-slate-400">{m.note}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleDeleteModel(m.modelId)}
                      className="p-1.5 text-slate-400 hover:text-rose-500 shrink-0"
                      aria-label="Delete model artifact"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="pt-2 border-t border-slate-200 dark:border-slate-800 space-y-2">
            <div className="text-xs font-semibold text-slate-600 dark:text-slate-400">Host Container Python Packages</div>
            <div className="flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-slate-500 font-mono">
              {Object.entries(health?.packages || {}).map(([pkg, avail]) => (
                <span key={pkg} className={avail ? 'text-emerald-600 dark:text-emerald-400' : ''}>
                  {pkg}: {avail ? 'installed' : 'local SDK'}
                </span>
              ))}
            </div>
          </div>
        </div>
      )}

      {tab === 'share' && (
        <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 space-y-5">
          <div className="space-y-1">
            <h3 className="font-display text-base font-semibold">Public Sharing & Deployment</h3>
            <p className="text-xs text-slate-500">
              Publish a real database-backed interactive demo hosted directly by this server, or use <code className="font-mono">cloudflared</code> locally for CLI tunnels.
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-700 dark:text-slate-300">Public Slug</label>
              <input
                type="text"
                value={slug}
                onChange={(e) => setSlug(e.target.value)}
                className="w-full h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 font-mono text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-700 dark:text-slate-300">Visibility</label>
              <select
                value={visibility}
                onChange={(e) => setVisibility(e.target.value as 'public' | 'private')}
                className="w-full h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                <option value="public">Public (anyone with the link)</option>
                <option value="private">Private (owner only)</option>
              </select>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-700 dark:text-slate-300">Share Mode</label>
              <select
                value={shareMode}
                onChange={(e) => setShareMode(e.target.value as 'temporary' | 'permanent')}
                className="w-full h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                <option value="temporary">Temporary (expiring link)</option>
                <option value="permanent">Permanent link</option>
              </select>
            </div>

            {shareMode === 'temporary' && (
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-700 dark:text-slate-300">Expiration Time</label>
                <input
                  type="datetime-local"
                  value={expiresAt}
                  onChange={(e) => setExpiresAt(e.target.value)}
                  className="w-full h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 font-mono text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
            )}
          </div>

          <label className="inline-flex items-center gap-2.5 text-sm text-slate-700 dark:text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
              className="w-4 h-4 accent-indigo-600"
            />
            <span>Enable public demo access</span>
          </label>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={handlePublish}
              disabled={publishing}
              className="inline-flex items-center gap-2 h-10 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors disabled:opacity-60"
            >
              <Globe className="w-4 h-4" />
              {publishing ? 'Publishing...' : project.isPublished ? 'Update Published Demo' : 'Publish Live Demo'}
            </button>

            {project.publicSlug && (
              <button
                type="button"
                onClick={() => onOpenPublicDemo(project.publicSlug!)}
                className="inline-flex items-center gap-1.5 h-10 px-4 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-xs font-medium transition-colors"
              >
                <ExternalLink className="w-3.5 h-3.5" />
                Open Demo Page
              </button>
            )}
          </div>

          {shareNotice && (
            <p className="text-xs text-indigo-600 dark:text-indigo-400 font-medium">{shareNotice}</p>
          )}

          {/* Share URL Box */}
          <div className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/70 p-3.5 flex items-center justify-between gap-3">
            <span className="font-mono text-xs text-slate-700 dark:text-slate-300 truncate">{liveShareUrl}</span>
            <button
              type="button"
              onClick={copyShareUrl}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-slate-200 dark:bg-slate-800 hover:bg-slate-300 dark:hover:bg-slate-700 text-xs font-medium shrink-0"
            >
              {copiedUrl ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
              {copiedUrl ? 'Copied' : 'Copy Link'}
            </button>
          </div>

          {/* Honest Cloudflare Tunnel Note */}
          <div className="pt-3 border-t border-slate-200 dark:border-slate-800 space-y-2 text-xs text-slate-600 dark:text-slate-400">
            <p className="font-medium text-slate-800 dark:text-slate-200">
              External Local Tunnel (Cloudflare Tunnel): {health?.cloudflaredInstalled ? 'Available' : 'Not installed in host container'}
            </p>
            <p>
              Hosted links above serve directly from this running server URL (never simulated external domains). To expose a local workstation model running native PyTorch or TensorFlow, download the SDK and run:
            </p>
            <pre className="rounded-lg bg-[#0D1117] text-slate-200 p-3 font-mono text-[11px] overflow-x-auto">
              cloudflared tunnel --url http://127.0.0.1:7860
            </pre>
          </div>

          {/* Visitor Analytics */}
          <div className="pt-3 border-t border-slate-200 dark:border-slate-800 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-slate-700 dark:text-slate-300">Recorded Visitor Events</span>
              <span className="font-mono text-slate-500 tabular-nums">{visits.length} events</span>
            </div>
            {visits.length === 0 ? (
              <p className="text-xs text-slate-500">No visits logged for this slug yet.</p>
            ) : (
              <div className="max-h-40 overflow-y-auto divide-y divide-slate-200 dark:divide-slate-800 rounded-lg border border-slate-200 dark:border-slate-800">
                {visits.slice(0, 20).map((v) => (
                  <div key={v.id} className="px-3 py-2 flex items-center justify-between text-xs">
                    <span className="font-medium text-slate-700 dark:text-slate-300">
                      {v.eventType === 'prediction' ? 'Prediction executed' : 'Demo page viewed'}
                      <span className="text-slate-400 font-normal"> · {v.referrer}</span>
                    </span>
                    <span className="font-mono text-[11px] text-slate-500 tabular-nums">
                      {v.createdAt ? v.createdAt.toLocaleString() : '—'}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {tab === 'history' && (
        <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 space-y-3">
          <h3 className="font-display text-base font-semibold">Saved Project History</h3>
          {revisions.length === 0 ? (
            <p className="text-xs text-slate-500">Save your project to create version snapshots.</p>
          ) : (
            <div className="divide-y divide-slate-200 dark:divide-slate-800">
              {revisions.map((rev) => (
                <div key={rev.id} className="py-3 flex items-center justify-between gap-4">
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-slate-800 dark:text-slate-200 truncate">{rev.summary}</p>
                    <p className="text-xs text-slate-500 font-mono tabular-nums">
                      {rev.createdAt ? rev.createdAt.toLocaleString() : '—'} · {rev.pythonCode.split('\n').length} lines
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setPythonCode(rev.pythonCode);
                      setTab('code');
                    }}
                    className="px-3 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-xs font-medium shrink-0"
                  >
                    Restore Code
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Always-accessible Live Demo Preview */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <h3 className="font-display text-sm font-semibold text-slate-700 dark:text-slate-300">
            Live Preview (E2B Isolated Python Sandbox)
          </h3>
          <span className="text-xs text-slate-500">
            {health?.executionReady ? 'E2B sandbox ready' : 'E2B sandbox offline'} · Publish in Share & Deploy for a public URL
          </span>
        </div>
        <LiveDemoRunner
          title={launchedInterface?.title || name || 'Untitled Demo'}
          description={launchedInterface?.description || description}
          inputsConfig={inputsConfig}
          outputsConfig={outputsConfig}
          onRun={handleRunPrediction}
          running={running}
          result={execResult}
          executionDisabled={health?.executionReady !== true}
          disabledMessage={
            !health
              ? 'Checking E2B sandbox backend status...'
              : health.remoteReachable === false
              ? 'The execution backend is currently unreachable or waking up. E2B execution will unlock once it responds healthy.'
              : !health.e2bSdkInstalled || !health.e2bConfigured
              ? 'E2B sandbox is not yet configured on the deployed Render backend. Redeploy backend/ with E2B_API_KEY configured.'
              : health.e2bProbeStatus === 'failed'
              ? `E2B health probe failed: ${health.e2bProbeError || 'Unable to create a sandbox right now.'}`
              : 'E2B Python execution is currently disabled on the backend. Set PYTHON_EXECUTION_ENABLED=true once E2B verification passes.'
          }
          onResetResult={() => setExecResult(null)}
        />
      </div>
    </div>
  );
}
