import { IDataAdapter } from './adapter';
import {
  Model,
  Workflow,
  ExecutionRun,
  RuntimeStatus,
  AppSettings,
  ApiTestRequest,
  ApiTestResponse,
} from '../types';
import { REPROLENS_WORKFLOW } from './devAdapter';

export class ApiDataAdapter implements IDataAdapter {
  private baseUrl: string;

  constructor(host = '127.0.0.1', port = 8420) {
    this.baseUrl = `http://${host}:${port}`;
  }

  private async request(url: string, init: RequestInit = {}): Promise<Response> {
    return fetch(url, { ...init, signal: init.signal ?? AbortSignal.timeout(init.method && init.method !== 'GET' ? 300000 : 10000) });
  }

  async getRuntimeStatus(): Promise<RuntimeStatus> {
    const res = await this.request(`${this.baseUrl}/api/runtime/resources`);
    if (!res.ok) throw new Error(`HTTP ${res.status}: ${res.statusText}`);
    return res.json();
  }

  async getModels(): Promise<Model[]> {
    const res = await this.request(`${this.baseUrl}/api/models`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async getModel(id: string): Promise<Model | null> {
    const res = await this.request(`${this.baseUrl}/api/models/${encodeURIComponent(id)}`);
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async loadModel(id: string): Promise<Model> {
    const res = await this.request(`${this.baseUrl}/api/models/${encodeURIComponent(id)}/load`, { method: 'POST' });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return res.json();
  }

  async unloadModel(id: string): Promise<Model> {
    const res = await this.request(`${this.baseUrl}/api/models/${encodeURIComponent(id)}/unload`, { method: 'POST' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async testModelPrompt(
    modelId: string,
    prompt: string
  ): Promise<{ response: string; latencyTps: number; durationMs: number; tokens: number }> {
    const res = await this.request(`${this.baseUrl}/api/models/${encodeURIComponent(modelId)}/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt, maxTokens: 512, temperature: 0.2 }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    return {
      response: data.response,
      latencyTps: data.latencyTps ?? 0,
      durationMs: data.durationMs,
      tokens: data.completionTokens,
    };
  }

  async registerModel(modelData: Partial<Model>): Promise<Model> {
    const res = await this.request(`${this.baseUrl}/api/models`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(modelData),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async resolveRoute(
    taskCategory: string,
    priorities?: { latency?: string; memory?: string }
  ): Promise<{ selectedModelId: string; modelName: string; reason: string }> {
    const res = await this.request(`${this.baseUrl}/api/router/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        taskCategory,
        latencyPriority: priorities?.latency,
        allowFallback: true,
      }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async getWorkflows(): Promise<Workflow[]> {
    const res = await this.request(`${this.baseUrl}/api/workflows`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const list: Workflow[] = await res.json();

    // Ensure built-in ReproLens workflow nodes/edges structure is preserved if empty
    return list.map((w) => {
      if (w.isBuiltin && (!w.nodes || w.nodes.length === 0)) {
        return {
          ...w,
          nodes: REPROLENS_WORKFLOW.nodes,
          edges: REPROLENS_WORKFLOW.edges,
        };
      }
      return w;
    });
  }

  async getWorkflow(id: string): Promise<Workflow | null> {
    const list = await this.getWorkflows();
    return list.find((w) => w.id === id) || null;
  }

  async saveWorkflow(workflow: Workflow): Promise<Workflow> {
    const res = await this.request(`${this.baseUrl}/api/workflows`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(workflow),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async deleteWorkflow(id: string): Promise<boolean> {
    const res = await this.request(`${this.baseUrl}/api/workflows/${id}`, { method: 'DELETE' });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return true;
  }

  async duplicateWorkflow(id: string): Promise<Workflow> {
    const src = await this.getWorkflow(id);
    if (!src) throw new Error('Workflow not found');
    const dup: Workflow = {
      ...JSON.parse(JSON.stringify(src)),
      id: `wf-${Date.now()}`,
      name: `${src.name} (Copy)`,
      isBuiltin: false,
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString(),
      lastRunStatus: 'idle',
    };
    return this.saveWorkflow(dup);
  }

  async getRuns(): Promise<ExecutionRun[]> {
    const res = await this.request(`${this.baseUrl}/api/runs`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async getRun(id: string): Promise<ExecutionRun | null> {
    const res = await this.request(`${this.baseUrl}/api/runs/${id}`);
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async startWorkflowRun(workflowId: string, initialInputs?: Record<string, any>): Promise<ExecutionRun> {
    const res = await this.request(`${this.baseUrl}/api/workflows/${workflowId}/run`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(initialInputs || {}),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async resumeRun(runId: string, approved: boolean, feedback?: string): Promise<ExecutionRun> {
    const res = await this.request(`${this.baseUrl}/api/runs/${runId}/resume`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approved, feedback }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async cancelRun(runId: string): Promise<boolean> {
    await this.resumeRun(runId, false);
    return true;
  }

  async getSettings(): Promise<AppSettings> {
    const response = await this.request(`${this.baseUrl}/api/settings`);
    if (!response.ok) throw new Error(`HTTP ${response.status}: could not load settings`);
    return response.json();
  }

  async updateSettings(settings: Partial<AppSettings>): Promise<AppSettings> {
    const response = await this.request(`${this.baseUrl}/api/settings`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(settings) });
    if (!response.ok) {
      const detail = await response.text();
      throw new Error(`HTTP ${response.status}: ${detail || 'could not save settings'}`);
    }
    return response.json();
  }

  async executeApiRequest(request: ApiTestRequest): Promise<ApiTestResponse> {
    const startTime = performance.now();
    try {
      const res = await this.request(request.endpoint, {
        method: request.method,
        headers: request.headers,
        body: request.method !== 'GET' ? request.body : undefined,
      });
      const text = await res.text();
      let data: unknown = text;
      try { data = JSON.parse(text); } catch { /* Keep non-JSON bodies visible. */ }
      const duration = Math.round(performance.now() - startTime);
      return {
        status: res.status,
        statusText: res.statusText,
        headers: Object.fromEntries(res.headers.entries()),
        body: data,
        durationMs: duration,
      };
    } catch (err: any) {
      return {
        status: 0,
        statusText: 'Network Error',
        headers: {},
        body: { error: err.message },
        durationMs: Math.round(performance.now() - startTime),
      };
    }
  }
}
