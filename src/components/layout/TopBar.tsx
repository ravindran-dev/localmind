import { Select } from '../ui/Select';
import React from 'react';
import { ChevronRight, Workflow, Play, Save, RefreshCw, Server } from 'lucide-react';
import { useLocalMind } from '../../context/LocalMindContext';

const titles = { jarvis: 'JARVIS', agents: 'Agents & Graphs', orchestrator: 'Orchestrator Studio', models: 'Model Workshop', runs: 'Execution Runs', playground: 'API Playground', workflows: 'Workflow Library', settings: 'Runtime & Settings' };

export const TopBar: React.FC = () => {
  const { activeView, activeWorkflow, workflows, setActiveWorkflow, useRealBackend, setUseRealBackend, triggerWorkflowRun, triggerWorkflowSave, isExecuting, canRunWorkflow, refreshModels, refreshRuns, refreshWorkflows, isBackendConnected, pendingModels } = useLocalMind();
  const refresh = activeView === 'models' ? refreshModels : activeView === 'runs' ? refreshRuns : activeView === 'workflows' ? refreshWorkflows : null;
  return <header className="app-topbar">
    <div className="breadcrumbs"><span className="breadcrumb-workspace">Workspace</span><ChevronRight size={13} /><span>{titles[activeView]}</span>
      {activeView === 'orchestrator' && activeWorkflow && <><ChevronRight size={13} /><Select aria-label="Active workflow" value={activeWorkflow.id} onValueChange={value => { const workflow = workflows.find(w => w.id === value); if (workflow) setActiveWorkflow(workflow); }}><option value={activeWorkflow.id}>{activeWorkflow.name}</option>{workflows.filter(w => w.id !== activeWorkflow.id).map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</Select>{activeWorkflow.isBuiltin && <span className="badge badge-violet breadcrumb-tag">Built-in</span>}</>}
    </div>
    <div className="topbar-actions">
      <div className="backend-selector"><Server size={14} /><Select disabled={isExecuting || pendingModels.length > 0} aria-label="Data source" value={useRealBackend ? 'live' : 'demo'} onValueChange={value => setUseRealBackend(value === 'live')}><option value="live">Local API{!isBackendConnected && useRealBackend ? ' · offline' : ''}</option><option value="demo">Demo · sample data</option></Select></div>
      {refresh && <button aria-label="Refresh data" className="btn" onClick={() => void refresh()} title="Refresh data"><RefreshCw size={14} /><span>Refresh</span></button>}
      {activeView === 'orchestrator' && <><button aria-label="Save" className="btn" disabled={!activeWorkflow || isExecuting} onClick={triggerWorkflowSave}><Save size={14} /><span>Save</span></button><button aria-label="Run workflow" title={!canRunWorkflow ? 'Add a node before running this workflow' : 'Run workflow'} className="btn btn-mint" disabled={!activeWorkflow || isExecuting || !canRunWorkflow} onClick={triggerWorkflowRun}><Play size={14} /><span>{isExecuting ? 'Running…' : 'Run workflow'}</span></button></>}
      {activeView !== 'orchestrator' && <Workflow size={16} className="topbar-symbol" />}
    </div>
  </header>;
};
