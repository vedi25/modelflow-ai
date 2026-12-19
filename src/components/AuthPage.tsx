import React, { useState } from 'react';
import { ArrowRight, Code2, Eye, EyeOff, Globe, Lock, Mail, Moon, Play, Sun } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { useTheme } from '../contexts/ThemeContext';

const HERO_IMG = '/src/assets/images/auth_hero_workspace_1797667869819.jpg';

type AuthMode = 'login' | 'register' | 'forgot';

function friendlyAuthError(err: unknown): { message: string; isCredentialError?: boolean } {
  const code = (err as { code?: string })?.code || '';
  if (code.includes('operation-not-allowed')) {
    return {
      message:
        'Email/Password sign-in is disabled in Firebase Console. Use Google Sign-in, or enable Email/Password under Authentication → Sign-in method.',
    };
  }
  if (code.includes('popup-closed-by-user')) {
    return { message: 'Sign-in window was closed before completing.' };
  }
  if (code.includes('popup-blocked')) {
    return { message: 'Browser blocked the Google Sign-in popup. Please allow popups for this site and try again.' };
  }
  if (code.includes('invalid-credential') || code.includes('wrong-password') || code.includes('user-not-found')) {
    return {
      message:
        'No matching Email/Password account was found for those credentials. Verify your password, register this email if you are new, or use Continue with Google if you signed up with Google.',
      isCredentialError: true,
    };
  }
  if (code.includes('email-already-in-use')) {
    return { message: 'An account with this email already exists. Switch to Sign in or reset your password.' };
  }
  if (code.includes('account-exists-with-different-credential')) {
    return { message: 'This email is already linked to another sign-in method (such as Google). Please use Continue with Google.' };
  }
  if (code.includes('weak-password')) {
    return { message: 'Choose a stronger password (at least 6 characters).' };
  }
  if (code.includes('invalid-email')) {
    return { message: 'Enter a valid email address.' };
  }
  if (code.includes('too-many-requests')) {
    return { message: 'Too many failed attempts. Please wait a few minutes or reset your password.' };
  }
  if (code.includes('user-disabled')) {
    return { message: 'This account has been disabled. Contact the project administrator.' };
  }
  if (code.includes('network-request-failed')) {
    return { message: 'Network error contacting Firebase Authentication. Check your connection and try again.' };
  }
  return { message: err instanceof Error ? err.message : 'Authentication failed. Please try again.' };
}

export function AuthPage() {
  const { signInWithGoogle, signInEmail, registerEmail, resetPassword } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const [mode, setMode] = useState<AuthMode>('login');
  const [displayName, setDisplayName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [isCredentialError, setIsCredentialError] = useState(false);
  const [notice, setNotice] = useState('');

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setIsCredentialError(false);
    setNotice('');
    setLoading(true);
    try {
      const normalizedEmail = email.trim();
      if (mode === 'login') {
        await signInEmail(normalizedEmail, password);
      } else if (mode === 'register') {
        await registerEmail(normalizedEmail, password, displayName);
      } else {
        await resetPassword(normalizedEmail);
        setNotice('If an account exists for that email, a password reset link has been sent. Check your inbox and spam folder.');
      }
    } catch (err) {
      const mapped = friendlyAuthError(err);
      setError(mapped.message);
      setIsCredentialError(Boolean(mapped.isCredentialError));
    } finally {
      setLoading(false);
    }
  };

  const handleGoogle = async () => {
    setError('');
    setIsCredentialError(false);
    setNotice('');
    setLoading(true);
    try {
      await signInWithGoogle();
    } catch (err) {
      const mapped = friendlyAuthError(err);
      setError(mapped.message);
      setIsCredentialError(false);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col lg:flex-row bg-slate-50 dark:bg-[#0B0F17] text-slate-900 dark:text-slate-100">
      {/* Left Visual Editorial Column */}
      <div className="relative lg:w-[54%] min-h-[340px] lg:min-h-screen flex flex-col justify-between p-8 lg:p-14 overflow-hidden bg-slate-950 text-white">
        <img
          src={HERO_IMG}
          alt="Minimalist developer workspace at dusk"
          referrerPolicy="no-referrer"
          className="absolute inset-0 w-full h-full object-cover opacity-55"
        />
        <div className="absolute inset-0 bg-gradient-to-t from-[#0B0F17] via-[#0B0F17]/65 to-[#0B0F17]/35" />

        <div className="relative z-10 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-indigo-600 flex items-center justify-center">
              <Code2 className="w-4 h-4 text-white" />
            </div>
            <span className="font-display text-lg font-bold tracking-tight whitespace-nowrap">
              ModelFlow AI
            </span>
          </div>
          <button
            type="button"
            onClick={toggleTheme}
            aria-label="Toggle light or dark theme"
            className="p-2 rounded-lg border border-white/15 bg-white/5 hover:bg-white/10 transition-colors"
          >
            {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
          </button>
        </div>

        <div className="relative z-10 max-w-xl my-12 lg:my-0 space-y-6">
          <h1
            className="font-display font-bold tracking-tight text-white leading-[1.08]"
            style={{ fontSize: 'clamp(2.25rem, 3.8vw, 3.35rem)', textWrap: 'balance' }}
          >
            Build. Deploy. Share. All Without Frontend Code.
          </h1>
          <p className="text-base text-slate-300 leading-relaxed max-w-lg">
            Convert Python functions and machine learning models into interactive, shareable web demos using the <code className="font-mono text-indigo-300">modelflow</code> Python SDK.
          </p>

          <div className="rounded-xl border border-white/12 bg-slate-950/75 backdrop-blur-sm p-4 font-mono text-xs leading-relaxed text-slate-200 overflow-x-auto">
            <pre>{`import modelflow as mf

def predict(text, temperature):
    return f"Prediction: {text}"

app = mf.Interface(
    fn=predict,
    inputs=[mf.Textbox(label="Enter text"), mf.Slider(0, 1, label="Temperature")],
    outputs=mf.Textbox(label="Prediction")
)
app.launch(share=True)`}</pre>
          </div>

          <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-xs text-slate-300">
            <span className="inline-flex items-center gap-1.5">
              <Code2 className="w-3.5 h-3.5 text-indigo-400" />
              Pure Python SDK
            </span>
            <span className="inline-flex items-center gap-1.5">
              <Play className="w-3.5 h-3.5 text-blue-400" />
              Isolated Sandbox Runner
            </span>
            <span className="inline-flex items-center gap-1.5">
              <Globe className="w-3.5 h-3.5 text-violet-400" />
              Live Shareable Demos
            </span>
          </div>
        </div>

        <div className="relative z-10 text-xs text-slate-400 flex items-center gap-2">
          <span>Write Python</span>
          <ArrowRight className="w-3 h-3" />
          <span>Preview Model</span>
          <ArrowRight className="w-3 h-3" />
          <span>Launch Demo</span>
          <ArrowRight className="w-3 h-3" />
          <span>Share Link</span>
        </div>
      </div>

      {/* Right Authentication Form Column */}
      <div className="flex-1 flex items-center justify-center p-6 sm:p-10 lg:p-16">
        <div className="w-full max-w-md space-y-6">
          <div className="space-y-1.5">
            <h2 className="font-display text-2xl font-bold tracking-tight">
              {mode === 'login' && 'Sign in to ModelFlow AI'}
              {mode === 'register' && 'Create your developer account'}
              {mode === 'forgot' && 'Reset your password'}
            </h2>
            <p className="text-sm text-slate-600 dark:text-slate-400">
              {mode === 'login' && 'Access your ML projects, Python editor, and published demos.'}
              {mode === 'register' && 'Start building and sharing Python ML interfaces in minutes.'}
              {mode === 'forgot' && 'Enter your account email and we will send a reset link.'}
            </p>
          </div>

          {error && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-700 dark:text-rose-300 space-y-2">
              <p>{error}</p>
              {isCredentialError && mode === 'login' && (
                <div className="flex flex-wrap items-center gap-3 text-xs font-medium">
                  <button
                    type="button"
                    onClick={() => { setMode('register'); setError(''); setIsCredentialError(false); }}
                    className="underline hover:opacity-80"
                  >
                    Create an account with this email
                  </button>
                  <button
                    type="button"
                    onClick={() => { setMode('forgot'); setError(''); setIsCredentialError(false); }}
                    className="underline hover:opacity-80"
                  >
                    Reset password
                  </button>
                </div>
              )}
            </div>
          )}
          {notice && (
            <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-700 dark:text-emerald-300">
              {notice}
            </div>
          )}

          {mode !== 'forgot' && (
            <>
              <button
                type="button"
                onClick={handleGoogle}
                disabled={loading}
                className="w-full h-11 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 hover:bg-slate-50 dark:hover:bg-slate-800 font-medium text-sm flex items-center justify-center gap-2.5 transition-colors disabled:opacity-60"
              >
                <svg className="w-4 h-4" viewBox="0 0 24 24" aria-hidden="true">
                  <path fill="#4285F4" d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17z" />
                  <path fill="#34A853" d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24z" />
                  <path fill="#FBBC05" d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14z" />
                  <path fill="#EA4335" d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96z" />
                </svg>
                Continue with Google
              </button>

              <div className="relative flex items-center">
                <div className="flex-1 border-t border-slate-200 dark:border-slate-800" />
                <span className="px-3 text-xs text-slate-500">or with email</span>
                <div className="flex-1 border-t border-slate-200 dark:border-slate-800" />
              </div>
            </>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            {mode === 'register' && (
              <div className="space-y-1.5">
                <label htmlFor="auth-name" className="block text-xs font-medium text-slate-700 dark:text-slate-300">
                  Full name
                </label>
                <input
                  id="auth-name"
                  type="text"
                  required
                  autoComplete="name"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="Alex Rivera"
                  className="w-full h-11 px-3.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
            )}

            <div className="space-y-1.5">
              <label htmlFor="auth-email" className="block text-xs font-medium text-slate-700 dark:text-slate-300">
                Email address
              </label>
              <div className="relative">
                <Mail className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
                <input
                  id="auth-email"
                  type="email"
                  required
                  autoComplete="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="developer@company.com"
                  className="w-full h-11 pl-10 pr-3.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
            </div>

            {mode !== 'forgot' && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <label htmlFor="auth-password" className="block text-xs font-medium text-slate-700 dark:text-slate-300">
                    Password
                  </label>
                  {mode === 'login' && (
                    <button
                      type="button"
                      onClick={() => { setMode('forgot'); setError(''); setIsCredentialError(false); setNotice(''); }}
                      className="text-xs text-indigo-600 dark:text-indigo-400 hover:underline"
                    >
                      Forgot password?
                    </button>
                  )}
                </div>
                <div className="relative">
                  <Lock className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
                  <input
                    id="auth-password"
                    type={showPassword ? 'text' : 'password'}
                    required
                    minLength={6}
                    autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Minimum 6 characters"
                    className="w-full h-11 pl-10 pr-10 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((prev) => !prev)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 transition-colors"
                  >
                    {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>
              </div>
            )}

            <button
              type="submit"
              disabled={loading}
              className="w-full h-11 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-medium transition-colors disabled:opacity-60"
            >
              {loading
                ? 'Processing...'
                : mode === 'login'
                ? 'Sign In'
                : mode === 'register'
                ? 'Create Account'
                : 'Send Reset Link'}
            </button>
          </form>

          <div className="text-center text-sm text-slate-600 dark:text-slate-400">
            {mode === 'login' && (
              <>
                New to ModelFlow AI?{' '}
                <button
                  type="button"
                  onClick={() => { setMode('register'); setError(''); setIsCredentialError(false); setNotice(''); }}
                  className="text-indigo-600 dark:text-indigo-400 font-medium hover:underline"
                >
                  Create an account
                </button>
              </>
            )}
            {mode === 'register' && (
              <>
                Already have an account?{' '}
                <button
                  type="button"
                  onClick={() => { setMode('login'); setError(''); setIsCredentialError(false); setNotice(''); }}
                  className="text-indigo-600 dark:text-indigo-400 font-medium hover:underline"
                >
                  Sign in
                </button>
              </>
            )}
            {mode === 'forgot' && (
              <button
                type="button"
                onClick={() => { setMode('login'); setError(''); setIsCredentialError(false); setNotice(''); }}
                className="text-indigo-600 dark:text-indigo-400 font-medium hover:underline"
              >
                Back to sign in
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
