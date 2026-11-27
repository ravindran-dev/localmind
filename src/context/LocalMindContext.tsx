import React, { createContext, useContext, useState, useEffect, useLayoutEffect, useCallback, useRef } from 'react';
import type { Model, Workflow, ExecutionRun, RuntimeStatus, AppSettings } from '../types';
import type { IDataAdapter } from '../services/adapter';
import { DevDataAdapter } from '../services/devAdapter';
import { ApiDataAdapter } from '../services/apiAdapter';

export type ActiveView = 'jarvis' | 'agents' | 'orchestrator' | 'models' | 'runs' | 'playground' | 'workflows' | 'settings';
interface Toast { id: string; type: 'info' | 'success' | 'warning' | 'error'; message: string }
const views: ActiveView[] = ['jarvis', 'agents', 'orchestrator', 'models', 'runs', 'playground', 'workflows', 'settings'];
const viewFromHash = (): ActiveView => { const view = location.hash.replace(/^#\/?/, '') as ActiveView; return views.includes(view) ? view : 'jarvis'; };
const message = (error: unknown) => error instanceof Error ? error.message : 'Unexpected error';

interface LocalMindContextType {
  adapter: IDataAdapter;
  activeView: ActiveView;
  setActiveView: (view: ActiveView) => void;
  runtimeStatus: RuntimeStatus | null;
  refreshRuntime: () => Promise<void>;
  models: Model[];
  pendingModels: string[];
  refreshModels: () => Promise<void>;
  loadModel: (id: string) => Promise<void>;
  unloadModel: (id: string) => Promise<void>;
  activeWorkflow: Workflow | null;
  setActiveWorkflow: (workflow: Workflow | null) => void;
  workflows: Workflow[];
  refreshWorkflows: () => Promise<void>;
  saveCurrentWorkflow: (workflow: Workflow) => Promise<void>;
  getWorkflowDraft: (id: string) => Workflow | undefined;
  storeWorkflowDraft: (workflow: Workflow) => void;
  runs: ExecutionRun[];
  refreshRuns: () => Promise<void>;
  startRun: (workflowId: string, inputs?: Record<string, unknown>) => Promise<ExecutionRun>;
  resumeRun: (id: string, approved: boolean, feedback?: string) => Promise<void>;
  settings: AppSettings | null;
  updateSettings: (settings: Partial<AppSettings>) => Promise<void>;
  toasts: Toast[];
  addToast: (message: string, type?: Toast['type']) => void;
  removeToast: (id: string) => void;
  isBackendConnected: boolean;
  setUseRealBackend: (real: boolean) => void;
  useRealBackend: boolean;
  registerWorkflowActions: (actions: { run?: () => void; save?: () => void; isExecuting?: boolean; canRun?: boolean }) => void;
  triggerWorkflowRun: () => void;
  triggerWorkflowSave: () => void;
  isExecuting: boolean;
  canRunWorkflow: boolean;
  isLoadingData: boolean;
  retryWorkspace: () => void;
}
const LocalMindContext = createContext<LocalMindContextType | null>(null);

export const LocalMindProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [activeView, changeView] = useState<ActiveView>(viewFromHash);
  const setActiveView = useCallback((view: ActiveView) => { changeView(view); if (viewFromHash() !== view || !location.hash) location.hash = `/${view}`; }, []);
  useEffect(() => { const update = () => changeView(viewFromHash()); window.addEventListener('hashchange', update); return () => window.removeEventListener('hashchange', update); }, []);
  const [useRealBackend, setUseRealBackend] = useState(() => { try { return localStorage.getItem('localmind-data-source') !== 'demo'; } catch { return true; } });
  const adapter = React.useMemo<IDataAdapter>(() => useRealBackend ? new ApiDataAdapter() : new DevDataAdapter(), [useRealBackend]);
  const source = useRef(adapter);
  useLayoutEffect(() => { source.current = adapter; }, [adapter]);
  useEffect(() => { try { localStorage.setItem('localmind-data-source', useRealBackend ? 'live' : 'demo'); } catch { /* Storage may be disabled in the browser. */ } }, [useRealBackend]);
  const [reloadVersion, setReloadVersion] = useState(0);
  const retryWorkspace = useCallback(() => setReloadVersion(version => version + 1), []);
  const bootSource = useRef<IDataAdapter | null>(null);
  const [isLoadingData, setIsLoadingData] = useState(true);
  const [isBackendConnected, setIsBackendConnected] = useState(false);
  const [runtimeStatus, setRuntimeStatus] = useState<RuntimeStatus | null>(null);
  const [models, setModels] = useState<Model[]>([]);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [activeWorkflow, setActiveWorkflow] = useState<Workflow | null>(null);
  const [runs, setRuns] = useState<ExecutionRun[]>([]);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [pendingModels, setPendingModels] = useState<string[]>([]);
  const modelLocks = useRef(new Set<string>());
  const drafts = useRef(new Map<string, Workflow>());
  const getWorkflowDraft = useCallback((id: string) => source.current === adapter ? drafts.current.get(id) : undefined, [adapter]);
  const storeWorkflowDraft = useCallback((workflow: Workflow) => { if (source.current === adapter) drafts.current.set(workflow.id, structuredClone(workflow)); }, [adapter]);
  const actions = useRef<{ run?: () => void; save?: () => void }>({});
  const [isExecuting, setIsExecuting] = useState(false);
  const [canRunWorkflow, setCanRunWorkflow] = useState(false);
  const registerWorkflowActions = useCallback((next: { run?: () => void; save?: () => void; isExecuting?: boolean; canRun?: boolean }) => { actions.current = next; if (next.isExecuting !== undefined) setIsExecuting(next.isExecuting); if (next.canRun !== undefined) setCanRunWorkflow(next.canRun); }, []);
  const triggerWorkflowRun = useCallback(() => actions.current.run?.(), []);
  const triggerWorkflowSave = useCallback(() => actions.current.save?.(), []);
  const removeToast = useCallback((id: string) => setToasts(previous => previous.filter(toast => toast.id !== id)), []);
  const addToast = useCallback((text: string, type: Toast['type'] = 'info') => { const id = crypto.randomUUID(); setToasts(previous => [...previous.slice(-3), { id, type, message: text }]); window.setTimeout(() => removeToast(id), 6000); }, [removeToast]);

  const refreshRuntime = useCallback(async () => {
    try { const status = await adapter.getRuntimeStatus(); if (source.current !== adapter) return; setRuntimeStatus(status); setIsBackendConnected(status.status !== 'offline'); }
    catch { if (source.current === adapter) { setRuntimeStatus(null); setIsBackendConnected(false); } }
  }, [adapter]);
  const refreshModels = useCallback(async () => {
    try { const list = await adapter.getModels(); if (source.current === adapter) setModels(list); }
    catch (error) { if (source.current === adapter) addToast(`Could not refresh models: ${message(error)}`, 'error'); }
  }, [adapter, addToast]);
  const refreshWorkflows = useCallback(async () => {
    try {
      const list = await adapter.getWorkflows(); if (source.current !== adapter) return;
      setWorkflows(list);
      setActiveWorkflow(previous => previous && list.some(workflow => workflow.id === previous.id) ? previous : list[0] ?? null);
      for (const id of drafts.current.keys()) if (!list.some(workflow => workflow.id === id)) drafts.current.delete(id);
    } catch (error) { if (source.current === adapter) addToast(`Could not refresh workflows: ${message(error)}`, 'error'); }
  }, [adapter, addToast]);
  const refreshRuns = useCallback(async () => {
    try { const list = await adapter.getRuns(); if (source.current === adapter) setRuns(list); }
    catch (error) { if (source.current === adapter) addToast(`Could not refresh runs: ${message(error)}`, 'error'); }
  }, [adapter, addToast]);

  useEffect(() => {
    let cancelled = false;
    setIsLoadingData(true); setRuntimeStatus(null); setIsBackendConnected(false); setModels([]); setWorkflows([]); setActiveWorkflow(null); setRuns([]); setSettings(null); setToasts([]); setPendingModels([]); setIsExecuting(false); setCanRunWorkflow(false);
    if (bootSource.current !== adapter) drafts.current.clear();
    bootSource.current = adapter; actions.current = {}; modelLocks.current.clear();
    void Promise.allSettled([adapter.getRuntimeStatus(), adapter.getModels(), adapter.getWorkflows(), adapter.getRuns(), adapter.getSettings()]).then(([runtime, inventory, library, history, configuration]) => {
      if (cancelled || source.current !== adapter) return;
      if (runtime.status === 'fulfilled') { setRuntimeStatus(runtime.value); setIsBackendConnected(runtime.value.status !== 'offline'); }
      if (inventory.status === 'fulfilled') setModels(inventory.value);
      if (library.status === 'fulfilled') { setWorkflows(library.value); setActiveWorkflow(library.value[0] ?? null); }
      if (history.status === 'fulfilled') setRuns(history.value);
      if (configuration.status === 'fulfilled') setSettings(configuration.value);
      setIsLoadingData(false);
      if (runtime.status === 'fulfilled' && [inventory, library, history, configuration].some(result => result.status === 'rejected')) addToast('Some workspace data could not be loaded. Use Refresh to retry.', 'warning');
    });
    const timer = window.setInterval(() => { if (!cancelled) void refreshRuntime(); }, 10000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [adapter, addToast, refreshRuntime, reloadVersion]);

  const changeModel = useCallback(async (id: string, load: boolean) => {
    if (modelLocks.current.has(id)) return;
    modelLocks.current.add(id); setPendingModels(previous => [...previous, id]);
    try {
      if (load) await adapter.loadModel(id); else await adapter.unloadModel(id);
      if (source.current !== adapter) return;
      await Promise.all([refreshModels(), refreshRuntime()]);
      addToast(load ? 'Model loaded' : 'Model unloaded', 'success');
    } catch (error) { if (source.current === adapter) addToast(`Model operation failed: ${message(error)}`, 'error'); }
    finally { if (source.current === adapter) { modelLocks.current.delete(id); setPendingModels(previous => previous.filter(model => model !== id)); } }
  }, [adapter, refreshModels, refreshRuntime, addToast]);
  const loadModel = useCallback((id: string) => changeModel(id, true), [changeModel]);
  const unloadModel = useCallback((id: string) => changeModel(id, false), [changeModel]);
  const saveCurrentWorkflow = useCallback(async (workflow: Workflow) => {
    try {
      const saved = await adapter.saveWorkflow(workflow);
      if (source.current !== adapter) throw new Error('The data source changed during save.');
      setActiveWorkflow(saved); drafts.current.set(saved.id, structuredClone(saved)); await refreshWorkflows(); addToast(`Saved "${saved.name}"`, 'success');
    } catch (error) { if (source.current === adapter) addToast(`Save failed: ${message(error)}`, 'error'); throw error; }
  }, [adapter, refreshWorkflows, addToast]);
  const startRun = useCallback(async (id: string, inputs?: Record<string, unknown>) => {
    try {
      const run = await adapter.startWorkflowRun(id, inputs);
      if (source.current !== adapter) throw new Error('The data source changed during execution.');
      setRuns(previous => [run, ...previous.filter(item => item.id !== run.id)]);
      addToast(`Execution ${run.status.replace('_', ' ')}`, run.status === 'failed' ? 'error' : run.status === 'completed' ? 'success' : 'info');
      return run;
    } catch (error) { if (source.current === adapter) addToast(`Execution failed: ${message(error)}`, 'error'); throw error; }
  }, [adapter, addToast]);
  const resumeRun = useCallback(async (id: string, approved: boolean, feedback?: string) => {
    try { const run = await adapter.resumeRun(id, approved, feedback); if (source.current !== adapter) return; setRuns(previous => previous.map(item => item.id === id ? run : item)); addToast(approved ? 'Approval submitted' : 'Run rejected', approved ? 'success' : 'warning'); }
    catch (error) { if (source.current === adapter) addToast(`Resume failed: ${message(error)}`, 'error'); }
  }, [adapter, addToast]);
  const updateSettings = useCallback(async (next: Partial<AppSettings>) => {
    try { const updated = await adapter.updateSettings(next); if (source.current !== adapter) throw new Error('The data source changed during save.'); setSettings(updated); addToast(useRealBackend ? 'Settings saved' : 'Demo settings updated for this session', 'success'); }
    catch (error) { if (source.current === adapter) addToast(`Settings save failed: ${message(error)}`, 'error'); throw error; }
  }, [adapter, addToast, useRealBackend]);
  useEffect(() => {
    if (!runs.some(run => run.status === 'running')) return;
    let cancelled = false;
    const timer = window.setInterval(async () => { try { const list = await adapter.getRuns(); if (!cancelled && source.current === adapter) setRuns(list); } catch { /* Preserve existing history on a transient polling failure. */ } }, 1500);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [adapter, runs]);

  return <LocalMindContext.Provider value={{ adapter, activeView, setActiveView, runtimeStatus, refreshRuntime, models, pendingModels, refreshModels, loadModel, unloadModel, activeWorkflow, setActiveWorkflow, workflows, refreshWorkflows, saveCurrentWorkflow, getWorkflowDraft, storeWorkflowDraft, runs, refreshRuns, startRun, resumeRun, settings, updateSettings, toasts, addToast, removeToast, isBackendConnected, setUseRealBackend, useRealBackend, registerWorkflowActions, triggerWorkflowRun, triggerWorkflowSave, isExecuting, canRunWorkflow, isLoadingData, retryWorkspace }}>{children}</LocalMindContext.Provider>;
};
export const useLocalMind = () => { const context = useContext(LocalMindContext); if (!context) throw new Error('useLocalMind must be used within LocalMindProvider'); return context; };
