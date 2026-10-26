import type { AppSettings, Workflow, ApiTestRequest } from '../types';

export function parseRequestHeaders(text: string): Record<string, string> {
  let headers: unknown;
  try { headers = JSON.parse(text); } catch { throw new Error('Request headers are not valid JSON.'); }
  if (!headers || typeof headers !== 'object' || Array.isArray(headers) || Object.values(headers).some(value => typeof value !== 'string')) throw new Error('Headers must be a JSON object with string values.');
  return headers as Record<string, string>;
}

export function createCurlSnippet(request: ApiTestRequest): string {
  const quote = (value: string) => `'${value.replaceAll("'", "'\\''")}'`;
  const lines = [`curl -X ${request.method} ${quote(request.endpoint)}`, ...Object.entries(request.headers).map(([key, value]) => `  -H ${quote(`${key}: ${value}`)}`)];
  if (request.method !== 'GET' && request.body.trim()) lines.push(`  --data-raw ${quote(request.body)}`);
  return lines.join(' \\\n');
}

export function validateSettings(settings: AppSettings): string | null {
  const ranges: [keyof AppSettings, number, number][] = [
    ['apiPort', 1, 65535], ['maxConcurrency', 1, 8], ['idleUnloadTimeoutMins', 1, 120],
    ['memoryThresholdPercent', 50, 95], ['dataRetentionDays', 1, 365],
  ];
  for (const [key, min, max] of ranges) {
    const value = settings[key];
    if (typeof value !== 'number' || !Number.isInteger(value) || value < min || value > max) return `${({ apiPort: 'Local port', maxConcurrency: 'Concurrency', idleUnloadTimeoutMins: 'Idle timeout', memoryThresholdPercent: 'Memory threshold', dataRetentionDays: 'Retention' } as Record<string, string>)[key]}: enter a whole number between ${min} and ${max}.`;
  }
  if (!settings.apiHost.trim() || !settings.modelsDirectory.trim()) return 'Binding host and models directory are required.';
  return null;
}

export function parseWorkflowImport(text: string): Workflow {
  let input: unknown;
  try { input = JSON.parse(text); } catch { throw new Error('The file is not valid JSON.'); }
  const fail = (message: string): never => { throw new Error(message); };
  if (!input || typeof input !== 'object') return fail('Expected a workflow object.');
  const workflow = input as Workflow;
  if (typeof workflow.name !== 'string' || !workflow.name.trim()) return fail('A workflow name is required.');
  if (!Array.isArray(workflow.nodes) || !Array.isArray(workflow.edges)) return fail('Workflow nodes and edges must be arrays.');
  const ids = new Set<string>();
  const categories = ['input', 'model', 'agent', 'tool', 'control'];
  const types = ['inputNode', 'modelNode', 'agentNode', 'toolNode', 'controlNode'];
  for (const node of workflow.nodes) {
    if (!node || typeof node.id !== 'string' || !node.id.trim() || ids.has(node.id)) return fail('Every node must have a unique, nonempty ID.');
    ids.add(node.id);
    if (!node.position || !Number.isFinite(node.position.x) || !Number.isFinite(node.position.y)) return fail(`Node ${node.id} has an invalid position.`);
    if (!types.includes(node.type) || !node.data || !categories.includes(node.data.category) || typeof node.data.label !== 'string' || typeof node.data.nodeType !== 'string') return fail(`Node ${node.id} has unsupported or incomplete configuration.`);
    if (!node.data.config || typeof node.data.config !== 'object' || Array.isArray(node.data.config)) return fail(`Node ${node.id} requires a configuration object.`);
    node.data.description = typeof node.data.description === 'string' ? node.data.description : '';
    node.data.status = 'idle';
  }
  const edgeIds = new Set<string>();
  for (const edge of workflow.edges) {
    if (!edge || typeof edge.id !== 'string' || !edge.id.trim() || edgeIds.has(edge.id)) return fail('Every connection must have a unique, nonempty ID.');
    edgeIds.add(edge.id);
    if (!ids.has(edge.source) || !ids.has(edge.target) || edge.source === edge.target) return fail(`Connection ${edge.id} must link two existing, distinct nodes.`);
  }
  const now = new Date().toISOString();
  return { ...workflow, id: `wf-${crypto.randomUUID()}`, name: workflow.name.trim(), description: typeof workflow.description === 'string' ? workflow.description : '', version: typeof workflow.version === 'string' ? workflow.version : '1.0.0', isBuiltin: false, createdAt: now, updatedAt: now, lastRunStatus: 'idle', lastRunAt: undefined };
}
