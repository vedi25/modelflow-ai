import React, { useMemo, useRef } from 'react';
import { Check, Copy, Loader2, Play } from 'lucide-react';

interface PythonCodeEditorProps {
  value: string;
  onChange: (next: string) => void;
  errorLine?: number | null;
  heightClass?: string;
  onRun?: () => void;
  running?: boolean;
  executionDisabled?: boolean;
  disabledReason?: string;
}

const PYTHON_KEYWORDS = new Set([
  'import', 'from', 'as', 'def', 'return', 'class', 'if', 'elif', 'else',
  'for', 'while', 'in', 'not', 'and', 'or', 'True', 'False', 'None',
  'try', 'except', 'finally', 'raise', 'with', 'pass', 'break', 'continue', 'lambda', 'yield',
]);

const BUILTINS = new Set([
  'print', 'len', 'range', 'float', 'int', 'str', 'bool', 'dict', 'list',
  'tuple', 'set', 'sorted', 'round', 'sum', 'min', 'max', 'abs', 'enumerate', 'zip', 'isinstance',
]);

function escapeHtml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function tokenizeLine(line: string): React.ReactNode[] {
  const tokens: React.ReactNode[] = [];
  const regex = /(#.*$|"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g;
  let lastIdx = 0;
  let match: RegExpExecArray | null;
  let key = 0;

  while ((match = regex.exec(line)) !== null) {
    if (match.index > lastIdx) {
      tokens.push(<span key={key++}>{line.slice(lastIdx, match.index)}</span>);
    }
    const tok = match[0];
    if (tok.startsWith('#')) {
      tokens.push(<span key={key++} className="text-slate-500 italic">{tok}</span>);
    } else if (tok.startsWith('"') || tok.startsWith("'")) {
      tokens.push(<span key={key++} className="text-emerald-400">{tok}</span>);
    } else if (/^\d/.test(tok)) {
      tokens.push(<span key={key++} className="text-amber-300">{tok}</span>);
    } else if (PYTHON_KEYWORDS.has(tok)) {
      tokens.push(<span key={key++} className="text-violet-400 font-medium">{tok}</span>);
    } else if (BUILTINS.has(tok)) {
      tokens.push(<span key={key++} className="text-sky-400">{tok}</span>);
    } else if (tok === 'mf' || tok === 'Interface') {
      tokens.push(<span key={key++} className="text-indigo-300 font-medium">{tok}</span>);
    } else {
      tokens.push(<span key={key++}>{tok}</span>);
    }
    lastIdx = regex.lastIndex;
  }
  if (lastIdx < line.length) {
    tokens.push(<span key={key++}>{line.slice(lastIdx)}</span>);
  }
  return tokens.length ? tokens : [<span key={0}>&nbsp;</span>];
}

export function PythonCodeEditor({
  value,
  onChange,
  errorLine,
  heightClass = 'h-[440px]',
  onRun,
  running = false,
  executionDisabled = false,
  disabledReason,
}: PythonCodeEditorProps) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const preRef = useRef<HTMLPreElement>(null);
  const gutterRef = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = React.useState(false);

  const lines = useMemo(() => value.split('\n'), [value]);

  const syncScroll = () => {
    const ta = textareaRef.current;
    if (!ta) return;
    if (preRef.current) {
      preRef.current.scrollTop = ta.scrollTop;
      preRef.current.scrollLeft = ta.scrollLeft;
    }
    if (gutterRef.current) {
      gutterRef.current.scrollTop = ta.scrollTop;
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const ta = e.currentTarget;
    const start = ta.selectionStart;
    const end = ta.selectionEnd;

    if (e.key === 'Tab') {
      e.preventDefault();
      const next = value.slice(0, start) + '    ' + value.slice(end);
      onChange(next);
      requestAnimationFrame(() => {
        ta.selectionStart = ta.selectionEnd = start + 4;
      });
    } else if (e.key === 'Enter') {
      const before = value.slice(0, start);
      const currentLine = before.split('\n').pop() || '';
      const indentMatch = currentLine.match(/^(\s*)/);
      let indent = indentMatch ? indentMatch[1] : '';
      if (currentLine.trimEnd().endsWith(':')) {
        indent += '    ';
      }
      e.preventDefault();
      const next = value.slice(0, start) + '\n' + indent + value.slice(end);
      onChange(next);
      requestAnimationFrame(() => {
        ta.selectionStart = ta.selectionEnd = start + 1 + indent.length;
      });
    } else if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      if (onRun && !running && !executionDisabled) {
        e.preventDefault();
        onRun();
      }
    }
  };

  const copyCode = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  const insertSnippet = (snippet: string) => {
    const ta = textareaRef.current;
    if (!ta) {
      onChange(value + '\n' + snippet);
      return;
    }
    const start = ta.selectionStart;
    const end = ta.selectionEnd;
    const next = value.slice(0, start) + snippet + value.slice(end);
    onChange(next);
    requestAnimationFrame(() => {
      ta.focus();
      ta.selectionStart = ta.selectionEnd = start + snippet.length;
    });
  };

  // Suppress unused helper lint
  void escapeHtml;

  return (
    <div className="rounded-xl border border-slate-200 dark:border-slate-800 overflow-hidden bg-[#0D1117] text-slate-100">
      {/* Editor Toolbar */}
      <div className="flex items-center justify-between gap-2 px-3 py-2 border-b border-slate-800 bg-[#131924] overflow-x-auto">
        <div className="flex items-center gap-1.5 shrink-0">
          <span className="text-[11px] font-mono text-slate-400 mr-1">Insert:</span>
          {[
            { label: 'Textbox', code: 'mf.Textbox(label="Input text")' },
            { label: 'Slider', code: 'mf.Slider(0, 1, value=0.5, label="Scale")' },
            { label: 'Dropdown', code: 'mf.Dropdown(["Option A", "Option B"], label="Choice")' },
            { label: 'Label', code: 'mf.Label(label="Classification")' },
            { label: 'Plot', code: 'mf.Plot(label="Chart")' },
          ].map((item) => (
            <button
              key={item.label}
              type="button"
              onClick={() => insertSnippet(item.code)}
              className="px-2 py-1 text-[11px] font-mono rounded bg-slate-800/80 hover:bg-indigo-600/40 text-slate-300 hover:text-white transition-colors whitespace-nowrap"
            >
              +{item.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          <button
            type="button"
            onClick={copyCode}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs rounded bg-slate-800 hover:bg-slate-700 text-slate-200 transition-colors shrink-0"
          >
            {copied ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
            {copied ? 'Copied' : 'Copy'}
          </button>
          {onRun && (
            <button
              type="button"
              onClick={onRun}
              disabled={running || executionDisabled}
              title={executionDisabled ? disabledReason || 'E2B sandbox is not ready' : 'Execute this Python code in E2B (Ctrl/Cmd+Enter)'}
              data-testid="editor-run-button"
              className="inline-flex items-center gap-1.5 px-3 py-1 text-xs font-medium rounded bg-indigo-600 hover:bg-indigo-500 text-white transition-colors shrink-0 disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap"
            >
              {running ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Play className="w-3.5 h-3.5" />
              )}
              {running ? 'Running…' : 'Run Code'}
            </button>
          )}
        </div>
      </div>

      {/* Main Editor Body */}
      <div className={`relative flex font-mono text-[13px] leading-[1.6] ${heightClass}`}>
        {/* Line Numbers */}
        <div
          ref={gutterRef}
          aria-hidden="true"
          className="w-12 shrink-0 select-none overflow-hidden bg-[#0A0E14] border-r border-slate-800/80 py-3 text-right pr-3 text-slate-600 tabular-nums"
        >
          {lines.map((_, idx) => {
            const lineNum = idx + 1;
            const isErr = errorLine === lineNum;
            return (
              <div
                key={lineNum}
                className={isErr ? 'text-rose-400 font-semibold bg-rose-500/15 -mr-3 pr-3' : ''}
              >
                {lineNum}
              </div>
            );
          })}
        </div>

        {/* Highlighted Overlay + Editable Textarea */}
        <div className="relative flex-1 overflow-hidden">
          <pre
            ref={preRef}
            aria-hidden="true"
            className="absolute inset-0 m-0 py-3 px-4 overflow-hidden pointer-events-none whitespace-pre text-slate-200"
          >
            {lines.map((line, idx) => {
              const isErr = errorLine === idx + 1;
              return (
                <div
                  key={idx}
                  className={isErr ? 'bg-rose-500/15 -mx-4 px-4' : ''}
                >
                  {tokenizeLine(line)}
                </div>
              );
            })}
          </pre>
          <textarea
            ref={textareaRef}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={handleKeyDown}
            onScroll={syncScroll}
            spellCheck={false}
            autoCapitalize="off"
            autoComplete="off"
            autoCorrect="off"
            aria-label="Python code editor"
            className="relative z-10 w-full h-full py-3 px-4 resize-none bg-transparent text-transparent caret-indigo-400 focus:outline-none whitespace-pre overflow-auto selection:bg-indigo-500/35"
          />
        </div>
      </div>
    </div>
  );
}
