import React from 'react';
import { Workflow, Layers, Terminal, FolderGit2, Settings, Activity, ArrowUpRight, Shield, Sparkles, Bot } from 'lucide-react';
import { useLocalMind, ActiveView } from '../../context/LocalMindContext';

const navigation: { id: ActiveView; label: string; icon: typeof Workflow; group: string }[] = [
  { id: 'jarvis', label: 'JARVIS', icon: Sparkles, group: 'Assist' },
  { id: 'agents', label: 'Agents & Graphs', icon: Bot, group: 'Assist' },
  { id: 'orchestrator', label: 'Orchestrator Studio', icon: Workflow, group: 'Build' },
  { id: 'workflows', label: 'Workflow Library', icon: FolderGit2, group: 'Build' },
  { id: 'models', label: 'Model Workshop', icon: Layers, group: 'Build' },
  { id: 'runs', label: 'Execution Runs', icon: Activity, group: 'Inspect' },
  { id: 'playground', label: 'API Playground', icon: Terminal, group: 'Inspect' },
  { id: 'settings', label: 'Runtime & Settings', icon: Settings, group: 'System' },
];

export const Sidebar: React.FC = () => {
  const { activeView, setActiveView, runtimeStatus, isBackendConnected, useRealBackend } = useLocalMind();
  const connected = isBackendConnected && !!runtimeStatus && runtimeStatus.status !== 'offline';
  const memory = runtimeStatus && connected ? Math.min(100, runtimeStatus.memoryUsedMb / runtimeStatus.memoryTotalMb * 100) : null;
  return (
    <aside className="app-sidebar">
      <div className="brand"><div className="brand-mark"><Workflow size={21} /></div><div><strong>LocalMind<span className="brand-dot">.</span></strong><small>YOUR LOCAL AI WORKSPACE</small></div></div>
      <div className="workspace-label"><span className="workspace-avatar">LM</span><div>Personal workspace<small>On this device</small></div><Shield size={14} /></div>
      <nav aria-label="Main navigation" className="main-navigation">
        {['Assist', 'Build', 'Inspect', 'System'].map(group => <div className="nav-group" key={group}>
          <div className="section-label">{group}</div>
          {navigation.filter(item => item.group === group).map(({ id, label, icon: Icon }) => <button key={id} className={`nav-link ${activeView === id ? 'active' : ''}`} aria-current={activeView === id ? 'page' : undefined} onClick={() => setActiveView(id)} title={label} aria-label={label}><Icon size={17} /><span>{label}</span></button>)}
        </div>)}
      </nav>
      <button className="runtime-summary" onClick={() => setActiveView('settings')} title="Open runtime details">
        <div className="runtime-summary-heading"><span className={`status-dot ${connected ? 'connected' : ''}`} /><strong>{useRealBackend ? 'Local API' : 'Demo workspace'}</strong><ArrowUpRight size={14} /></div>
        <p>{useRealBackend ? connected ? `${runtimeStatus?.loadedModelsCount ?? 0} models loaded · ${runtimeStatus?.activeJobs ?? 0} active jobs` : 'Disconnected · check your backend' : 'Sample data · simulated execution'}</p>
        <div className="resource-label"><span>Memory {useRealBackend ? '' : '(sample)'}</span><span>{memory !== null && Number.isFinite(memory) ? `${(runtimeStatus!.memoryUsedMb / 1024).toFixed(1)} / ${(runtimeStatus!.memoryTotalMb / 1024).toFixed(1)} GB` : 'Unavailable'}</span></div>
        <div className="resource-track"><div style={{ width: `${memory !== null && Number.isFinite(memory) ? memory : 0}%` }} /></div>
        <div className="resource-label"><span>CPU {useRealBackend ? '' : '(sample)'}</span><span>{connected && runtimeStatus ? `${runtimeStatus.cpuUsagePercent.toFixed(0)}%` : 'Unavailable'}</span></div>
      </button>
      <div className="sidebar-footer"><Shield size={13} /><span>Local-first by design</span><span>v0.1</span></div>
    </aside>
  );
};
