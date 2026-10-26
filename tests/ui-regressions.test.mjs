import test from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'rolldown';

async function loadModule(input) {
  const result = await build({ input, output: { format: 'esm' }, write: false });
  const chunk = result.output.find(item => item.type === 'chunk' && item.isEntry);
  return import(`data:text/javascript;base64,${Buffer.from(chunk.code).toString('base64')}`);
}
const { parseWorkflowImport, validateSettings, parseRequestHeaders, createCurlSnippet } = await loadModule('src/services/uiValidation.ts');
const { ApiDataAdapter } = await loadModule('src/services/apiAdapter.ts');
const settings = { apiPort: 8420, maxConcurrency: 2, idleUnloadTimeoutMins: 15, memoryThresholdPercent: 85, dataRetentionDays: 30, apiHost: '127.0.0.1', modelsDirectory: '/models' };
const graph = { name: 'Imported workflow', nodes: [{ id: 'a', type: 'inputNode', position: { x: 0, y: 0 }, data: { label: 'Input', nodeType: 'textInput', category: 'input', config: {} } }, { id: 'b', type: 'agentNode', position: { x: 300, y: 0 }, data: { label: 'Agent', nodeType: 'generalAgent', category: 'agent', config: {} } }], edges: [{ id: 'ab', source: 'a', target: 'b' }] };

test('settings accept valid boundaries', () => assert.equal(validateSettings(settings), null));
test('settings reject cleared, fractional and out-of-range numeric fields', () => {
  for (const value of [NaN, -1, 0, 65536, 1.5]) assert.match(validateSettings({ ...settings, apiPort: value }), /Local port/);
  assert.match(validateSettings({ ...settings, maxConcurrency: 9 }), /Concurrency/);
  assert.match(validateSettings({ ...settings, dataRetentionDays: 0 }), /Retention/);
});
test('settings reject empty paths', () => assert.match(validateSettings({ ...settings, modelsDirectory: '   ' }), /required/));
test('import gives each workflow a fresh ID and clears execution status', () => {
  const first = parseWorkflowImport(JSON.stringify({ ...graph, isBuiltin: true, lastRunStatus: 'completed' }));
  const second = parseWorkflowImport(JSON.stringify(graph));
  assert.notEqual(first.id, second.id); assert.equal(first.isBuiltin, false); assert.equal(first.lastRunStatus, 'idle'); assert.equal(first.nodes[0].data.status, 'idle'); assert.equal(first.description, '');
});
test('import rejects malformed JSON and missing workflow names', () => {
  assert.throws(() => parseWorkflowImport('bad'), /valid JSON/);
  assert.throws(() => parseWorkflowImport('{}'), /name/);
  assert.throws(() => parseWorkflowImport('null'), /object/);
});
test('import rejects duplicate and null nodes', () => {
  assert.throws(() => parseWorkflowImport(JSON.stringify({ ...graph, nodes: [graph.nodes[0], graph.nodes[0]] })), /unique/);
  assert.throws(() => parseWorkflowImport(JSON.stringify({ ...graph, nodes: [null] })), /unique/);
});
test('import rejects missing or unsupported node config', () => {
  assert.throws(() => parseWorkflowImport(JSON.stringify({ ...graph, nodes: [{ ...graph.nodes[0], type: 'unknown' }] })), /unsupported/);
  assert.throws(() => parseWorkflowImport(JSON.stringify({ ...graph, nodes: [{ ...graph.nodes[0], data: { ...graph.nodes[0].data, config: [] } }] })), /configuration object/);
});
test('import rejects dangling, self-referential and duplicate connections', () => {
  for (const edges of [[{ id: 'a', source: 'a', target: 'missing' }], [{ id: 'a', source: 'a', target: 'a' }], [graph.edges[0], graph.edges[0]]]) assert.throws(() => parseWorkflowImport(JSON.stringify({ ...graph, edges })), /connection|Connection/);
});
test('import rejects nonnumeric positions', () => assert.throws(() => parseWorkflowImport(JSON.stringify({ ...graph, nodes: [{ ...graph.nodes[0], position: { x: '0', y: 0 } }] })), /position/));
test('headers accept custom string values and reject invalid objects', () => {
  assert.deepEqual(parseRequestHeaders('{"X-Test":"hello"}'), { 'X-Test': 'hello' });
  for (const invalid of ['null', '[]', '{"X-Test":1}', 'broken']) assert.throws(() => parseRequestHeaders(invalid));
});
test('cURL includes actual headers and escapes shell apostrophes', () => {
  const text = createCurlSnippet({ method: 'POST', endpoint: 'http://127.0.0.1:8420/api/test', headers: { 'X-Test': "it's local" }, body: '{"input":"can\'t"}' });
  assert.ok(text.includes("-H 'X-Test: it'\\''s local'"));
  assert.ok(text.includes("can'\\''t"));
  assert.ok(text.includes(' \\\n')); assert.ok(!text.includes('Content-Type'));
});
test('GET cURL omits the request body', () => assert.ok(!createCurlSnippet({ method: 'GET', endpoint: '/api/test', headers: {}, body: 'input' }).includes('--data')));

test('live settings fail honestly rather than returning sample defaults', async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => { throw new Error('offline'); };
  try { const adapter = new ApiDataAdapter(); await assert.rejects(adapter.getSettings(), /offline/); await assert.rejects(adapter.updateSettings({ maxConcurrency: 3 }), /offline/); }
  finally { globalThis.fetch = original; }
});
test('HTTP failure during settings save propagates the server error', async () => {
  const original = globalThis.fetch; globalThis.fetch = async () => new Response('Invalid settings', { status: 422 });
  try { await assert.rejects(new ApiDataAdapter().updateSettings({ apiPort: -1 }), /422.*Invalid settings/); }
  finally { globalThis.fetch = original; }
});
test('playground preserves non-JSON error bodies and response headers', async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (_, options) => { assert.ok(options.signal instanceof AbortSignal); return new Response('Backend temporarily unavailable', { status: 503, headers: { 'X-Test': 'present' } }); };
  try { const response = await new ApiDataAdapter().executeApiRequest({ endpoint: 'http://127.0.0.1:8420/test', method: 'GET', headers: {}, body: '' }); assert.equal(response.status, 503); assert.equal(response.body, 'Backend temporarily unavailable'); assert.equal(response.headers['x-test'], 'present'); }
  finally { globalThis.fetch = original; }
});
test('network failures have no invented HTTP status code', async () => {
  const original = globalThis.fetch; globalThis.fetch = async () => { throw new Error('connection refused'); };
  try { const response = await new ApiDataAdapter().executeApiRequest({ endpoint: 'http://127.0.0.1:8420/test', method: 'GET', headers: {}, body: '' }); assert.equal(response.status, 0); assert.equal(response.statusText, 'Network Error'); assert.match(response.body.error, /connection refused/); }
  finally { globalThis.fetch = original; }
});
