import React, { useState } from 'react';
import { ChevronDown, Download, KeyRound, Moon, Save, Sun } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { useTheme } from '../contexts/ThemeContext';
import type { ServerHealthInfo } from '../types/modelflow';

export function SettingsView() {
  const { user, profile, saveProfile, resetPassword } = useAuth();
  const { theme, setTheme } = useTheme();
  const [displayName, setDisplayName] = useState(profile?.displayName || user?.displayName || '');
  const [bio, setBio] = useState(profile?.bio || '');
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState('');

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setNotice('');
    try {
      await saveProfile({ displayName, bio, theme });
      setNotice('Profile saved successfully.');
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Unable to save profile.');
    } finally {
      setSaving(false);
    }
  };

  const handlePasswordReset = async () => {
    if (!user?.email) return;
    setNotice('');
    try {
      await resetPassword(user.email);
      setNotice(`Password reset email sent to ${user.email}.`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Could not send reset email.');
    }
  };

  return (
    <div className="max-w-3xl space-y-6">
      <div className="space-y-1">
        <h1 className="font-display text-2xl font-bold tracking-tight">Settings</h1>
        <p className="text-sm text-slate-600 dark:text-slate-400">
          Manage your developer profile, appearance preferences, and account security.
        </p>
      </div>

      <form
        onSubmit={handleSave}
        className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-6 space-y-5"
      >
        <h2 className="font-display text-base font-semibold">Developer Profile</h2>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-slate-700 dark:text-slate-300">Display Name</label>
            <input
              type="text"
              required
              maxLength={80}
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              className="w-full h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-medium text-slate-700 dark:text-slate-300">Email Address</label>
            <input
              type="email"
              disabled
              value={user?.email || ''}
              className="w-full h-10 px-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-100 dark:bg-slate-900/50 text-sm text-slate-500"
            />
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="text-xs font-medium text-slate-700 dark:text-slate-300">Bio</label>
          <textarea
            rows={3}
            maxLength={400}
            value={bio}
            onChange={(e) => setBio(e.target.value)}
            placeholder="What kind of ML models do you build?"
            className="w-full px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>

        <div className="space-y-2">
          <label className="text-xs font-medium text-slate-700 dark:text-slate-300">Theme Preference</label>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setTheme('dark')}
              className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg border text-xs font-medium transition-colors ${
                theme === 'dark'
                  ? 'border-indigo-500 bg-indigo-600/10 text-indigo-400'
                  : 'border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-400'
              }`}
            >
              <Moon className="w-3.5 h-3.5" />
              Dark Mode
            </button>
            <button
              type="button"
              onClick={() => setTheme('light')}
              className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg border text-xs font-medium transition-colors ${
                theme === 'light'
                  ? 'border-indigo-500 bg-indigo-600/10 text-indigo-600'
                  : 'border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-400'
              }`}
            >
              <Sun className="w-3.5 h-3.5" />
              Light Mode
            </button>
          </div>
        </div>

        {notice && (
          <p className="text-xs text-indigo-600 dark:text-indigo-400 font-medium">{notice}</p>
        )}

        <div className="flex flex-wrap items-center gap-3 pt-2">
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-2 h-10 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors disabled:opacity-60"
          >
            <Save className="w-3.5 h-3.5" />
            {saving ? 'Saving...' : 'Save Preferences'}
          </button>
          <button
            type="button"
            onClick={handlePasswordReset}
            className="inline-flex items-center gap-2 h-10 px-4 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-xs font-medium transition-colors"
          >
            <KeyRound className="w-3.5 h-3.5" />
            Send Password Reset Email
          </button>
        </div>
      </form>
    </div>
  );
}

const FAQS = [
  {
    q: 'Why can’t PyTorch or TensorFlow execute inside the hosted sandbox?',
    a: 'The hosted container runs Python 3.11 standard library with strict CPU/memory isolation to stay fast and secure. Download modelflow-sdk-1.0.0.zip to run native ML libraries like PyTorch, TensorFlow, Scikit-learn, XGBoost, and ONNXRuntime locally or inside the included Dockerfile.',
  },
  {
    q: 'Are generated share links genuinely public?',
    a: 'Yes. Links in the format {origin}/demo/{slug} load the published demo snapshot directly from Firestore and execute predictions on the server through /api/demo/{slug}/predict. Temporary expiration dates, visibility toggles, and access disable switches are enforced both in Firestore rules and on the server.',
  },
  {
    q: 'How do I enable Email/Password sign-in?',
    a: 'Google Sign-in works out of the box. If you also want Email/Password registration, open your Firebase Console → Authentication → Sign-in method and toggle Email/Password ON.',
  },
  {
    q: 'How do I expose a local Python demo using Cloudflare Tunnel?',
    a: 'Install cloudflared on your machine and run app.launch(share=True) inside your Python script. The modelflow SDK automatically launches a real quick tunnel and prints the *.trycloudflare.com URL.',
  },
];

export function SupportView({ health }: { health: ServerHealthInfo | null }) {
  const [openIdx, setOpenIdx] = useState<number | null>(0);

  return (
    <div className="max-w-3xl space-y-6">
      <div className="space-y-1">
        <h1 className="font-display text-2xl font-bold tracking-tight">Help & Support</h1>
        <p className="text-sm text-slate-600 dark:text-slate-400">
          Environment readiness checklist, SDK package downloads, and answers to common deployment questions.
        </p>
      </div>

      <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="font-display text-base font-semibold">Runtime Environment</h2>
          <a
            href="/api/sdk/download"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium"
          >
            <Download className="w-3.5 h-3.5" />
            Download modelflow SDK
          </a>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
          <div className="p-3 rounded-lg bg-slate-50 dark:bg-slate-900/60 border border-slate-200 dark:border-slate-800">
            <p className="text-slate-500">Python Sandbox</p>
            <p className="font-mono font-semibold text-slate-900 dark:text-white mt-0.5">
              {health?.pythonVersion || 'Checking...'}
            </p>
          </div>
          <div className="p-3 rounded-lg bg-slate-50 dark:bg-slate-900/60 border border-slate-200 dark:border-slate-800">
            <p className="text-slate-500">Execution Limits</p>
            <p className="font-mono font-semibold text-slate-900 dark:text-white mt-0.5 tabular-nums">
              {health?.executionTimeoutSec || 5}s timeout · {health?.memoryLimitMb || 256} MB RAM
            </p>
          </div>
          <div className="p-3 rounded-lg bg-slate-50 dark:bg-slate-900/60 border border-slate-200 dark:border-slate-800">
            <p className="text-slate-500">Model Upload Cap</p>
            <p className="font-mono font-semibold text-slate-900 dark:text-white mt-0.5 tabular-nums">
              {health?.maxUploadMb || 25} MB (.pkl, .joblib, .h5, .keras, .onnx)
            </p>
          </div>
          <div className="p-3 rounded-lg bg-slate-50 dark:bg-slate-900/60 border border-slate-200 dark:border-slate-800">
            <p className="text-slate-500">Cloudflare Tunnel CLI</p>
            <p className="font-mono font-semibold text-slate-900 dark:text-white mt-0.5">
              {health?.cloudflaredInstalled ? 'Installed' : 'Run locally with cloudflared'}
            </p>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#111827] divide-y divide-slate-200 dark:divide-slate-800 overflow-hidden">
        {FAQS.map((faq, idx) => {
          const isOpen = openIdx === idx;
          return (
            <div key={faq.q}>
              <button
                type="button"
                onClick={() => setOpenIdx(isOpen ? null : idx)}
                className="w-full px-5 py-4 flex items-center justify-between gap-4 text-left hover:bg-slate-50 dark:hover:bg-slate-800/30 transition-colors"
              >
                <span className="text-sm font-medium text-slate-900 dark:text-white">{faq.q}</span>
                <ChevronDown className={`w-4 h-4 text-slate-400 shrink-0 transition-transform ${isOpen ? 'rotate-180' : ''}`} />
              </button>
              {isOpen && (
                <div className="px-5 pb-4 text-sm text-slate-600 dark:text-slate-400 leading-relaxed">
                  {faq.a}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
