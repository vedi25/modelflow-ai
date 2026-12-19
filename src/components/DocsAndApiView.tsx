import React, { useState } from 'react';
import { Check, Copy, Download } from 'lucide-react';
import { API_ENDPOINTS, DOC_SECTIONS } from '../data/docsData';

function CopyBlock({ code }: { code: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      // ignore
    }
  };
  return (
    <div className="relative rounded-lg border border-slate-800 bg-[#0D1117] text-slate-200 overflow-hidden">
      <button
        type="button"
        onClick={copy}
        className="absolute right-2.5 top-2.5 inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[11px] text-slate-200 transition-colors"
      >
        {copied ? <Check className="w-3 h-3 text-emerald-400" /> : <Copy className="w-3 h-3" />}
        {copied ? 'Copied' : 'Copy'}
      </button>
      <pre className="p-4 pr-20 text-xs font-mono overflow-x-auto leading-relaxed">{code}</pre>
    </div>
  );
}

export function DocsView() {
  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div className="space-y-1">
          <h1 className="font-display text-2xl font-bold tracking-tight">Documentation</h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Learn how to build, validate, upload, and deploy ML interfaces using the <code className="font-mono">modelflow</code> Python SDK.
          </p>
        </div>
        <a
          href="/api/sdk/download"
          className="inline-flex items-center gap-2 h-10 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors whitespace-nowrap shrink-0"
        >
          <Download className="w-4 h-4" />
          Download SDK (.zip)
        </a>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        <nav className="lg:col-span-3 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-4 space-y-1 lg:sticky lg:top-20">
          <p className="px-2 pb-2 text-xs font-semibold text-slate-500">On this page</p>
          {DOC_SECTIONS.map((s) => (
            <a
              key={s.id}
              href={`#doc-${s.id}`}
              className="block px-2 py-1.5 rounded-md text-xs text-slate-600 dark:text-slate-400 hover:text-indigo-600 dark:hover:text-indigo-400 hover:bg-slate-100 dark:hover:bg-slate-800/60 transition-colors"
            >
              {s.title}
            </a>
          ))}
        </nav>

        <div className="lg:col-span-9 space-y-6">
          {DOC_SECTIONS.map((section) => (
            <section
              key={section.id}
              id={`doc-${section.id}`}
              className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-6 space-y-4 scroll-mt-20"
            >
              <div className="space-y-1">
                <h2 className="font-display text-lg font-semibold text-slate-900 dark:text-white">
                  {section.title}
                </h2>
                <p className="text-xs text-slate-500">{section.summary}</p>
              </div>
              <div className="space-y-2.5 text-sm text-slate-700 dark:text-slate-300 leading-relaxed max-w-[75ch]">
                {section.paragraphs.map((p, idx) => (
                  <p key={idx}>{p}</p>
                ))}
              </div>
              {section.code && <CopyBlock code={section.code} />}
            </section>
          ))}
        </div>
      </div>
    </div>
  );
}

export function ApiReferenceView() {
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="font-display text-2xl font-bold tracking-tight">API Reference</h1>
        <p className="text-sm text-slate-600 dark:text-slate-400">
          REST endpoints backing the ModelFlow AI Python execution sandbox, model upload inspector, and public demo runner.
        </p>
      </div>

      <div className="space-y-4">
        {API_ENDPOINTS.map((ep) => (
          <div
            key={`${ep.method}-${ep.path}`}
            className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2.5 font-mono text-sm">
                <span className="font-semibold text-indigo-600 dark:text-indigo-400">{ep.method}</span>
                <span className="text-slate-900 dark:text-white">{ep.path}</span>
              </div>
              <span className="text-xs text-slate-500">Auth: {ep.auth}</span>
            </div>
            <p className="text-sm text-slate-600 dark:text-slate-400 leading-relaxed">{ep.description}</p>
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
              {ep.exampleBody && (
                <div className="space-y-1">
                  <span className="text-[11px] font-mono text-slate-500">Request body</span>
                  <CopyBlock code={ep.exampleBody} />
                </div>
              )}
              <div className={`space-y-1 ${ep.exampleBody ? '' : 'lg:col-span-2'}`}>
                <span className="text-[11px] font-mono text-slate-500">Response</span>
                <CopyBlock code={ep.exampleResponse} />
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
