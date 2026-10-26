import { Dialog } from '../components/ui/Dialog';
import { parseWorkflowImport } from '../services/uiValidation';
import React, { useState, useMemo } from 'react';
import { FolderGit2, Play, Copy, Trash2, Download, Upload, Plus, ArrowRight, Search } from 'lucide-react';
import { useLocalMind } from '../context/LocalMindContext';
import { Workflow } from '../types';

export const WorkflowsLibrary: React.FC = () => {
  const {
    workflows,
    setActiveWorkflow,
    setActiveView,
    adapter,
    refreshWorkflows,
    addToast,
  } = useLocalMind();

  const [isCreating, setIsCreating] = useState(false);
  const [createError, setCreateError] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<Workflow | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [showCreateModal, setShowCreateModal] = useState<boolean>(false);
  const [newWfName, setNewWfName] = useState<string>('');
  const [newWfDesc, setNewWfDesc] = useState<string>('');
  const [searchQuery, setSearchQuery] = useState<string>('');

  const filteredWorkflows = useMemo(() => {
    if (!searchQuery.trim()) return workflows;
    const q = searchQuery.trim().toLowerCase();
    return workflows.filter(
      (w) => w.name.toLowerCase().includes(q) || w.description.toLowerCase().includes(q)
    );
  }, [workflows, searchQuery]);

  const handleOpenInStudio = (wf: Workflow) => {
    setActiveWorkflow(wf);
    setActiveView('orchestrator');
    addToast(`Loaded "${wf.name}" in Orchestrator Studio`, 'info');
  };

  const handleRunWorkflowDirect = async (wf: Workflow) => {
    try {
      setActiveWorkflow(wf);
      setActiveView('orchestrator');
      addToast('Provide workflow input using Run workflow in the studio.', 'info');
    } catch (err: any) {
      addToast(`Failed to run workflow: ${err.message}`, 'error');
    }
  };

  const handleDuplicate = async (id: string) => {
    try {
      const dup = await adapter.duplicateWorkflow(id);
      await refreshWorkflows();
      addToast(`Duplicated to "${dup.name}"`, 'success');
    } catch (err: any) {
      addToast(`Duplicate failed: ${err.message}`, 'error');
    }
  };

  const handleDelete = async () => {
    if (!deleteTarget || isDeleting) return;
    setIsDeleting(true);
    try { await adapter.deleteWorkflow(deleteTarget.id); await refreshWorkflows(); setDeleteTarget(null); addToast('Workflow deleted', 'info'); }
    catch (error) { addToast(error instanceof Error ? error.message : 'Could not delete workflow', 'error'); }
    finally { setIsDeleting(false); }
  };

  const handleExport = (workflow: Workflow) => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(workflow, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a'); link.href = url; link.download = `${workflow.id}.json`; link.click(); URL.revokeObjectURL(url);
    addToast(`Exported "${workflow.name}"`, 'success');
  };

  const handleImportFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error('Workflow files must be smaller than 5 MB.');
      const workflow = parseWorkflowImport(await file.text());
      await adapter.saveWorkflow(workflow);
      await refreshWorkflows();
      addToast(`Imported "${workflow.name}"`, 'success');
    } catch (error) { addToast(error instanceof Error ? error.message : 'Could not import workflow', 'error'); }
  };

  const handleCreate = async () => {
    if (isCreating || !newWfName.trim()) return;
    setIsCreating(true);
    setCreateError('');

    const newWorkflow: Workflow = {
      id: `wf-${crypto.randomUUID()}`,
      name: newWfName.trim(),
      description: newWfDesc,
      version: '1.0.0',
      isBuiltin: false,
      nodes: [
        {
          id: 'n-start',
          type: 'inputNode',
          position: { x: 100, y: 150 },
          data: {
            label: 'Initial Input',
            category: 'input',
            nodeType: 'textInput',
            description: 'Workflow entry point.',
            status: 'idle',
            config: {},
          },
        },
        {
          id: 'n-agent',
          type: 'agentNode',
          position: { x: 380, y: 150 },
          data: {
            label: 'Task Agent',
            category: 'agent',
            nodeType: 'specialistAgent',
            description: 'Executes core workflow task.',
            status: 'idle',
            config: { modelAlias: 'general' },
          },
        },
      ],
      edges: [{ id: 'e1', source: 'n-start', target: 'n-agent' }],
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString(),
      lastRunStatus: 'idle',
    };

    try {
      await adapter.saveWorkflow(newWorkflow);
      await refreshWorkflows();
      setShowCreateModal(false);
      handleOpenInStudio(newWorkflow);
    } catch (error) { setCreateError(error instanceof Error ? error.message : 'Could not create workflow'); } finally { setIsCreating(false); }
  };

  return (
    <div className="workspace-page" style={{ padding: '28px 32px', overflowY: 'auto', height: 'calc(100vh - var(--topbar-height))', width: '100%', background: 'var(--bg-app)' }}>
      {/* Header bar */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 20 }}>
        <div>
          <h1 style={{ fontSize: 24, fontWeight: 700, color: '#f8fafc', letterSpacing: '-0.3px', margin: 0 }}>
            Workflow Library
          </h1>
          <p style={{ fontSize: 13, color: 'var(--text-muted)', marginTop: 2, margin: 0 }}>
            Catalog of preconfigured and custom multi-agent graph workflows powered by local models and LangGraph.
          </p>
        </div>

        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <div className="search-input" style={{ position: 'relative', width: 200 }}>
            <Search size={13} style={{ position: 'absolute', left: 9, top: 8, color: 'var(--text-muted)' }} />
            <input
              type="text"
              placeholder="Filter workflows..."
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

          <label className="btn btn-sm" style={{ cursor: 'pointer', fontSize: 13 }}>
            <Upload size={12} />
            <span>Import JSON</span>
            <input aria-label="Import workflow JSON" type="file" accept=".json" onChange={handleImportFile} style={{ display: 'none' }} />
          </label>

          <button onClick={() => { setCreateError(''); setShowCreateModal(true); }} className="btn btn-primary" style={{ fontSize: 13 }}>
            <Plus size={13} />
            <span>Create Workflow</span>
          </button>
        </div>
      </div>

      {!filteredWorkflows.length && <div className="empty-state"><FolderGit2 size={28} /><h2>{searchQuery ? 'No matching workflows' : 'Your workflow library is empty'}</h2><p>{searchQuery ? 'Try another name or clear your search.' : 'Create a workflow or import a saved graph to begin.'}</p></div>}
      {/* Grid of Workflows */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 360px), 1fr))', gap: 16 }}>
        {filteredWorkflows.map((wf) => {
          return (
            <div
              key={wf.id}
              className="card"
              style={{
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'space-between',
                border: wf.isBuiltin ? '1px solid rgba(139, 92, 246, 0.4)' : '1px solid var(--border-default)',
                background: wf.isBuiltin
                  ? 'linear-gradient(180deg, #131c2e 0%, #0e1524 100%)'
                  : 'var(--bg-surface-card)',
                boxShadow: wf.isBuiltin ? '0 4px 20px rgba(139, 92, 246, 0.1)' : 'none',
                position: 'relative',
              }}
            >
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <h3 style={{ fontSize: 15, fontWeight: 700, color: '#f8fafc', margin: 0 }}>
                      {wf.name}
                    </h3>
                  </div>
                  {wf.isBuiltin && (
                    <span className="badge badge-violet" style={{ fontSize: 11 }}>
                      Built-in Reference
                    </span>
                  )}
                </div>

                <p style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.45, marginBottom: 14 }}>
                  {wf.description}
                </p>

                <div style={{ display: 'flex', gap: 10, fontSize: 12, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)', marginBottom: 16, alignItems: 'center' }}>
                  <span>{wf.nodes.length} nodes</span>
                  <span>·</span>
                  <span>{wf.edges.length} edges</span>
                  {wf.lastRunStatus && (
                    <>
                      <span>·</span>
                      <span className={`badge ${wf.lastRunStatus === 'completed' ? 'badge-mint' : wf.lastRunStatus === 'failed' ? 'badge-rose' : wf.lastRunStatus === 'paused_approval' ? 'badge-amber' : wf.lastRunStatus === 'running' ? 'badge-cyan' : 'badge-muted'}`} style={{ fontSize: 10 }}>
                        {wf.lastRunStatus}
                      </span>
                    </>
                  )}
                </div>
              </div>

              {/* Action Buttons */}
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderTop: '1px solid var(--border-subtle)', paddingTop: 10 }}>
                <div style={{ display: 'flex', gap: 4 }}>
                  <button onClick={() => handleDuplicate(wf.id)} className="btn-icon" style={{ padding: 4 }} title="Duplicate Workflow">
                    <Copy size={13} color="var(--text-secondary)" />
                  </button>
                  <button onClick={() => handleExport(wf)} className="btn-icon" style={{ padding: 4 }} title="Export JSON">
                    <Download size={13} color="var(--text-secondary)" />
                  </button>
                  {!wf.isBuiltin && (
                    <button onClick={() => setDeleteTarget(wf)} className="btn-icon" style={{ padding: 4 }} title="Delete Workflow">
                      <Trash2 size={13} color="var(--accent-rose)" />
                    </button>
                  )}
                </div>

                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    onClick={() => handleRunWorkflowDirect(wf)}
                    className="btn btn-sm btn-mint"
                    style={{ fontSize: 12, padding: '4px 10px' }}
                    title="Run Workflow Directly"
                  >
                    <Play size={11} fill="currentColor" />
                    <span>Run</span>
                  </button>
                  <button
                    onClick={() => handleOpenInStudio(wf)}
                    className="btn btn-sm btn-primary"
                    style={{ fontSize: 12, padding: '4px 10px' }}
                  >
                    <span>Open in Studio</span>
                    <ArrowRight size={11} />
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Create Workflow Modal */}
      {showCreateModal && <Dialog title="Create workflow" onClose={() => setShowCreateModal(false)} busy={isCreating}>
        <p>Start with an input and an agent, then configure your graph in the studio.</p>
        <form onSubmit={event => { event.preventDefault(); void handleCreate(); }}>
          <label htmlFor="workflow-name">Workflow name</label><input id="workflow-name" type="text" required maxLength={160} placeholder="e.g. Application log analysis" value={newWfName} onChange={event => setNewWfName(event.target.value)} disabled={isCreating} />
          <label htmlFor="workflow-description">Description</label><textarea id="workflow-description" rows={3} placeholder="What should this workflow do?" value={newWfDesc} onChange={event => setNewWfDesc(event.target.value)} disabled={isCreating} />
          {createError && <p role="alert" className="field-error">{createError}</p>}
          <footer><button type="button" className="btn" disabled={isCreating} onClick={() => setShowCreateModal(false)}>Cancel</button><button type="submit" className="btn btn-primary" disabled={isCreating || !newWfName.trim()}>{isCreating ? 'Creating…' : 'Create & open studio'}</button></footer>
        </form>
      </Dialog>}
      {deleteTarget && <Dialog title="Delete workflow" onClose={() => setDeleteTarget(null)} busy={isDeleting}>
        <p>Delete “{deleteTarget.name}” from your library? This cannot be undone. Export a copy first if you need to keep it.</p>
        <footer><button className="btn" onClick={() => setDeleteTarget(null)} disabled={isDeleting}>Cancel</button><button className="btn btn-danger" disabled={isDeleting} onClick={() => void handleDelete()}>{isDeleting ? 'Deleting…' : 'Delete workflow'}</button></footer>
      </Dialog>}
    </div>
  );
};
