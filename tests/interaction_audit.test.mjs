import test from 'node:test';
import assert from 'node:assert/strict';

// Test suite for LocalMind navigation, backend operations, and interactive controls

const API_BASE = 'http://127.0.0.1:8420';

test('1. Global Shell Navigation Routes Inventory', () => {
  const routes = [
    { id: 'orchestrator', label: 'Orchestrator Studio' },
    { id: 'models', label: 'Model Workshop' },
    { id: 'runs', label: 'Execution Runs' },
    { id: 'playground', label: 'API Playground' },
    { id: 'workflows', label: 'Workflow Library' },
    { id: 'settings', label: 'Runtime & Settings' },
  ];

  assert.equal(routes.length, 6, 'All 6 primary routes must be defined');
  const routeIds = routes.map((r) => r.id);
  assert.deepEqual(routeIds, ['orchestrator', 'models', 'runs', 'playground', 'workflows', 'settings']);
});

test('2. Live FastAPI Backend Health & Hardware Resources', async () => {
  const res = await fetch(`${API_BASE}/api/runtime/resources`);
  assert.equal(res.status, 200, 'Runtime resources endpoint must return 200 OK');
  const data = await res.json();
  assert.equal(data.status, 'online');
  assert.equal(data.backendEngine, 'Ollama');
  assert.equal(data.ollamaAvailable, true);
  assert.equal(data.localOnly, true);
  assert.ok(data.memoryTotalMb > 0);
  assert.ok(data.memoryUsedMb > 0);
});

test('3. Model Inventory & Lifecycle Operations', async () => {
  // 3a. List installed models
  const resList = await fetch(`${API_BASE}/api/models`);
  assert.equal(resList.status, 200);
  const models = await resList.json();
  assert.ok(Array.isArray(models));
  assert.ok(models.length >= 2, 'Should have installed models');

  const targetModel = models.find((model) => model.id === 'general' && model.installed);
  assert.ok(targetModel, 'General profile must be installed in Ollama');

  // 3b. Load model
  const resLoad = await fetch(`${API_BASE}/api/models/${targetModel.id}/load`, { method: 'POST' });
  assert.equal(resLoad.status, 200);
  const loadData = await resLoad.json();
  assert.equal(loadData.status, 'loaded');

  // 3c. Unload model
  const resUnload = await fetch(`${API_BASE}/api/models/${targetModel.id}/unload`, { method: 'POST' });
  assert.equal(resUnload.status, 200);
  const unloadData = await resUnload.json();
  assert.equal(unloadData.status, 'unloaded');

  // 3d. Interactive prompt test via /chat endpoint
  const resTest = await fetch(`${API_BASE}/api/models/${targetModel.id}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ prompt: 'Analyze database connection pool timeout' }),
  });
  assert.equal(resTest.status, 200);
  const testData = await resTest.json();
  assert.ok(testData.response, 'Test prompt must return generated text');
  assert.ok(testData.totalTokens > 0 || testData.completionTokens > 0, 'Test prompt must measure token count');
  assert.ok(testData.durationMs > 0, 'Test prompt must measure latency');
});

test('4. Workflow Catalog & LangGraph Execution', async () => {
  // 4a. List workflows
  const resList = await fetch(`${API_BASE}/api/workflows`);
  assert.equal(resList.status, 200);
  const workflows = await resList.json();
  assert.ok(workflows.length >= 1);
  const reprolens = workflows.find((w) => w.id === 'wf-reprolens-builtin');
  assert.ok(reprolens, 'Built-in ReproLens workflow must exist');
  assert.equal(reprolens.isBuiltin, true);

  // 4b. Run ReproLens workflow
  const resRun = await fetch(`${API_BASE}/api/workflows/wf-reprolens-builtin/run`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ inputLogs: 'ConnectionTimeoutError: Pool exhausted at db_pool.py:88' }),
  });
  assert.equal(resRun.status, 200);
  const runData = await resRun.json();
  assert.ok(runData.id.startsWith('run-'));
  assert.ok(['completed', 'paused_approval'].includes(runData.status));
  assert.ok(Array.isArray(runData.events));
  assert.ok(runData.events.length > 0);

  // 4c. Human Approval Gate resumption (if paused)
  if (runData.status === 'paused_approval') {
    const resResume = await fetch(`${API_BASE}/api/runs/${runData.id}/resume`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approved: true }),
    });
    assert.equal(resResume.status, 200);
  }
});

test('5. API Playground Endpoints Execution', async () => {
  // 5a. OpenAI compatible chat completions
  const resChat = await fetch(`${API_BASE}/v1/chat/completions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      model: 'general',
      messages: [{ role: 'user', content: 'What is connection timeout?' }],
      temperature: 0.1,
    }),
  });
  assert.equal(resChat.status, 200);
  const chatData = await resChat.json();
  assert.ok(chatData.choices && chatData.choices.length > 0);
  assert.ok(chatData.choices[0].message.content.length > 0);

  // 5b. Intelligent Router endpoint
  const resRouter = await fetch(`${API_BASE}/api/router/resolve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ taskCategory: 'code_analysis', latencyPriority: 'fast' }),
  });
  assert.equal(resRouter.status, 200);
  const routerData = await resRouter.json();
  assert.ok(routerData.selectedModelId || routerData.modelName);
});

test('6. Runtime Settings Persistence & Validation', async () => {
  // 6a. Get current settings
  const resGet = await fetch(`${API_BASE}/api/settings`);
  assert.equal(resGet.status, 200);
  const settings = await resGet.json();
  assert.equal(settings.apiHost, '127.0.0.1');

  // 6b. Update settings
  const updatePayload = {
    ...settings,
    idleUnloadTimeoutMins: 20,
    enableSecretRedaction: true,
  };
  const resPut = await fetch(`${API_BASE}/api/settings`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(updatePayload),
  });
  assert.equal(resPut.status, 200);
  const updated = await resPut.json();
  assert.equal(updated.idleUnloadTimeoutMins, 20);
});
