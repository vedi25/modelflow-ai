import React, { useCallback, useEffect, useState } from 'react';
import { Menu, Plus } from 'lucide-react';
import { ErrorBoundary } from './components/ErrorBoundary';
import { ThemeProvider } from './contexts/ThemeContext';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import { AuthPage } from './components/AuthPage';
import { Sidebar } from './components/Sidebar';
import { OverviewView } from './components/OverviewView';
import { ProjectsView } from './components/ProjectsView';
import { StudioView } from './components/StudioView';
import { TemplatesView } from './components/TemplatesView';
import { ApiReferenceView, DocsView } from './components/DocsAndApiView';
import { SettingsView, SupportView } from './components/SettingsAndSupportView';
import { PublicDemoPage } from './components/PublicDemoPage';
import { MODEL_TEMPLATES } from './data/templates';
import {
  createProject,
  deleteProject,
  listDemoVisits,
  listUserProjects,
  listUserPublicDemos,
  updateProjectContent,
} from './services/firestoreService';
import type {
  NavSection,
  ProjectRecord,
  PublicDemoRecord,
  ServerHealthInfo,
  TemplateDefinition,
} from './types/modelflow';

const STARTER_CODE = `import modelflow as mf

def predict(text, temperature):
    """Example prediction function ready to run immediately."""
    cleaned = str(text).strip() or "ModelFlow AI"
    mode = "creative" if float(temperature) >= 0.7 else "deterministic"
    return f"Prediction ({mode}, temp={float(temperature):.2f}): {cleaned}"

app = mf.Interface(
    fn=predict,
    inputs=[
        mf.Textbox(label="Enter text", value="Hello ModelFlow AI"),
        mf.Slider(0, 1, value=0.5, step=0.05, label="Temperature"),
    ],
    outputs=mf.Textbox(label="Prediction"),
    title="Quick Prediction Demo",
)

app.launch(share=True)
`;

function getDemoSlugFromPath(pathname: string): string | null {
  const m = pathname.match(/^\/demo\/([a-zA-Z0-9_-]{3,64})\/?$/);
  return m ? m[1] : null;
}

const SECTION_LABELS: Record<NavSection, string> = {
  overview: 'Overview',
  projects: 'My Projects',
  studio: 'Studio',
  templates: 'Templates',
  docs: 'Documentation',
  api: 'API Reference',
  settings: 'Settings',
  support: 'Help & Support',
};

function WorkspaceApp() {
  const { user, authReady } = useAuth();
  const [publicSlugRoute, setPublicSlugRoute] = useState<string | null>(() =>
    getDemoSlugFromPath(window.location.pathname)
  );
  const [section, setSection] = useState<NavSection>('overview');
  const [mobileOpen, setMobileOpen] = useState(false);

  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [publicDemos, setPublicDemos] = useState<PublicDemoRecord[]>([]);
  const [totalVisits, setTotalVisits] = useState(0);
  const [loadingData, setLoadingData] = useState(false);
  const [activeProject, setActiveProject] = useState<ProjectRecord | null>(null);
  const [health, setHealth] = useState<ServerHealthInfo | null>(null);
  const [actionError, setActionError] = useState('');

  useEffect(() => {
    const onPop = () => {
      setPublicSlugRoute(getDemoSlugFromPath(window.location.pathname));
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      const r = await fetch('/api/health');
      const d = (await r.json()) as ServerHealthInfo;
      setHealth(d);
    } catch {
      // keep existing state on transient error
    }
  }, []);

  useEffect(() => {
    refreshHealth();
  }, [refreshHealth]);

  const refreshData = useCallback(async (uid: string) => {
    setLoadingData(true);
    setActionError('');
    try {
      const [projList, demoList] = await Promise.all([
        listUserProjects(uid),
        listUserPublicDemos(uid),
      ]);
      setProjects(projList);
      setPublicDemos(demoList);

      // Sum recorded visit events across user's published demos (capped to first 10 for quota safety)
      let visitSum = 0;
      const sampleDemos = demoList.slice(0, 10);
      await Promise.all(
        sampleDemos.map(async (d) => {
          try {
            const events = await listDemoVisits(d.slug);
            visitSum += events.length;
          } catch {
            // ignore individual lookup errors
          }
        })
      );
      setTotalVisits(visitSum);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Could not load workspace projects.');
    } finally {
      setLoadingData(false);
    }
  }, []);

  useEffect(() => {
    if (authReady && user && !publicSlugRoute) {
      refreshData(user.uid);
    } else if (!user) {
      setProjects([]);
      setPublicDemos([]);
      setActiveProject(null);
      setTotalVisits(0);
    }
  }, [authReady, user, publicSlugRoute, refreshData]);

  const navigateToDemo = (slug: string) => {
    window.history.pushState({}, '', `/demo/${slug}`);
    setPublicSlugRoute(slug);
  };

  const exitDemoRoute = () => {
    window.history.pushState({}, '', '/');
    setPublicSlugRoute(null);
  };

  const handleCreateStarterProject = async () => {
    if (!user) return;
    setActionError('');
    try {
      const created = await createProject(user.uid, {
        name: `ModelFlow Demo ${projects.length + 1}`,
        description: 'Interactive Python function powered by the modelflow SDK.',
        category: 'General',
        framework: 'Python SDK',
        pythonCode: STARTER_CODE,
        inputsConfig: [
          { id: 'text', type: 'textbox', label: 'Enter text', defaultValue: 'Hello ModelFlow AI' },
          { id: 'temp', type: 'slider', label: 'Temperature', min: 0, max: 1, step: 0.05, defaultValue: 0.5 },
        ],
        outputsConfig: [{ id: 'pred', type: 'text', label: 'Prediction' }],
      });
      setProjects((prev) => [created, ...prev]);
      setActiveProject(created);
      setSection('studio');
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to create project.');
    }
  };

  const handleUseTemplate = async (tpl: TemplateDefinition) => {
    if (!user) return;
    setActionError('');
    try {
      const created = await createProject(user.uid, {
        name: tpl.title,
        description: tpl.description,
        category: tpl.category,
        framework: tpl.framework,
        templateId: tpl.id,
        pythonCode: tpl.pythonCode,
        inputsConfig: tpl.inputsConfig,
        outputsConfig: tpl.outputsConfig,
      });
      setProjects((prev) => [created, ...prev]);
      setActiveProject(created);
      setSection('studio');
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to create project from template.');
    }
  };

  const handleOpenProject = (p: ProjectRecord) => {
    setActiveProject(p);
    setSection('studio');
  };

  const handleDuplicate = async (p: ProjectRecord) => {
    if (!user) return;
    try {
      const dup = await createProject(user.uid, {
        name: `${p.name} (Copy)`,
        description: p.description,
        category: p.category,
        framework: p.framework,
        templateId: p.templateId,
        pythonCode: p.pythonCode,
        inputsConfig: p.inputsConfig,
        outputsConfig: p.outputsConfig,
      });
      setProjects((prev) => [dup, ...prev]);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Duplicate failed.');
    }
  };

  const handleDelete = async (p: ProjectRecord) => {
    try {
      await deleteProject(p.id, p.publicSlug);
      setProjects((prev) => prev.filter((item) => item.id !== p.id));
      if (p.publicSlug) {
        setPublicDemos((prev) => prev.filter((d) => d.slug !== p.publicSlug));
      }
      if (activeProject?.id === p.id) {
        setActiveProject(null);
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Delete failed.');
    }
  };

  const handleRename = async (p: ProjectRecord, nextName: string) => {
    try {
      await updateProjectContent(p.id, {
        name: nextName,
        description: p.description,
        category: p.category,
        framework: p.framework,
        pythonCode: p.pythonCode,
        inputsConfig: p.inputsConfig,
        outputsConfig: p.outputsConfig,
        status: p.status,
      });
      setProjects((prev) =>
        prev.map((item) => (item.id === p.id ? { ...item, name: nextName, updatedAt: new Date() } : item))
      );
      if (activeProject?.id === p.id) {
        setActiveProject({ ...activeProject, name: nextName });
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Rename failed.');
    }
  };

  const handleSelectNav = (next: NavSection) => {
    if (next === 'studio' && !activeProject) {
      if (projects.length > 0) {
        setActiveProject(projects[0]);
      } else {
        handleCreateStarterProject();
        return;
      }
    }
    setSection(next);
  };

  const handleProjectUpdated = (updated: ProjectRecord) => {
    setActiveProject(updated);
    setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
    if (user) {
      listUserPublicDemos(user.uid).then(setPublicDemos).catch(() => {});
    }
  };

  // Public shareable demo route is accessible without authentication
  if (publicSlugRoute) {
    return <PublicDemoPage slug={publicSlugRoute} onBack={exitDemoRoute} />;
  }

  if (!authReady) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 dark:bg-[#0B0F17] text-slate-600 dark:text-slate-400 text-sm">
        Loading ModelFlow AI...
      </div>
    );
  }

  if (!user) {
    return <AuthPage />;
  }

  return (
    <div className="min-h-screen flex bg-slate-50 dark:bg-[#0B0F17] text-slate-900 dark:text-slate-100">
      <Sidebar
        active={section}
        onSelect={handleSelectNav}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
      />

      <div className="flex-1 min-w-0 flex flex-col">
        <header className="h-16 sticky top-0 z-30 px-4 sm:px-8 border-b border-slate-200 dark:border-slate-800/80 bg-white/90 dark:bg-[#0B0F17]/90 backdrop-blur-sm flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation menu"
              className="lg:hidden p-2 rounded-lg text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="flex items-center gap-2 text-sm min-w-0">
              <span className="text-slate-500 hidden sm:inline">Workspace</span>
              <span className="text-slate-400 hidden sm:inline">/</span>
              <span className="font-semibold text-slate-900 dark:text-white truncate">
                {SECTION_LABELS[section]}
                {section === 'studio' && activeProject ? ` — ${activeProject.name}` : ''}
              </span>
            </div>
          </div>

          <button
            type="button"
            onClick={handleCreateStarterProject}
            className="inline-flex items-center gap-1.5 h-9 px-3.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors whitespace-nowrap shrink-0"
          >
            <Plus className="w-3.5 h-3.5" />
            New Demo
          </button>
        </header>

        <main className="flex-1 w-full max-w-[1360px] mx-auto p-4 sm:p-8 space-y-6">
          {actionError && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-700 dark:text-rose-300">
              {actionError}
            </div>
          )}

          {section === 'overview' && (
            <OverviewView
              projects={projects}
              publicDemos={publicDemos}
              totalVisits={totalVisits}
              loading={loadingData}
              onQuickCreate={handleCreateStarterProject}
              onOpenProject={handleOpenProject}
              onOpenTemplates={() => setSection('templates')}
              onOpenPublicDemo={navigateToDemo}
            />
          )}

          {section === 'projects' && (
            <ProjectsView
              projects={projects}
              onCreate={handleCreateStarterProject}
              onOpen={handleOpenProject}
              onDuplicate={handleDuplicate}
              onDelete={handleDelete}
              onRename={handleRename}
              onOpenPublicDemo={navigateToDemo}
            />
          )}

          {section === 'studio' && activeProject && (
            <StudioView
              project={activeProject}
              health={health}
              onRefreshHealth={refreshHealth}
              onProjectUpdated={handleProjectUpdated}
              onOpenPublicDemo={navigateToDemo}
            />
          )}

          {section === 'studio' && !activeProject && (
            <div className="rounded-xl border border-dashed border-slate-300 dark:border-slate-700 p-12 text-center space-y-4">
              <p className="text-sm text-slate-600 dark:text-slate-400">
                Create a new demo or pick a starter template to launch the Python Studio.
              </p>
              <div className="flex items-center justify-center gap-3">
                <button
                  type="button"
                  onClick={handleCreateStarterProject}
                  className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium"
                >
                  Create Blank Demo
                </button>
                <button
                  type="button"
                  onClick={() => handleUseTemplate(MODEL_TEMPLATES[0])}
                  className="px-4 py-2 rounded-lg border border-slate-300 dark:border-slate-700 text-xs font-medium"
                >
                  Load Churn Template
                </button>
              </div>
            </div>
          )}

          {section === 'templates' && (
            <TemplatesView onUseTemplate={handleUseTemplate} />
          )}

          {section === 'docs' && <DocsView />}

          {section === 'api' && <ApiReferenceView />}

          {section === 'settings' && <SettingsView />}

          {section === 'support' && <SupportView health={health} />}
        </main>
      </div>
    </div>
  );
}

export default function App() {
  return (
    <ErrorBoundary>
      <ThemeProvider>
        <AuthProvider>
          <WorkspaceApp />
        </AuthProvider>
      </ThemeProvider>
    </ErrorBoundary>
  );
}
