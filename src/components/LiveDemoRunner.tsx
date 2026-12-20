import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  Clock,
  FileUp,
  Image as ImageIcon,
  Mic,
  Play,
  RotateCcw,
  Trash2,
} from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type {
  ComponentConfig,
  ExecutionOutputItem,
  ExecutionResult,
} from '../types/modelflow';

interface LiveDemoRunnerProps {
  title: string;
  description?: string;
  inputsConfig: ComponentConfig[];
  outputsConfig: ComponentConfig[];
  onRun: (inputValues: unknown[]) => Promise<ExecutionResult>;
  running?: boolean;
  result?: ExecutionResult | null;
  onResetResult?: () => void;
  executionDisabled?: boolean;
  disabledMessage?: string;
}

function getInitialValue(comp: ComponentConfig): unknown {
  if (comp.defaultValue !== undefined) return comp.defaultValue;
  switch (comp.type) {
    case 'number':
      return comp.min ?? 0;
    case 'slider':
      return comp.min ?? 0;
    case 'checkbox':
      return false;
    case 'dropdown':
    case 'radio':
      return comp.choices?.[0] ?? '';
    case 'date_picker':
      return new Date().toISOString().slice(0, 10);
    case 'file_upload':
    case 'image_upload':
    case 'audio_upload':
      return null;
    default:
      return '';
  }
}

function isSafeMediaUrl(val: string): boolean {
  return (
    val.startsWith('https://') ||
    val.startsWith('http://') ||
    val.startsWith('data:image/') ||
    val.startsWith('data:audio/') ||
    val.startsWith('/')
  );
}

const SAFE_IMAGE_DATA_URL_RE = /^data:(image\/(?:png|jpeg|jpg|gif|webp));base64,[A-Za-z0-9+/=]+$/i;
const INTERNAL_FS_PATH_RE = /^(?:\/(?:tmp|var|home|root|app|usr|etc|opt|proc|sys|mnt|data)\/|[A-Za-z]:\\)/;

export interface ResolvedImageOutput {
  src: string | null;
  mimeType?: string;
  width?: number;
  height?: number;
  mode?: string;
  sizeBytes?: number;
  error?: string;
}

export function isSafeImageUrl(val: string): boolean {
  const s = val.trim();
  if (s.startsWith('https://') || s.startsWith('http://')) return true;
  return SAFE_IMAGE_DATA_URL_RE.test(s);
}

function formatImageBytes(bytes?: number): string | null {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return null;
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function resolveImageOutput(item: ExecutionOutputItem): ResolvedImageOutput {
  const rawVal = item.value;
  let metaSource: Record<string, unknown> = item as unknown as Record<string, unknown>;
  let candidate: string | null = null;

  if (rawVal && typeof rawVal === 'object' && !Array.isArray(rawVal)) {
    const obj = rawVal as Record<string, unknown>;
    metaSource = { ...metaSource, ...obj };
    const nested = obj.dataUrl ?? obj.url ?? obj.value;
    if (typeof nested === 'string') candidate = nested.trim();
  } else if (typeof rawVal === 'string') {
    candidate = rawVal.trim();
  }

  let src: string | null = null;
  let mimeFromUrl: string | undefined;
  let error = typeof metaSource.error === 'string' && metaSource.error.trim()
    ? metaSource.error.trim()
    : undefined;

  if (candidate) {
    const dataMatch = candidate.match(SAFE_IMAGE_DATA_URL_RE);
    if (dataMatch) {
      src = candidate;
      const rawMime = dataMatch[1].toLowerCase();
      mimeFromUrl = rawMime === 'image/jpg' ? 'image/jpeg' : rawMime;
    } else if (candidate.startsWith('https://') || candidate.startsWith('http://')) {
      src = candidate;
    } else if (candidate.startsWith('<PIL.')) {
      error =
        'The backend returned an unserialized PIL Image object. Redeploy the latest backend/e2b_runner.py to Render to enable PNG serialization.';
    } else if (INTERNAL_FS_PATH_RE.test(candidate)) {
      error = 'Local filesystem image paths cannot be rendered directly. Return a PIL Image object or image bytes.';
    } else if (!error) {
      error = 'Unsupported image output format. Return a PIL Image object, PNG/JPEG/GIF/WebP bytes, or an image URL.';
    }
  }

  const rawMime = typeof metaSource.mimeType === 'string' ? metaSource.mimeType.trim().toLowerCase() : mimeFromUrl;
  const mimeType = rawMime === 'image/jpg' ? 'image/jpeg' : rawMime;
  const width =
    typeof metaSource.width === 'number' && Number.isFinite(metaSource.width) && metaSource.width > 0
      ? Math.round(metaSource.width)
      : undefined;
  const height =
    typeof metaSource.height === 'number' && Number.isFinite(metaSource.height) && metaSource.height > 0
      ? Math.round(metaSource.height)
      : undefined;
  const mode = typeof metaSource.mode === 'string' && metaSource.mode.trim() ? metaSource.mode.trim() : undefined;
  const sizeBytes =
    typeof metaSource.sizeBytes === 'number' && Number.isFinite(metaSource.sizeBytes) && metaSource.sizeBytes >= 0
      ? Math.round(metaSource.sizeBytes)
      : undefined;

  return {
    src,
    mimeType,
    width,
    height,
    mode,
    sizeBytes,
    error: src ? undefined : error || 'No renderable image returned.',
  };
}

function ImageOutputView({ item }: { item: ExecutionOutputItem }) {
  const resolved = resolveImageOutput(item);
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    setLoadFailed(false);
  }, [resolved.src]);

  if (!resolved.src || loadFailed) {
    return (
      <div
        data-testid="image-output-error"
        className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3.5 text-xs text-amber-800 dark:text-amber-200 flex items-start gap-2"
      >
        <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-amber-600 dark:text-amber-400" />
        <span>
          {loadFailed
            ? 'Image data could not be decoded by the browser.'
            : resolved.error || 'No renderable image returned.'}
        </span>
      </div>
    );
  }

  const metaParts: string[] = [];
  if (resolved.mimeType) metaParts.push(resolved.mimeType.replace('image/', '').toUpperCase());
  if (resolved.width && resolved.height) metaParts.push(`${resolved.width} × ${resolved.height}`);
  if (resolved.mode) metaParts.push(resolved.mode);
  const formattedSize = formatImageBytes(resolved.sizeBytes);
  if (formattedSize) metaParts.push(formattedSize);

  return (
    <div
      data-testid="image-output-container"
      className="rounded-lg border border-slate-200 dark:border-slate-800 overflow-hidden bg-slate-100 dark:bg-slate-900"
    >
      <div className="p-2 flex items-center justify-center">
        <img
          src={resolved.src}
          alt={item.label || 'Image output'}
          referrerPolicy="no-referrer"
          onError={() => setLoadFailed(true)}
          className="max-h-80 max-w-full rounded-md mx-auto object-contain"
        />
      </div>
      {metaParts.length > 0 && (
        <div
          data-testid="image-output-metadata"
          className="px-3 py-1.5 border-t border-slate-200 dark:border-slate-800 bg-white/70 dark:bg-slate-950/50 text-[11px] font-mono text-slate-500 dark:text-slate-400 tabular-nums"
        >
          {metaParts.join(' · ')}
        </div>
      )}
    </div>
  );
}

function OutputRenderer({ item }: { item: ExecutionOutputItem }) {
  if (item.type === 'text') {
    return (
      <div className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/70 p-3.5 text-sm text-slate-900 dark:text-slate-100 whitespace-pre-wrap leading-relaxed">
        {String(item.value ?? '')}
      </div>
    );
  }

  if (item.type === 'number') {
    const raw = item.value;
    const formatted =
      typeof raw === 'number'
        ? raw.toLocaleString(undefined, { maximumFractionDigits: 4 })
        : String(raw ?? '0');
    return (
      <div className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/70 p-4">
        <span className="font-mono text-2xl font-semibold text-indigo-600 dark:text-indigo-400 tabular-nums">
          {formatted}
        </span>
      </div>
    );
  }

  if (item.type === 'json') {
    return (
      <pre className="rounded-lg border border-slate-200 dark:border-slate-800 bg-[#0D1117] text-slate-200 p-3.5 text-xs font-mono overflow-x-auto leading-relaxed">
        {JSON.stringify(item.value, null, 2)}
      </pre>
    );
  }

  if (item.type === 'label') {
    const data = (item.value || {}) as { label?: string; confidences?: Record<string, number> };
    const entries = Object.entries(data.confidences || {}).sort((a, b) => b[1] - a[1]);
    return (
      <div className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/70 p-4 space-y-3">
        <div className="flex items-baseline justify-between gap-2">
          <span className="font-display text-lg font-semibold text-slate-900 dark:text-white">
            {data.label || 'Result'}
          </span>
          {entries[0] && (
            <span className="font-mono text-xs text-indigo-600 dark:text-indigo-400 tabular-nums">
              {(entries[0][1] * 100).toFixed(1)}%
            </span>
          )}
        </div>
        {entries.length > 0 && (
          <div className="space-y-2">
            {entries.slice(0, 10).map(([lbl, score]) => {
              const pct = Math.max(0, Math.min(100, Number(score) * 100));
              return (
                <div key={lbl} className="space-y-1">
                  <div className="flex justify-between text-xs text-slate-600 dark:text-slate-400">
                    <span className="truncate pr-2">{lbl}</span>
                    <span className="font-mono tabular-nums">{pct.toFixed(1)}%</span>
                  </div>
                  <div className="h-2 w-full rounded-full bg-slate-200 dark:bg-slate-800 overflow-hidden">
                    <div
                      className="h-full rounded-full bg-indigo-600 dark:bg-indigo-500 transition-all duration-300"
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    );
  }

  if (item.type === 'dataframe') {
    const df = (item.value || { columns: [], rows: [] }) as {
      columns: string[];
      rows: unknown[][];
    };
    return (
      <div className="rounded-lg border border-slate-200 dark:border-slate-800 overflow-x-auto">
        <table className="w-full text-left text-xs border-collapse">
          <thead className="bg-slate-100 dark:bg-slate-800/80 text-slate-700 dark:text-slate-300">
            <tr>
              {(df.columns || []).map((col, idx) => (
                <th key={idx} className="px-3 py-2 font-semibold whitespace-nowrap border-b border-slate-200 dark:border-slate-700">
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200 dark:divide-slate-800 bg-white dark:bg-slate-900/50">
            {(df.rows || []).map((row, rIdx) => (
              <tr key={rIdx} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                {row.map((cell, cIdx) => (
                  <td
                    key={cIdx}
                    className={`px-3 py-2 text-slate-700 dark:text-slate-300 whitespace-nowrap ${
                      typeof cell === 'number' ? 'font-mono tabular-nums' : ''
                    }`}
                  >
                    {cell === null || cell === undefined ? '—' : String(cell)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  if (item.type === 'plot') {
    const plotVal = (item.value || {}) as {
      title?: string;
      points?: Array<{ label: string; value: number }>;
    };
    if (Array.isArray(plotVal.points) && plotVal.points.length > 0) {
      return (
        <div className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/70 p-4 space-y-2">
          {plotVal.title && (
            <p className="text-xs font-medium text-slate-600 dark:text-slate-400">{plotVal.title}</p>
          )}
          <div className="h-52 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={plotVal.points} margin={{ top: 8, right: 8, left: -16, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" />
                <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#94A3B8' }} />
                <YAxis tick={{ fontSize: 11, fill: '#94A3B8' }} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: '#0F172A',
                    borderColor: '#334155',
                    borderRadius: '8px',
                    fontSize: '12px',
                    color: '#F1F5F9',
                  }}
                />
                <Bar dataKey="value" fill="#6366F1" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      );
    }
    return (
      <pre className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/70 p-3 text-xs font-mono overflow-x-auto">
        {JSON.stringify(item.value, null, 2)}
      </pre>
    );
  }

  if (item.type === 'image') {
    return <ImageOutputView item={item} />;
  }

  if (item.type === 'audio') {
    const src = typeof item.value === 'string' && isSafeMediaUrl(item.value) ? item.value : '';
    return src ? (
      <audio controls src={src} className="w-full" />
    ) : (
      <div className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/70 p-4 text-xs text-slate-500">
        Audio output: {String(item.value ?? 'No audio returned')}
      </div>
    );
  }

  return (
    <pre className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900/70 p-3 text-xs font-mono overflow-x-auto">
      {JSON.stringify(item.value, null, 2)}
    </pre>
  );
}

export function LiveDemoRunner({
  title,
  description,
  inputsConfig,
  outputsConfig,
  onRun,
  running = false,
  result,
  onResetResult,
  executionDisabled = false,
  disabledMessage = 'E2B Python execution is not ready yet. Configure E2B_API_KEY and enable PYTHON_EXECUTION_ENABLED on the FastAPI backend.',
}: LiveDemoRunnerProps) {
  const [values, setValues] = useState<unknown[]>(() => inputsConfig.map(getInitialValue));
  const [localPreviews, setLocalPreviews] = useState<Record<number, string>>({});

  useEffect(() => {
    setValues(inputsConfig.map(getInitialValue));
    setLocalPreviews({});
  }, [inputsConfig]);

  const updateValue = (idx: number, val: unknown) => {
    setValues((prev) => {
      const next = [...prev];
      next[idx] = val;
      return next;
    });
  };

  const handleFileChange = (idx: number, file: File | null, isImage = false) => {
    if (!file) {
      updateValue(idx, null);
      setLocalPreviews((p) => {
        const next = { ...p };
        delete next[idx];
        return next;
      });
      return;
    }
    updateValue(idx, {
      name: file.name,
      size: file.size,
      type: file.type || 'application/octet-stream',
    });
    if (isImage) {
      const reader = new FileReader();
      reader.onload = () => {
        if (typeof reader.result === 'string') {
          setLocalPreviews((p) => ({ ...p, [idx]: reader.result as string }));
        }
      };
      reader.readAsDataURL(file);
    }
  };

  const handleReset = () => {
    setValues(inputsConfig.map(getInitialValue));
    setLocalPreviews({});
    onResetResult?.();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    await onRun(values);
  };

  return (
    <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] overflow-hidden">
      <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 space-y-1">
        <h3 className="font-display text-lg font-semibold text-slate-900 dark:text-white">{title || 'Interactive Demo'}</h3>
        {description && (
          <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">{description}</p>
        )}
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 divide-y xl:divide-y-0 xl:divide-x divide-slate-200 dark:divide-slate-800">
        {/* Inputs Pane */}
        <form onSubmit={handleSubmit} className="p-5 space-y-4">
          <div className="text-xs font-semibold text-slate-500 dark:text-slate-400">Inputs</div>

          {inputsConfig.length === 0 ? (
            <p className="text-sm text-slate-500 py-6">
              No input components configured yet. Add inputs from the Components tab or inside your Python <code className="font-mono">mf.Interface</code>.
            </p>
          ) : (
            <div className="space-y-4">
              {inputsConfig.map((comp, idx) => {
                const val = values[idx];
                return (
                  <div key={comp.id || idx} className="space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <label className="text-xs font-medium text-slate-700 dark:text-slate-300">
                        {comp.label}
                      </label>
                      {comp.type === 'slider' && (
                        <span className="text-xs font-mono text-indigo-600 dark:text-indigo-400 tabular-nums">
                          {Number(val ?? comp.min ?? 0)}
                        </span>
                      )}
                    </div>

                    {comp.type === 'textbox' && (comp.lines && comp.lines > 1 ? (
                      <textarea
                        rows={Math.min(8, comp.lines)}
                        value={String(val ?? '')}
                        placeholder={comp.placeholder || `Enter ${comp.label.toLowerCase()}...`}
                        onChange={(e) => updateValue(idx, e.target.value)}
                        className="w-full px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    ) : (
                      <input
                        type="text"
                        value={String(val ?? '')}
                        placeholder={comp.placeholder || `Enter ${comp.label.toLowerCase()}...`}
                        onChange={(e) => updateValue(idx, e.target.value)}
                        className="w-full h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    ))}

                    {comp.type === 'number' && (
                      <input
                        type="number"
                        min={comp.min}
                        max={comp.max}
                        step={comp.step ?? 'any'}
                        value={String(val ?? 0)}
                        onChange={(e) => updateValue(idx, e.target.value === '' ? '' : Number(e.target.value))}
                        className="w-full h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-sm font-mono tabular-nums focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    )}

                    {comp.type === 'slider' && (
                      <div className="space-y-1">
                        <input
                          type="range"
                          min={comp.min ?? 0}
                          max={comp.max ?? 1}
                          step={comp.step ?? 0.1}
                          value={Number(val ?? comp.min ?? 0)}
                          onChange={(e) => updateValue(idx, Number(e.target.value))}
                          className="w-full accent-indigo-600 cursor-pointer"
                        />
                        <div className="flex justify-between text-[11px] font-mono text-slate-400 tabular-nums">
                          <span>{comp.min ?? 0}</span>
                          <span>{comp.max ?? 1}</span>
                        </div>
                      </div>
                    )}

                    {comp.type === 'dropdown' && (
                      <select
                        value={String(val ?? '')}
                        onChange={(e) => updateValue(idx, e.target.value)}
                        className="w-full h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      >
                        {(comp.choices || ['Option A', 'Option B']).map((opt) => (
                          <option key={opt} value={opt}>{opt}</option>
                        ))}
                      </select>
                    )}

                    {comp.type === 'checkbox' && (
                      <label className="inline-flex items-center gap-2.5 text-sm text-slate-700 dark:text-slate-300 cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={Boolean(val)}
                          onChange={(e) => updateValue(idx, e.target.checked)}
                          className="w-4 h-4 rounded border-slate-300 text-indigo-600 accent-indigo-600"
                        />
                        <span>{Boolean(val) ? 'Enabled' : 'Disabled'}</span>
                      </label>
                    )}

                    {comp.type === 'radio' && (
                      <div className="flex flex-wrap gap-2">
                        {(comp.choices || ['A', 'B']).map((opt) => {
                          const selected = String(val) === opt;
                          return (
                            <button
                              key={opt}
                              type="button"
                              onClick={() => updateValue(idx, opt)}
                              className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
                                selected
                                  ? 'bg-indigo-600 border-indigo-600 text-white'
                                  : 'bg-slate-50 dark:bg-slate-900 border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:border-indigo-400'
                              }`}
                            >
                              {opt}
                            </button>
                          );
                        })}
                      </div>
                    )}

                    {comp.type === 'date_picker' && (
                      <input
                        type="date"
                        value={String(val ?? '')}
                        onChange={(e) => updateValue(idx, e.target.value)}
                        className="w-full h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                    )}

                    {(comp.type === 'file_upload' || comp.type === 'image_upload' || comp.type === 'audio_upload') && (
                      <div className="space-y-2">
                        <label className="flex flex-col items-center justify-center gap-1.5 rounded-lg border border-dashed border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900/60 hover:border-indigo-500 px-4 py-4 cursor-pointer transition-colors text-center">
                          {comp.type === 'image_upload' ? (
                            <ImageIcon className="w-4 h-4 text-indigo-500" />
                          ) : comp.type === 'audio_upload' ? (
                            <Mic className="w-4 h-4 text-indigo-500" />
                          ) : (
                            <FileUp className="w-4 h-4 text-indigo-500" />
                          )}
                          <span className="text-xs text-slate-600 dark:text-slate-400">
                            {val && typeof val === 'object'
                              ? (val as { name?: string }).name
                              : `Choose ${comp.type === 'image_upload' ? 'image' : comp.type === 'audio_upload' ? 'audio' : 'file'}`}
                          </span>
                          <input
                            type="file"
                            className="sr-only"
                            accept={
                              comp.type === 'image_upload'
                                ? 'image/*'
                                : comp.type === 'audio_upload'
                                ? 'audio/*'
                                : comp.fileTypes?.join(',')
                            }
                            onChange={(e) => handleFileChange(idx, e.target.files?.[0] || null, comp.type === 'image_upload')}
                          />
                        </label>
                        {localPreviews[idx] && (
                          <img
                            src={localPreviews[idx]}
                            alt="Uploaded preview"
                            className="max-h-36 rounded-lg border border-slate-200 dark:border-slate-800 object-contain"
                          />
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          <div className="flex items-center gap-2.5 pt-2">
            <button
              type="submit"
              disabled={running || executionDisabled}
              className="flex-1 inline-flex items-center justify-center gap-2 h-10 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-medium transition-colors disabled:opacity-60 disabled:cursor-not-allowed whitespace-nowrap"
            >
              <Play className="w-4 h-4" />
              {executionDisabled
                ? 'E2B Sandbox Not Ready'
                : running
                ? 'Running in E2B...'
                : 'Run Prediction'}
            </button>
            <button
              type="button"
              onClick={handleReset}
              className="inline-flex items-center justify-center gap-1.5 h-10 px-3.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-300 text-sm transition-colors whitespace-nowrap"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              Reset
            </button>
          </div>
        </form>

        {/* Outputs Pane */}
        <div className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold text-slate-500 dark:text-slate-400">Outputs</span>
              {running && (
                <span className="text-[11px] font-medium text-indigo-600 dark:text-indigo-400">
                  Running…
                </span>
              )}
              {!running && result?.ok && (
                <span className="text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
                  Succeeded
                </span>
              )}
              {!running && result && !result.ok && (
                <span className="text-[11px] font-medium text-rose-600 dark:text-rose-400">
                  {result.errorType === 'TimeoutError' || result.errorType === 'EngineTimeout'
                    ? 'Timed Out'
                    : result.errorType === 'SyntaxError'
                    ? 'Syntax Error'
                    : result.errorType === 'NetworkError' || result.errorType === 'EngineConnectionError'
                    ? 'Network Error'
                    : 'Failed'}
                </span>
              )}
            </div>
            <div className="flex items-center gap-2.5">
              {(result?.durationMs !== undefined || result?.engine) && (
                <span className="inline-flex items-center gap-1.5 text-[11px] font-mono text-slate-500 tabular-nums">
                  {result?.engine && (
                    <span>
                      {result.engine === 'e2b'
                        ? 'E2B Sandbox'
                        : result.engine === 'fastapi-engine'
                        ? 'FastAPI Engine'
                        : 'Python Sandbox'}
                    </span>
                  )}
                  {result?.engine && result?.durationMs !== undefined && <span aria-hidden="true">·</span>}
                  {result?.durationMs !== undefined && (
                    <>
                      <Clock className="w-3 h-3" />
                      {result.durationMs.toFixed(0)} ms
                    </>
                  )}
                </span>
              )}
              {result && !running && onResetResult && (
                <button
                  type="button"
                  onClick={onResetResult}
                  className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-200 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-[11px] text-slate-600 dark:text-slate-300 transition-colors"
                  title="Clear execution output"
                >
                  <Trash2 className="w-3 h-3" />
                  Clear
                </button>
              )}
            </div>
          </div>

          {!result && !running && (
            <div className="rounded-lg border border-dashed border-slate-200 dark:border-slate-800 p-8 text-center space-y-1.5">
              <p className="text-sm font-medium text-slate-600 dark:text-slate-300">
                {executionDisabled ? 'E2B execution unavailable' : 'Ready to run'}
              </p>
              <p className="text-xs text-slate-500">
                {executionDisabled
                  ? disabledMessage
                  : 'Adjust the inputs and click Run Prediction to execute Python in an isolated E2B sandbox.'}
              </p>
            </div>
          )}

          {running && (
            <div className="space-y-3 animate-pulse">
              <div className="h-4 w-28 rounded bg-slate-200 dark:bg-slate-800" />
              <div className="h-24 w-full rounded-lg bg-slate-200 dark:bg-slate-800" />
            </div>
          )}

          {result && !result.ok && !running && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-4 space-y-2">
              <div className="flex items-center gap-2 text-rose-600 dark:text-rose-400 text-sm font-semibold">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>
                  {result.errorType || 'Execution Error'}
                  {result.line ? ` (line ${result.line})` : ''}
                </span>
              </div>
              <p className="text-xs text-rose-700 dark:text-rose-300 leading-relaxed break-words">
                {result.error}
              </p>
              {(result.errorType === 'TimeoutError' || result.errorType === 'EngineTimeout') && (
                <p className="text-[11px] text-rose-600/90 dark:text-rose-300/90">
                  Tip: Simplify heavy loops or reduce input size so execution finishes inside the sandbox timeout limit.
                </p>
              )}
              {(result.errorType === 'NetworkError' || result.errorType === 'EngineConnectionError') && (
                <p className="text-[11px] text-rose-600/90 dark:text-rose-300/90">
                  Tip: Check your network connection or wait a few seconds if the Render backend is waking from sleep.
                </p>
              )}
              {result.traceback && (
                <pre className="mt-2 p-2.5 rounded bg-slate-950/90 text-rose-200 text-[11px] font-mono overflow-x-auto leading-relaxed">
                  {result.traceback}
                </pre>
              )}
              {result.stdout && (
                <div className="space-y-1 pt-2 border-t border-rose-500/20">
                  <div className="text-[11px] font-mono text-rose-600 dark:text-rose-300">stdout</div>
                  <pre className="rounded-lg bg-[#0D1117] text-slate-300 p-2.5 text-[11px] font-mono overflow-x-auto">
                    {result.stdout}
                  </pre>
                </div>
              )}
              {result.stderr && (
                <div className="space-y-1 pt-2 border-t border-rose-500/20">
                  <div className="text-[11px] font-mono text-rose-600 dark:text-rose-300">stderr</div>
                  <pre className="rounded-lg bg-[#0D1117] text-amber-200 p-2.5 text-[11px] font-mono overflow-x-auto">
                    {result.stderr}
                  </pre>
                </div>
              )}
            </div>
          )}

          {result?.ok && !running && (
            <div className="space-y-4">
              {(result.outputs || []).map((out, idx) => (
                <div key={idx} className="space-y-1.5">
                  <div className="text-xs font-medium text-slate-600 dark:text-slate-400">
                    {out.label || outputsConfig[idx]?.label || `Output ${idx + 1}`}
                  </div>
                  <OutputRenderer item={out} />
                </div>
              ))}
              {result.stdout && (
                <div className="space-y-1 pt-2 border-t border-slate-200 dark:border-slate-800">
                  <div className="text-[11px] font-mono text-slate-500">stdout</div>
                  <pre className="rounded-lg bg-[#0D1117] text-slate-300 p-3 text-xs font-mono overflow-x-auto">
                    {result.stdout}
                  </pre>
                </div>
              )}
              {result.stderr && (
                <div className="space-y-1 pt-2 border-t border-slate-200 dark:border-slate-800">
                  <div className="text-[11px] font-mono text-amber-600 dark:text-amber-400">stderr</div>
                  <pre className="rounded-lg bg-[#0D1117] text-amber-200 p-3 text-xs font-mono overflow-x-auto">
                    {result.stderr}
                  </pre>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
