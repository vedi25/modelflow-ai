import { getAuthBearerHeader } from '../lib/firebase';
import type { ComponentConfig, ExecutionResult } from '../types/modelflow';

export type ExecutionMode = 'script' | 'interface';

export interface ExecutePythonParams {
  code: string;
  inputs: unknown[];
  projectId?: string;
  inputSpecs?: ComponentConfig[];
  outputSpecs?: ComponentConfig[];
  packages?: string[];
  executionMode?: ExecutionMode;
}

export async function parseExecutionResponse(resp: Response): Promise<ExecutionResult> {
  const rawText = await resp.text();
  try {
    const parsed = JSON.parse(rawText) as ExecutionResult;
    if (typeof parsed.ok !== 'boolean') {
      return {
        ok: false,
        engine: 'e2b',
        errorType: 'InvalidEngineResponse',
        error: `Backend returned HTTP ${resp.status} with an unexpected response format.`,
      };
    }
    return parsed;
  } catch {
    return {
      ok: false,
      engine: 'e2b',
      errorType: resp.status === 504 ? 'EngineTimeout' : 'EngineUnavailable',
      error: `Backend returned HTTP ${resp.status} with an unexpected non-JSON response. Please retry shortly.`,
    };
  }
}

export async function executePythonCode(params: ExecutePythonParams): Promise<ExecutionResult> {
  try {
    const authHeaders = await getAuthBearerHeader();
    if (!authHeaders.Authorization) {
      return {
        ok: false,
        engine: 'e2b',
        errorType: 'AuthRequired',
        error: 'Please sign in before executing Python code.',
      };
    }

    const body: Record<string, unknown> = {
      code: params.code,
      inputs: params.inputs,
      executionMode: params.executionMode || 'interface',
    };
    if (params.projectId) {
      body.projectId = params.projectId;
    }
    if (params.inputSpecs) {
      body.inputSpecs = params.inputSpecs.map((c) => ({
        type: c.type,
        label: c.label,
        defaultValue: c.defaultValue,
        min: c.min,
        max: c.max,
        step: c.step,
        lines: c.lines,
        placeholder: c.placeholder,
        choices: c.choices,
        fileTypes: c.fileTypes,
      }));
    }
    if (params.outputSpecs) {
      body.outputSpecs = params.outputSpecs.map((o) => ({ type: o.type, label: o.label }));
    }
    if (params.packages && params.packages.length > 0) {
      body.packages = params.packages;
    }

    const resp = await fetch('/api/python/execute', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...authHeaders,
      },
      body: JSON.stringify(body),
    });

    return await parseExecutionResponse(resp);
  } catch (err) {
    return {
      ok: false,
      engine: 'e2b',
      errorType: 'NetworkError',
      error: err instanceof Error ? err.message : 'Failed to reach Python sandbox API.',
    };
  }
}
