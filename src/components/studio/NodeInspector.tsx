import { Select } from '../ui/Select';
import React, { useState } from 'react';
import { X, SlidersHorizontal, Trash2, Copy, Check, CircleDot } from 'lucide-react';
import { WorkflowNode, Model } from '../../types';

interface NodeInspectorProps {
  node: WorkflowNode | null;
  models: Model[];
  onClose: () => void;
  onUpdateNode: (updated: WorkflowNode) => void;
  onDeleteNode: (nodeId: string) => void;
}
const fieldLabel = (key: string) => key.replace(/([A-Z])/g, ' $1').replace(/^./, letter => letter.toUpperCase());

export const NodeInspector: React.FC<NodeInspectorProps> = ({ node, models, onClose, onUpdateNode, onDeleteNode }) => {
  const [tab, setTab] = useState('configure');
  const [copied, setCopied] = useState(false);
  const update = (key: string, value: unknown) => { if (node) onUpdateNode({ ...node, data: { ...node.data, config: { ...node.data.config, [key]: value } } }); };
  const payload = tab === 'inputs' ? node?.data.inputs : node?.data.outputs;
  return <aside className="node-inspector inspector-panel">
    <div className="inspector-header"><div className="section-label">Node inspector</div><button className="btn-icon" aria-label="Close inspector" onClick={onClose}><X size={15} /></button></div>
    {!node ? <div className="empty-state"><SlidersHorizontal size={24} /><h2>Select a node</h2><p>Inspect its configuration, inputs, and output.</p></div> : <>
      <div className="inspector-title"><span className={`badge ${node.data.category === 'agent' || node.data.category === 'model' ? 'badge-violet' : 'badge-cyan'}`}>{node.data.category}</span><h2>{node.data.label}</h2><p>{node.data.description}</p><span className="inspector-node-status"><CircleDot size={12} />{(node.data.status || 'idle').replace('_', ' ')}</span></div>
      <div className="tab-bar">{['configure', 'inputs', 'output'].map(value => <button key={value} className={`tab-item ${tab === value ? 'active' : ''}`} onClick={() => { setTab(value); setCopied(false); }}>{fieldLabel(value)}</button>)}</div>
      <div className="inspector-content">
        {tab === 'configure' ? <>
          <label className="inspector-field"><span>Node name</span><input type="text" value={node.data.label} onChange={event => onUpdateNode({ ...node, data: { ...node.data, label: event.target.value } })} /></label>
          {Object.entries(node.data.config).map(([key,value]) => <label className="inspector-field" key={key}><span>{fieldLabel(key)}</span>
            {typeof value === 'boolean' ? <div className="inspector-checkbox"><input type="checkbox" checked={value} onChange={event => update(key,event.target.checked)} /><span>{value ? 'Enabled' : 'Disabled'}</span></div> : typeof value === 'number' ? <input type="number" value={value} step="any" onChange={event => { if (event.target.value && Number.isFinite(event.target.valueAsNumber)) update(key,event.target.valueAsNumber); }} /> : key === 'modelAlias' ? <Select aria-label="Model alias" value={String(value)} onValueChange={value => update(key,value)}>{Array.from(new Set([String(value), 'general', 'reasoning', 'code-analysis', 'fast-classifier', ...models.map(model => model.roleAlias)])).map(alias => <option key={alias} value={alias}>{alias}</option>)}</Select> : typeof value === 'string' ? <textarea rows={String(value).length > 80 ? 5 : 2} value={value} onChange={event => update(key,event.target.value)} /> : <pre>{JSON.stringify(value,null,2)}</pre>}
          </label>)}
          {!Object.keys(node.data.config).length && <p className="inspector-hint">This node has no additional configuration.</p>}
          <p className="inspector-hint">Changes apply to the graph. Save the workflow to persist them.</p>
        </> : payload !== undefined && payload !== null ? <><button className="btn btn-sm" onClick={async () => { try { await navigator.clipboard.writeText(JSON.stringify(payload,null,2)); setCopied(true); } catch { setCopied(false); } }}>{copied ? <Check size={13} /> : <Copy size={13} />}{copied ? 'Copied' : 'Copy JSON'}</button><pre>{JSON.stringify(payload,null,2)}</pre></> : <div className="empty-state"><CircleDot size={22} /><p>No {tab === 'inputs' ? 'input' : 'output'} recorded for this node. Run the workflow to inspect its execution.</p></div>}
      </div>
      <div className="inspector-footer"><button className="btn" onClick={() => onDeleteNode(node.id)}><Trash2 size={14} />Delete node</button><span>{node.id}</span></div>
    </>}
  </aside>;
};
