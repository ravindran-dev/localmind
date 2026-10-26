import { Dialog } from '../components/ui/Dialog';
import React, { useState, useCallback, useEffect, useLayoutEffect } from 'react';
import {
  ReactFlow,
  Background,
  MiniMap,
  applyNodeChanges,
  applyEdgeChanges,
  addEdge,
  Connection,
  Edge,
  Node,
  NodeChange,
  EdgeChange,
  useReactFlow,
  ReactFlowProvider,
  MarkerType,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';

import { Undo2, Redo2, Network, Plus, Minus, Maximize2, Lock, Unlock, PanelLeft, PanelRight } from 'lucide-react';

import { useLocalMind } from '../context/LocalMindContext';
import { WorkflowNode, WorkflowEdge, ExecutionRun } from '../types';
import { nodeTypes } from '../components/studio/CustomNodes';
import { NodePalette, NodeTemplate } from '../components/studio/NodePalette';
import { NodeInspector } from '../components/studio/NodeInspector';
import { ExecutionConsole } from '../components/studio/ExecutionConsole';

const StudioContent: React.FC = () => {
  const {
    activeWorkflow,
    saveCurrentWorkflow,
    models,
    startRun,
    resumeRun,
    runs,
    addToast,
    registerWorkflowActions,
    getWorkflowDraft,
    storeWorkflowDraft,
    setActiveView,
  } = useLocalMind();

  const { zoomIn, zoomOut, fitView, screenToFlowPosition } = useReactFlow();

  const [nodes, setNodes] = useState<Node[]>([]);
  const [edges, setEdges] = useState<Edge[]>([]);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [currentRun, setCurrentRun] = useState<ExecutionRun | null>(null);
  const [isExecuting, setIsExecuting] = useState<boolean>(false);
  const [canvasTab, setCanvasTab] = useState<'graph' | 'code' | 'schema'>('graph');
  const [zoomLevel, setZoomLevel] = useState<number>(100);
  const [showPalette, setShowPalette] = useState(() => window.innerWidth > 1000);
  const [showMinimap, setShowMinimap] = useState(false);
  const [showInspector, setShowInspector] = useState(false);
  const [showRunDialog, setShowRunDialog] = useState(false);
  const [inputLogs, setInputLogs] = useState('');
  const historyRef = React.useRef<{ nodes: Node[]; edges: Edge[] }[]>([]);
  const redoRef = React.useRef<{ nodes: Node[]; edges: Edge[] }[]>([]);
  const [historyAvailable, setHistoryAvailable] = useState({ undo: false, redo: false });
  const [historyVersion, setHistoryVersion] = useState(0);
  const [isLocked, setIsLocked] = useState<boolean>(false);

  const nodesRef = React.useRef(nodes);
  useLayoutEffect(() => { nodesRef.current = nodes; }, [nodes]);
  const edgesRef = React.useRef(edges);
  useLayoutEffect(() => { edgesRef.current = edges; }, [edges]);

  const workflowRef = React.useRef(activeWorkflow);
  useLayoutEffect(() => { workflowRef.current = activeWorkflow; }, [activeWorkflow]);
  const runsRef = React.useRef(runs);
  useLayoutEffect(() => { runsRef.current = runs; }, [runs]);
  const canvasRef = React.useRef<HTMLDivElement>(null);
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || canvasTab !== 'graph') return;
    let frame = 0;
    const observer = new ResizeObserver(() => { if (!canvas.clientWidth || !canvas.clientHeight) return; cancelAnimationFrame(frame); frame = requestAnimationFrame(() => void fitView({ padding: 0.18, maxZoom: 1, duration: 150 })); });
    observer.observe(canvas);
    return () => { observer.disconnect(); cancelAnimationFrame(frame); };
  }, [fitView, canvasTab, activeWorkflow?.id]);
  // Restore editor drafts when returning to a workflow.
  useEffect(() => {
    const workflow = workflowRef.current;
    if (workflow) {
      const loaded = getWorkflowDraft(workflow.id) ?? workflow;
      const rfNodes: Node[] = loaded.nodes.map((n) => ({
        id: n.id,
        type: n.type || 'agentNode',
        position: loaded.isBuiltin && loaded.nodes.some(node => node.position.x > 1000) ? { x: (loaded.nodes.indexOf(n) % 3) * 300, y: Math.floor(loaded.nodes.indexOf(n) / 3) * 185 } : n.position,
        data: { ...n.data, status: 'idle', inputs: undefined, outputs: undefined, executionResult: undefined, durationMs: undefined, modelBadge: undefined },
      }));
      nodesRef.current = rfNodes;
      setNodes(rfNodes);
      const nextEdges = loaded.edges.map((e) => ({
          ...e,
          animated: e.animated || false,
          type: 'smoothstep',
          style: { stroke: '#334155', strokeWidth: 1.8 },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            width: 14,
            height: 14,
            color: '#334155',
          },
        }));
      edgesRef.current = nextEdges;
      setEdges(nextEdges);
      setSelectedNodeId(null);
      setShowInspector(false);
      setCurrentRun(runsRef.current.find(run => run.workflowId === workflow.id) ?? null);
      historyRef.current = [];
      redoRef.current = [];
      setHistoryAvailable({ undo: false, redo: false });
      setHistoryVersion(v => v + 1);
      return () => storeWorkflowDraft({ ...workflow, nodes: nodesRef.current.map(node => ({ id: node.id, type: node.type || 'agentNode', position: node.position, data: node.data as WorkflowNode['data'] })), edges: edgesRef.current as WorkflowEdge[] });
    }
  }, [activeWorkflow?.id, getWorkflowDraft, storeWorkflowDraft]);

  const checkpoint = () => {
    historyRef.current = [...historyRef.current.slice(-39), structuredClone({ nodes: nodesRef.current, edges: edgesRef.current })];
    redoRef.current = [];
    setHistoryAvailable({ undo: true, redo: false });
    setHistoryVersion(v => v + 1);
  };
  const restoreHistory = (direction: 'undo' | 'redo') => {
    const from = direction === 'undo' ? historyRef : redoRef;
    const to = direction === 'undo' ? redoRef : historyRef;
    const snapshot = from.current.pop();
    if (!snapshot) return;
    to.current.push(structuredClone({ nodes: nodesRef.current, edges: edgesRef.current }));
    setNodes(snapshot.nodes);
    setEdges(snapshot.edges);
    setHistoryAvailable({ undo: !!historyRef.current.length, redo: !!redoRef.current.length });
    setHistoryVersion(v => v + 1);
  };
  // Sync active run from runs list
  useEffect(() => {
    if (currentRun) {
      const updated = runs.find(r => r.id === currentRun.id);
      if (updated && updated !== currentRun) setCurrentRun(updated);
    }
  }, [runs, currentRun]);

  useEffect(() => {
    if (!currentRun) return;
    setNodes(previous => previous.map(node => {
      const events = currentRun.events.filter(event => event.nodeId === node.id);
      const state = [...events].reverse().find(event => ['node_start', 'node_complete', 'error', 'approval_requested', 'approval_granted', 'approval_rejected'].includes(event.eventType));
      const status = state?.eventType === 'error' || state?.eventType === 'approval_rejected' ? 'error' : state?.eventType === 'approval_requested' ? 'waiting_approval' : state?.eventType === 'node_complete' || state?.eventType === 'approval_granted' ? 'completed' : state?.eventType === 'node_start' && currentRun.status === 'running' ? 'running' : 'idle';
      return { ...node, data: { ...node.data, status, outputs: events.findLast(event => event.eventType === 'node_complete')?.details } };
    }));
  }, [currentRun]);

  const onNodesChange = useCallback(
    (changes: NodeChange[]) => setNodes((nds) => applyNodeChanges(changes, nds)),
    []
  );

  const onEdgesChange = useCallback(
    (changes: EdgeChange[]) => setEdges((eds) => applyEdgeChanges(changes, eds)),
    []
  );

  const onConnect =
    (connection: Connection) => {
      if (connection.source === connection.target || edges.some(edge => edge.source === connection.source && edge.target === connection.target)) return;
      checkpoint();
      setEdges((eds) =>
        addEdge(
          {
            ...connection,
            type: 'smoothstep',
            style: { stroke: '#334155', strokeWidth: 1.8 },
            markerEnd: {
              type: MarkerType.ArrowClosed,
              width: 14,
              height: 14,
              color: '#334155',
            },
          },
          eds
        )
      );
    };

  const onNodeClick = useCallback((_: React.MouseEvent, node: Node) => {
    setSelectedNodeId(node.id);
    setShowInspector(true);
    if (window.innerWidth <= 1000) setShowPalette(false);
  }, []);

  const handleAddNode = (template: NodeTemplate) => {
    if (isLocked) { addToast('Unlock the canvas before adding nodes.', 'info'); return; }
    checkpoint();
    const id = `node-${template.nodeType}-${crypto.randomUUID()}`;
    const newNode: Node = {
      id,
      type: template.reactFlowType,
      position: screenToFlowPosition({ x: window.innerWidth / 2, y: window.innerHeight / 2 }),
      data: {
        label: template.label,
        category: template.category,
        nodeType: template.nodeType,
        description: template.description,
        status: 'idle',
        config: { ...template.defaultConfig },
      },
    };
    setNodes((nds) => [...nds, newNode]);
    setSelectedNodeId(id);
    setShowInspector(true);
    if (window.innerWidth <= 1000) setShowPalette(false);
    addToast(`Added node: ${template.label}`, 'info');
  };

  const handleUpdateNode = (updated: WorkflowNode) => {
    checkpoint();
    setNodes((nds) =>
      nds.map((n) => (n.id === updated.id ? { ...n, data: updated.data } : n))
    );
  };

  const handleDeleteNode = (nodeId: string) => {
    checkpoint();
    setNodes((nds) => nds.filter((n) => n.id !== nodeId));
    setEdges((eds) => eds.filter((e) => e.source !== nodeId && e.target !== nodeId));
    if (selectedNodeId === nodeId) {
      setSelectedNodeId(null);
    }
    addToast('Node deleted', 'info');
  };

  const handleSaveWorkflow = useCallback(async () => {
    if (!activeWorkflow) return;
    const updatedWorkflow = {
      ...activeWorkflow,
      nodes: nodesRef.current.map((n) => ({
        id: n.id,
        type: n.type || 'agentNode',
        position: n.position,
        data: n.data as any,
      })),
      edges: edgesRef.current as WorkflowEdge[],
    };
    try { await saveCurrentWorkflow(updatedWorkflow); } catch { /* Error is reported by the provider. */ }
  }, [activeWorkflow, saveCurrentWorkflow]);

  const handleRunWorkflow = useCallback(async () => {
    if (!activeWorkflow) return;
    setIsExecuting(true);
    try {
      await saveCurrentWorkflow({
        ...activeWorkflow,
        nodes: nodesRef.current.map(node => ({ id: node.id, type: node.type || 'agentNode', position: node.position, data: node.data as WorkflowNode['data'] })),
        edges: edgesRef.current as WorkflowEdge[],
      });
      const run = await startRun(activeWorkflow.id, {
        inputLogs,
      });
      setCurrentRun(run);

    } catch {
      // Handled in context toast
    } finally {
      setIsExecuting(false);
    }
  }, [activeWorkflow, startRun, inputLogs, saveCurrentWorkflow]);

  useEffect(() => {
    registerWorkflowActions({
      run: () => setShowRunDialog(true),
      save: handleSaveWorkflow,
      isExecuting,
      canRun: nodes.length > 0,
    });
    return () => registerWorkflowActions({ isExecuting: false, canRun: false });
  }, [registerWorkflowActions, handleRunWorkflow, handleSaveWorkflow, isExecuting, nodes.length]);

  const handleApprove = async (runId: string) => {
    await resumeRun(runId, true);
  };

  const handleReject = async (runId: string) => {
    await resumeRun(runId, false);
  };

  const handleZoomIn = () => {
    zoomIn();

  };

  const handleZoomOut = () => {
    zoomOut();

  };

  const handleFitView = () => {
    fitView({ padding: 0.2, maxZoom: 1, duration: 200 });

  };

  const selectedNode = (nodes.find((n) => n.id === selectedNodeId) as unknown as WorkflowNode) || null;

  if (!activeWorkflow) return <div className="empty-state"><Network size={28} /><h2>No workflow open</h2><p>Connect to your backend or open a workflow from the library to begin.</p><button className="btn btn-primary" onClick={() => setActiveView('workflows')}>Open workflow library</button></div>;

  return (
    <div data-history-version={historyVersion} style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0, width: '100%' }}>
      <div className="studio-heading">
        <div><h1>{activeWorkflow.name}</h1><p>{activeWorkflow?.description || 'Build, connect, and run your local agent workflows.'}</p></div>
        <div className="studio-heading-actions"><button className="btn" aria-pressed={showPalette} onClick={() => { setShowPalette(v => !v); if (window.innerWidth <= 1000) setShowInspector(false); }}><PanelLeft size={14} />Components</button><button className="btn" aria-pressed={showInspector} onClick={() => { setShowInspector(v => !v); if (window.innerWidth <= 1000) setShowPalette(false); }}><PanelRight size={14} />Inspector</button></div>
      </div>
      {/* 3-Panel Main Area */}
      <div className="studio-main" style={{ display: 'flex', flex: 1, position: 'relative', overflow: 'hidden' }}>
        {/* Left: Component Palette */}
        {showPalette && <NodePalette onAddNode={handleAddNode} />}

        {/* Center: React Flow Canvas with Toolbar */}
        <div ref={canvasRef} className="studio-canvas" style={{ flex: 1, minWidth: 0, height: '100%', display: 'flex', flexDirection: 'column', position: 'relative', overflow: 'hidden' }}>
          {/* Top Canvas Toolbar matching reference image */}
          <div className="canvas-toolbar"
            style={{
              height: 38,
              borderBottom: '1px solid var(--border-subtle)',
              background: 'var(--bg-surface)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '0 14px',
              zIndex: 10,
              flexShrink: 0,
            }}
          >
            {/* Left Canvas Tabs: Graph | Code | Schema */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 2 }}>
              {(['graph', 'code', 'schema'] as const).map((tab) => {
                const isActive = canvasTab === tab;
                return (
                  <button
                    key={tab === 'code' ? 'Definition' : tab}
                    onClick={() => setCanvasTab(tab)}
                    style={{
                      background: 'transparent',
                      border: 'none',
                      padding: '8px 12px',
                      fontSize: 13,
                      fontWeight: isActive ? 600 : 400,
                      color: isActive ? '#f8fafc' : 'var(--text-muted)',
                      cursor: 'pointer',
                      borderBottom: isActive ? '2px solid var(--accent-cyan)' : '2px solid transparent',
                      textTransform: 'capitalize',
                      transition: 'all 0.15s ease',
                    }}
                  >
                    {tab === 'code' ? 'Definition' : tab}
                  </button>
                );
              })}
            </div>

            {/* Canvas actions */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <button className="btn-icon" aria-pressed={showMinimap} onClick={() => setShowMinimap(v => !v)} title="Toggle minimap"><Network size={13} /></button>
              <button className="btn-icon" aria-pressed={isLocked} onClick={() => setIsLocked(v => !v)} title={isLocked ? 'Unlock Canvas' : 'Lock Canvas'}>{isLocked ? <Lock size={13} /> : <Unlock size={13} />}</button>
              <button
                onClick={() => restoreHistory('undo')} disabled={!historyAvailable.undo}
                className="btn-icon"
                style={{ padding: 4 }}
                title="Undo"
              >
                <Undo2 size={13} />
              </button>
              <button
                onClick={() => restoreHistory('redo')} disabled={!historyAvailable.redo}
                className="btn-icon"
                style={{ padding: 4 }}
                title="Redo"
              >
                <Redo2 size={13} />
              </button>
              <button
                onClick={() => {
                  checkpoint();
                  setNodes(previous => previous.map((node, index) => ({ ...node, position: { x: (index % 3) * 300, y: Math.floor(index / 3) * 185 } })));
                  requestAnimationFrame(() => fitView({ padding: 0.15, duration: 250 }));
                }}
                className="btn-icon"
                style={{ padding: 4 }}
                title="Auto Layout"
              >
                <Network size={13} />
              </button>

              <div style={{ width: 1, height: 14, background: 'var(--border-subtle)', margin: '0 4px' }} />

              {/* Zoom Controls */}
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 2,
                  background: 'var(--bg-input)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: 5,
                  padding: '1px 4px',
                }}
              >
                <button
                  onClick={handleZoomOut}
                  className="btn-icon"
                  style={{ padding: 2, width: 18, height: 18 }}
                  title="Zoom Out"
                >
                  <Minus size={11} />
                </button>
                <span
                  style={{
                    fontSize: 12,
                    fontFamily: 'var(--font-mono)',
                    color: 'var(--text-secondary)',
                    minWidth: 36,
                    textAlign: 'center',
                  }}
                >
                  {zoomLevel}%
                </span>
                <button
                  onClick={handleZoomIn}
                  className="btn-icon"
                  style={{ padding: 2, width: 18, height: 18 }}
                  title="Zoom In"
                >
                  <Plus size={11} />
                </button>
              </div>

              <button
                onClick={handleFitView}
                className="btn-icon"
                style={{ padding: 4 }}
                title="Fit View"
              >
                <Maximize2 size={13} />
              </button>
            </div>
          </div>

          {/* Canvas or Code/Schema View */}
          <div style={{ flex: 1, height: 'calc(100% - 38px)', position: 'relative' }}>
            {canvasTab === 'graph' && nodes.length === 0 && <div className="canvas-empty"><Network size={28} /><h2>Your graph is empty</h2><p>Add an input, agent, or tool to start building.</p><button className="btn btn-primary" onClick={() => setShowPalette(true)}>Browse components</button></div>}
            {canvasTab === 'graph' ? (
              <ReactFlow
                nodes={nodes}
                onInit={() => fitView({ padding: 0.2, maxZoom: 1 })}
                edges={edges}
                onNodesChange={onNodesChange}
                onEdgesChange={onEdgesChange}
                onConnect={onConnect}
                onNodeClick={onNodeClick}
                isValidConnection={connection => connection.source !== connection.target && !edges.some(edge => edge.source === connection.source && edge.target === connection.target)}
                deleteKeyCode={isLocked ? null : ['Backspace', 'Delete']}
                onNodeDragStart={checkpoint}
                onNodesDelete={checkpoint}
                onEdgesDelete={checkpoint}
                onMove={(_, viewport) => setZoomLevel(Math.round(viewport.zoom * 100))}
                nodesDraggable={!isLocked}
                nodesConnectable={!isLocked}
                elementsSelectable={!isLocked}
                nodeTypes={nodeTypes}
                panOnDrag={!isLocked}
                zoomOnScroll={!isLocked}
                fitView
                fitViewOptions={{ padding: 0.1, maxZoom: 1 }}
                minZoom={0.2}
                maxZoom={2}
                proOptions={{ hideAttribution: true }}
                defaultEdgeOptions={{
                  type: 'smoothstep',
                  style: { stroke: '#3b82f6', strokeWidth: 1.8 },
                }}
              >
                <Background color="#151e2f" gap={24} size={1} />
                {showMinimap && <MiniMap className="studio-minimap"
                  nodeColor={(n: any) => {
                    if (n.data?.category === 'input') return '#10b981';
                    if (n.data?.category === 'model') return '#a855f7';
                    if (n.data?.category === 'agent') return '#8b5cf6';
                    if (n.data?.category === 'tool') return '#3b82f6';
                    return '#f59e0b';
                  }}
                  maskColor="rgba(8, 12, 20, 0.75)"
                  style={{
                    background: 'rgba(11, 17, 29, 0.9)',
                    border: '1px solid var(--border-subtle)',
                    borderRadius: 6,
                    width: 140,
                    height: 80,
                    bottom: 12,
                    right: 12,
                  }}
                />}
              </ReactFlow>
            ) : canvasTab === 'code' ? (
              <div style={{ padding: 20, height: '100%', overflowY: 'auto' }}>
                <pre
                  style={{
                    background: 'var(--bg-surface)',
                    border: '1px solid var(--border-subtle)',
                    borderRadius: 8,
                    padding: 16,
                    fontSize: 12,
                    fontFamily: 'var(--font-mono)',
                    color: 'var(--text-primary)',
                  }}
                >
                  {JSON.stringify({ ...activeWorkflow, nodes, edges }, null, 2)}
                </pre>
              </div>
            ) : (
              <div style={{ padding: 20, height: '100%', overflowY: 'auto' }}>
                <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 12 }}>ReproLens reference output schema</div>
                <pre
                  style={{
                    background: 'var(--bg-surface)',
                    border: '1px solid var(--border-subtle)',
                    borderRadius: 8,
                    padding: 16,
                    fontSize: 12,
                    fontFamily: 'var(--font-mono)',
                    color: 'var(--accent-cyan)',
                  }}
                >
{`{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "BugReportEvidence",
  "type": "object",
  "properties": {
    "errorType": { "type": "string" },
    "groundedExcerpts": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "logLine": { "type": "integer" },
          "evidence": { "type": "string" },
          "verified": { "type": "boolean" }
        }
      }
    },
    "reproductionSequence": { "type": "array", "items": { "type": "string" } },
    "confidenceScore": { "type": "number", "minimum": 0, "maximum": 1 }
  },
  "required": ["errorType", "groundedExcerpts", "reproductionSequence"]
}`}
                </pre>
              </div>
            )}
          </div>
        </div>

        {/* Right: Selected Node Inspector */}
        {showInspector && <NodeInspector
          node={selectedNode}
          models={models}
          onClose={() => setShowInspector(false)}
          onUpdateNode={handleUpdateNode}
          onDeleteNode={handleDeleteNode}
        />}
      </div>

      {showRunDialog && <Dialog title="Run workflow" onClose={() => setShowRunDialog(false)}>
        <p>Provide input for {activeWorkflow.name}. Your current graph is saved before execution.</p>
        <form onSubmit={event => { event.preventDefault(); if (inputLogs.trim()) { setShowRunDialog(false); void handleRunWorkflow(); } }}>
          <label htmlFor="workflow-input">Workflow input</label><textarea id="workflow-input" required rows={8} placeholder="Paste application logs or input text here…" value={inputLogs} onChange={event => setInputLogs(event.target.value)} />
          <footer><button type="button" className="btn" onClick={() => setShowRunDialog(false)}>Cancel</button><button type="submit" className="btn btn-mint" disabled={!inputLogs.trim() || isExecuting}>Start execution</button></footer>
        </form>
      </Dialog>}
      {/* Bottom: Live Execution Console */}
      <ExecutionConsole
        currentRun={currentRun}
        onApprove={handleApprove}
        onReject={handleReject}
      />
    </div>
  );
};

export const OrchestratorStudio: React.FC = () => {
  return (
    <ReactFlowProvider>
      <StudioContent />
    </ReactFlowProvider>
  );
};
