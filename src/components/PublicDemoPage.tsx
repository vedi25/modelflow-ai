import React, { useEffect, useState } from 'react';
import { ArrowLeft, Code2, Globe, Lock } from 'lucide-react';
import { LiveDemoRunner } from './LiveDemoRunner';
import { getPublicDemo, logDemoVisit } from '../services/firestoreService';
import type { ExecutionResult, PublicDemoRecord } from '../types/modelflow';

interface PublicDemoPageProps {
  slug: string;
  onBack: () => void;
}

export function PublicDemoPage({ slug, onBack }: PublicDemoPageProps) {
  const [demo, setDemo] = useState<PublicDemoRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState('');
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<ExecutionResult | null>(null);
  const [executionEnabled, setExecutionEnabled] = useState<boolean>(false);

  useEffect(() => {
    let active = true;
    fetch('/api/health')
      .then((r) => r.json())
      .then((data: { executionEnabled?: boolean }) => {
        if (active) setExecutionEnabled(Boolean(data.executionEnabled));
      })
      .catch(() => {
        if (active) setExecutionEnabled(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setErrorMsg('');
    getPublicDemo(slug)
      .then((record) => {
        if (!active) return;
        if (!record) {
          setErrorMsg('This demo does not exist or public access has been disabled.');
          return;
        }
        if (record.expiresAt) {
          const exp = Date.parse(record.expiresAt);
          if (!Number.isNaN(exp) && exp < Date.now()) {
            setErrorMsg('This temporary demo link has expired.');
            return;
          }
        }
        setDemo(record);
        if (record.enabled && record.visibility === 'public') {
          logDemoVisit(record.slug, record.ownerId, 'view');
        }
      })
      .catch(() => {
        if (active) setErrorMsg('This demo is private or unavailable.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [slug]);

  const handleRun = async (inputs: unknown[]): Promise<ExecutionResult> => {
    setRunning(true);
    setResult(null);
    try {
      const resp = await fetch(`/api/demo/${encodeURIComponent(slug)}/predict`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ inputs }),
      });
      const data = (await resp.json()) as ExecutionResult;
      setResult(data);
      if (data.ok && demo && demo.enabled && demo.visibility === 'public') {
        logDemoVisit(demo.slug, demo.ownerId, 'prediction');
      }
      return data;
    } catch (err) {
      const fallback: ExecutionResult = {
        ok: false,
        errorType: 'NetworkError',
        error: err instanceof Error ? err.message : 'Unable to execute prediction.',
      };
      setResult(fallback);
      return fallback;
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-[#0B0F17] text-slate-900 dark:text-slate-100">
      <header className="h-16 px-6 border-b border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0E1420] flex items-center justify-between gap-4">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-2 text-sm font-medium text-slate-700 dark:text-slate-300 hover:text-indigo-600 dark:hover:text-indigo-400 whitespace-nowrap"
        >
          <ArrowLeft className="w-4 h-4" />
          ModelFlow AI
        </button>
        <div className="inline-flex items-center gap-1.5 text-xs text-slate-500">
          <Globe className="w-3.5 h-3.5 text-indigo-500" />
          <span className="font-mono truncate max-w-[220px]">/demo/{slug}</span>
        </div>
      </header>

      <main className="max-w-5xl mx-auto p-6 sm:p-10 space-y-6">
        {loading && (
          <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-8 space-y-3 animate-pulse">
            <div className="h-6 w-56 rounded bg-slate-200 dark:bg-slate-800" />
            <div className="h-4 w-96 max-w-full rounded bg-slate-200 dark:bg-slate-800" />
            <div className="h-48 w-full rounded bg-slate-200 dark:bg-slate-800" />
          </div>
        )}

        {!loading && errorMsg && (
          <div className="max-w-md mx-auto mt-12 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-8 text-center space-y-4">
            <Lock className="w-8 h-8 text-slate-400 mx-auto" />
            <h1 className="font-display text-lg font-semibold">Demo Unavailable</h1>
            <p className="text-sm text-slate-600 dark:text-slate-400">{errorMsg}</p>
            <button
              type="button"
              onClick={onBack}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-medium"
            >
              Return to ModelFlow AI
            </button>
          </div>
        )}

        {!loading && demo && (
          <>
            <div className="space-y-1.5">
              <div className="flex items-center gap-2 text-xs text-slate-500">
                <span>Published by {demo.ownerName || 'Developer'}</span>
                <span aria-hidden="true">·</span>
                <span>{demo.framework || 'Python SDK'}</span>
                {demo.expiresAt && (
                  <>
                    <span aria-hidden="true">·</span>
                    <span className="font-mono tabular-nums">
                      Expires {new Date(demo.expiresAt).toLocaleDateString()}
                    </span>
                  </>
                )}
              </div>
              <h1 className="font-display text-2xl sm:text-3xl font-bold tracking-tight">
                {demo.title}
              </h1>
              {demo.description && (
                <p className="text-sm text-slate-600 dark:text-slate-400 max-w-2xl">
                  {demo.description}
                </p>
              )}
            </div>

            {!executionEnabled && (
              <div
                role="status"
                className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-800 dark:text-amber-300"
              >
                Python execution is temporarily unavailable while secure execution infrastructure is being configured.
              </div>
            )}

            <LiveDemoRunner
              title={demo.title}
              description={demo.description}
              inputsConfig={demo.inputsConfig}
              outputsConfig={demo.outputsConfig}
              onRun={handleRun}
              running={running}
              result={result}
              executionDisabled={!executionEnabled}
              onResetResult={() => setResult(null)}
            />

            <footer className="pt-4 flex items-center justify-center gap-2 text-xs text-slate-500">
              <Code2 className="w-3.5 h-3.5 text-indigo-500" />
              <span>Powered by ModelFlow AI · Hosted Python Sandbox</span>
            </footer>
          </>
        )}
      </main>
    </div>
  );
}
