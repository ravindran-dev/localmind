import React from 'react';
import { Bot, GitBranch, RefreshCw, ShieldCheck, Wrench } from 'lucide-react';

const API = 'http://127.0.0.1:8420';
type Agent = {id:string; name:string; role:string; model?:string|null; model_available?:boolean; status:string; tool_ids?:string[]};
type Tool = {id:string; description:string; permission:string; agents:string[]; input_schema:Record<string,unknown>};
type Graph = {id:string; name:string; description:string; nodes:string[]; edges:string[]};
type Catalog = {agents:Agent[]; graphs:Graph[]; tools?:Tool[]; local_only:boolean};

export const AgentsView: React.FC = () => {
  const [catalog, setCatalog] = React.useState<Catalog|null>(null);
  const [error, setError] = React.useState('');
  const load = React.useCallback(async () => {
    try { const response = await fetch(`${API}/api/jarvis/agents`); if (!response.ok) throw new Error(`Runtime returned HTTP ${response.status}`); setCatalog(await response.json()); setError(''); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not load agent catalog'); }
  }, []);
  React.useEffect(() => { void load(); }, [load]);
  return <section className="agents-view">
    <header className="agents-heading"><div><div className="jarvis-eyebrow"><ShieldCheck size={14}/> LIVE LOCAL RUNTIME</div><h1>Agents & LangGraph</h1><p>Implemented roles and actual workflow paths. Unimplemented specialists are not shown as active.</p></div><button className="btn" onClick={() => void load()}><RefreshCw size={14}/> Refresh</button></header>
    {error && <div role="alert" className="jarvis-error">{error}</div>}
    {!catalog && !error && <div className="empty-state">Loading agent and graph catalog…</div>}
    {catalog && <>
      <div className="agent-grid">{catalog.agents.map(agent => <article className="agent-card" key={agent.id}><div className="agent-card-title"><Bot size={17}/><strong>{agent.name}</strong><span className="agent-active">{agent.status}</span></div><p>{agent.role}</p><small>Model: <b>{agent.model || 'Not configured'}</b>{agent.model_available === false ? ' · unavailable' : agent.model_available === true ? ' · installed' : ''}</small>{Boolean(agent.tool_ids?.length) && <div className="agent-tool-list">Tools: {agent.tool_ids?.map(id => <code key={id}>{id}</code>)}</div>}</article>)}</div>
      <h2 className="graph-section-title"><Wrench size={17}/> Shared local tools</h2>
      <div className="jarvis-tool-grid">{(catalog.tools ?? []).map(tool => <article className="jarvis-tool-card" key={tool.id}><header><code>{tool.id}</code><span className={tool.permission === 'ask' ? 'tool-permission tool-approval' : 'tool-permission'}>{tool.permission === 'ask' ? 'approval required' : 'allow'}</span></header><p>{tool.description}</p><small>Agents: {tool.agents.join(', ')}</small></article>)}</div>
      <h2 className="graph-section-title"><GitBranch size={17}/> Implemented graph designs</h2>
      <div className="graph-grid">{catalog.graphs.map(graph => <article className="graph-card" key={graph.id}><h3>{graph.name}</h3><p>{graph.description}</p><div className="graph-nodes">{graph.nodes.map((node,index) => <React.Fragment key={node}><span className={node === 'START' || node === 'END' ? 'graph-terminal' : ''}>{node}</span>{index < graph.nodes.length - 1 && <i>→</i>}</React.Fragment>)}</div><ul>{graph.edges.map(edge => <li key={edge}><code>{edge}</code></li>)}</ul></article>)}</div>
      <p className="agents-footnote">{catalog.local_only ? 'Local-only execution. System observation uses local read-only collectors; no cloud model route is configured.' : 'Runtime privacy status unavailable.'}</p>
    </>}
  </section>;
};
