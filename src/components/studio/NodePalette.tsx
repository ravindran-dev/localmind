import React, { useState, useMemo } from 'react';
import {
  FileText,
  FileCode,
  Cpu,
  Route,
  Sparkles,
  Bot,
  CheckCheck,
  FolderOpen,
  Search,
  GitFork,
  Merge,
  UserCheck,
  RotateCcw,
  ChevronDown,
  ChevronRight,
  Globe,
} from 'lucide-react';
import { NodeCategory } from '../../types';

export interface NodeTemplate {
  category: NodeCategory;
  nodeType: string;
  reactFlowType: string;
  label: string;
  description: string;
  iconBg: string;
  iconColor: string;
  icon: React.ReactNode;
  defaultConfig: Record<string, any>;
}

export const NODE_TEMPLATES: NodeTemplate[] = [
  // Inputs
  {
    category: 'input',
    nodeType: 'logInput',
    reactFlowType: 'inputNode',
    label: 'Log Input',
    description: 'Parse application or system logs',
    iconBg: 'rgba(16, 185, 129, 0.15)',
    iconColor: '#34d399',
    icon: <FileText size={12} color="#34d399" />,
    defaultConfig: { sampleLog: '' },
  },
  {
    category: 'input',
    nodeType: 'textInput',
    reactFlowType: 'inputNode',
    label: 'Text Input',
    description: 'Plain text or user prompt',
    iconBg: 'rgba(16, 185, 129, 0.15)',
    iconColor: '#34d399',
    icon: <FileCode size={12} color="#34d399" />,
    defaultConfig: { text: '' },
  },
  {
    category: 'input',
    nodeType: 'fileInput',
    reactFlowType: 'inputNode',
    label: 'File Input',
    description: 'Load file from local system',
    iconBg: 'rgba(59, 130, 246, 0.15)',
    iconColor: '#60a5fa',
    icon: <FolderOpen size={12} color="#60a5fa" />,
    defaultConfig: { path: '' },
  },
  {
    category: 'input',
    nodeType: 'jsonInput',
    reactFlowType: 'inputNode',
    label: 'JSON Input',
    description: 'Structured data input',
    iconBg: 'rgba(16, 185, 129, 0.15)',
    iconColor: '#34d399',
    icon: <FileCode size={12} color="#34d399" />,
    defaultConfig: { json: '{}' },
  },
  // Models & Routing
  {
    category: 'model',
    nodeType: 'modelCall',
    reactFlowType: 'modelNode',
    label: 'Model Call',
    description: 'Single model inference',
    iconBg: 'rgba(168, 85, 247, 0.15)',
    iconColor: '#c084fc',
    icon: <Cpu size={12} color="#c084fc" />,
    defaultConfig: { modelAlias: 'general', temperature: 0.2 },
  },
  {
    category: 'model',
    nodeType: 'modelRouter',
    reactFlowType: 'modelNode',
    label: 'Intelligent Router',
    description: 'Select best model by capability',
    iconBg: 'rgba(249, 115, 22, 0.15)',
    iconColor: '#fb923c',
    icon: <Route size={12} color="#fb923c" />,
    defaultConfig: { priority: 'capability', allowFallback: true },
  },
  {
    category: 'model',
    nodeType: 'embedding',
    reactFlowType: 'modelNode',
    label: 'Vector Embedding',
    description: 'Generate embeddings',
    iconBg: 'rgba(59, 130, 246, 0.15)',
    iconColor: '#60a5fa',
    icon: <Sparkles size={12} color="#60a5fa" />,
    defaultConfig: { modelAlias: 'embedder' },
  },
  // Agents
  {
    category: 'agent',
    nodeType: 'specialistAgent',
    reactFlowType: 'agentNode',
    label: 'Specialist Agent',
    description: 'Domain specific analysis',
    iconBg: 'rgba(168, 85, 247, 0.15)',
    iconColor: '#c084fc',
    icon: <Bot size={12} color="#c084fc" />,
    defaultConfig: { modelAlias: 'reasoning', role: 'diagnostician' },
  },
  {
    category: 'agent',
    nodeType: 'generalAgent',
    reactFlowType: 'agentNode',
    label: 'General Agent',
    description: 'Reasoning and task execution',
    iconBg: 'rgba(20, 184, 166, 0.15)',
    iconColor: '#2dd4bf',
    icon: <Bot size={12} color="#2dd4bf" />,
    defaultConfig: { modelAlias: 'general' },
  },
  {
    category: 'agent',
    nodeType: 'verifier',
    reactFlowType: 'agentNode',
    label: 'Evidence Verifier',
    description: 'Validate outputs with sources',
    iconBg: 'rgba(16, 185, 129, 0.15)',
    iconColor: '#34d399',
    icon: <CheckCheck size={12} color="#34d399" />,
    defaultConfig: { strictMode: true },
  },
  {
    category: 'agent',
    nodeType: 'rootCauseAnalyst',
    reactFlowType: 'agentNode',
    label: 'Root Cause Analyst',
    description: 'Analyze error sequence',
    iconBg: 'rgba(168, 85, 247, 0.15)',
    iconColor: '#c084fc',
    icon: <Cpu size={12} color="#c084fc" />,
    defaultConfig: { modelAlias: 'reasoning' },
  },
  // Agents
  {
    category: 'agent',
    nodeType: 'specialistAgent',
    reactFlowType: 'agentNode',
    label: 'Specialist Agent',
    description: 'Domain specific analysis',
    iconBg: 'rgba(168, 85, 247, 0.15)',
    iconColor: '#c084fc',
    icon: <Bot size={12} color="#c084fc" />,
    defaultConfig: { modelAlias: 'reasoning', role: 'diagnostician' },
  },
  {
    category: 'agent',
    nodeType: 'generalAgent',
    reactFlowType: 'agentNode',
    label: 'General Agent',
    description: 'Reasoning and task execution',
    iconBg: 'rgba(20, 184, 166, 0.15)',
    iconColor: '#2dd4bf',
    icon: <Bot size={12} color="#2dd4bf" />,
    defaultConfig: { modelAlias: 'general' },
  },
  {
    category: 'agent',
    nodeType: 'verifier',
    reactFlowType: 'agentNode',
    label: 'Evidence Verifier',
    description: 'Validate outputs with sources',
    iconBg: 'rgba(16, 185, 129, 0.15)',
    iconColor: '#34d399',
    icon: <CheckCheck size={12} color="#34d399" />,
    defaultConfig: { strictMode: true },
  },
  // Control Flow
  {
    category: 'control',
    nodeType: 'condition',
    reactFlowType: 'controlNode',
    label: 'Conditional Branch',
    description: 'Route based on condition',
    iconBg: 'rgba(249, 115, 22, 0.15)',
    iconColor: '#fb923c',
    icon: <GitFork size={12} color="#fb923c" />,
    defaultConfig: { condition: 'severity == "HIGH"' },
  },
  {
    category: 'control',
    nodeType: 'parallel',
    reactFlowType: 'controlNode',
    label: 'Parallel Execution',
    description: 'Run multiple nodes',
    iconBg: 'rgba(59, 130, 246, 0.15)',
    iconColor: '#60a5fa',
    icon: <Merge size={12} color="#60a5fa" />,
    defaultConfig: {},
  },
  {
    category: 'control',
    nodeType: 'humanApproval',
    reactFlowType: 'controlNode',
    label: 'Human Approval',
    description: 'Require user confirmation',
    iconBg: 'rgba(245, 158, 11, 0.15)',
    iconColor: '#fbbf24',
    icon: <UserCheck size={12} color="#fbbf24" />,
    defaultConfig: { requireExplicitConfirmation: true },
  },
  {
    category: 'control',
    nodeType: 'retry',
    reactFlowType: 'controlNode',
    label: 'Retry',
    description: 'Retry with backoff',
    iconBg: 'rgba(249, 115, 22, 0.15)',
    iconColor: '#fb923c',
    icon: <RotateCcw size={12} color="#fb923c" />,
    defaultConfig: { maxRetries: 3 },
  },
  {
    category: 'control',
    nodeType: 'merge',
    reactFlowType: 'controlNode',
    label: 'Result Merge',
    description: 'Combine parallel results',
    iconBg: 'rgba(168, 85, 247, 0.15)',
    iconColor: '#c084fc',
    icon: <Merge size={12} color="#c084fc" />,
    defaultConfig: {},
  },
  // Tools
  {
    category: 'tool',
    nodeType: 'privacyRedactor',
    reactFlowType: 'toolNode',
    label: 'Privacy Redactor',
    description: 'Remove secrets and sensitive data',
    iconBg: 'rgba(59, 130, 246, 0.15)',
    iconColor: '#60a5fa',
    icon: <FolderOpen size={12} color="#60a5fa" />,
    defaultConfig: { redactIpv4: true, redactJwt: true },
  },
  {
    category: 'tool',
    nodeType: 'githubExport',
    reactFlowType: 'toolNode',
    label: 'GitHub Issue Export',
    description: 'Generate markdown issue report',
    iconBg: 'rgba(16, 185, 129, 0.15)',
    iconColor: '#34d399',
    icon: <FileText size={12} color="#34d399" />,
    defaultConfig: { template: 'bug_report' },
  },
  {
    category: 'tool',
    nodeType: 'fileReader',
    reactFlowType: 'toolNode',
    label: 'File Reader',
    description: 'Read local files securely',
    iconBg: 'rgba(16, 185, 129, 0.15)',
    iconColor: '#34d399',
    icon: <FolderOpen size={12} color="#34d399" />,
    defaultConfig: { path: '' },
  },
  {
    category: 'tool',
    nodeType: 'webSearch',
    reactFlowType: 'toolNode',
    label: 'Web Search (Local)',
    description: 'Search local knowledge base',
    iconBg: 'rgba(59, 130, 246, 0.15)',
    iconColor: '#60a5fa',
    icon: <Globe size={12} color="#60a5fa" />,
    defaultConfig: {},
  },
];

interface NodePaletteProps {
  onAddNode: (template: NodeTemplate) => void;
}

export const NodePalette: React.FC<NodePaletteProps> = ({ onAddNode }) => {
  const [collapsedCategories, setCollapsedCategories] = useState<Record<string, boolean>>({});
  const [searchQuery, setSearchQuery] = useState('');

  const categories: { id: NodeCategory | 'tool'; label: string }[] = [
    { id: 'input', label: 'Inputs' },
    { id: 'model', label: 'Models & Routing' },
    { id: 'agent', label: 'Agents' },
    { id: 'control', label: 'Control Flow' },
    { id: 'tool', label: 'Tools' },
  ];

  const toggleCategory = (catId: string) => {
    setCollapsedCategories((prev) => ({ ...prev, [catId]: !prev[catId] }));
  };

  const filteredTemplates = useMemo(() => {
    if (!searchQuery.trim()) return NODE_TEMPLATES.filter((t, index, all) => all.findIndex(candidate => candidate.nodeType === t.nodeType) === index);
    const q = searchQuery.toLowerCase();
    return NODE_TEMPLATES.filter((t, index, all) => all.findIndex(candidate => candidate.nodeType === t.nodeType) === index).filter(
      (t) =>
        t.label.toLowerCase().includes(q) ||
        t.description.toLowerCase().includes(q) ||
        t.category.includes(q)
    );
  }, [searchQuery]);

  return (
    <div className="node-palette"
      style={{
        width: 'var(--palette-width)',
        background: 'var(--bg-sidebar)',
        borderRight: '1px solid var(--border-subtle)',
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        flexShrink: 0,
      }}
    >
      {/* Header */}
      <div
        style={{
          padding: '12px 14px 8px',
          fontSize: 11,
          fontWeight: 700,
          textTransform: 'uppercase',
          letterSpacing: '0.06em',
          color: 'var(--text-muted)',
        }}
      >
        COMPONENT PALETTE
      </div>

      {/* Search Bar */}
      <div style={{ padding: '0 10px 8px' }}>
        <div className="search-input">
          <Search size={12} />
          <input
            type="text"
            placeholder="Search components..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            style={{
              background: 'var(--bg-surface)',
              border: '1px solid var(--border-default)',
              borderRadius: 6,
              height: 28,
              fontSize: 12,
            }}
          />
        </div>
      </div>

      {/* Categories */}
      <div style={{ flex: 1, overflowY: 'auto', padding: '0 8px 12px', display: 'flex', flexDirection: 'column', gap: 6 }}>
        {!filteredTemplates.length && <p className="palette-empty" role="status">No components match your search.</p>}
        {categories.map((cat) => {
          const isCollapsed = collapsedCategories[cat.id];
          const catTemplates = filteredTemplates.filter((t) => t.category === cat.id);

          if (catTemplates.length === 0 && searchQuery) return null;

          return (
            <div key={cat.id} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
              {/* Category Header */}
              <button
                aria-expanded={!isCollapsed}
                onClick={() => toggleCategory(cat.id)}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  padding: '4px 6px',
                  background: 'transparent',
                  border: 'none',
                  color: 'var(--text-secondary)',
                  cursor: 'pointer',
                  fontSize: 12,
                  fontWeight: 600,
                  textAlign: 'left',
                  width: '100%',
                }}
              >
                <span>{cat.label}</span>
                {isCollapsed ? <ChevronRight size={11} color="var(--text-muted)" /> : <ChevronDown size={11} color="var(--text-muted)" />}
              </button>

              {/* Items List */}
              {!isCollapsed && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                  {catTemplates.map((t) => (
                    <button className="palette-item" type="button" title={t.description}
                      key={t.nodeType}
                      onClick={() => onAddNode(t)}
                      style={{
                        padding: '6px 8px',
                        borderRadius: 6,
                        background: 'transparent',
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        gap: 8,
                        transition: 'all 0.12s ease',
                      }}
                      onMouseEnter={(e) => {
                        e.currentTarget.style.background = 'var(--bg-surface)';
                      }}
                      onMouseLeave={(e) => {
                        e.currentTarget.style.background = 'transparent';
                      }}
                    >
                      {/* Square icon box */}
                      <div
                        style={{
                          width: 22,
                          height: 22,
                          borderRadius: 5,
                          background: t.iconBg,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          flexShrink: 0,
                        }}
                      >
                        {t.icon}
                      </div>

                      {/* Text */}
                      <div style={{ overflow: 'hidden', flex: 1, minWidth: 0 }}>
                        <div
                          style={{
                            fontSize: 13,
                            fontWeight: 600,
                            color: '#f8fafc',
                            whiteSpace: 'nowrap',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                          }}
                        >
                          {t.label}
                        </div>
                        <div
                          style={{
                            fontSize: 11,
                            color: 'var(--text-muted)',
                            whiteSpace: 'nowrap',
                            textOverflow: 'ellipsis',
                            overflow: 'hidden',
                            marginTop: 1,
                          }}
                        >
                          {t.description}
                        </div>
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};
