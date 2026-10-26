import { Dialog } from '../components/ui/Dialog';
import { Select } from '../components/ui/Select';
import React, { useState, useMemo } from 'react';
import { Cpu, Play, Zap, Layers, Plus, Search, Copy, Check } from 'lucide-react';
import { useLocalMind } from '../context/LocalMindContext';
import { ModelRole } from '../types';

export const ModelsWorkshop: React.FC = () => {
  const { models, loadModel, unloadModel, adapter, addToast, refreshModels, pendingModels } = useLocalMind();
  const [selectedModelId, setSelectedModelId] = useState<string>(models[0]?.id || '');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [testPrompt, setTestPrompt] = useState<string>(
    'Analyze this database connection pool timeout: pool exhausted with 50/50 active connections.'
  );
  const [isRunningTest, setIsRunningTest] = useState<boolean>(false);
  const [testResult, setTestResult] = useState<{
    response: string;
    latencyTps: number;
    durationMs: number;
    tokens: number;
  } | null>(null);
  const [copiedOutput, setCopiedOutput] = useState<boolean>(false);
  const [copiedPath, setCopiedPath] = useState<boolean>(false);

  // Model registration modal state
  const [isRegistering, setIsRegistering] = useState(false);
  const [registerError, setRegisterError] = useState('');
  const [testedModelId, setTestedModelId] = useState('');
  const [showRegisterModal, setShowRegisterModal] = useState<boolean>(false);
  const [newModelPath, setNewModelPath] = useState<string>('');
  const [newModelRole, setNewModelRole] = useState<ModelRole>('code-analysis');

  const filteredModels = useMemo(() => {
    if (!searchQuery.trim()) return models;
    const q = searchQuery.trim().toLowerCase();
    return models.filter(
      (m) =>
        m.name.toLowerCase().includes(q) ||
        m.roleAlias.toLowerCase().includes(q) ||
        m.quantization.toLowerCase().includes(q)
    );
  }, [models, searchQuery]);

  const selectedModel = filteredModels.find((m) => m.id === selectedModelId) || filteredModels[0];

  const handleRunTest = async () => {
    if (!selectedModel || !testPrompt.trim() || isRunningTest) return;
    setTestedModelId(selectedModel.id);
    setIsRunningTest(true);
    setTestResult(null);
    try {
      const res = await adapter.testModelPrompt(selectedModel.id, testPrompt);
      setTestResult(res);
      addToast(`Inference completed in ${res.durationMs}ms (${res.latencyTps} t/s)`, 'success');
    } catch (err: any) {
      addToast(`Inference failed: ${err.message}`, 'error');
    } finally {
      setIsRunningTest(false);
    }
  };

  const handleRegister = async () => {
    if (isRegistering) return;
    if (!newModelPath.trim().toLowerCase().endsWith('.gguf')) { setRegisterError('Choose a local model file with a .gguf extension.'); return; }
    setRegisterError('');
    setIsRegistering(true);
    try {
      const filename = newModelPath.split('\\').pop()?.split('/').pop() || 'model.gguf';
      await adapter.registerModel({
        name: filename,
        path: newModelPath.trim(),
        format: 'GGUF',
        quantization: 'Q4_K_M',
        roleAlias: newModelRole,
      });
      setShowRegisterModal(false);
      await refreshModels();
      addToast(`Successfully registered model: ${filename}`, 'success');
    } catch (err: any) {
      setRegisterError(err.message);
    } finally { setIsRegistering(false); }
  };

  const handleCopyOutput = async () => {
    if (!testResult?.response) return;
    try { await navigator.clipboard.writeText(testResult.response); setCopiedOutput(true); setTimeout(() => setCopiedOutput(false), 2000); }
    catch { addToast('Could not copy output. Check clipboard access.', 'error'); }
  };
  const handleCopyPath = async () => {
    if (!selectedModel?.path) return;
    try { await navigator.clipboard.writeText(selectedModel.path); setCopiedPath(true); setTimeout(() => setCopiedPath(false), 2000); }
    catch { addToast('Could not copy the file path.', 'error'); }
  };

  const PROMPT_PRESETS = [
    { label: 'Database Timeout', text: 'Analyze this database connection pool timeout: pool exhausted with 50/50 active connections.' },
    { label: 'Code Review', text: 'Inspect this SQL query for deadlocks: SELECT * FROM orders WHERE status = "pending" FOR UPDATE;' },
    { label: 'Classification', text: 'Classify error severity: FATAL: failed to bind address 0.0.0.0:5432 (Address already in use)' },
  ];

  return (
    <div className="workspace-page" style={{ padding: '28px 32px', overflowY: 'auto', height: 'calc(100vh - var(--topbar-height))', width: '100%', background: 'var(--bg-app)' }}>
      {/* Header bar */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 18 }}>
        <div>
          <h1 style={{ fontSize: 24, fontWeight: 700, color: '#f8fafc', letterSpacing: '-0.3px', margin: 0 }}>
            Local Model Workshop
          </h1>
          <p style={{ fontSize: 13, color: 'var(--text-muted)', marginTop: 2, margin: 0 }}>
            Manage registered GGUF models, inspect runtime status, and test prompts with your selected data source.
          </p>
        </div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <div className="search-input" style={{ position: 'relative', width: 220 }}>
            <Search size={13} style={{ position: 'absolute', left: 9, top: 8, color: 'var(--text-muted)' }} />
            <input
              type="text"
              placeholder="Search models..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              style={{
                width: '100%',
                paddingLeft: 28,
                height: 28,
                fontSize: 12,
                background: 'var(--bg-surface)',
                border: '1px solid var(--border-default)',
                borderRadius: 6,
              }}
            />
          </div>
          <button onClick={() => { setRegisterError(''); setShowRegisterModal(true); }} className="btn btn-primary" style={{ padding: '5px 12px', fontSize: 13 }}>
            <Plus size={13} />
            <span>Register GGUF Model</span>
          </button>
        </div>
      </div>

      {/* Model Inventory Table */}
      <div className="card" style={{ marginBottom: 20, padding: 0, overflow: 'hidden', border: '1px solid var(--border-default)' }}>
        <div style={{ padding: '10px 16px', background: 'var(--bg-surface-elevated)', borderBottom: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Layers size={14} color="var(--accent-cyan)" />
            <span style={{ fontSize: 13, fontWeight: 600, color: '#f8fafc' }}>
              Installed Models ({filteredModels.length})
            </span>
          </div>
          <span style={{ fontSize: 12, fontFamily: 'var(--font-mono)', color: 'var(--accent-cyan)' }}>
            Inference Engine: llama.cpp GGUF Native
          </span>
        </div>

        <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left', fontSize: 13 }}>
          <thead>
            <tr style={{ borderBottom: '1px solid var(--border-subtle)', color: 'var(--text-muted)', fontSize: 12, background: 'rgba(11, 16, 27, 0.6)' }}>
              <th style={{ padding: '8px 16px' }}>Model Name</th>
              <th style={{ padding: '8px 12px' }}>Role Alias</th>
              <th style={{ padding: '8px 12px' }}>Quant / Params</th>
              <th style={{ padding: '8px 12px' }}>Context</th>
              <th style={{ padding: '8px 12px' }}>Memory</th>
              <th style={{ padding: '8px 12px' }}>Speed</th>
              <th style={{ padding: '8px 12px' }}>Status</th>
              <th style={{ padding: '8px 16px', textAlign: 'right' }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {!filteredModels.length && <tr><td colSpan={8}><div className="empty-state"><Layers size={26} /><h2>{searchQuery ? 'No matching models' : 'No models registered'}</h2><p>{searchQuery ? 'Try another name or role.' : 'Register a local GGUF model to start working with inference.'}</p></div></td></tr>}
            {filteredModels.map((m) => {
              const isLoaded = m.status === 'loaded';
              const isSelected = selectedModel?.id === m.id;
              return (
                <tr
                  key={m.id}
                  style={{
                    borderBottom: '1px solid var(--border-subtle)',
                    background: isSelected ? 'rgba(6, 182, 212, 0.06)' : 'transparent',
                    cursor: 'pointer',
                    transition: 'background 0.12s ease',
                  }}
                  tabIndex={0}
                  aria-label={`Select ${m.name}`}
                  onKeyDown={event => { if (event.target !== event.currentTarget) return; if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setSelectedModelId(m.id); } }}
                  onClick={() => setSelectedModelId(m.id)}
                >
                  <td style={{ padding: '10px 16px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      {isSelected && (
                        <div style={{ width: 3, height: 16, borderRadius: 2, background: 'var(--accent-cyan)' }} />
                      )}
                      <div>
                        <div style={{ fontWeight: 600, color: isSelected ? 'var(--accent-cyan)' : 'var(--text-primary)' }}>
                          {m.name}
                        </div>
                        <div style={{ fontSize: 11, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
                          {m.fileSize} · {m.format}
                        </div>
                      </div>
                    </div>
                  </td>
                  <td style={{ padding: '10px 12px' }}>
                    <span className="badge badge-violet" style={{ fontSize: 11 }}>{m.roleAlias}</span>
                  </td>
                  <td style={{ padding: '10px 12px', fontFamily: 'var(--font-mono)', color: 'var(--text-secondary)' }}>
                    {m.quantization} · {m.parameterSize}
                  </td>
                  <td style={{ padding: '10px 12px', fontFamily: 'var(--font-mono)', color: 'var(--text-secondary)' }}>
                    {m.contextLength.toLocaleString()} tok
                  </td>
                  <td style={{ padding: '10px 12px', fontFamily: 'var(--font-mono)' }}>
                    {isLoaded ? (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <span style={{ color: 'var(--accent-mint)', fontWeight: 600 }}>
                          {(Math.round((m.memoryUsageMb / 1024) * 10) / 10).toFixed(1)} GB
                        </span>

                      </div>
                    ) : (
                      <span style={{ color: 'var(--text-muted)' }}>0 MB</span>
                    )}
                  </td>
                  <td style={{ padding: '10px 12px', fontFamily: 'var(--font-mono)', color: 'var(--text-secondary)' }}>
                    {m.measuredLatencyTps ? `${m.measuredLatencyTps} t/s` : '--'}
                  </td>
                  <td style={{ padding: '10px 12px' }}>
                    <span className={`badge ${isLoaded ? 'badge-mint' : 'badge-muted'}`} style={{ fontSize: 11 }}>
                      {m.status.toUpperCase()}
                    </span>
                  </td>
                  <td style={{ padding: '10px 16px', textAlign: 'right' }}>
                    {isLoaded ? (
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          unloadModel(m.id);
                        }}
                        disabled={pendingModels.includes(m.id)} className="btn btn-sm"
                        style={{ padding: '3px 10px', fontSize: 12 }}
                      >
                        {pendingModels.includes(m.id) ? 'Unloading…' : 'Unload'}
                      </button>
                    ) : (
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          loadModel(m.id);
                        }}
                        disabled={pendingModels.includes(m.id) || m.status === 'loading' || m.status === 'unavailable'} className="btn btn-sm btn-mint"
                        style={{ padding: '3px 10px', fontSize: 12 }}
                      >
                        {pendingModels.includes(m.id) ? 'Loading…' : 'Load model'}
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Model Benchmark & Test Playground */}
      {selectedModel && (
        <div style={{ display: 'grid', gridTemplateColumns: '1.25fr 1fr', gap: 16 }}>
          {/* Playground Prompt Test */}
          <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Zap size={15} color="var(--accent-cyan)" />
                <span style={{ fontWeight: 600, fontSize: 13, color: '#f8fafc' }}>
                  Interactive Inference Test: {selectedModel.name}
                </span>
              </div>
              <span className="badge badge-cyan" style={{ fontSize: 11 }}>{selectedModel.roleAlias}</span>
            </div>

            {/* Quick preset prompts */}
            <div className="model-presets" style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>Presets:</span>
              {PROMPT_PRESETS.map((p) => (
                <button
                  key={p.label}
                  onClick={() => setTestPrompt(p.text)}
                  className="btn btn-sm"
                  style={{
                    fontSize: 11,
                    padding: '2px 8px',
                    background: testPrompt === p.text ? 'var(--bg-surface-elevated)' : 'transparent',
                    borderColor: testPrompt === p.text ? 'var(--border-focus)' : 'var(--border-subtle)',
                    color: testPrompt === p.text ? 'var(--accent-cyan)' : 'var(--text-muted)',
                  }}
                >
                  {p.label}
                </button>
              ))}
            </div>

            <div>
              <label style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)', display: 'block', marginBottom: 5 }}>
                Test Input Prompt
              </label>
              <textarea aria-label="Test input prompt"
                rows={3}
                value={testPrompt}
                onChange={(e) => setTestPrompt(e.target.value)}
                placeholder="Enter prompt for local test..."
                style={{
                  width: '100%',
                  background: 'var(--bg-input)',
                  border: '1px solid var(--border-default)',
                  borderRadius: 6,
                  padding: '8px 10px',
                  color: 'var(--text-primary)',
                  fontSize: 13,
                  resize: 'none',
                }}
              />
            </div>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div style={{ fontSize: 12, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
                Target: {selectedModel.status === 'loaded' ? 'In-Memory Resident (Fast)' : 'Will auto-load on trigger'}
              </div>
              <button
                onClick={handleRunTest}
                disabled={isRunningTest || !testPrompt.trim() || selectedModel.status === 'unavailable' || selectedModel.status === 'loading'}
                className="btn btn-primary"
                style={{ padding: '6px 14px', fontSize: 13 }}
              >
                <Play size={12} fill="currentColor" />
                <span>{isRunningTest ? 'Running Inference...' : 'Execute Test'}</span>
              </button>
            </div>

            {testResult && testedModelId === selectedModel?.id && (
              <div style={{ marginTop: 4, background: 'var(--bg-surface-card)', borderRadius: 6, padding: 12, border: '1px solid var(--border-subtle)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                  <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)' }}>
                    Generated Output
                  </span>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 12, fontFamily: 'var(--font-mono)' }}>
                    <span style={{ color: 'var(--accent-mint)' }}>{testResult.latencyTps} tok/s</span>
                    <span style={{ color: 'var(--accent-cyan)' }}>{testResult.durationMs}ms</span>
                    <span style={{ color: 'var(--text-muted)' }}>{testResult.tokens} tokens</span>
                    <button
                      onClick={handleCopyOutput}
                      className="btn-icon"
                      style={{ padding: 2, color: 'var(--text-muted)' }}
                      title="Copy response"
                    >
                      {copiedOutput ? <Check size={11} color="#10b981" /> : <Copy size={11} />}
                    </button>
                  </div>
                </div>
                <pre
                  style={{
                    background: 'var(--bg-input)',
                    padding: 10,
                    borderRadius: 6,
                    border: '1px solid var(--border-subtle)',
                    fontSize: 12,
                    whiteSpace: 'pre-wrap',
                    color: '#e2e8f0',
                    maxHeight: 140,
                    overflowY: 'auto',
                    margin: 0,
                  }}
                >
                  {testResult.response}
                </pre>
              </div>
            )}
          </div>

          {/* Model Technical Profile & Hardware Specs */}
          <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Cpu size={15} color="var(--accent-violet)" />
              <span style={{ fontWeight: 600, fontSize: 13, color: '#f8fafc' }}>
                Technical & Hardware Profile
              </span>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 9, fontSize: 13 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderBottom: '1px solid var(--border-subtle)', paddingBottom: 6 }}>
                <span style={{ color: 'var(--text-muted)' }}>File Path:</span>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, maxWidth: 220 }}>
                  <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--text-secondary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {selectedModel.path}
                  </span>
                  <button onClick={handleCopyPath} className="btn-icon" style={{ padding: 2, color: 'var(--text-muted)' }} title="Copy path">
                    {copiedPath ? <Check size={10} color="#10b981" /> : <Copy size={10} />}
                  </button>
                </div>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid var(--border-subtle)', paddingBottom: 6 }}>
                <span style={{ color: 'var(--text-muted)' }}>Format & Quant:</span>
                <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--accent-violet)' }}>
                  {selectedModel.format} ({selectedModel.quantization})
                </span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid var(--border-subtle)', paddingBottom: 6 }}>
                <span style={{ color: 'var(--text-muted)' }}>Parameter Size:</span>
                <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--text-primary)' }}>
                  {selectedModel.parameterSize}
                </span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid var(--border-subtle)', paddingBottom: 6 }}>
                <span style={{ color: 'var(--text-muted)' }}>Speed Rating:</span>
                <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--accent-mint)' }}>
                  {selectedModel.measuredLatencyTps ? `${selectedModel.measuredLatencyTps} tok/sec` : 'Untested'}
                </span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid var(--border-subtle)', paddingBottom: 6 }}>
                <span style={{ color: 'var(--text-muted)' }}>Assigned Router Role:</span>
                <span className="badge badge-cyan">{selectedModel.roleAlias}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid var(--border-subtle)', paddingBottom: 6 }}>
                <span style={{ color: 'var(--text-muted)' }}>Max Context Window:</span>
                <span style={{ fontFamily: 'var(--font-mono)' }}>{selectedModel.contextLength.toLocaleString()} tokens</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ color: 'var(--text-muted)' }}>Memory Allocation:</span>
                <span style={{ fontFamily: 'var(--font-mono)', color: selectedModel.status === 'loaded' ? 'var(--accent-mint)' : 'var(--text-muted)', fontWeight: 600 }}>
                  {selectedModel.status === 'loaded' ? `${selectedModel.memoryUsageMb} MB (${(Math.round((selectedModel.memoryUsageMb / 1024) * 10) / 10).toFixed(1)} GB)` : '0 MB (Evicted)'}
                </span>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Register Model Modal Dialog */}
      {showRegisterModal && <Dialog title="Register local model" onClose={() => setShowRegisterModal(false)} busy={isRegistering}>
        <p>Register a GGUF file already stored on this device. Availability is checked by the selected backend.</p>
        <form onSubmit={event => { event.preventDefault(); void handleRegister(); }}>
          <label htmlFor="model-path">Absolute file path (.gguf)</label>
          <input id="model-path" type="text" required placeholder="C:\models\model.gguf" value={newModelPath} onChange={event => setNewModelPath(event.target.value)} disabled={isRegistering} />
          <label htmlFor="model-role">Router role</label>
          <Select id="model-role" aria-label="Router role" value={newModelRole} onValueChange={value => setNewModelRole(value as ModelRole)} disabled={isRegistering}>
            <option value="general">General reasoning</option><option value="fast-classifier">Fast classifier</option><option value="code-analysis">Code analysis</option><option value="reasoning">Deep reasoning</option><option value="embedder">Embeddings</option>
          </Select>
          {registerError && <p role="alert" className="field-error">{registerError}</p>}
          <footer><button type="button" className="btn" onClick={() => setShowRegisterModal(false)} disabled={isRegistering}>Cancel</button><button type="submit" className="btn btn-primary" disabled={isRegistering}>{isRegistering ? 'Registering…' : 'Register model'}</button></footer>
        </form>
      </Dialog>}
    </div>
  );
};
