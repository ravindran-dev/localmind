export type ModelFormat = 'GGUF' | 'SafeTensors' | 'PyTorch';
export type ModelStatus = 'loaded' | 'generating' | 'unloaded' | 'loading' | 'error' | 'unavailable';
export type ModelRole = 'fast' | 'coding' | 'embeddings' | 'general' | 'other' | 'fast-classifier' | 'reasoning' | 'code-analysis' | 'embedder';

export interface Model {
  id: string;
  name: string;
  format: ModelFormat;
  quantization: string;
  parameterSize: string;
  fileSize: string;
  contextLength: number;
  path: string;
  status: ModelStatus;
  backend: 'ollama' | 'llama.cpp' | 'vllm' | 'mock';
  roleAlias: ModelRole;
  roles?: string[];
  capabilities?: string[];
  memoryUsageMb: number;
  measuredLatencyTps?: number;
  lastLoadedAt?: string;
  description?: string;
  installed?: boolean;
  modelType?: 'chat' | 'embedding';
  processor?: 'GPU' | 'CPU/GPU' | 'CPU' | null;
  gpuInferenceAvailable?: boolean;
}

export type NodeCategory = 'input' | 'model' | 'agent' | 'tool' | 'control';

export interface WorkflowNodeData {
  label: string;
  category: NodeCategory;
  nodeType: string;
  description: string;
  status?: 'idle' | 'running' | 'completed' | 'error' | 'waiting_approval';
  config: Record<string, any>;
  inputs?: Record<string, any>;
  outputs?: Record<string, any>;
  selectedModel?: string;
  routingReason?: string;
  durationMs?: number;
  error?: string;
  retries?: number;
  [key: string]: any;
}

export interface WorkflowNode {
  id: string;
  type: string;
  position: { x: number; y: number };
  data: WorkflowNodeData;
}

export interface WorkflowEdge {
  id: string;
  source: string;
  target: string;
  sourceHandle?: string | null;
  targetHandle?: string | null;
  animated?: boolean;
  label?: string;
}

export interface Workflow {
  id: string;
  name: string;
  description: string;
  version: string;
  isBuiltin?: boolean;
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
  createdAt: string;
  updatedAt: string;
  lastRunStatus?: 'completed' | 'failed' | 'running' | 'idle' | 'paused_approval';
  lastRunAt?: string;
}

export type EventType =
  | 'node_start'
  | 'node_complete'
  | 'model_routed'
  | 'tool_call'
  | 'approval_requested'
  | 'approval_granted'
  | 'approval_rejected'
  | 'error'
  | 'log';

export interface ExecutionEvent {
  id: string;
  timestamp: string;
  nodeId: string;
  nodeLabel: string;
  eventType: EventType;
  message: string;
  details?: any;
}

export interface ApprovalRequest {
  nodeId: string;
  action: string;
  prompt: string;
  data: any;
  requestedAt: string;
}

export interface ExecutionRun {
  id: string;
  workflowId: string;
  workflowName: string;
  status: 'running' | 'completed' | 'failed' | 'paused_approval' | 'cancelled';
  startedAt: string;
  completedAt?: string;
  durationMs?: number;
  totalTokens?: number;
  promptTokens?: number;
  completionTokens?: number;
  events: ExecutionEvent[];
  approvalState?: ApprovalRequest;
  finalOutput?: any;
}

export interface RuntimeStatus {
  status: 'online' | 'degraded' | 'offline';
  host: string;
  port: number;
  memoryUsedMb: number;
  memoryTotalMb: number;
  cpuUsagePercent: number;
  activeJobs: number;
  loadedModelsCount: number;
  backendEngine: string;
  loopbackEnforced: boolean;
  uptimeSeconds: number;
  ollamaAvailable?: boolean;
  ollamaBaseUrl?: string;
  ollamaVersion?: string | null;
  gpuInferenceAvailable?: boolean;
  nvidiaGpuDetected?: boolean;
  usingCpuOffload?: boolean;
  activeGenerations?: number;
  loadedModels?: string[];
  localOnly?: boolean;
  cloudFallbackAllowed?: boolean;
}

export interface AppSettings {
  apiHost: string;
  apiPort: number;
  defaultModelAlias: ModelRole;
  inferenceEngine: string;
  modelsDirectory: string;
  maxConcurrency: number;
  idleUnloadTimeoutMins: number;
  memoryThresholdPercent: number;
  enableSecretRedaction: boolean;
  secretRedactionPatterns: string[];
  loopbackOnly: boolean;
  requireHumanApprovalForSandbox: boolean;
  dataRetentionDays: number;
}

export interface ApiTestRequest {
  endpoint: string;
  method: 'GET' | 'POST' | 'PUT' | 'DELETE';
  headers: Record<string, string>;
  body: string;
}

export interface ApiTestResponse {
  status: number;
  statusText: string;
  headers: Record<string, string>;
  body: any;
  durationMs: number;
}
