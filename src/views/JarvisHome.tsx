import React from 'react';
import { Activity, ArrowUp, CheckCircle2, Cpu, HardDrive, Image, KeyRound, LoaderCircle, MessageSquare, Package, RefreshCw, ShieldCheck, Terminal, XCircle } from 'lucide-react';
import { Dialog } from '../components/ui/Dialog';

const API = 'http://127.0.0.1:8420';
type Message = { role: 'user' | 'assistant'; content: string; model?: string };
type AgentActivity = { name: string; status: 'active' | 'completed' | 'failed'; detail: string };
type ExecutionInfo = { model: string; agent: string; context: string[] };
const INDEXABLE = new Set(['.py', '.rs', '.ts', '.tsx', '.js', '.jsx', '.go', '.java', '.c', '.h', '.cpp', '.md', '.rst', '.toml', '.yaml', '.yml', '.json', '.sql', '.sh', '.css', '.html', '.txt']);
const SENSITIVE = /(^|\/)(\.env[^/]*|[^/]*(secret|credential|token|private)[^/]*|[^/]*\.(pem|key|p12|pfx))$/i;
const redactSource = (text: string) => text
  .replace(/bearer\s+[A-Za-z0-9\-._~+/]+=*/gi, '[REDACTED_BEARER_TOKEN]')
  .replace(/eyJh[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+/gi, '[REDACTED_JWT]')
  .replace(/(password|passwd|secret|token)\s*[:=]\s*["']?([^"'\s,;]+)/gi, '$1=[REDACTED_SECRET]')
  .replace(/(api[_-]?key|access[_-]?key)\s*[:=]\s*["']?([A-Za-z0-9_-]{8,})/gi, '$1=[REDACTED_KEY]')
  .replace(/\b(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b/g, '[REDACTED_PRIVATE_IP]');

const generatedImageLink = /^\[Open generated image\]\((http:\/\/127\.0\.0\.1:8420\/api\/jarvis\/(?:image-files\/localmind_[\w.-]+\.png|images\/[\da-f-]+\/view\?filename=localmind_[\w.-]+\.png))\)$/i;

function MessageContent({ message }: { message: Message }) {
  return message.content.split('\n').map((line, index) => {
    const url = message.role === 'assistant' ? generatedImageLink.exec(line)?.[1] : undefined;
    return url
      ? <a key={index} href={url} target="_blank" rel="noreferrer"><img className="jarvis-generated-image" src={url} alt="Locally generated image" /></a>
      : <React.Fragment key={index}>{index > 0 ? '\n' : ''}{line}</React.Fragment>;
  });
}

export const JarvisHome: React.FC = () => {
  const [tab, setTab] = React.useState<'chat' | 'system' | 'images'>('chat');
  const [mode, setMode] = React.useState<'chat' | 'plan' | 'code' | 'review'>('chat');
  const [workspaceId, setWorkspaceId] = React.useState<string | null>(null);
  const [workspaceName, setWorkspaceName] = React.useState('');
  const [indexStatus, setIndexStatus] = React.useState('');
  const [indexBusy, setIndexBusy] = React.useState(false);
  const [messages, setMessages] = React.useState<Message[]>([]);
  const [session, setSession] = React.useState<string | null>(null);
  const [sessions, setSessions] = React.useState<Array<{id: string; title: string}>>([]);
  const [prompt, setPrompt] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [activity, setActivity] = React.useState<AgentActivity[]>([]);
  const [executionInfo, setExecutionInfo] = React.useState<ExecutionInfo | null>(null);
  const [status, setStatus] = React.useState('Connecting to local runtime…');
  const [system, setSystem] = React.useState<Record<string, unknown> | null>(null);
  const [error, setError] = React.useState('');
  const [imagePrompt, setImagePrompt] = React.useState('');
  const [imageBusy, setImageBusy] = React.useState(false);
  const [imageStatus, setImageStatus] = React.useState('Checking local image runtime…');
  const [generatedImages, setGeneratedImages] = React.useState<string[]>([]);
  const [packagePlan, setPackagePlan] = React.useState<{package: string; packages?: string[]; source: string; plan: string; plan_hash: string; command: string[]; privilege: string} | null>(null);
  const [packageBusy, setPackageBusy] = React.useState(false);
  const [packageResult, setPackageResult] = React.useState('');
  const scroll = React.useRef<HTMLDivElement>(null);
  const sessionRef = React.useRef<string | null>(null);
  const updateSession = (value: string | null) => { sessionRef.current = value; setSession(value); };
  const invokeTool = async (toolId: string, arguments_: Record<string, unknown>, agentId: string, approved = false) => {
    const response = await fetch(`${API}/api/jarvis/tools/${encodeURIComponent(toolId)}/invoke`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({arguments: arguments_, agent_id: agentId,
        session_id: sessionRef.current, approved}),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail ?? `Tool ${toolId} failed (HTTP ${response.status})`);
    return payload;
  };

  const indexWorkspace = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    event.target.value = '';
    if (!files.length || indexBusy) return;
    setIndexBusy(true); setError(''); setIndexStatus('Reading selected source files…');
    try {
      const first = files[0].webkitRelativePath || files[0].name;
      const name = first.split('/')[0] || 'selected workspace';
      const scopeMaterial = `${name}\0${files.map(file => file.webkitRelativePath || file.name).sort().join('\n')}`;
      const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(scopeMaterial)));
      const scope = Array.from(digest.slice(0, 16), byte => byte.toString(16).padStart(2, '0')).join('');
      const chunks: Array<{path: string; index: number; text: string}> = [];
      let skipped = 0;
      for (const file of files.slice(0, 2500)) {
        const path = file.webkitRelativePath || file.name;
        const ext = `.${file.name.split('.').pop()?.toLowerCase() ?? ''}`;
        if (!INDEXABLE.has(ext) || SENSITIVE.test(path) || file.size > 128_000) { skipped++; continue; }
        const content = redactSource(await file.text());
        for (let start = 0, index = 0; start < content.length && chunks.length < 256; start += 2000, index++) {
          const excerpt = content.slice(start, start + 2500).trim();
          if (excerpt) chunks.push({path, index, text: excerpt});
        }
        if (chunks.length >= 256) break;
      }
      if (!chunks.length) throw new Error('No supported, non-sensitive source files were found.');
      setIndexStatus(`Embedding ${chunks.length} source excerpts locally…`);
      const vectors: number[][] = [];
      for (let start = 0; start < chunks.length; start += 16) {
        const response = await fetch(`${API}/api/models/embeddings/embeddings`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({input: chunks.slice(start, start + 16).map(item => item.text)})});
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.detail ?? 'Local embedding request failed');
        vectors.push(...payload.embeddings);
      }
      const response = await fetch(`${API}/api/jarvis/index`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({workspace_id: scope, replace_existing: true, chunks: chunks.map((item, index) => ({...item, embedding: vectors[index]}))})});
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail ?? 'Workspace indexing failed');
      setWorkspaceId(scope); setWorkspaceName(name);
      setIndexStatus(`Indexed ${result.stored_chunks} excerpts${skipped ? ` · skipped ${skipped} unsupported or large files` : ''}. Coding chats can now retrieve relevant files.`);
    } catch (e) { setIndexStatus(''); setError(e instanceof Error ? e.message : 'Workspace indexing failed'); }
    finally { setIndexBusy(false); }
  };

  const refreshSessions = React.useCallback(async () => {
    const res = await fetch(`${API}/api/jarvis/sessions`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const items = await res.json();
    setSessions(items);
    const current = sessionRef.current;
    const chosen = current && items.some((item: {id: string}) => item.id === current) ? current : items[0]?.id ?? null;
    updateSession(chosen);
    if (chosen) {
      const detail = await fetch(`${API}/api/jarvis/sessions/${chosen}`);
      if (detail.ok) setMessages((await detail.json()).messages.map((item: Message) => ({role: item.role, content: item.content, model: item.model})));
    }
  }, []);

  React.useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const health = await fetch(`${API}/api/jarvis/status`);
        if (!health.ok) throw new Error(`Runtime returned HTTP ${health.status}`);
        const data = await health.json();
        if (cancelled) return;
        const installed = data.models.filter((model: {installed: boolean}) => model.installed).length;
        setStatus(`${installed} local models · ${data.runtime.ollamaAvailable ? 'Ollama online' : 'Ollama offline'} · cloud fallback disabled`);
        await refreshSessions();
      } catch (e) { if (!cancelled) setError(e instanceof Error ? e.message : 'Could not reach LocalMind'); }
    };
    void load();
    return () => { cancelled = true; };
  }, [refreshSessions]);
  React.useEffect(() => { scroll.current?.scrollTo({top: scroll.current.scrollHeight, behavior: 'smooth'}); }, [messages]);

  const send = async (event?: React.SyntheticEvent) => {
    event?.preventDefault();
    const text = prompt.trim();
    if (!text || busy) return;
    setPrompt(''); setBusy(true); setError(''); setActivity([]); setExecutionInfo(null);
    setMessages(previous => [...previous, {role: 'user', content: text}, {role: 'assistant', content: ''}]);
    try {
      const packageMatch = text.match(/\binstall\s+(?:(?:the|package)\s+)?([A-Za-z0-9@._+-]{1,128})\s+(?:using|with|via)\s+archon\b/i);
      if (packageMatch) {
        const invocation = await invokeTool('package.install', {package: packageMatch[1]}, 'package_manager');
        const plan = invocation.permission_request;
        if (!plan) throw new Error('Archon did not return an approval request.');
        if (invocation.session_id) updateSession(invocation.session_id);
        setPackagePlan(plan); setPackageResult('');
        setMessages(previous => [...previous.slice(0, -1), {role: 'assistant', content: `Archon resolved ${plan.package}. Review the package plan and approve it before any system change.`}]);
        return;
      }
      const requestPrompt = mode === 'code'
        ? `Draft a reviewable unified Git diff for this request. Return the diff only, using repository-relative paths. Do not claim to edit or apply files, run commands, or execute tests. Keep the patch limited to the request and relevant indexed workspace context.\n\nRequest: ${text}`
        : text;
      const response = await fetch(`${API}/api/jarvis/chat`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({prompt: requestPrompt, session_id: session, mode, workspace_id: workspaceId, stream: true})});
      if (!response.ok || !response.body) throw new Error(`JARVIS request failed (HTTP ${response.status})`);
      const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = ''; let event = '';
      while (true) {
        const {done, value} = await reader.read(); if (done) break;
        buffer += decoder.decode(value, {stream: true});
        const lines = buffer.split('\n'); buffer = lines.pop() ?? '';
        for (const line of lines) {
          if (line.startsWith('event: ')) event = line.slice(7);
          if (!line.startsWith('data: ')) continue;
          const payload = JSON.parse(line.slice(6));
          if (event === 'meta') {
            updateSession(payload.session_id);
            setExecutionInfo({model: payload.model, agent: payload.agent, context: payload.context_used ?? []});
          }
          if (event === 'agent') setActivity(previous => {
            const next = previous.filter(item => item.name !== payload.name);
            return [...next, {name: payload.name, status: payload.status, detail: payload.detail}];
          });
          if (event === 'token') setMessages(previous => previous.map((item, index) => index === previous.length - 1 ? {...item, content: item.content + payload.text} : item));
          if (event === 'error') throw new Error(payload.error);
        }
      }
      await refreshSessions();
    } catch (e) {
      const message = e instanceof Error ? e.message : 'Request failed'; setError(message);
      setMessages(previous => previous.at(-1)?.content ? previous : [...previous.slice(0, -1), {role: 'assistant', content: `Request failed\n${message}`}]);
    } finally { setBusy(false); }
  };

  const authorizePackageInstall = async () => {
    if (!packagePlan || packageBusy) return;
    setPackageBusy(true); setPackageResult('Waiting for the desktop authentication dialog…'); setError('');
    try {
      const invocation = await invokeTool('package.install', {
        ...(packagePlan.packages?.length ? {packages: packagePlan.packages} : {package: packagePlan.package}),
        plan_hash: packagePlan.plan_hash,
      }, 'package_manager', true);
      const result = invocation.result;
      if (!result?.success) throw new Error(`${result?.message ?? 'Installation failed'}\n${result?.output ?? ''}`);
      setPackageResult(`${result.message}\n${result.output || 'Archon completed successfully.'}`);
      if (invocation.session_id) updateSession(invocation.session_id);
      await refreshSessions();
    } catch (e) { const detail = e instanceof Error ? e.message : 'Package installation failed'; setPackageResult(detail); setError(detail); }
    finally { setPackageBusy(false); }
  };

  const inspect = async () => {
    setError('');
    try { const invocation = await invokeTool('system.inspect', {category: 'health'}, 'system_observer'); setSystem(invocation.result); }
    catch (e) { setError(e instanceof Error ? e.message : 'System inspection failed'); }
  };

  const generateImage = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!imagePrompt.trim() || imageBusy) return;
    setImageBusy(true); setError(''); setGeneratedImages([]); setImageStatus('Queueing local generation…');
    try {
      const invocation = await invokeTool('image.generate', {prompt: imagePrompt}, 'general');
      const payload = invocation.result;
      setImageStatus(`Generating with ${payload.model} · ${payload.width} × ${payload.height}`);
      for (let attempt = 0; attempt < 240; attempt++) {
        await new Promise(resolve => window.setTimeout(resolve, 1500));
        const response = await fetch(`${API}/api/jarvis/images/${payload.prompt_id}`);
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail ?? 'Image runtime failed');
        if (result.status === 'completed') { setGeneratedImages(result.images.map((item: {url: string}) => `${API}${item.url}`)); setImageStatus('Image ready · generated locally'); return; }
        if (result.status === 'failed') throw new Error('ComfyUI reported a generation failure. Check `journalctl --user -u localmind-imagegen`.');
      }
      throw new Error('Image generation timed out after six minutes.');
    } catch (e) { setImageStatus('Generation failed'); setError(e instanceof Error ? e.message : 'Image generation failed'); }
    finally { setImageBusy(false); }
  };

  return <section className="jarvis-home">
    <header className="jarvis-heading"><div><div className="jarvis-eyebrow"><ShieldCheck size={14}/> LOCALMIND · PRIVATE BY DEFAULT</div><h1>JARVIS</h1><p>Your Local Intelligence. Your System. Your Control.</p></div>
      <div className="jarvis-runtime"><span className="status-dot connected"/>{status}</div></header>
    <nav className="jarvis-tabs"><button className={tab === 'chat' ? 'active' : ''} onClick={() => setTab('chat')}><MessageSquare size={15}/> Chat</button><button className={tab === 'system' ? 'active' : ''} onClick={() => {setTab('system'); void inspect();}}><Activity size={15}/> System monitor</button><button className={tab === 'images' ? 'active' : ''} onClick={async () => {setTab('images'); try {const res = await fetch(`${API}/api/jarvis/images/status`); const info = await res.json(); setImageStatus(info.available ? `Ready · ${info.checkpoint}` : `Stopped · starts on demand`);} catch {setImageStatus('Local image runtime unavailable');}}}><Image size={15}/> Image studio</button></nav>
    {error && <div role="alert" className="jarvis-error">{error}</div>}
    {tab === 'chat' ? <div className="jarvis-chat">
      <div className="jarvis-session-row"><span>Persistent local conversation</span><select aria-label="Conversation history" value={session ?? ''} onChange={async e => { const id = e.target.value || null; updateSession(id); if (id) { const res = await fetch(`${API}/api/jarvis/sessions/${id}`); if (res.ok) setMessages((await res.json()).messages); } else setMessages([]); }}><option value="">New conversation</option>{sessions.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select><button className="btn btn-sm" onClick={() => {updateSession(null); setMessages([]);}}><RefreshCw size={13}/> New</button></div>
      <div className="jarvis-workspace-context"><div><strong>{workspaceId ? `Workspace · ${workspaceName}` : 'Workspace context'}</strong><small>{indexStatus || 'Choose a project folder to include relevant files in coding requests.'}</small></div><label className="btn btn-sm">{indexBusy ? 'Indexing…' : workspaceId ? 'Replace index' : 'Index folder'}<input aria-label="Choose project folder to index" type="file" hidden multiple {...{webkitdirectory: '', directory: ''}} onChange={event => void indexWorkspace(event)}/></label>{workspaceId && <button className="btn btn-sm" onClick={() => {setWorkspaceId(null); setWorkspaceName(''); setIndexStatus('Workspace context disconnected for this conversation. The stored local index remains available.');}}>Clear context</button>}</div>
      <div className="jarvis-messages" ref={scroll} aria-live="polite">{messages.length === 0 && <div className="jarvis-empty"><Terminal size={26}/><h2>What should we look into?</h2><p>Ask about your system or current work. JARVIS gathers host facts before diagnosing system issues.</p><div className="jarvis-suggestions">{['Show my system health', 'Why is GPU inference slow?', 'Explain the errors in this project'].map(value => <button key={value} onClick={() => setPrompt(value)}>{value}</button>)}</div></div>}{messages.map((item, index) => <article key={index} className={`jarvis-message ${item.role}`}><small>{item.role === 'user' ? 'YOU' : `JARVIS${item.model ? ` · ${item.model}` : ''}`}</small><div>{item.content ? <MessageContent message={item} /> : (busy && index === messages.length - 1 ? <div className="jarvis-thinking"><LoaderCircle size={16} className="jarvis-loader"/><span>Working locally…</span></div> : '')}</div></article>)}{busy && <aside className="jarvis-agent-activity" aria-live="polite"><div className="jarvis-activity-title"><LoaderCircle size={15} className="jarvis-loader"/><strong>JARVIS is working</strong><small>Live agent activity</small></div>{activity.length === 0 ? <div className="jarvis-agent-step active"><span className="jarvis-step-mark"><LoaderCircle size={13} className="jarvis-loader"/></span><span>Preparing request<small>Local workflow</small></span></div> : activity.map((item, index) => <div className={`jarvis-agent-step ${item.status}`} key={`${item.name}-${index}`}><span className="jarvis-step-mark">{item.status === 'completed' ? '✓' : item.status === 'failed' ? '!' : <LoaderCircle size={13} className="jarvis-loader"/>}</span><span>{item.name}<small>{item.detail}</small></span></div>)}</aside>}{executionInfo && !busy && <aside className="jarvis-answer-meta"><strong>{executionInfo.agent} · {executionInfo.model}</strong><span>Context used: {executionInfo.context.join(' · ') || 'conversation request'}</span></aside>}</div>
      <form className="jarvis-composer" onSubmit={send}><textarea aria-label="Message JARVIS" value={prompt} onChange={e => setPrompt(e.target.value)} onKeyDown={e => {if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send(e); }}} placeholder="Ask JARVIS… (Enter to send, Shift+Enter for newline)"/><button className="btn btn-primary" disabled={busy || !prompt.trim()} aria-label="Send message"><ArrowUp size={17}/></button><div className="jarvis-composer-options"><label>Mode <select aria-label="JARVIS mode" value={mode} onChange={event => setMode(event.target.value as typeof mode)}><option value="chat">Ask</option><option value="plan">Plan</option><option value="code">Build patch</option><option value="review">Review</option></select></label><small>Local Ollama · no cloud fallback{workspaceId ? ` · ${workspaceName} indexed` : ''}</small></div></form>
    </div> : tab === 'system' ? <div className="jarvis-system"><div className="jarvis-system-toolbar"><div><h2>Live host observations</h2><p>Collected by local read-only system tools. Refresh to collect a new snapshot.</p></div><button className="btn" onClick={() => void inspect()}><RefreshCw size={14}/> Refresh</button></div>{system ? <div className="jarvis-metrics"><Metric icon={<Cpu size={17}/>} label="CPU" value={`${(system.cpu as {usage_percent: number}).usage_percent}%`} detail={`${(system.cpu as {logical_threads: number}).logical_threads} logical threads`}/><Metric icon={<Activity size={17}/>} label="Memory" value={`${(system.memory as {used_percent: number}).used_percent}%`} detail={`${Math.round((system.memory as {available_bytes: number}).available_bytes / 1024 ** 3)} GiB available`}/><Metric icon={<HardDrive size={17}/>} label="Root filesystem" value={`${(system.root_filesystem as {used_percent: number}).used_percent}%`} detail={`${Math.round((system.root_filesystem as {free_bytes: number}).free_bytes / 1024 ** 3)} GiB free`}/><Metric icon={<Activity size={17}/>} label="Kernel" value={(system.host as {kernel: string}).kernel} detail={(system.host as {architecture: string}).architecture}/><pre>{JSON.stringify(system, null, 2)}</pre></div> : <div className="empty-state">Collecting system status…</div>}</div> : <div className="jarvis-image-studio"><div className="jarvis-system-toolbar"><div><h2>Local image generation</h2><p>Generate with the local ComfyUI runtime.</p></div><span className="jarvis-image-runtime"><span className="status-dot connected"/>{imageStatus}</span></div><form onSubmit={generateImage} className="jarvis-image-form"><textarea value={imagePrompt} onChange={e => setImagePrompt(e.target.value)} maxLength={2000} placeholder="Describe an image to generate locally…"/><div><small>768 × 768 · local runtime</small><button className="btn btn-primary" disabled={imageBusy || !imagePrompt.trim()}>{imageBusy ? <LoaderCircle size={15} className="jarvis-loader"/> : <Image size={15}/>} {imageBusy ? 'Generating…' : 'Generate image'}</button></div></form>{imageBusy && <div className="jarvis-image-progress"><LoaderCircle size={16} className="jarvis-loader"/>{imageStatus}</div>}{generatedImages.map(src => <img key={src} className="jarvis-generated-image" src={src} alt={imagePrompt}/>)}</div>}
    {packagePlan && <Dialog title="Review package permission" className="jarvis-approval-dialog" busy={packageBusy}
      onClose={() => { if (!packageBusy) { setPackagePlan(null); setPackageResult(''); } }}>
      <div className="jarvis-approval-brand"><div className="jarvis-approval-brand-icon"><ShieldCheck size={19}/></div><div><span>LOCALMIND SECURITY</span><small>One-time action · reviewed before execution</small></div><b>APPROVAL REQUIRED</b></div>
      <div className="jarvis-approval-agent"><div className="jarvis-approval-agent-icon"><Package size={17}/></div><div><strong>Archon Package Manager</strong><small>LocalMind agent · package.install</small></div><span>ASK EACH TIME</span></div>
      <div className="jarvis-approval-target"><small>{packagePlan.packages?.length && packagePlan.packages.length > 1 ? 'INSTALL PACKAGES' : 'INSTALL PACKAGE'}</small><strong>{packagePlan.packages?.join(', ') || packagePlan.package}</strong><span>{packagePlan.source}</span></div>
      <section className="jarvis-approval-section"><div className="jarvis-approval-section-title"><Terminal size={14}/> Exact command</div><pre>{packagePlan.command.join(' ')}</pre></section>
      <section className="jarvis-approval-section"><div className="jarvis-approval-section-title"><Package size={14}/> Archon plan</div><pre className="jarvis-plan-preview">{packagePlan.plan}</pre></section>
      <div className="jarvis-auth-note"><KeyRound size={16}/><p><strong>Linux authentication stays with your system.</strong><span>Approving opens the desktop PolicyKit prompt. LocalMind never receives or stores your password.</span></p></div>
      {packageResult && <div className={`jarvis-approval-result ${packageResult.startsWith('Package installed successfully') ? 'success' : 'failure'}`} role="status">{packageBusy ? <LoaderCircle size={15} className="jarvis-loader"/> : packageResult.startsWith('Package installed successfully') ? <CheckCircle2 size={15}/> : <XCircle size={15}/>}<span>{packageResult}</span></div>}
      <footer className="jarvis-approval-actions"><button className="btn" disabled={packageBusy} onClick={() => { setPackagePlan(null); setPackageResult(''); }}>Cancel</button>{packageResult && !packageBusy ? <button className="btn btn-primary" onClick={() => { setPackagePlan(null); setPackageResult(''); }}>Done</button> : <button className="btn btn-primary" disabled={packageBusy} onClick={() => void authorizePackageInstall()}>{packageBusy ? <><LoaderCircle size={15} className="jarvis-loader"/> Waiting for system authentication…</> : <><ShieldCheck size={15}/> Approve once</>}</button>}</footer>
    </Dialog>}
  </section>;
};

const Metric: React.FC<{icon: React.ReactNode; label: string; value: string; detail: string}> = ({icon,label,value,detail}) => <div className="jarvis-metric">{icon}<small>{label}</small><strong>{value}</strong><span>{detail}</span></div>;

export default JarvisHome;
