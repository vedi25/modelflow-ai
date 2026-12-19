import React, { useMemo, useState } from 'react';
import {
  Copy,
  ExternalLink,
  Pencil,
  Plus,
  Search,
  Trash2,
} from 'lucide-react';
import type { ProjectRecord } from '../types/modelflow';

interface ProjectsViewProps {
  projects: ProjectRecord[];
  onCreate: () => void;
  onOpen: (p: ProjectRecord) => void;
  onDuplicate: (p: ProjectRecord) => Promise<void>;
  onDelete: (p: ProjectRecord) => Promise<void>;
  onRename: (p: ProjectRecord, nextName: string) => Promise<void>;
  onOpenPublicDemo: (slug: string) => void;
}

export function ProjectsView({
  projects,
  onCreate,
  onOpen,
  onDuplicate,
  onDelete,
  onRename,
  onOpenPublicDemo,
}: ProjectsViewProps) {
  const [queryText, setQueryText] = useState('');
  const [filter, setFilter] = useState<'all' | 'published' | 'draft'>('all');
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const filtered = useMemo(() => {
    const q = queryText.trim().toLowerCase();
    return projects.filter((p) => {
      const mQ =
        !q ||
        p.name.toLowerCase().includes(q) ||
        p.description.toLowerCase().includes(q) ||
        p.category.toLowerCase().includes(q);
      const mF = filter === 'all' ? true : filter === 'published' ? p.isPublished : !p.isPublished;
      return mQ && mF;
    });
  }, [projects, queryText, filter]);

  const startRename = (p: ProjectRecord) => {
    setRenamingId(p.id);
    setRenameValue(p.name);
  };

  const commitRename = async (p: ProjectRecord) => {
    if (renameValue.trim() && renameValue.trim() !== p.name) {
      await onRename(p, renameValue.trim());
    }
    setRenamingId(null);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="font-display text-2xl font-bold tracking-tight">My Projects</h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Create, rename, duplicate, manage, and deploy your Python ML demo projects.
          </p>
        </div>
        <button
          type="button"
          onClick={onCreate}
          className="inline-flex items-center gap-2 h-10 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-medium transition-colors whitespace-nowrap shrink-0"
        >
          <Plus className="w-4 h-4" />
          New Project
        </button>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="relative flex-1 min-w-[220px] max-w-sm">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={queryText}
            onChange={(e) => setQueryText(e.target.value)}
            placeholder="Filter by name, category, or description..."
            className="w-full h-10 pl-9 pr-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>
        <div className="flex items-center gap-1 p-1 rounded-lg bg-slate-200/70 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
          {(['all', 'published', 'draft'] as const).map((f) => (
            <button
              key={f}
              type="button"
              onClick={() => setFilter(f)}
              className={`px-3 py-1 rounded-md text-xs font-medium capitalize transition-colors ${
                filter === f
                  ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-white shadow-sm'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white'
              }`}
            >
              {f}
            </button>
          ))}
        </div>
      </div>

      {filtered.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 dark:border-slate-700 p-12 text-center space-y-3">
          <p className="text-sm font-medium text-slate-700 dark:text-slate-300">No projects match your view.</p>
          <button
            type="button"
            onClick={onCreate}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium"
          >
            <Plus className="w-3.5 h-3.5" />
            Create Your First Project
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {filtered.map((p) => (
            <div
              key={p.id}
              className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 flex flex-col justify-between gap-4 hover:border-indigo-500/50 transition-colors"
            >
              <div className="space-y-2">
                <div className="flex items-start justify-between gap-2">
                  {renamingId === p.id ? (
                    <input
                      autoFocus
                      type="text"
                      value={renameValue}
                      onChange={(e) => setRenameValue(e.target.value)}
                      onBlur={() => commitRename(p)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') commitRename(p);
                        if (e.key === 'Escape') setRenamingId(null);
                      }}
                      className="flex-1 h-8 px-2 rounded border border-indigo-500 bg-slate-50 dark:bg-slate-900 text-sm font-semibold focus:outline-none"
                    />
                  ) : (
                    <button
                      type="button"
                      onClick={() => onOpen(p)}
                      className="font-display text-base font-semibold text-left text-slate-900 dark:text-white hover:text-indigo-600 dark:hover:text-indigo-400 truncate"
                    >
                      {p.name}
                    </button>
                  )}
                </div>

                <div className="text-xs text-slate-500 flex flex-wrap items-center gap-x-1.5">
                  <span>{p.category}</span>
                  <span aria-hidden="true">·</span>
                  <span>{p.framework}</span>
                  <span aria-hidden="true">·</span>
                  <span className={p.isPublished ? 'text-emerald-600 dark:text-emerald-400 font-medium' : ''}>
                    {p.isPublished ? 'Published' : 'Draft'}
                  </span>
                </div>

                <p className="text-xs text-slate-600 dark:text-slate-400 line-clamp-2 leading-relaxed">
                  {p.description || 'No description added yet.'}
                </p>
              </div>

              <div className="pt-3 border-t border-slate-200 dark:border-slate-800 flex items-center justify-between gap-2">
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => onOpen(p)}
                    className="px-3 py-1.5 rounded-md bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors"
                  >
                    Open Studio
                  </button>
                  {p.isPublished && p.publicSlug && (
                    <button
                      type="button"
                      onClick={() => onOpenPublicDemo(p.publicSlug!)}
                      className="p-1.5 rounded-md text-slate-500 hover:text-indigo-500 hover:bg-slate-100 dark:hover:bg-slate-800"
                      title="Open live public demo"
                      aria-label="Open live public demo"
                    >
                      <ExternalLink className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>

                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => startRename(p)}
                    className="p-1.5 rounded-md text-slate-500 hover:text-slate-900 dark:hover:text-white hover:bg-slate-100 dark:hover:bg-slate-800"
                    title="Rename project"
                    aria-label="Rename project"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => onDuplicate(p)}
                    className="p-1.5 rounded-md text-slate-500 hover:text-slate-900 dark:hover:text-white hover:bg-slate-100 dark:hover:bg-slate-800"
                    title="Duplicate project"
                    aria-label="Duplicate project"
                  >
                    <Copy className="w-3.5 h-3.5" />
                  </button>
                  {confirmDeleteId === p.id ? (
                    <button
                      type="button"
                      onClick={async () => {
                        await onDelete(p);
                        setConfirmDeleteId(null);
                      }}
                      className="px-2 py-1 rounded text-[11px] font-medium bg-rose-600 text-white hover:bg-rose-500"
                    >
                      Confirm
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteId(p.id)}
                      className="p-1.5 rounded-md text-slate-500 hover:text-rose-500 hover:bg-slate-100 dark:hover:bg-slate-800"
                      title="Delete project"
                      aria-label="Delete project"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
