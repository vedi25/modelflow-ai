import React, { useMemo, useState } from 'react';
import { Code2, Play } from 'lucide-react';
import { MODEL_TEMPLATES } from '../data/templates';
import type { TemplateDefinition } from '../types/modelflow';

interface TemplatesViewProps {
  onUseTemplate: (tpl: TemplateDefinition) => Promise<void>;
}

export function TemplatesView({ onUseTemplate }: TemplatesViewProps) {
  const [category, setCategory] = useState<string>('All');
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [creatingId, setCreatingId] = useState<string | null>(null);

  const categories = useMemo(
    () => ['All', ...Array.from(new Set(MODEL_TEMPLATES.map((t) => t.category)))],
    []
  );

  const filtered = useMemo(
    () => (category === 'All' ? MODEL_TEMPLATES : MODEL_TEMPLATES.filter((t) => t.category === category)),
    [category]
  );

  const handleUse = async (tpl: TemplateDefinition) => {
    setCreatingId(tpl.id);
    try {
      await onUseTemplate(tpl);
    } finally {
      setCreatingId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="font-display text-2xl font-bold tracking-tight">Templates Gallery</h1>
        <p className="text-sm text-slate-600 dark:text-slate-400">
          Start immediately with 10 executable Python ML templates. Every template runs live inside the isolated Python sandbox.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-1 p-1 rounded-lg bg-slate-200/70 dark:bg-slate-900 border border-slate-200 dark:border-slate-800 w-fit">
        {categories.map((cat) => (
          <button
            key={cat}
            type="button"
            onClick={() => setCategory(cat)}
            className={`px-3 py-1.5 rounded-md text-xs font-medium transition-colors whitespace-nowrap ${
              category === cat
                ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-white shadow-sm'
                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white'
            }`}
          >
            {cat}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {filtered.map((tpl) => {
          const isOpen = expandedId === tpl.id;
          return (
            <div
              key={tpl.id}
              className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 flex flex-col justify-between gap-4"
            >
              <div className="space-y-2.5">
                <div className="space-y-1">
                  <h2 className="font-display text-base font-semibold text-slate-900 dark:text-white">
                    {tpl.title}
                  </h2>
                  <p className="text-xs text-slate-500">
                    {tpl.category} · {tpl.framework} · {tpl.inputsConfig.length} inputs · {tpl.outputsConfig.length} outputs
                  </p>
                </div>

                <p className="text-sm text-slate-600 dark:text-slate-400 leading-relaxed">
                  {tpl.description}
                </p>

                <p className="text-xs text-slate-500 leading-relaxed">
                  {tpl.instructions}
                </p>

                {isOpen && (
                  <pre className="rounded-lg border border-slate-800 bg-[#0D1117] text-slate-200 p-3.5 text-xs font-mono overflow-x-auto max-h-64 leading-relaxed">
                    {tpl.pythonCode}
                  </pre>
                )}
              </div>

              <div className="pt-3 border-t border-slate-200 dark:border-slate-800 flex items-center justify-between gap-3">
                <button
                  type="button"
                  onClick={() => setExpandedId(isOpen ? null : tpl.id)}
                  className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-600 dark:text-slate-400 hover:text-indigo-600 dark:hover:text-indigo-400"
                >
                  <Code2 className="w-3.5 h-3.5" />
                  {isOpen ? 'Hide Python Code' : 'View Python Code'}
                </button>
                <button
                  type="button"
                  disabled={creatingId === tpl.id}
                  onClick={() => handleUse(tpl)}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors disabled:opacity-60 whitespace-nowrap"
                >
                  <Play className="w-3.5 h-3.5" />
                  {creatingId === tpl.id ? 'Creating...' : 'Use Template'}
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
