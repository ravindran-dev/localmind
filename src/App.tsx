import React from 'react';
import { LocalMindProvider, useLocalMind } from './context/LocalMindContext';
import { Sidebar } from './components/layout/Sidebar';
import { TopBar } from './components/layout/TopBar';
import { ToastContainer } from './components/layout/ToastContainer';
const OrchestratorStudio = React.lazy(() => import('./views/OrchestratorStudio').then(module => ({ default: module.OrchestratorStudio })));
const ModelsWorkshop = React.lazy(() => import('./views/ModelsWorkshop').then(module => ({ default: module.ModelsWorkshop })));
const RunsInspector = React.lazy(() => import('./views/RunsInspector').then(module => ({ default: module.RunsInspector })));
const ApiPlayground = React.lazy(() => import('./views/ApiPlayground').then(module => ({ default: module.ApiPlayground })));
const WorkflowsLibrary = React.lazy(() => import('./views/WorkflowsLibrary').then(module => ({ default: module.WorkflowsLibrary })));
const SettingsView = React.lazy(() => import('./views/SettingsView').then(module => ({ default: module.SettingsView })));
const JarvisHome = React.lazy(() => import('./views/JarvisHome').then(module => ({ default: module.JarvisHome })));
const AgentsView = React.lazy(() => import('./views/AgentsView').then(module => ({ default: module.AgentsView })));

const AppShell: React.FC = () => {
  const { activeView, isLoadingData, isBackendConnected, useRealBackend, retryWorkspace } = useLocalMind();
  const [visited, setVisited] = React.useState<string[]>([activeView]);
  React.useEffect(() => { setVisited(previous => previous.includes(activeView) ? previous : [...previous, activeView]); }, [activeView]);
  const views = { jarvis: JarvisHome, agents: AgentsView, orchestrator: OrchestratorStudio, models: ModelsWorkshop, runs: RunsInspector, playground: ApiPlayground, workflows: WorkflowsLibrary, settings: SettingsView };

  return (
    <div id="app-shell" style={{ display: 'flex', width: '100%', height: '100dvh', background: 'var(--bg-app)', overflow: 'hidden' }}>
      {/* Left Navigation Rail */}
      <Sidebar />

      {/* Main Workspace Area */}
      <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minWidth: 0, height: '100dvh', overflow: 'hidden' }}>
        <TopBar />

        {!isLoadingData && useRealBackend && !isBackendConnected && <div className="connection-banner" role="status"><span>Local API disconnected. Start the backend at 127.0.0.1:8420, or select Demo to explore sample data.</span><button className="btn btn-sm" onClick={retryWorkspace}>Retry connection</button></div>}
        <main style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0, overflow: 'hidden' }}>
          {isLoadingData && <div className="empty-state" role="status"><h2>Opening workspace…</h2><p>Loading workflows, models, and runtime status.</p></div>}
          {!isLoadingData && Object.entries(views).filter(([id]) => visited.includes(id) || id === activeView).map(([id, View]) => (
            <div key={`${useRealBackend}-${id}`} className="view-container" data-view={id} hidden={id !== activeView}>
              <React.Suspense fallback={<div className="empty-state" role="status">Opening page…</div>}><View /></React.Suspense>
            </div>
          ))}
        </main>
      </div>

      {/* Floating System Toasts */}
      <ToastContainer />
    </div>
  );
};

export default function App() {
  return (
    <LocalMindProvider>
      <AppShell />
    </LocalMindProvider>
  );
}
