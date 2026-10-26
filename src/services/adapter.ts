import {
  Model,
  Workflow,
  ExecutionRun,
  RuntimeStatus,
  AppSettings,
  ApiTestRequest,
  ApiTestResponse,
} from '../types';

export interface IDataAdapter {
  // Runtime
  getRuntimeStatus(): Promise<RuntimeStatus>;
  
  // Models
  getModels(): Promise<Model[]>;
  getModel(id: string): Promise<Model | null>;
  loadModel(id: string): Promise<Model>;
  unloadModel(id: string): Promise<Model>;
  testModelPrompt(modelId: string, prompt: string): Promise<{ response: string; latencyTps: number; durationMs: number; tokens: number }>;
  registerModel(modelData: Partial<Model>): Promise<Model>;

  // Router
  resolveRoute(taskCategory: string, priorities?: { latency?: string; memory?: string }): Promise<{ selectedModelId: string; modelName: string; reason: string }>;

  // Workflows
  getWorkflows(): Promise<Workflow[]>;
  getWorkflow(id: string): Promise<Workflow | null>;
  saveWorkflow(workflow: Workflow): Promise<Workflow>;
  deleteWorkflow(id: string): Promise<boolean>;
  duplicateWorkflow(id: string): Promise<Workflow>;
  
  // Execution
  getRuns(): Promise<ExecutionRun[]>;
  getRun(id: string): Promise<ExecutionRun | null>;
  startWorkflowRun(workflowId: string, initialInputs?: Record<string, any>): Promise<ExecutionRun>;
  resumeRun(runId: string, approved: boolean, feedback?: string): Promise<ExecutionRun>;
  cancelRun(runId: string): Promise<boolean>;

  // Settings
  getSettings(): Promise<AppSettings>;
  updateSettings(settings: Partial<AppSettings>): Promise<AppSettings>;

  // API Playground
  executeApiRequest(request: ApiTestRequest): Promise<ApiTestResponse>;
}
