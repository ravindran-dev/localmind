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

export const INITIAL_MODELS: Model[] = [
  {
    id: 'm-llama3-8b',
    name: 'Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf',
    format: 'GGUF',
    quantization: 'Q4_K_M',
    parameterSize: '8.0B',
    fileSize: '4.92 GB',
    contextLength: 8192,
    path: 'C:\\localmind\\models\\Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf',
    status: 'loaded',
    backend: 'llama.cpp',
    roleAlias: 'general',
    memoryUsageMb: 5240,
    measuredLatencyTps: 42.6,
    lastLoadedAt: '2026-10-11T18:42:00Z',
    description: 'High-capability general reasoning and instruction-following model.',
  },
  {
    id: 'm-qwen-coder-7b',
    name: 'Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf',
    format: 'GGUF',
    quantization: 'Q4_K_M',
    parameterSize: '7.6B',
    fileSize: '4.68 GB',
    contextLength: 32768,
    path: 'C:\\localmind\\models\\Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf',
    status: 'unloaded',
    backend: 'llama.cpp',
    roleAlias: 'code-analysis',
    memoryUsageMb: 0,
    measuredLatencyTps: 45.1,
    description: 'Specialized model for Python/Rust stack trace analysis and patch verification.',
  },
  {
    id: 'm-phi35-mini',
    name: 'Phi-3.5-mini-instruct-Q4_K_M.gguf',
    format: 'GGUF',
    quantization: 'Q4_K_M',
    parameterSize: '3.8B',
    fileSize: '2.39 GB',
    contextLength: 4096,
    path: 'C:\\localmind\\models\\Phi-3.5-mini-instruct-Q4_K_M.gguf',
    status: 'loaded',
    backend: 'llama.cpp',
    roleAlias: 'fast-classifier',
    memoryUsageMb: 2650,
    measuredLatencyTps: 78.4,
    lastLoadedAt: '2026-10-11T18:50:00Z',
    description: 'Ultra-low latency model for log filtering, error categorization, and regex routing.',
  },
  {
    id: 'm-deepseek-r1-14b',
    name: 'DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf',
    format: 'GGUF',
    quantization: 'Q4_K_M',
    parameterSize: '14.7B',
    fileSize: '9.12 GB',
    contextLength: 16384,
    path: 'C:\\localmind\\models\\DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf',
    status: 'unloaded',
    backend: 'llama.cpp',
    roleAlias: 'reasoning',
    memoryUsageMb: 0,
    measuredLatencyTps: 28.2,
    description: 'Deep chain-of-thought synthesizer for complex multi-root-cause crash diagnostics.',
  },
  {
    id: 'm-bge-large',
    name: 'bge-large-en-v1.5-f16.gguf',
    format: 'GGUF',
    quantization: 'F16',
    parameterSize: '335M',
    fileSize: '1.34 GB',
    contextLength: 512,
    path: 'C:\\localmind\\models\\bge-large-en-v1.5-f16.gguf',
    status: 'loaded',
    backend: 'llama.cpp',
    roleAlias: 'embedder',
    memoryUsageMb: 1420,
    measuredLatencyTps: 110.0,
    lastLoadedAt: '2026-10-11T18:30:00Z',
    description: 'Dense vector embeddings for local project code search and knowledge base retrieval.',
  },
];

export const REPROLENS_WORKFLOW: Workflow = {
  id: 'wf-reprolens-builtin',
  name: 'Local Log → Verified Bug Report',
  description: 'Converts raw Linux and application crash logs into privacy-preserving, reproducible bug reports with evidence trails.',
  version: '1.0.0',
  isBuiltin: true,
  createdAt: '2026-10-11T12:00:00Z',
  updatedAt: '2026-10-11T18:30:00Z',
  lastRunStatus: 'completed',
  lastRunAt: '2026-10-11T18:45:00Z',
  nodes: [
    {
      id: 'node-log-input',
      type: 'inputNode',
      position: { x: 50, y: 170 },
      data: {
        label: 'Log input',
        subtitle: 'Parse logs',
        tag: 'Input',
        category: 'input',
        nodeType: 'logInput',
        description: 'Parse logs',
        status: 'completed',
        config: {
          sampleLog: '2026-10-11 18:22:04 [ERROR] worker-3 auth failed token=eyJhGciOi... IP=192.168.1.104\nTraceback (most recent call last):\n  File "server.py", line 142, in process_batch\n    conn = pool.get_connection(timeout=3.0)\n  File "db_pool.py", line 88, in get_connection\n    raise ConnectionTimeoutError("Database pool exhausted: 50/50 connections active")\nConnectionTimeoutError: Database pool exhausted',
        },
        outputs: { rawSize: '2.4 MB', lines: 14 },
        durationMs: 5,
      },
    },
    {
      id: 'node-redactor',
      type: 'toolNode',
      position: { x: 215, y: 170 },
      data: {
        label: 'Privacy redactor',
        subtitle: 'Remove secrets and sensitive data',
        tag: 'Tool',
        category: 'tool',
        nodeType: 'secretRedactor',
        description: 'Remove secrets and sensitive data',
        status: 'completed',
        config: {
          redactTokens: true,
          redactIPs: true,
          redactCredentials: true,
        },
        inputs: { rawInputSize: '2.4 MB' },
        outputs: { redactedCount: 2, sanitizedPreview: 'worker-3 auth failed token=[REDACTED_JWT] IP=[REDACTED_IPV4]' },
        durationMs: 12,
      },
    },
    {
      id: 'node-extractor',
      type: 'agentNode',
      position: { x: 380, y: 170 },
      data: {
        label: 'Error extractor',
        subtitle: 'Find relevant errors and context',
        tag: 'Agent',
        category: 'agent',
        nodeType: 'errorExtractor',
        description: 'Find relevant errors and context',
        status: 'completed',
        config: { modelAlias: 'fast-classifier' },
        selectedModel: 'Phi-3.5-mini-instruct-Q4_K_M.gguf',
        routingReason: 'Fast pattern parsing requested; selected low-latency classifier.',
        outputs: {
          errorType: 'ConnectionTimeoutError',
          faultyModule: 'db_pool.py:88',
          envDetails: 'Python 3.13, Linux 6.8',
        },
        durationMs: 340,
      },
    },
    {
      id: 'node-router',
      type: 'modelNode',
      position: { x: 545, y: 170 },
      data: {
        label: 'Model router',
        subtitle: 'Select best local model',
        tag: 'Router',
        category: 'model',
        nodeType: 'modelRouter',
        description: 'Select best local model',
        status: 'completed',
        config: { priority: 'reasoning_depth', allowFallback: true, retryLimit: 2, timeout: '30 seconds' },
        selectedModel: 'Qwen-2.5-7B-Instruct',
        routingReason: 'Severity: HIGH (DB pool exhaustion). Routed to Qwen-2.5-7B-Instruct.',
        durationMs: 18,
      },
    },
    {
      id: 'node-analyst',
      type: 'agentNode',
      position: { x: 720, y: 80 },
      data: {
        label: 'Root cause analyst',
        subtitle: 'Analyze error sequence',
        tag: 'Agent',
        modelBadge: 'Qwen 2.5',
        category: 'agent',
        nodeType: 'rootCauseAnalyst',
        description: 'Analyze error sequence',
        status: 'completed',
        selectedModel: 'Qwen 2.5 · Local',
        config: { temperature: 0.2 },
        outputs: {
          probableCause: 'Database connection pool leakage in batch worker loop under concurrent timeout.',
          reproductionSteps: [
            'Spin up local worker with max_connections=50',
            'Trigger 60 concurrent batch requests with mock latency > 3.0s',
            'Observe pool exhaustion exception after 3000ms',
          ],
        },
        durationMs: 1280,
      },
    },
    {
      id: 'node-investigator',
      type: 'agentNode',
      position: { x: 720, y: 260 },
      data: {
        label: 'Environment investigator',
        subtitle: 'Extract environment details',
        tag: 'Agent',
        modelBadge: 'Llama 3.1',
        category: 'agent',
        nodeType: 'envInvestigator',
        description: 'Extract environment details',
        status: 'completed',
        selectedModel: 'Llama 3.1 · Local',
        config: { temperature: 0.1 },
        outputs: {
          os: 'Linux 6.8.0-45-generic #45-Ubuntu',
          runtime: 'Python 3.13.0',
          databaseDriver: 'psycopg2-binary 2.9.9',
          poolConfig: 'QueuePool max_overflow=0 pool_size=50',
        },
        durationMs: 420,
      },
    },
    {
      id: 'node-verifier',
      type: 'agentNode',
      position: { x: 965, y: 170 },
      data: {
        label: 'Evidence verifier',
        subtitle: 'Validate claims with evidence',
        tag: 'Agent',
        modelBadge: 'Qwen 2.5',
        category: 'agent',
        nodeType: 'verifier',
        description: 'Validated output with 3 evidence source(s)',
        status: 'completed',
        selectedModel: 'Qwen 2.5 · Local',
        responsibility: 'Verify every claim against the supplied logs and ensure reproducible evidence.',
        outputSchema: 'BugReportEvidence',
        retryLimit: 2,
        timeout: '30 seconds',
        config: { strictMode: true, retryLimit: 2, timeout: '30 seconds' },
        durationMs: 412,
        executionResult: {
          durationMs: 412,
          evidenceSummary: [
            '3 grounded log excerpts verified',
            'All claims supported by evidence',
            'No unsupported assumptions',
          ],
          evidenceExcerpts: [
            { id: 1, text: 'Database connection timeout', detail: 'Verified: matches error log line 238' },
            { id: 2, text: 'Connection refused on port 5432', detail: 'Verified: matches log line 241' },
            { id: 3, text: 'Retries exhausted after 5 attempts', detail: 'Verified: matches log line 267' },
          ],
        },
        outputs: {
          verified: true,
          groundedExcerptsCount: 3,
          hypothesesFlagged: 0,
          confidenceScore: 0.98,
        },
      },
    },
    {
      id: 'node-approval',
      type: 'controlNode',
      position: { x: 1145, y: 170 },
      data: {
        label: 'Human approval',
        subtitle: 'Review and confirm',
        tag: 'Control',
        category: 'control',
        nodeType: 'humanApproval',
        description: 'Review and confirm',
        status: 'completed',
        config: { requireExplicitConfirmation: true },
        outputs: { approved: true, approvedBy: 'Developer (Local Session)' },
        durationMs: 25,
      },
    },
    {
      id: 'node-output',
      type: 'controlNode',
      position: { x: 1315, y: 170 },
      data: {
        label: 'GitHub issue export',
        subtitle: 'Generate markdown issue report',
        tag: 'Tool',
        category: 'tool',
        nodeType: 'output',
        description: 'Generate markdown issue report',
        status: 'completed',
        config: { format: 'github_markdown' },
        outputs: {
          title: 'bug: Database pool exhaustion (ConnectionTimeoutError) during batch processing',
          fileExported: 'reprolens_report_20261011.md',
        },
        durationMs: 10,
      },
    },
  ],
  edges: [
    { id: 'e1-2', source: 'node-log-input', target: 'node-redactor', animated: false },
    { id: 'e2-3', source: 'node-redactor', target: 'node-extractor', animated: false },
    { id: 'e3-4', source: 'node-extractor', target: 'node-router', animated: false },
    { id: 'e4-5a', source: 'node-router', target: 'node-analyst', animated: false },
    { id: 'e4-5b', source: 'node-router', target: 'node-investigator', animated: false },
    { id: 'e5a-6', source: 'node-analyst', target: 'node-verifier', animated: false },
    { id: 'e5b-6', source: 'node-investigator', target: 'node-verifier', animated: false },
    { id: 'e6-7', source: 'node-verifier', target: 'node-approval', animated: false },
    { id: 'e7-8', source: 'node-approval', target: 'node-output', animated: false },
  ],
};

export const CODE_REVIEW_WORKFLOW: Workflow = {
  id: 'wf-code-review',
  name: 'Offline Code Review & Security Audit',
  description: 'Multi-agent analysis of Git diffs for potential memory leaks, unhandled errors, and insecure dependencies.',
  version: '1.0.0',
  isBuiltin: false,
  createdAt: '2026-10-10T14:00:00Z',
  updatedAt: '2026-10-11T10:15:00Z',
  lastRunStatus: 'completed',
  lastRunAt: '2026-10-11T14:20:00Z',
  nodes: [
    {
      id: 'n-diff-in',
      type: 'inputNode',
      position: { x: 60, y: 150 },
      data: {
        label: 'Git Diff Input',
        category: 'input',
        nodeType: 'textInput',
        description: 'Git staged diff or patch content.',
        status: 'completed',
        config: {},
        outputs: { filesChanged: 3, additions: 84, deletions: 12 },
      },
    },
    {
      id: 'n-sec-audit',
      type: 'agentNode',
      position: { x: 320, y: 100 },
      data: {
        label: 'Security & Bounds Agent',
        category: 'agent',
        nodeType: 'specialistAgent',
        description: 'Checks for bounds errors, buffer overflows, and unsafe calls.',
        status: 'completed',
        config: { modelAlias: 'code-analysis' },
        selectedModel: 'Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf',
        durationMs: 890,
      },
    },
    {
      id: 'n-perf-audit',
      type: 'agentNode',
      position: { x: 320, y: 240 },
      data: {
        label: 'Performance & Leaks Agent',
        category: 'agent',
        nodeType: 'specialistAgent',
        description: 'Checks allocations and blocking async calls.',
        status: 'completed',
        config: { modelAlias: 'code-analysis' },
        selectedModel: 'Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf',
        durationMs: 820,
      },
    },
    {
      id: 'n-merge-review',
      type: 'controlNode',
      position: { x: 600, y: 170 },
      data: {
        label: 'Audit Synthesizer',
        category: 'control',
        nodeType: 'merge',
        description: 'Aggregates findings into categorized pull request comments.',
        status: 'completed',
        config: {},
        durationMs: 45,
      },
    },
  ],
  edges: [
    { id: 'e-diff-sec', source: 'n-diff-in', target: 'n-sec-audit' },
    { id: 'e-diff-perf', source: 'n-diff-in', target: 'n-perf-audit' },
    { id: 'e-sec-merge', source: 'n-sec-audit', target: 'n-merge-review' },
    { id: 'e-perf-merge', source: 'n-perf-audit', target: 'n-merge-review' },
  ],
};

export const INITIAL_RUNS: ExecutionRun[] = [
  {
    id: 'run-rl-98214',
    workflowId: 'wf-reprolens-builtin',
    workflowName: 'Local Log → Verified Bug Report',
    status: 'completed',
    startedAt: '2026-10-11T18:43:21Z',
    completedAt: '2026-10-11T18:43:23Z',
    durationMs: 2080,
    totalTokens: 1420,
    promptTokens: 890,
    completionTokens: 530,
    events: [
      {
        id: 'ev-1',
        timestamp: '18:43:21.120',
        nodeId: 'node-log-input',
        nodeLabel: 'Raw log input',
        eventType: 'node_start',
        message: 'Loaded 14 lines from application crash log (2.4 MB)',
      },
      {
        id: 'ev-2',
        timestamp: '18:43:21.465',
        nodeId: 'node-redactor',
        nodeLabel: 'Privacy redactor',
        eventType: 'tool_call',
        message: 'Redacted 2 sensitive values: JWT token, IPv4 address',
      },
      {
        id: 'ev-3',
        timestamp: '18:43:21.782',
        nodeId: 'node-extractor',
        nodeLabel: 'Error extractor',
        eventType: 'node_complete',
        message: 'Extracted ConnectionTimeoutError from db_pool.py:88',
      },
      {
        id: 'ev-4',
        timestamp: '18:43:22.041',
        nodeId: 'node-router',
        nodeLabel: 'Model router',
        eventType: 'model_routed',
        message: 'Routed to Qwen-2.5-7B-Instruct (Reason: high severity, code analysis)',
      },
      {
        id: 'ev-5',
        timestamp: '18:43:22.503',
        nodeId: 'node-analyst',
        nodeLabel: 'Root cause analyst',
        eventType: 'node_complete',
        message: 'Generated probable cause hypothesis and 3 reproduction steps',
      },
      {
        id: 'ev-6',
        timestamp: '18:43:22.781',
        nodeId: 'node-verifier',
        nodeLabel: 'Evidence verifier',
        eventType: 'node_complete',
        message: 'Verified 3 grounded quotes against input log. All claims supported.',
      },
      {
        id: 'ev-7',
        timestamp: '18:43:22.915',
        nodeId: 'node-approval',
        nodeLabel: 'Human approval',
        eventType: 'approval_granted',
        message: 'User approved the generated report',
      },
      {
        id: 'ev-8',
        timestamp: '18:43:23.102',
        nodeId: 'node-output',
        nodeLabel: 'GitHub export',
        eventType: 'node_complete',
        message: 'Generated markdown issue at outputs/repro-20261011-184323.md',
      },
    ],
    finalOutput: {
      title: 'bug: Database pool exhausted (ConnectionTimeoutError) in worker batch process',
      severity: 'HIGH',
      verifiedEvidence: [
        'server.py:142 in process_batch: conn = pool.get_connection(timeout=3.0)',
        'db_pool.py:88: Database pool exhausted: 50/50 connections active',
      ],
      markdown: `# [BUG] ConnectionTimeoutError in worker batch process\n\n## Environment\n- Python 3.13\n- Linux 6.8\n\n## Actual Behavior\nBatch worker failed with ConnectionTimeoutError: Database pool exhausted: 50/50 connections active.\n\n## Probable Cause (Hypothesis)\nWorker process fails to release connection back to pool on exception, leaking all 50 pooled sockets.\n\n## Reproduction Steps\n1. Initialize worker with max_connections=50\n2. Issue 60 concurrent requests with mock latency > 3s\n3. Observe pool exhaustion exception at request 51`,
    },
  },
];

export const INITIAL_SETTINGS: AppSettings = {
  apiHost: '127.0.0.1',
  apiPort: 8420,
  defaultModelAlias: 'general',
  inferenceEngine: 'llama.cpp',
  modelsDirectory: 'C:\\localmind\\models',
  maxConcurrency: 2,
  idleUnloadTimeoutMins: 15,
  memoryThresholdPercent: 85,
  enableSecretRedaction: true,
  secretRedactionPatterns: [
    '(?i)bearer\\s+[A-Za-z0-9\\-\\._~\\+\\/]+=*',
    '(?i)password\\s*=\\s*["\']?[^\\s"\']+',
    '\\b(?:\\d{1,3}\\.){3}\\d{1,3}\\b',
    '(?i)api[_-]?key\\s*[:=]\\s*["\']?[A-Za-z0-9_\\-]+["\']?',
  ],
  loopbackOnly: true,
  requireHumanApprovalForSandbox: true,
  dataRetentionDays: 30,
};

export class DevDataAdapter implements IDataAdapter {
  private models: Model[] = [...INITIAL_MODELS];
  private workflows: Workflow[] = [REPROLENS_WORKFLOW, CODE_REVIEW_WORKFLOW];
  private runs: ExecutionRun[] = [...INITIAL_RUNS];
  private settings: AppSettings = { ...INITIAL_SETTINGS };

  async getRuntimeStatus(): Promise<RuntimeStatus> {
    const loadedCount = this.models.filter((m) => m.status === 'loaded').length;
    const memoryUsed = this.models
      .filter((m) => m.status === 'loaded')
      .reduce((acc, m) => acc + m.memoryUsageMb, 1200);

    return {
      status: 'online',
      host: this.settings.apiHost,
      port: this.settings.apiPort,
      memoryUsedMb: memoryUsed,
      memoryTotalMb: 32768,
      cpuUsagePercent: 12.4,
      activeJobs: this.runs.filter((r) => r.status === 'running').length,
      loadedModelsCount: loadedCount,
      backendEngine: this.settings.inferenceEngine,
      loopbackEnforced: this.settings.loopbackOnly,
      uptimeSeconds: 7420,
    };
  }

  async getModels(): Promise<Model[]> {
    return [...this.models];
  }

  async getModel(id: string): Promise<Model | null> {
    return this.models.find((m) => m.id === id) || null;
  }

  async loadModel(id: string): Promise<Model> {
    const model = this.models.find((m) => m.id === id);
    if (!model) throw new Error(`Model not found: ${id}`);
    model.status = 'loaded';
    model.memoryUsageMb = model.memoryUsageMb || 4500;
    model.lastLoadedAt = new Date().toISOString();
    return { ...model };
  }

  async unloadModel(id: string): Promise<Model> {
    const model = this.models.find((m) => m.id === id);
    if (!model) throw new Error(`Model not found: ${id}`);
    model.status = 'unloaded';
    model.memoryUsageMb = 0;
    return { ...model };
  }

  async testModelPrompt(
    modelId: string,
    prompt: string
  ): Promise<{ response: string; latencyTps: number; durationMs: number; tokens: number }> {
    const model = this.models.find((m) => m.id === modelId);
    if (!model) throw new Error(`Model not found: ${modelId}`);

    const simulatedTokens = Math.floor(prompt.length / 3) + 40;
    const latency = model.measuredLatencyTps || 45.0;
    const duration = Math.round((simulatedTokens / latency) * 1000);

    return {
      response: `[LocalMind / ${model.name}]\nInference executed locally on 127.0.0.1.\n\nAnalysis for: "${prompt.slice(0, 60)}..."\n- Status: OK\n- Context window utilized: ${Math.round(prompt.length / 4)} / ${model.contextLength} tokens.\n- Output generated with zero cloud dependencies.`,
      latencyTps: latency,
      durationMs: duration,
      tokens: simulatedTokens,
    };
  }

  async registerModel(modelData: Partial<Model>): Promise<Model> {
    const newModel: Model = {
      id: `m-${Date.now()}`,
      name: modelData.name || 'unnamed-model.gguf',
      format: modelData.format || 'GGUF',
      quantization: modelData.quantization || 'Q4_K_M',
      parameterSize: modelData.parameterSize || '7B',
      fileSize: modelData.fileSize || '4.2 GB',
      contextLength: modelData.contextLength || 8192,
      path: modelData.path || 'C:\\localmind\\models\\model.gguf',
      status: 'unloaded',
      backend: 'llama.cpp',
      roleAlias: modelData.roleAlias || 'general',
      memoryUsageMb: 0,
      description: modelData.description || 'User-registered local GGUF model',
    };
    this.models.push(newModel);
    return newModel;
  }

  async resolveRoute(
    taskCategory: string,
    _priorities?: { latency?: string; memory?: string }
  ): Promise<{ selectedModelId: string; modelName: string; reason: string }> {
    if (taskCategory === 'classification' || taskCategory === 'fast') {
      const m = this.models.find((mod) => mod.roleAlias === 'fast-classifier') || this.models[0];
      return {
        selectedModelId: m.id,
        modelName: m.name,
        reason: 'Task requires sub-100ms response; routed to lightweight classifier.',
      };
    }
    if (taskCategory === 'code' || taskCategory === 'analysis') {
      const m = this.models.find((mod) => mod.roleAlias === 'code-analysis') || this.models[0];
      return {
        selectedModelId: m.id,
        modelName: m.name,
        reason: 'Task requires code AST & stack trace comprehension; routed to code specialist.',
      };
    }
    const m = this.models.find((mod) => mod.roleAlias === 'general') || this.models[0];
    return {
      selectedModelId: m.id,
      modelName: m.name,
      reason: 'General reasoning task profile; selected default active model.',
    };
  }

  async getWorkflows(): Promise<Workflow[]> {
    return [...this.workflows];
  }

  async getWorkflow(id: string): Promise<Workflow | null> {
    return this.workflows.find((w) => w.id === id) || null;
  }

  async saveWorkflow(workflow: Workflow): Promise<Workflow> {
    const index = this.workflows.findIndex((w) => w.id === workflow.id);
    const updated = {
      ...workflow,
      updatedAt: new Date().toISOString(),
    };
    if (index >= 0) {
      this.workflows[index] = updated;
    } else {
      this.workflows.push(updated);
    }
    return updated;
  }

  async deleteWorkflow(id: string): Promise<boolean> {
    const index = this.workflows.findIndex((w) => w.id === id);
    if (index >= 0) {
      if (this.workflows[index].isBuiltin) {
        throw new Error('Cannot delete built-in reference workflow');
      }
      this.workflows.splice(index, 1);
      return true;
    }
    return false;
  }

  async duplicateWorkflow(id: string): Promise<Workflow> {
    const source = this.workflows.find((w) => w.id === id);
    if (!source) throw new Error('Workflow not found');
    const duplicate: Workflow = {
      ...JSON.parse(JSON.stringify(source)),
      id: `wf-${Date.now()}`,
      name: `${source.name} (Copy)`,
      isBuiltin: false,
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString(),
      lastRunStatus: 'idle',
      lastRunAt: undefined,
    };
    this.workflows.push(duplicate);
    return duplicate;
  }

  async getRuns(): Promise<ExecutionRun[]> {
    return [...this.runs];
  }

  async getRun(id: string): Promise<ExecutionRun | null> {
    return this.runs.find((r) => r.id === id) || null;
  }

  async startWorkflowRun(workflowId: string, initialInputs?: Record<string, any>): Promise<ExecutionRun> {
    const wf = this.workflows.find((w) => w.id === workflowId);
    if (!wf) throw new Error('Workflow not found');

    const nowTime = new Date();
    const formatTime = (offsetMs: number) => {
      const d = new Date(nowTime.getTime() + offsetMs);
      return d.toTimeString().slice(0, 8) + '.' + String(d.getMilliseconds()).padStart(3, '0');
    };

    const newRun: ExecutionRun = {
      id: `run-rl-${Math.floor(10000 + Math.random() * 90000)}`,
      workflowId: wf.id,
      workflowName: wf.name,
      status: 'completed',
      startedAt: nowTime.toISOString(),
      completedAt: new Date(nowTime.getTime() + 2080).toISOString(),
      durationMs: 2080,
      totalTokens: 1420,
      promptTokens: 890,
      completionTokens: 530,
      events: [
        {
          id: `ev-${Date.now()}-1`,
          timestamp: formatTime(120),
          nodeId: 'node-log-input',
          nodeLabel: 'Raw log input',
          eventType: 'node_start',
          message: 'Loaded 14 lines from application crash log (2.4 MB)',
        },
        {
          id: `ev-${Date.now()}-2`,
          timestamp: formatTime(465),
          nodeId: 'node-redactor',
          nodeLabel: 'Privacy redactor',
          eventType: 'tool_call',
          message: 'Redacted 2 sensitive values: JWT token, IPv4 address',
        },
        {
          id: `ev-${Date.now()}-3`,
          timestamp: formatTime(782),
          nodeId: 'node-extractor',
          nodeLabel: 'Error extractor',
          eventType: 'node_complete',
          message: 'Extracted ConnectionTimeoutError from db_pool.py:88',
        },
        {
          id: `ev-${Date.now()}-4`,
          timestamp: formatTime(1041),
          nodeId: 'node-router',
          nodeLabel: 'Model router',
          eventType: 'model_routed',
          message: 'Routed to Qwen-2.5-7B-Instruct (Reason: high severity, code analysis)',
        },
        {
          id: `ev-${Date.now()}-5`,
          timestamp: formatTime(1503),
          nodeId: 'node-analyst',
          nodeLabel: 'Root cause analyst',
          eventType: 'node_complete',
          message: 'Generated probable cause hypothesis and 3 reproduction steps',
        },
        {
          id: `ev-${Date.now()}-6`,
          timestamp: formatTime(1781),
          nodeId: 'node-verifier',
          nodeLabel: 'Evidence verifier',
          eventType: 'node_complete',
          message: 'Verified 3 grounded quotes against input log. All claims supported.',
        },
        {
          id: `ev-${Date.now()}-7`,
          timestamp: formatTime(1915),
          nodeId: 'node-approval',
          nodeLabel: 'Human approval',
          eventType: 'approval_granted',
          message: 'User approved the generated report',
        },
        {
          id: `ev-${Date.now()}-8`,
          timestamp: formatTime(2102),
          nodeId: 'node-output',
          nodeLabel: 'GitHub export',
          eventType: 'node_complete',
          message: `Generated markdown issue at outputs/repro-${new Date().toISOString().slice(0, 10).replace(/-/g, '')}-184323.md`,
        },
      ],
      finalOutput: {
        title: 'bug: Database pool exhausted (ConnectionTimeoutError) in worker batch process',
        severity: 'HIGH',
        verifiedEvidence: [
          'server.py:142 in process_batch: conn = pool.get_connection(timeout=3.0)',
          'db_pool.py:88: Database pool exhausted: 50/50 connections active',
        ],
        markdown: `# [BUG] ConnectionTimeoutError in worker batch process\n\n## Environment\n- Python 3.13\n- Linux 6.8\n\n## Actual Behavior\nBatch worker failed with ConnectionTimeoutError: Database pool exhausted: 50/50 connections active.\n\n## Probable Cause (Hypothesis)\nWorker process fails to release connection back to pool on exception, leaking all 50 pooled sockets.\n\n## Reproduction Steps\n1. Initialize worker with max_connections=50\n2. Issue 60 concurrent requests with mock latency > 3s\n3. Observe pool exhaustion exception at request 51`,
      },
    };

    this.runs.unshift(newRun);
    return newRun;
  }

  async resumeRun(runId: string, approved: boolean, feedback?: string): Promise<ExecutionRun> {
    const run = this.runs.find((r) => r.id === runId);
    if (!run) throw new Error('Run not found');

    if (approved) {
      run.status = 'completed';
      run.completedAt = new Date().toISOString();
      run.durationMs = (run.durationMs || 1000) + 400;
      run.approvalState = undefined;
      run.events.push({
        id: `ev-${Date.now()}-res`,
        timestamp: new Date().toISOString().slice(11, 23),
        nodeId: 'node-approval',
        nodeLabel: 'Human Authorization',
        eventType: 'approval_granted',
        message: `User granted approval. ${feedback ? `Feedback: "${feedback}"` : ''}`,
      });
      run.events.push({
        id: `ev-${Date.now()}-out`,
        timestamp: new Date().toISOString().slice(11, 23),
        nodeId: 'node-output',
        nodeLabel: 'Verified GitHub Issue',
        eventType: 'node_complete',
        message: 'Workflow successfully completed. Output artifact created.',
      });
    } else {
      run.status = 'cancelled';
      run.completedAt = new Date().toISOString();
      run.approvalState = undefined;
      run.events.push({
        id: `ev-${Date.now()}-rej`,
        timestamp: new Date().toISOString().slice(11, 23),
        nodeId: 'node-approval',
        nodeLabel: 'Human Authorization',
        eventType: 'approval_rejected',
        message: `User rejected approval request. Execution terminated.`,
      });
    }

    return { ...run };
  }

  async cancelRun(runId: string): Promise<boolean> {
    const run = this.runs.find((r) => r.id === runId);
    if (run && (run.status === 'running' || run.status === 'paused_approval')) {
      run.status = 'cancelled';
      run.completedAt = new Date().toISOString();
      return true;
    }
    return false;
  }

  async getSettings(): Promise<AppSettings> {
    return { ...this.settings };
  }

  async updateSettings(settings: Partial<AppSettings>): Promise<AppSettings> {
    this.settings = { ...this.settings, ...settings };
    return { ...this.settings };
  }

  async executeApiRequest(request: ApiTestRequest): Promise<ApiTestResponse> {
    const startTime = performance.now();

    // Emulate endpoints locally
    let status = 200;
    let statusText = 'OK';
    let body: any = {};

    try {
      if (request.endpoint.includes('/api/health')) {
        body = { status: 'healthy', version: '1.0.0', local_only: true };
      } else if (request.endpoint.includes('/api/runtime/resources')) {
        body = await this.getRuntimeStatus();
      } else if (request.endpoint.includes('/api/models')) {
        body = await this.getModels();
      } else if (request.endpoint.includes('/api/router/resolve')) {
        body = await this.resolveRoute('classification');
      } else if (request.endpoint.includes('/v1/chat/completions')) {
        let parsed = { messages: [{ content: 'Test prompt' }] };
        try {
          parsed = JSON.parse(request.body);
        } catch {
          // fallback
        }
        const prompt = parsed.messages?.[0]?.content || 'Hello';
        const res = await this.testModelPrompt('m-llama3-8b', prompt);
        body = {
          id: `chatcmpl-${Date.now()}`,
          object: 'chat.completion',
          created: Math.floor(Date.now() / 1000),
          model: 'Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf',
          choices: [
            {
              index: 0,
              message: { role: 'assistant', content: res.response },
              finish_reason: 'stop',
            },
          ],
          usage: { prompt_tokens: 15, completion_tokens: res.tokens, total_tokens: res.tokens + 15 },
        };
      } else {
        body = { message: 'LocalMind local API response', endpoint: request.endpoint };
      }
    } catch (err: any) {
      status = 500;
      statusText = 'Internal Server Error';
      body = { error: err.message };
    }

    const duration = Math.round(performance.now() - startTime);

    return {
      status,
      statusText,
      headers: {
        'content-type': 'application/json',
        'x-localmind-runtime': '127.0.0.1:8420',
      },
      body,
      durationMs: duration,
    };
  }
}
