import React, { useState, useMemo } from 'react';
import { Search, FileText, UserCheck, Copy, Check, Download, ExternalLink } from 'lucide-react';
import { useLocalMind } from '../context/LocalMindContext';


export const RunsInspector: React.FC = () => {
  const { runs, resumeRun, addToast, setActiveWorkflow, setActiveView, workflows } = useLocalMind();
  const [selectedRunId, setSelectedRunId] = useState<string>(runs[0]?.id || '');
  const [filterStatus, setFilterStatus] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [copied, setCopied] = useState<boolean>(false);

  const filteredRuns = useMemo(() => {
    return runs.filter((r) => {
      if (filterStatus !== 'all' && r.status !== filterStatus) return false;
      if (searchQuery) {
        const q = searchQuery.trim().toLowerCase();
        if (!r.workflowName.toLowerCase().includes(q) && !r.id.toLowerCase().includes(q)) {
          return false;
        }
      }
      return true;
    });
  }, [runs, filterStatus, searchQuery]);

  const selectedRun = filteredRuns.find((r) => r.id === selectedRunId) || filteredRuns[0];

  const handleCopyMarkdown = async () => {
    if (!selectedRun?.finalOutput?.markdown) return;
    try { await navigator.clipboard.writeText(selectedRun.finalOutput.markdown); setCopied(true); setTimeout(() => setCopied(false), 2000); }
    catch { addToast('Could not copy the report.', 'error'); }
  };

  const handleDownloadMarkdown = () => {
    if (!selectedRun?.finalOutput?.markdown) return;
    const blob = new Blob([selectedRun.finalOutput.markdown], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `bug-report-${selectedRun.id}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    addToast(`Downloaded bug-report-${selectedRun.id}.md`, 'success');
  };

  const handleOpenWorkflowInStudio = () => {
    if (!selectedRun) return;
    const wf = workflows.find((w) => w.id === selectedRun.workflowId);
    if (wf) {
      setActiveWorkflow(wf);
      setActiveView('orchestrator');
      addToast(`Opened "${wf.name}" in Orchestrator Studio`, 'info');
    } else { addToast('This run’s workflow is no longer in the library.', 'warning'); }
  };

  const getNodeTagColor = (eventType: string) => {
    const t = eventType.toLowerCase();
    if (t.includes('input')) return { bg: 'rgba(16, 185, 129, 0.15)', color: '#34d399', border: 'rgba(16, 185, 129, 0.3)' };
    if (t.includes('redact') || t.includes('tool')) return { bg: 'rgba(59, 130, 246, 0.15)', color: '#60a5fa', border: 'rgba(59, 130, 246, 0.3)' };
    if (t.includes('extract') || t.includes('invest')) return { bg: 'rgba(6, 182, 212, 0.15)', color: '#22d3ee', border: 'rgba(6, 182, 212, 0.3)' };
    if (t.includes('router')) return { bg: 'rgba(168, 85, 247, 0.15)', color: '#c084fc', border: 'rgba(168, 85, 247, 0.3)' };
    if (t.includes('analyst') || t.includes('agent')) return { bg: 'rgba(139, 92, 246, 0.15)', color: '#a78bfa', border: 'rgba(139, 92, 246, 0.3)' };
    if (t.includes('verify')) return { bg: 'rgba(16, 185, 129, 0.15)', color: '#34d399', border: 'rgba(16, 185, 129, 0.3)' };
    if (t.includes('approval')) return { bg: 'rgba(245, 158, 11, 0.15)', color: '#fbbf24', border: 'rgba(245, 158, 11, 0.3)' };
    if (t.includes('export')) return { bg: 'rgba(16, 185, 129, 0.15)', color: '#34d399', border: 'rgba(16, 185, 129, 0.3)' };
    return { bg: 'rgba(100, 116, 139, 0.15)', color: '#94a3b8', border: 'rgba(100, 116, 139, 0.3)' };
  };

  return (
    <div className="split-page" style={{ display: 'flex', height: 'calc(100vh - var(--topbar-height))', width: '100%', overflow: 'hidden', background: 'var(--bg-app)' }}>
      {/* Left Runs List */}
      <div
        style={{
          width: 320,
          background: 'var(--bg-sidebar)',
          borderRight: '1px solid var(--border-subtle)',
          display: 'flex',
          flexDirection: 'column',
          flexShrink: 0,
        }}
      >
        <div style={{ padding: '12px 14px', borderBottom: '1px solid var(--border-subtle)' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <span style={{ fontSize: 13, fontWeight: 700, color: '#f8fafc', letterSpacing: '-0.2px' }}>
              Execution History
            </span>
            <span style={{ fontSize: 11, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
              {runs.length} runs
            </span>
          </div>

          {/* Search & Filter */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div style={{ position: 'relative' }}>
              <Search size={12} style={{ position: 'absolute', left: 8, top: 8, color: 'var(--text-muted)' }} />
              <input
                type="text"
                placeholder="Search run ID or workflow..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                style={{
                  width: '100%',
                  paddingLeft: 26,
                  height: 26,
                  fontSize: 12,
                  background: 'var(--bg-surface)',
                  border: '1px solid var(--border-default)',
                  borderRadius: 5,
                }}
              />
            </div>
            <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap' }}>
              {[
                { id: 'all', label: 'All' },
                { id: 'completed', label: 'Completed' },
                { id: 'paused_approval', label: 'Approval' },
                { id: 'running', label: 'Running' },
                { id: 'failed', label: 'Failed' },
              ].map((st) => (
                <button
                  key={st.id}
                  onClick={() => setFilterStatus(st.id)}
                  style={{
                    fontSize: 11,
                    padding: '2px 7px',
                    borderRadius: 4,
                    background: filterStatus === st.id ? 'var(--bg-surface-elevated)' : 'transparent',
                    color: filterStatus === st.id ? 'var(--accent-cyan)' : 'var(--text-muted)',
                    border: `1px solid ${filterStatus === st.id ? 'var(--border-default)' : 'transparent'}`,
                    cursor: 'pointer',
                  }}
                >
                  {st.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Runs List */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '6px' }}>
          {filteredRuns.map((r) => {
            const isSelected = r.id === selectedRun?.id;
            return (
              <div
                role="button" tabIndex={0} aria-label={`Inspect run ${r.id}`} aria-pressed={isSelected}
                onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setSelectedRunId(r.id); } }}
                key={r.id}
                onClick={() => setSelectedRunId(r.id)}
                style={{
                  padding: '9px 11px',
                  borderRadius: 6,
                  background: isSelected ? 'rgba(6, 182, 212, 0.08)' : 'transparent',
                  border: `1px solid ${isSelected ? 'rgba(6, 182, 212, 0.3)' : 'transparent'}`,
                  cursor: 'pointer',
                  marginBottom: 3,
                  transition: 'all 0.12s ease',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 3 }}>
                  <span style={{ fontSize: 12, fontFamily: 'var(--font-mono)', color: isSelected ? 'var(--accent-cyan)' : 'var(--text-secondary)' }}>
                    {r.id}
                  </span>
                  <span className={`badge ${r.status === 'completed' ? 'badge-mint' : r.status === 'paused_approval' ? 'badge-amber' : r.status === 'failed' ? 'badge-rose' : 'badge-cyan'}`} style={{ fontSize: 10 }}>
                    {r.status === 'paused_approval' ? 'APPROVAL' : r.status.toUpperCase()}
                  </span>
                </div>
                <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary)', marginBottom: 3, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {r.workflowName}
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
                  <span>{new Date(r.startedAt).toLocaleTimeString()}</span>
                  <span>{r.durationMs ? `${(r.durationMs / 1000).toFixed(2)}s` : '--'}</span>
                  <span>{r.totalTokens ? `${r.totalTokens} tok` : ''}</span>
                </div>
              </div>
            );
          })}

          {filteredRuns.length === 0 && (
            <div style={{ padding: 20, textAlign: 'center', color: 'var(--text-muted)', fontSize: 12 }}>
              No execution runs matching current filter.
            </div>
          )}
        </div>
      </div>

      {/* Right Run Trace Detail */}
      {selectedRun ? (
        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflowY: 'auto', background: 'var(--bg-app)' }}>
          {/* Header Summary */}
          <div className="run-detail-header" style={{ padding: '20px 24px', background: 'var(--bg-surface)', borderBottom: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 4 }}>
                <h2 style={{ fontSize: 15, fontWeight: 700, color: '#f8fafc', margin: 0 }}>
                  {selectedRun.workflowName}
                </h2>
                <span className={`badge ${selectedRun.status === 'completed' ? 'badge-mint' : selectedRun.status === 'paused_approval' ? 'badge-amber' : selectedRun.status === 'failed' ? 'badge-rose' : 'badge-muted'}`} style={{ fontSize: 11 }}>
                  {selectedRun.status.toUpperCase()}
                </span>
              </div>
              <div className="run-metadata" style={{ display: 'flex', gap: 14, fontSize: 12, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
                <span>Run ID: <strong style={{ color: 'var(--text-secondary)' }}>{selectedRun.id}</strong></span>
                <span>Started: {selectedRun.startedAt}</span>
                <span>Duration: <strong style={{ color: 'var(--accent-cyan)' }}>{selectedRun.durationMs === undefined ? 'Unavailable' : `${selectedRun.durationMs} ms`}</strong></span>
                <span>Total Tokens: <strong style={{ color: 'var(--accent-mint)' }}>{selectedRun.totalTokens ?? 'Unavailable'}</strong></span>
              </div>
            </div>

            <div style={{ display: 'flex', gap: 8 }}>
              <button onClick={handleOpenWorkflowInStudio} className="btn btn-sm" style={{ fontSize: 12 }} title="Open in Orchestrator Studio">
                <span>View Graph</span>
                <ExternalLink size={12} />
              </button>
              {selectedRun.finalOutput?.markdown && (
                <>
                  <button onClick={handleCopyMarkdown} className="btn btn-sm" style={{ fontSize: 12 }}>
                    {copied ? <Check size={12} color="#10b981" /> : <Copy size={12} />}
                    <span>{copied ? 'Copied' : 'Copy Artifact'}</span>
                  </button>
                  <button onClick={handleDownloadMarkdown} className="btn btn-sm btn-mint" style={{ fontSize: 12 }}>
                    <Download size={12} />
                    <span>Export .md</span>
                  </button>
                </>
              )}
            </div>
          </div>

          {/* Trace Content */}
          <div style={{ padding: '20px', display: 'flex', flexDirection: 'column', gap: 18 }}>
            {/* Human in the loop pause banner */}
            {selectedRun.status === 'paused_approval' && selectedRun.approvalState && (
              <div className="run-approval-banner"
                style={{
                  background: 'rgba(245, 158, 11, 0.1)',
                  border: '1px solid rgba(245, 158, 11, 0.4)',
                  borderRadius: 8,
                  padding: '14px 18px',
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                }}
              >
                <div>
                  <div style={{ fontWeight: 600, color: 'var(--accent-amber)', fontSize: 13, display: 'flex', alignItems: 'center', gap: 8 }}>
                    <UserCheck size={16} />
                    <span>Human Authorization Gate: {selectedRun.approvalState.action}</span>
                  </div>
                  <div style={{ fontSize: 13, color: '#e2e8f0', marginTop: 4 }}>
                    {selectedRun.approvalState.prompt}
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button onClick={() => resumeRun(selectedRun.id, false)} className="btn btn-danger btn-sm">
                    Reject
                  </button>
                  <button onClick={() => resumeRun(selectedRun.id, true)} className="btn btn-mint btn-sm">
                    Approve & resume
                  </button>
                </div>
              </div>
            )}

            {/* Chronological Execution Timeline */}
            <div className="card" style={{ padding: 16 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
                <span style={{ fontSize: 13, fontWeight: 600, color: '#f8fafc' }}>
                  Chronological Execution Trace ({selectedRun.events.length} steps)
                </span>
                <span style={{ fontSize: 12, fontFamily: 'var(--font-mono)', color: 'var(--accent-mint)' }}>
                  Deterministic Local Execution
                </span>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {selectedRun.events.map((ev) => {
                  const tagStyle = getNodeTagColor(ev.eventType);
                  return (
                    <div className="run-event"
                      key={ev.id}
                      style={{
                        display: 'flex',
                        alignItems: 'flex-start',
                        gap: 12,
                        padding: '8px 12px',
                        borderRadius: 6,
                        background: 'var(--bg-input)',
                        border: '1px solid var(--border-subtle)',
                        fontSize: 13,
                      }}
                    >
                      <span style={{ fontSize: 11, fontFamily: 'var(--font-mono)', color: 'var(--text-muted)', paddingTop: 2, flexShrink: 0, width: 85 }}>
                        [{ev.timestamp}]
                      </span>
                      <span
                        style={{
                          fontSize: 11,
                          fontFamily: 'var(--font-mono)',
                          fontWeight: 700,
                          padding: '1px 6px',
                          borderRadius: 3,
                          background: tagStyle.bg,
                          color: tagStyle.color,
                          border: `1px solid ${tagStyle.border}`,
                          flexShrink: 0,
                          minWidth: 60,
                          textAlign: 'center',
                        }}
                      >
                        {ev.eventType.toUpperCase()}
                      </span>
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ fontWeight: 600, color: '#f8fafc', marginBottom: 2 }}>
                          {ev.nodeLabel}
                        </div>
                        <div style={{ color: 'var(--text-secondary)', lineHeight: 1.4 }}>{ev.message}</div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Final Output Excerpt */}
            {selectedRun.finalOutput && (
              <div className="card" style={{ padding: 16 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <FileText size={15} color="var(--accent-mint)" />
                    <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--accent-mint)' }}>
                      Generated Bug Report Artifact (Markdown)
                    </span>
                  </div>
                  <span style={{ fontSize: 11, fontFamily: 'var(--font-mono)', color: 'var(--text-muted)' }}>
                    Privacy-Preserving & Grounded
                  </span>
                </div>
                <pre
                  style={{
                    background: 'var(--bg-input)',
                    padding: 12,
                    borderRadius: 6,
                    border: '1px solid var(--border-subtle)',
                    fontSize: 12,
                    whiteSpace: 'pre-wrap',
                    color: '#e2e8f0',
                    maxHeight: 280,
                    overflowY: 'auto',
                    margin: 0,
                    fontFamily: 'var(--font-mono)',
                    lineHeight: 1.5,
                  }}
                >
                  {selectedRun.finalOutput.markdown || JSON.stringify(selectedRun.finalOutput, null, 2)}
                </pre>
              </div>
            )}
          </div>
        </div>
      ) : (
        <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--text-muted)', fontSize: 13 }}>
          Select an execution run to inspect traces
        </div>
      )}
    </div>
  );
};
