import { createCurlSnippet, parseRequestHeaders } from '../services/uiValidation';
import { Select } from '../components/ui/Select';
import React, { useState } from 'react';
import { Terminal, Play, Copy, Check } from 'lucide-react';
import { useLocalMind } from '../context/LocalMindContext';
import { ApiTestRequest, ApiTestResponse } from '../types';

interface PresetEndpoint {
  name: string;
  method: 'GET' | 'POST';
  endpoint: string;
  description: string;
  body: string;
  headers: Record<string, string>;
}

const PRESETS: PresetEndpoint[] = [
  {
    name: 'OpenAI Chat Completions',
    method: 'POST',
    endpoint: '/v1/chat/completions',
    description: 'Local standard OpenAI compatible completions',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(
      {
        model: 'Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf',
        messages: [
          { role: 'system', content: 'You are a local developer assistant.' },
          { role: 'user', content: 'Explain database connection pool starvation and prevention.' },
        ],
        temperature: 0.2,
      },
      null,
      2
    ),
  },
  {
    name: 'Intelligent Router Resolve',
    method: 'POST',
    endpoint: '/api/router/resolve',
    description: 'Match task category to best local model',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(
      {
        taskCategory: 'classification',
        latencyPriority: 'fast',
        allowFallback: true,
      },
      null,
      2
    ),
  },
  {
    name: 'Hardware & Runtime Resources',
    method: 'GET',
    endpoint: '/api/runtime/resources',
    description: 'Inspect live VRAM, RAM, CPU, and GPU load',
    headers: { 'Content-Type': 'application/json' },
    body: '',
  },
  {
    name: 'List Installed Models',
    method: 'GET',
    endpoint: '/api/models',
    description: 'Query all registered GGUF model files',
    headers: { 'Content-Type': 'application/json' },
    body: '',
  },
  {
    name: 'Execute ReproLens Workflow',
    method: 'POST',
    endpoint: '/api/workflows/wf-reprolens-builtin/run',
    description: 'Trigger full multi-agent bug reproduction',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(
      {
        inputLogs: 'Traceback (most recent call last):\n  File "server.py", line 142\nConnectionTimeoutError: Pool exhausted (50/50 connections busy)',
      },
      null,
      2
    ),
  },
];

export const ApiPlayground: React.FC = () => {
  const { adapter, addToast, runtimeStatus } = useLocalMind();

  const [requestError, setRequestError] = useState('');
  const [responseTab, setResponseTab] = useState<'body' | 'headers'>('body');
  const [selectedPreset, setSelectedPreset] = useState<PresetEndpoint>(PRESETS[0]);
  const [method, setMethod] = useState<'GET' | 'POST' | 'PUT' | 'DELETE'>('POST');
  const [endpoint, setEndpoint] = useState<string>('/v1/chat/completions');
  const [bodyText, setBodyText] = useState<string>(PRESETS[0].body);
  const [headersText, setHeadersText] = useState<string>('{\n  "Content-Type": "application/json"\n}');
  const [requestTab, setRequestTab] = useState<'body' | 'headers'>('body');
  const [isSending, setIsSending] = useState<boolean>(false);
  const [response, setResponse] = useState<ApiTestResponse | null>(null);
  const [copiedCurl, setCopiedCurl] = useState<boolean>(false);
  const [copiedResponse, setCopiedResponse] = useState<boolean>(false);

  const baseUrl = `http://${runtimeStatus?.host || '127.0.0.1'}:${runtimeStatus?.port || 8420}`;

  const handleSelectPreset = (preset: PresetEndpoint) => {
    setResponse(null);
    setRequestError('');
    setSelectedPreset(preset);
    setMethod(preset.method);
    setEndpoint(preset.endpoint);
    setBodyText(preset.body);
    setHeadersText(JSON.stringify(preset.headers, null, 2));
  };

  const handleSend = async () => {
    if (isSending) return;
    setRequestError('');
    setIsSending(true);
    setResponse(null);
    try {
      if (!endpoint.startsWith('/')) throw new Error('Endpoint paths must start with /.');
      const parsedHeaders = parseRequestHeaders(headersText);
      if (method !== 'GET' && bodyText.trim() && Object.entries(parsedHeaders).some(([key, value]) => key.toLowerCase() === 'content-type' && value.includes('application/json'))) {
        try { JSON.parse(bodyText); } catch { throw new Error('Request body is not valid JSON.'); }
      }

      const req: ApiTestRequest = {
        endpoint: `${baseUrl}${endpoint}`,
        method,
        headers: parsedHeaders,
        body: method !== 'GET' ? bodyText : '',
      };

      const res = await adapter.executeApiRequest(req);
      setResponse(res);
      addToast(`${res.status === 0 ? 'Network error' : `HTTP ${res.status}`} in ${res.durationMs}ms`, res.status === 0 || res.status >= 400 ? 'error' : 'success');
    } catch (err: any) {
      setRequestError(err.message);
    } finally {
      setIsSending(false);
    }
  };

  const handleCopyCurl = async () => {
    try {
      const headers = parseRequestHeaders(headersText);
      await navigator.clipboard.writeText(createCurlSnippet({ method, endpoint: `${baseUrl}${endpoint}`, headers, body: bodyText }));
      setCopiedCurl(true); setTimeout(() => setCopiedCurl(false), 2000); addToast('cURL copied', 'info');
    } catch (error) { setRequestError(error instanceof Error ? error.message : 'Could not copy cURL'); }
  };

  const handleCopyResponse = async () => {
    if (!response) return;
    try {
      await navigator.clipboard.writeText(responseTab === 'headers' ? JSON.stringify(response.headers,null,2) : typeof response.body === 'string' ? response.body : JSON.stringify(response.body,null,2));
      setCopiedResponse(true); setTimeout(() => setCopiedResponse(false),2000);
    } catch { addToast('Could not copy the response.', 'error'); }
  };

  return (
    <div className="split-page" style={{ display: 'flex', height: 'calc(100vh - var(--topbar-height))', width: '100%', overflow: 'hidden', background: 'var(--bg-app)' }}>
      {/* Left Presets Sidebar */}
      <div
        style={{
          width: 280,
          background: 'var(--bg-sidebar)',
          borderRight: '1px solid var(--border-subtle)',
          padding: '14px',
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
          flexShrink: 0,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Terminal size={14} color="var(--accent-cyan)" />
          <span style={{ fontSize: 13, fontWeight: 700, color: '#f8fafc' }}>Local Endpoints</span>
        </div>
        <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
          Preconfigured endpoints targeting the local inference and orchestration server.
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 5, marginTop: 4, overflowY: 'auto' }}>
          {PRESETS.map((p) => {
            const isSelected = selectedPreset.name === p.name;
            return (
              <button className="endpoint-preset" type="button" aria-pressed={isSelected}
                key={p.name}
                onClick={() => handleSelectPreset(p)}
                style={{
                  padding: '8px 10px',
                  borderRadius: 6,
                  background: isSelected ? 'rgba(6, 182, 212, 0.08)' : 'transparent',
                  border: `1px solid ${isSelected ? 'rgba(6, 182, 212, 0.3)' : 'var(--border-subtle)'}`,
                  cursor: 'pointer',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 3,
                  transition: 'all 0.12s ease',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ fontSize: 12, fontWeight: 600, color: isSelected ? 'var(--accent-cyan)' : 'var(--text-primary)' }}>
                    {p.name}
                  </span>
                  <span className={`badge ${p.method === 'GET' ? 'badge-cyan' : 'badge-violet'}`} style={{ fontSize: 10 }}>
                    {p.method}
                  </span>
                </div>
                <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                  {p.description}
                </span>
                <span style={{ fontSize: 11, fontFamily: 'var(--font-mono)', color: 'var(--text-secondary)' }}>
                  {p.endpoint}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Main Request / Response Workbench */}
      <div className="api-workbench" style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', background: 'var(--bg-app)', overflowY: 'auto', padding: '16px' }}>
        {requestError && <p className="field-error" role="alert">{requestError}</p>}
        {/* Request URL Bar */}
        <div className="card" style={{ marginBottom: 14, padding: '10px 14px' }}>
          <div className="request-url-bar" style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <Select aria-label="HTTP method"
              value={method}
              onValueChange={(value) => setMethod(value as any)}
              style={{
                width: 90,
                fontWeight: 700,
                fontSize: 13,
                background: 'var(--bg-input)',
                border: '1px solid var(--border-default)',
                borderRadius: 5,
                padding: '6px 8px',
                color: method === 'GET' ? 'var(--accent-cyan)' : 'var(--accent-violet)',
              }}
            >
              <option value="GET">GET</option>
              <option value="POST">POST</option>
              <option value="PUT">PUT</option>
              <option value="DELETE">DELETE</option>
            </Select>

            <div className="api-endpoint-field" style={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', background: 'var(--bg-input)', border: '1px solid var(--border-default)', borderRadius: 5, padding: '0 10px' }}>
              <span style={{ fontSize: 12, fontFamily: 'var(--font-mono)', color: 'var(--text-muted)', marginRight: 4 }}>
                {baseUrl}
              </span>
              <input aria-label="Endpoint path"
                type="text"
                value={endpoint}
                onChange={(e) => setEndpoint(e.target.value)}
                style={{
                  border: 'none',
                  background: 'transparent',
                  padding: '7px 0',
                  fontSize: 13,
                  color: '#f8fafc',
                  width: '100%',
                }}
              />
            </div>

            <button
              onClick={handleSend}
              disabled={isSending}
              className="btn btn-mint"
              style={{ padding: '7px 16px', fontSize: 13 }}
            >
              <Play size={12} fill="currentColor" />
              <span>{isSending ? 'Sending...' : 'Send Request'}</span>
            </button>
          </div>
        </div>

        {/* Request & Response Split Grid */}
        <div className="api-panels" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14, flex: 1, minHeight: 0 }}>
          {/* Request Panel */}
          <div className="card" style={{ display: 'flex', flexDirection: 'column', padding: 12 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
              {/* Tab selector */}
              <div style={{ display: 'flex', gap: 4 }}>
                <button
                  onClick={() => setRequestTab('body')}
                  style={{
                    fontSize: 12,
                    fontWeight: 600,
                    padding: '3px 8px',
                    borderRadius: 4,
                    background: requestTab === 'body' ? 'var(--bg-surface-elevated)' : 'transparent',
                    color: requestTab === 'body' ? 'var(--accent-cyan)' : 'var(--text-muted)',
                    border: 'none',
                    cursor: 'pointer',
                  }}
                >
                  Request Body
                </button>
                <button
                  onClick={() => setRequestTab('headers')}
                  style={{
                    fontSize: 12,
                    fontWeight: 600,
                    padding: '3px 8px',
                    borderRadius: 4,
                    background: requestTab === 'headers' ? 'var(--bg-surface-elevated)' : 'transparent',
                    color: requestTab === 'headers' ? 'var(--accent-cyan)' : 'var(--text-muted)',
                    border: 'none',
                    cursor: 'pointer',
                  }}
                >
                  Headers
                </button>
              </div>

              <button onClick={handleCopyCurl} className="btn btn-sm" style={{ fontSize: 12, padding: '3px 8px' }}>
                {copiedCurl ? <Check size={11} color="#10b981" /> : <Copy size={11} />}
                <span>{copiedCurl ? 'Copied' : 'Copy cURL'}</span>
              </button>
            </div>

            {requestTab === 'body' ? (
              <textarea aria-label="Request body"
                value={bodyText}
                onChange={(e) => setBodyText(e.target.value)}
                placeholder={method === 'GET' ? 'No request body for GET requests' : 'Enter JSON payload...'}
                disabled={method === 'GET'}
                style={{
                  flex: 1,
                  fontFamily: 'var(--font-mono)',
                  fontSize: 12,
                  resize: 'none',
                  background: 'var(--bg-input)',
                  border: '1px solid var(--border-default)',
                  borderRadius: 6,
                  padding: 10,
                  color: '#e2e8f0',
                  lineHeight: 1.45,
                }}
              />
            ) : (
              <textarea aria-label="Request headers"
                value={headersText}
                onChange={(e) => setHeadersText(e.target.value)}
                style={{
                  flex: 1,
                  fontFamily: 'var(--font-mono)',
                  fontSize: 12,
                  resize: 'none',
                  background: 'var(--bg-input)',
                  border: '1px solid var(--border-default)',
                  borderRadius: 6,
                  padding: 10,
                  color: '#e2e8f0',
                  lineHeight: 1.45,
                }}
              />
            )}
          </div>

          {/* Response Panel */}
          <div className="card" style={{ display: 'flex', flexDirection: 'column', padding: 12 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
              <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-secondary)' }}>
                Response
              </span>
              {response && (
                <div style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 12, fontFamily: 'var(--font-mono)' }}>
                  <span className={`badge ${response.status > 0 && response.status < 400 ? 'badge-mint' : 'badge-rose'}`} style={{ fontSize: 11 }}>
                    {response.status === 0 ? '' : response.status} {response.statusText}
                  </span>
                  <span style={{ color: 'var(--accent-cyan)' }}>{response.durationMs}ms</span>
                  <button onClick={handleCopyResponse} className="btn-icon" style={{ padding: 2, color: 'var(--text-muted)' }} title="Copy response">
                    {copiedResponse ? <Check size={11} color="#10b981" /> : <Copy size={11} />}
                  </button>
                </div>
              )}
            </div>

            <div className="tab-bar" style={{ marginBottom: 10 }}>{(['body', 'headers'] as const).map(tab => <button key={tab} className={`tab-item ${responseTab === tab ? 'active' : ''}`} onClick={() => setResponseTab(tab)}>{tab === 'body' ? 'Body' : 'Response headers'}</button>)}</div>
            {response ? (
              <pre
                style={{
                  flex: 1,
                  background: 'var(--bg-input)',
                  padding: 12,
                  borderRadius: 6,
                  border: '1px solid var(--border-default)',
                  fontSize: 12,
                  overflowY: 'auto',
                  color: '#e2e8f0',
                  margin: 0,
                  fontFamily: 'var(--font-mono)',
                  lineHeight: 1.45,
                }}
              >
                {responseTab === 'headers' ? JSON.stringify(response.headers, null, 2) : typeof response.body === 'string' ? response.body : JSON.stringify(response.body, null, 2)}
              </pre>
            ) : (
              <div
                style={{
                  flex: 1,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  color: 'var(--text-muted)',
                  fontSize: 12,
                  background: 'var(--bg-input)',
                  borderRadius: 6,
                  border: '1px solid var(--border-subtle)',
                }}
              >
                Execute an endpoint request to inspect live JSON payload
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
