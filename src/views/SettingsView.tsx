import { Dialog } from '../components/ui/Dialog';
import { validateSettings } from '../services/uiValidation';
import { INITIAL_SETTINGS } from '../services/devAdapter';
import { Select } from '../components/ui/Select';
import React, { useState } from 'react';
import { ShieldCheck, Save, RotateCcw, Sliders, Server, Activity } from 'lucide-react';
import { useLocalMind } from '../context/LocalMindContext';
import { AppSettings, ModelRole } from '../types';

export const SettingsView: React.FC = () => {
  const { settings, updateSettings, addToast, runtimeStatus, isBackendConnected, useRealBackend } = useLocalMind();

  const [form, setForm] = useState<AppSettings | null>(settings);
  const [resetOpen, setResetOpen] = useState(false);
  const [validationError, setValidationError] = useState('');
  const [isSaving, setIsSaving] = useState<boolean>(false);

  if (!form && settings) {
    setForm(settings);
  }

  const handleChange = (key: keyof AppSettings, val: any) => {
    if (form) {
      setForm({ ...form, [key]: val });
    }
  };

  const handleSave = async () => {
    if (!form || isSaving) return;
    const error = validateSettings(form);
    if (error) { setValidationError(error); return; }
    setValidationError('');
    setIsSaving(true);
    try {
      await updateSettings(form);

    } catch (err: any) {
      addToast(`Save failed: ${err.message}`, 'error');
    } finally {
      setIsSaving(false);
    }
  };

  const handleResetDefaults = () => {
    setForm({ ...INITIAL_SETTINGS });
    setValidationError('');
    setResetOpen(false);
    addToast('Defaults restored in the form. Save to apply them.', 'info');
  };

  if (!form) return <div className="empty-state"><Server size={28} /><h2>Settings unavailable</h2><p>Connect to the local API to load your configuration.</p></div>;

  return (
    <div className="workspace-page" style={{ padding: '28px 32px', overflowY: 'auto', height: 'calc(100vh - var(--topbar-height))', width: '100%', background: 'var(--bg-app)' }}>
      {/* Header bar */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 20 }}>
        <div>
          <h1 style={{ fontSize: 24, fontWeight: 700, color: '#f8fafc', letterSpacing: '-0.3px', margin: 0 }}>
            Runtime Controls & Security Policies
          </h1>
          <p style={{ fontSize: 13, color: 'var(--text-muted)', marginTop: 2, margin: 0 }}>
            Fine-tune hardware memory limits, local-first privacy trust gates, and offline model execution parameters.
          </p>
        </div>

        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <button onClick={() => setResetOpen(true)} disabled={isSaving} className="btn btn-sm" style={{ fontSize: 13 }}>
            <RotateCcw size={12} />
            <span>Reset Defaults</span>
          </button>
          <button onClick={handleSave} disabled={isSaving} className="btn btn-mint" style={{ padding: '6px 16px', fontSize: 13 }}>
            <Save size={13} />
            <span>{isSaving ? 'Saving...' : 'Save Settings'}</span>
          </button>
        </div>
      </div>

      {validationError && <p className="field-error" role="alert">{validationError}</p>}
      <div style={{ display: 'grid', gridTemplateColumns: '1.4fr 1fr', gap: 18, maxWidth: 1100 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {/* Local Runtime & Loopback Isolation */}
          <div className="card" style={{ padding: 16 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14 }}>
              <Server size={15} color="var(--accent-cyan)" />
              <span style={{ fontSize: 13, fontWeight: 600, color: '#f8fafc' }}>
                Universal Local Runtime Configuration
              </span>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
              <div>
                <label htmlFor="settings-host" style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                  Binding Host
                </label>
                <input id="settings-host"
                  type="text"
                  value={form.apiHost}
                  onChange={(e) => handleChange('apiHost', e.target.value)}
                  style={{ width: '100%', fontSize: 13 }}
                />
                <span style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 3, display: 'block' }}>
                  Strict loopback (127.0.0.1) prevents external LAN exposure.
                </span>
              </div>

              <div>
                <label htmlFor="settings-port" style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                  Local Port
                </label>
                <input id="settings-port"
                  type="number"
                  value={Number.isFinite(form.apiPort) ? form.apiPort : ''}
                  onChange={(e) => handleChange('apiPort', parseInt(e.target.value))}
                  style={{ width: '100%', fontSize: 13 }}
                />
                <span style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 3, display: 'block' }}>
                  Saved binding configuration. Restart the backend with this port to apply it.
                </span>
              </div>

              <div>
                <label htmlFor="settings-engine" style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                  Inference Engine
                </label>
                <Select id="settings-engine" aria-label="Inference engine"
                  value={form.inferenceEngine}
                  onValueChange={(value) => handleChange('inferenceEngine', value)}
                  style={{ width: '100%', fontSize: 13 }}
                >
                  <option value="ollama">Ollama (local runtime)</option>
                  <option value="vllm" disabled>vLLM (Future Adapter)</option>
                </Select>
              </div>

              <div>
                <label htmlFor="settings-alias" style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                  Default Model Alias
                </label>
                <Select id="settings-alias" aria-label="Default model alias"
                  value={form.defaultModelAlias}
                  onValueChange={(value) => handleChange('defaultModelAlias', value as ModelRole)}
                  style={{ width: '100%', fontSize: 13 }}
                >
                  <option value="general">general (Qwen 3.5 4B)</option>
                  <option value="coding">coding (Qwen 2.5 Coder 3B)</option>
                  <option value="fast">fast (Qwen 3.5 2B)</option>
                  <option value="embeddings">embeddings (Qwen3 Embedding 0.6B)</option>
                </Select>
              </div>

              <div style={{ gridColumn: 'span 2' }}>
                <label htmlFor="settings-directory" style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                  Local Models Storage Directory
                </label>
                <input id="settings-directory"
                  type="text"
                  value={form.modelsDirectory}
                  readOnly
                  style={{ width: '100%', fontSize: 13 }}
                />
              </div>
            </div>
          </div>

          {/* Hardware-Aware Scheduler */}
          <div className="card" style={{ padding: 16 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14 }}>
              <Sliders size={15} color="var(--accent-violet)" />
              <span style={{ fontSize: 13, fontWeight: 600, color: '#f8fafc' }}>
                Hardware-Aware Resource Scheduler
              </span>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
              <div>
                <label htmlFor="settings-concurrency" style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                  Max Inference Concurrency
                </label>
                <input id="settings-concurrency"
                  type="number"
                  min={1}
                  max={8}
                  value={Number.isFinite(form.maxConcurrency) ? form.maxConcurrency : ''}
                  onChange={(e) => handleChange('maxConcurrency', parseInt(e.target.value))}
                  style={{ width: '100%', fontSize: 13 }}
                />
                <span style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 3, display: 'block' }}>
                  Queues jobs when simultaneous runs exceed limit.
                </span>
              </div>

              <div>
                <label htmlFor="settings-idle" style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                  Idle Eviction Timeout (Minutes)
                </label>
                <input id="settings-idle"
                  type="number"
                  min={1}
                  max={120}
                  value={Number.isFinite(form.idleUnloadTimeoutMins) ? form.idleUnloadTimeoutMins : ''}
                  onChange={(e) => handleChange('idleUnloadTimeoutMins', parseInt(e.target.value))}
                  style={{ width: '100%', fontSize: 13 }}
                />
                <span style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 3, display: 'block' }}>
                  Frees inactive models from VRAM to prevent OOM.
                </span>
              </div>

              <div style={{ gridColumn: 'span 2' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                  <label htmlFor="settings-threshold" style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)' }}>
                    Memory Admission Threshold
                  </label>
                  <span style={{ fontSize: 12, fontFamily: 'var(--font-mono)', color: 'var(--accent-cyan)' }}>
                    {form.memoryThresholdPercent}%
                  </span>
                </div>
                <input id="settings-threshold"
                  type="range"
                  min={50}
                  max={95}
                  value={form.memoryThresholdPercent}
                  onChange={(e) => handleChange('memoryThresholdPercent', parseInt(e.target.value))}
                  style={{ width: '100%' }}
                />
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--text-muted)', marginTop: 2 }}>
                  <span>50% (Conservative)</span>
                  <span>Safety ceiling before rejecting heavy graphs</span>
                  <span>95% (Maximum)</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Security & System Info Side Column */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {/* Local-First Trust Layer & Security */}
          <div className="card" style={{ padding: 16 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14 }}>
              <ShieldCheck size={15} color="var(--accent-mint)" />
              <span style={{ fontSize: 13, fontWeight: 600, color: '#f8fafc' }}>
                Local-First Trust Layer & Privacy Controls
              </span>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <label style={{ display: 'flex', alignItems: 'flex-start', gap: 8, fontSize: 13, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={form.enableSecretRedaction}
                  onChange={(e) => handleChange('enableSecretRedaction', e.target.checked)}
                  style={{ marginTop: 2 }}
                />
                <div>
                  <div style={{ fontWeight: 600, color: '#f8fafc' }}>
                    Automatic Secret & PII Redaction
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--text-muted)', lineHeight: 1.4 }}>
                    Strips API keys, passwords, bearer tokens, and IP addresses before sending prompts to models.
                  </div>
                </div>
              </label>

              <label style={{ display: 'flex', alignItems: 'flex-start', gap: 8, fontSize: 13, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={form.requireHumanApprovalForSandbox}
                  onChange={(e) => handleChange('requireHumanApprovalForSandbox', e.target.checked)}
                  style={{ marginTop: 2 }}
                />
                <div>
                  <div style={{ fontWeight: 600, color: '#f8fafc' }}>
                    Require Human Authorization for Sandbox Actions
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--text-muted)', lineHeight: 1.4 }}>
                    Agents propose file modifications or issue exports; human approval is mandatory.
                  </div>
                </div>
              </label>

              <div style={{ borderTop: '1px solid var(--border-subtle)', paddingTop: 10, marginTop: 4 }}>
                <label htmlFor="settings-retention" style={{ fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)', display: 'block', marginBottom: 4 }}>
                  Execution Traces Retention (Days)
                </label>
                <input id="settings-retention"
                  type="number"
                  min={1}
                  max={365}
                  value={Number.isFinite(form.dataRetentionDays) ? form.dataRetentionDays : ''}
                  onChange={(e) => handleChange('dataRetentionDays', parseInt(e.target.value))}
                  style={{ width: '100%', fontSize: 13 }}
                />
              </div>
            </div>
          </div>

          {/* System Diagnostic Status Card */}
          <div className="card" style={{ padding: 16 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
              <Activity size={15} color="var(--accent-cyan)" />
              <span style={{ fontSize: 13, fontWeight: 600, color: '#f8fafc' }}>
                Diagnostic Status
              </span>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: 12 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid var(--border-subtle)', paddingBottom: 5 }}>
                <span style={{ color: 'var(--text-muted)' }}>Engine Status:</span>
                <span style={{ color: 'var(--accent-mint)', fontWeight: 600 }}>{useRealBackend ? isBackendConnected ? 'API connected' : 'Disconnected' : 'Demo · simulated'}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid var(--border-subtle)', paddingBottom: 5 }}>
                <span style={{ color: 'var(--text-muted)' }}>Backend Process:</span>
                <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--text-secondary)' }}>FastAPI 127.0.0.1:8420</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid var(--border-subtle)', paddingBottom: 5 }}>
                <span style={{ color: 'var(--text-muted)' }}>Memory (RAM):</span>
                <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--accent-cyan)' }}>{runtimeStatus && isBackendConnected ? `${(runtimeStatus.memoryUsedMb / 1024).toFixed(1)} / ${(runtimeStatus.memoryTotalMb / 1024).toFixed(1)} GB` : 'Unavailable'}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                <span style={{ color: 'var(--text-muted)' }}>GPU Acceleration:</span>
                <span style={{ fontFamily: 'var(--font-mono)', color: runtimeStatus?.gpuInferenceAvailable ? 'var(--accent-mint)' : 'var(--text-primary)' }}>
                  {runtimeStatus?.ollamaAvailable
                    ? runtimeStatus.gpuInferenceAvailable
                      ? runtimeStatus.usingCpuOffload ? 'GPU model loaded · CPU offload in use' : 'GPU model loaded and ready'
                      : runtimeStatus.nvidiaGpuDetected ? 'NVIDIA detected · no model using GPU now' : 'NVIDIA GPU not detected'
                    : 'Ollama unavailable'}
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
      {resetOpen && <Dialog title="Reset settings" onClose={() => setResetOpen(false)}><p>Restore the form to the recommended defaults? Your saved settings change only when you press Save settings.</p><footer><button className="btn" onClick={() => setResetOpen(false)}>Cancel</button><button className="btn btn-primary" onClick={handleResetDefaults}>Restore defaults</button></footer></Dialog>}
    </div>
  );
};
