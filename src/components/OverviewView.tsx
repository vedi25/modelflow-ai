import React, { useMemo, useState } from 'react';
import {
  ArrowRight,
  Download,
  ExternalLink,
  Plus,
  Search,
} from 'lucide-react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { ProjectRecord, PublicDemoRecord } from '../types/modelflow';
import { useAuth } from '../contexts/AuthContext';

const PIPELINE_VISUAL = '/src/assets/images/sdk_pipeline_visual_1797667870105.jpg';

interface OverviewViewProps {
  projects: ProjectRecord[];
  publicDemos: PublicDemoRecord[];
  totalVisits: number;
  loading: boolean;
  onQuickCreate: () => void;
  onOpenProject: (project: ProjectRecord) => void;
  onOpenTemplates: () => void;
  onOpenPublicDemo: (slug: string) => void;
}

export function OverviewView({
  projects,
  publicDemos,
  totalVisits,
  loading,
  onQuickCreate,
  onOpenProject,
  onOpenTemplates,
  onOpenPublicDemo,
}: OverviewViewProps) {
  const { profile, user } = useAuth();
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'published' | 'draft'>('all');

  const activeDemosCount = useMemo(
    () => publicDemos.filter((d) => d.enabled && d.visibility === 'public').length,
    [publicDemos]
  );

  const filteredProjects = useMemo(() => {
    const q = search.trim().toLowerCase();
    return projects.filter((p) => {
      const matchesQuery =
        !q ||
        p.name.toLowerCase().includes(q) ||
        p.framework.toLowerCase().includes(q) ||
        p.category.toLowerCase().includes(q);
      const matchesStatus =
        statusFilter === 'all'
          ? true
          : statusFilter === 'published'
          ? p.isPublished
          : !p.isPublished;
      return matchesQuery && matchesStatus;
    });
  }, [projects, search, statusFilter]);

  const activitySeries = useMemo(() => {
    const days: Array<{ day: string; updates: number; published: number }> = [];
    const now = new Date();
    for (let i = 6; i >= 0; i--) {
      const d = new Date(now);
      d.setDate(now.getDate() - i);
      const label = d.toLocaleDateString(undefined, { weekday: 'short' });
      const dayKey = d.toISOString().slice(0, 10);
      const updates = projects.filter(
        (p) => p.updatedAt && p.updatedAt.toISOString().slice(0, 10) === dayKey
      ).length;
      const published = publicDemos.filter(
        (p) => p.createdAt && p.createdAt.toISOString().slice(0, 10) === dayKey
      ).length;
      days.push({ day: label, updates, published });
    }
    return days;
  }, [projects, publicDemos]);

  const firstName = (profile?.displayName || user?.displayName || 'Developer').split(' ')[0];

  return (
    <div className="space-y-8">
      {/* Editorial Welcome Split */}
      <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] overflow-hidden grid grid-cols-1 lg:grid-cols-12 items-stretch">
        <div className="lg:col-span-7 p-6 lg:p-8 flex flex-col justify-between gap-6">
          <div className="space-y-2.5">
            <h1 className="font-display text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-white" style={{ textWrap: 'balance' }}>
              Welcome back, {firstName}
            </h1>
            <p className="text-sm text-slate-600 dark:text-slate-400 max-w-xl leading-relaxed">
              Write Python functions, connect trained ML models, preview interfaces live, and publish real shareable links without writing frontend code.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={onQuickCreate}
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-medium transition-colors whitespace-nowrap"
            >
              <Plus className="w-4 h-4" />
              Create New Demo
            </button>
            <button
              type="button"
              onClick={onOpenTemplates}
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-sm font-medium transition-colors whitespace-nowrap"
            >
              Browse Templates
              <ArrowRight className="w-4 h-4" />
            </button>
            <a
              href="/api/sdk/download"
              className="inline-flex items-center gap-1.5 px-3 py-2.5 text-sm font-medium text-slate-600 dark:text-slate-400 hover:text-indigo-600 dark:hover:text-indigo-400 transition-colors whitespace-nowrap"
            >
              <Download className="w-4 h-4" />
              modelflow SDK
            </a>
          </div>
        </div>

        <div className="lg:col-span-5 relative min-h-[180px] bg-slate-950 overflow-hidden">
          <img
            src={PIPELINE_VISUAL}
            alt="ModelFlow structured Python to web interface pipeline"
            referrerPolicy="no-referrer"
            className="w-full h-full object-cover"
          />
          <div className="absolute inset-0 bg-gradient-to-l from-transparent to-black/25 pointer-events-none" />
        </div>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {[
          { label: 'Total Projects', value: projects.length, detail: 'Stored in Firestore' },
          { label: 'Active Demos', value: activeDemosCount, detail: 'Publicly reachable' },
          { label: 'Total Demo Visits', value: totalVisits, detail: 'Logged visitor events' },
          {
            label: 'Published Ratio',
            value: projects.length ? `${Math.round((activeDemosCount / projects.length) * 100)}%` : '0%',
            detail: 'Live shareable projects',
          },
        ].map((kpi) => (
          <div
            key={kpi.label}
            className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 space-y-1.5"
          >
            <p className="text-xs font-medium text-slate-500 dark:text-slate-400">{kpi.label}</p>
            <p className="font-display text-3xl font-bold tracking-tight text-slate-900 dark:text-white tabular-nums">
              {loading ? '—' : kpi.value}
            </p>
            <p className="text-xs text-slate-500">{kpi.detail}</p>
          </div>
        ))}
      </div>

      {/* Activity Chart & Recent Activity Split */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-8 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 space-y-4">
          <div>
            <h2 className="font-display text-base font-semibold text-slate-900 dark:text-white">
              Workspace Activity (Last 7 Days)
            </h2>
            <p className="text-xs text-slate-500">Project updates and newly published demos from your account.</p>
          </div>
          <div className="h-56 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={activitySeries} margin={{ top: 8, right: 8, left: -20, bottom: 0 }}>
                <defs>
                  <linearGradient id="mfArea" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#6366F1" stopOpacity={0.35} />
                    <stop offset="95%" stopColor="#6366F1" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.18)" />
                <XAxis dataKey="day" tick={{ fontSize: 11, fill: '#94A3B8' }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#94A3B8' }} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: '#0F172A',
                    borderColor: '#334155',
                    borderRadius: '8px',
                    fontSize: '12px',
                    color: '#F1F5F9',
                  }}
                />
                <Area type="monotone" dataKey="updates" name="Project Updates" stroke="#6366F1" fillOpacity={1} fill="url(#mfArea)" strokeWidth={2} />
                <Area type="monotone" dataKey="published" name="Published Demos" stroke="#2563EB" fillOpacity={0} strokeWidth={2} />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="lg:col-span-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-5 space-y-4">
          <h2 className="font-display text-base font-semibold text-slate-900 dark:text-white">
            Recent Activity
          </h2>
          {projects.length === 0 ? (
            <p className="text-xs text-slate-500 py-8">
              Activity appears here once you create or publish your first Python ML project.
            </p>
          ) : (
            <div className="divide-y divide-slate-200 dark:divide-slate-800">
              {projects.slice(0, 5).map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => onOpenProject(p)}
                  className="w-full text-left py-2.5 hover:bg-slate-50 dark:hover:bg-slate-800/40 -mx-2 px-2 rounded-lg transition-colors"
                >
                  <p className="text-sm font-medium text-slate-900 dark:text-slate-100 truncate">{p.name}</p>
                  <p className="text-xs text-slate-500 tabular-nums">
                    {p.isPublished ? 'Published' : 'Draft'} · {p.framework} ·{' '}
                    {p.updatedAt ? p.updatedAt.toLocaleDateString() : 'Just now'}
                  </p>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Recently Updated Projects with Search & Filter */}
      <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] overflow-hidden">
        <div className="p-5 border-b border-slate-200 dark:border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <h2 className="font-display text-base font-semibold text-slate-900 dark:text-white">
            Recently Updated Projects
          </h2>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search projects..."
                className="h-9 pl-8 pr-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>
            <div className="flex items-center gap-1 p-0.5 rounded-lg bg-slate-100 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
              {(['all', 'published', 'draft'] as const).map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() => setStatusFilter(f)}
                  className={`px-2.5 py-1 rounded-md text-xs font-medium capitalize transition-colors ${
                    statusFilter === f
                      ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-white shadow-sm'
                      : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white'
                  }`}
                >
                  {f}
                </button>
              ))}
            </div>
          </div>
        </div>

        {loading ? (
          <div className="p-6 space-y-3 animate-pulse">
            <div className="h-10 rounded bg-slate-200 dark:bg-slate-800" />
            <div className="h-10 rounded bg-slate-200 dark:bg-slate-800" />
          </div>
        ) : filteredProjects.length === 0 ? (
          <div className="p-10 text-center space-y-3">
            <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
              {projects.length === 0 ? 'No projects yet' : 'No matching projects'}
            </p>
            <p className="text-xs text-slate-500 max-w-sm mx-auto">
              {projects.length === 0
                ? 'Launch your first Python ML interface from scratch or start with one of 10 ready-to-use templates.'
                : 'Try adjusting your search query or status filter.'}
            </p>
            {projects.length === 0 && (
              <button
                type="button"
                onClick={onOpenTemplates}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors"
              >
                Explore 10 Templates
              </button>
            )}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm border-collapse">
              <thead className="bg-slate-50 dark:bg-slate-900/60 text-xs text-slate-500">
                <tr>
                  <th className="px-5 py-3 font-medium">Project</th>
                  <th className="px-5 py-3 font-medium">Framework</th>
                  <th className="px-5 py-3 font-medium">Status</th>
                  <th className="px-5 py-3 font-medium text-right">Updated</th>
                  <th className="px-5 py-3 font-medium text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {filteredProjects.slice(0, 8).map((p) => (
                  <tr key={p.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/35">
                    <td className="px-5 py-3">
                      <button
                        type="button"
                        onClick={() => onOpenProject(p)}
                        className="font-medium text-slate-900 dark:text-slate-100 hover:text-indigo-600 dark:hover:text-indigo-400 text-left"
                      >
                        {p.name}
                      </button>
                    </td>
                    <td className="px-5 py-3 text-xs text-slate-500">{p.framework}</td>
                    <td className="px-5 py-3 text-xs text-slate-600 dark:text-slate-400">
                      {p.isPublished ? 'Published' : 'Draft'}
                    </td>
                    <td className="px-5 py-3 text-xs text-slate-500 text-right font-mono tabular-nums">
                      {p.updatedAt ? p.updatedAt.toLocaleDateString() : '—'}
                    </td>
                    <td className="px-5 py-3 text-right">
                      <div className="inline-flex items-center gap-3">
                        {p.isPublished && p.publicSlug && (
                          <button
                            type="button"
                            onClick={() => onOpenPublicDemo(p.publicSlug!)}
                            className="inline-flex items-center gap-1 text-xs text-indigo-600 dark:text-indigo-400 hover:underline"
                          >
                            Live
                            <ExternalLink className="w-3 h-3" />
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => onOpenProject(p)}
                          className="text-xs font-medium text-slate-700 dark:text-slate-300 hover:text-indigo-600 dark:hover:text-indigo-400"
                        >
                          Open
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
