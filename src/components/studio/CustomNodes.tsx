import React, { memo } from 'react';
import { Handle, Position, NodeProps } from '@xyflow/react';
import { FileText, ShieldCheck, Bot, Route, FlaskConical, UserCheck, CheckCircle2, AlertCircle, Loader2, FileCode, Terminal, Cpu } from 'lucide-react';
import { WorkflowNodeData } from '../../types';

interface CustomNodeProps extends NodeProps {
  data: WorkflowNodeData;
}

const getNodeTheme = (data: WorkflowNodeData) => {
  const { nodeType, category } = data;

  if (nodeType === 'logInput' || (category === 'input' && !nodeType)) {
    return {
      borderColor: '#10b981',
      glowColor: 'rgba(16, 185, 129, 0.4)',
      iconBg: 'rgba(16, 185, 129, 0.15)',
      iconColor: '#34d399',
      tagColor: '#34d399',
      tagBg: 'rgba(16, 185, 129, 0.1)',
      tagBorder: 'rgba(16, 185, 129, 0.25)',
      defaultTag: 'Input',
      Icon: FileText,
    };
  }

  if (nodeType === 'secretRedactor' || nodeType === 'fileReader') {
    return {
      borderColor: '#3b82f6',
      glowColor: 'rgba(59, 130, 246, 0.4)',
      iconBg: 'rgba(59, 130, 246, 0.15)',
      iconColor: '#60a5fa',
      tagColor: '#60a5fa',
      tagBg: 'rgba(59, 130, 246, 0.1)',
      tagBorder: 'rgba(59, 130, 246, 0.25)',
      defaultTag: 'Tool',
      Icon: ShieldCheck,
    };
  }

  if (nodeType === 'errorExtractor') {
    return {
      borderColor: '#06b6d4',
      glowColor: 'rgba(6, 182, 212, 0.4)',
      iconBg: 'rgba(6, 182, 212, 0.15)',
      iconColor: '#22d3ee',
      tagColor: '#22d3ee',
      tagBg: 'rgba(6, 182, 212, 0.1)',
      tagBorder: 'rgba(6, 182, 212, 0.25)',
      defaultTag: 'Agent',
      Icon: Bot,
    };
  }

  if (nodeType === 'modelRouter') {
    return {
      borderColor: '#a855f7',
      glowColor: 'rgba(168, 85, 247, 0.4)',
      iconBg: 'rgba(168, 85, 247, 0.15)',
      iconColor: '#c084fc',
      tagColor: '#c084fc',
      tagBg: 'rgba(168, 85, 247, 0.1)',
      tagBorder: 'rgba(168, 85, 247, 0.25)',
      defaultTag: 'Router',
      Icon: Route,
    };
  }

  if (nodeType === 'rootCauseAnalyst' || nodeType === 'envInvestigator' || (category === 'agent' && nodeType !== 'verifier')) {
    return {
      borderColor: '#8b5cf6',
      glowColor: 'rgba(139, 92, 246, 0.4)',
      iconBg: 'rgba(139, 92, 246, 0.15)',
      iconColor: '#a78bfa',
      tagColor: '#a78bfa',
      tagBg: 'rgba(139, 92, 246, 0.1)',
      tagBorder: 'rgba(139, 92, 246, 0.25)',
      defaultTag: 'Agent',
      Icon: nodeType === 'envInvestigator' ? Terminal : Bot,
    };
  }

  if (nodeType === 'verifier') {
    return {
      borderColor: '#06b6d4',
      glowColor: 'rgba(6, 182, 212, 0.5)',
      iconBg: 'rgba(6, 182, 212, 0.18)',
      iconColor: '#22d3ee',
      tagColor: '#22d3ee',
      tagBg: 'rgba(6, 182, 212, 0.1)',
      tagBorder: 'rgba(6, 182, 212, 0.25)',
      defaultTag: 'Agent',
      Icon: FlaskConical,
    };
  }

  if (nodeType === 'humanApproval') {
    return {
      borderColor: '#f59e0b',
      glowColor: 'rgba(245, 158, 11, 0.4)',
      iconBg: 'rgba(245, 158, 11, 0.15)',
      iconColor: '#fbbf24',
      tagColor: '#fbbf24',
      tagBg: 'rgba(245, 158, 11, 0.1)',
      tagBorder: 'rgba(245, 158, 11, 0.25)',
      defaultTag: 'Control',
      Icon: UserCheck,
    };
  }

  if (nodeType === 'output' || nodeType === 'githubExport') {
    return {
      borderColor: '#10b981',
      glowColor: 'rgba(16, 185, 129, 0.4)',
      iconBg: 'rgba(16, 185, 129, 0.15)',
      iconColor: '#34d399',
      tagColor: '#34d399',
      tagBg: 'rgba(16, 185, 129, 0.1)',
      tagBorder: 'rgba(16, 185, 129, 0.25)',
      defaultTag: 'Tool',
      Icon: FileCode,
    };
  }

  // Fallback defaults
  return {
    borderColor: '#3b82f6',
    glowColor: 'rgba(59, 130, 246, 0.4)',
    iconBg: 'rgba(59, 130, 246, 0.15)',
    iconColor: '#60a5fa',
    tagColor: '#60a5fa',
    tagBg: 'rgba(59, 130, 246, 0.1)',
    tagBorder: 'rgba(59, 130, 246, 0.25)',
    defaultTag: category.toUpperCase(),
    Icon: Cpu,
  };
};

export const StudioNode = memo(({ data, selected }: CustomNodeProps) => {
  const { label, subtitle, description, status, tag, modelBadge } = data;
  const theme = getNodeTheme(data);
  const { borderColor, glowColor, iconBg, iconColor, tagColor, tagBg, tagBorder, defaultTag, Icon } = theme;

  const isRunning = status === 'running';
  const isCompleted = status === 'completed';

  const displayTag = tag || defaultTag;
  const subtext = subtitle || description;

  return (
    <div
      style={{
        background: 'rgba(11, 17, 29, 0.94)',
        backdropFilter: 'blur(10px)',
        borderRadius: 8,
        border: `1px solid ${selected ? '#06b6d4' : borderColor}`,
        boxShadow: selected
          ? `0 0 0 3px rgba(6, 182, 212, 0.15), 0 8px 24px rgba(0, 0, 0, 0.25)`
          : isRunning
          ? `0 0 16px ${glowColor}, 0 4px 14px rgba(0, 0, 0, 0.4)`
          : '0 4px 14px rgba(0, 0, 0, 0.4)',
        width: 236,
        padding: '14px 16px',
        display: 'flex',
        flexDirection: 'column',
        gap: 5,
        cursor: 'pointer',
        transition: 'all 0.15s ease',
        position: 'relative',
      }}
      className={isRunning ? 'studio-node node-running' : 'studio-node'}
    >
      {/* Target Handle (Left) */}
      {data.category !== 'input' && (
        <Handle
          type="target"
          position={Position.Left}
          style={{
            background: borderColor,
            width: 7,
            height: 7,
            borderRadius: '50%',
            border: '2px solid #080c14',
            boxShadow: `0 0 4px ${borderColor}`,
          }}
        />
      )}

      {/* Top Row: Icon + Label + Status */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: 1 }}>
          <div
            style={{
              width: 22,
              height: 22,
              borderRadius: 5,
              background: iconBg,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              flexShrink: 0,
            }}
          >
            <Icon size={12} color={iconColor} strokeWidth={2} />
          </div>
          <span
            style={{
              fontWeight: 600,
              color: '#f8fafc',
              fontSize: 12,
              whiteSpace: 'nowrap',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              letterSpacing: '-0.1px',
            }}
          >
            {label}
          </span>
        </div>

        {/* Status Indicator */}
        {isRunning ? (
          <Loader2 size={12} color="#34d399" className="pulse-active" style={{ flexShrink: 0 }} />
        ) : isCompleted ? (
          <CheckCircle2 size={12} color="#10b981" fill="rgba(16, 185, 129, 0.2)" style={{ flexShrink: 0 }} />
        ) : status === 'error' ? (
          <AlertCircle size={12} color="#fb7185" style={{ flexShrink: 0 }} />
        ) : null}
      </div>

      {/* Subtitle / Description */}
      <div
        style={{
          color: '#94a3b8',
          fontSize: 11,
          lineHeight: 1.3,
          minHeight: 24,
          display: '-webkit-box',
          WebkitLineClamp: 2,
          WebkitBoxOrient: 'vertical',
          overflow: 'hidden',
        }}
      >
        {subtext}
      </div>

      {/* Bottom Row: Pill Badges */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginTop: 2 }}>
        <span
          style={{
            fontSize: 10,
            fontWeight: 500,
            padding: '1.5px 6px',
            borderRadius: 4,
            background: tagBg,
            color: tagColor,
            border: `1px solid ${tagBorder}`,
            lineHeight: 1.2,
          }}
        >
          {displayTag}
        </span>

        {modelBadge && (
          <span
            style={{
              fontSize: 10,
              fontWeight: 500,
              padding: '1.5px 6px',
              borderRadius: 4,
              background: 'rgba(139, 92, 246, 0.1)',
              color: '#c084fc',
              border: '1px solid rgba(139, 92, 246, 0.25)',
              lineHeight: 1.2,
            }}
          >
            {modelBadge}
          </span>
        )}
      </div>

      {/* Source Handle (Right) */}
      {data.nodeType !== 'output' && (
        <Handle
          type="source"
          position={Position.Right}
          style={{
            background: borderColor,
            width: 7,
            height: 7,
            borderRadius: '50%',
            border: '2px solid #080c14',
            boxShadow: `0 0 4px ${borderColor}`,
          }}
        />
      )}
    </div>
  );
});

export const nodeTypes = {
  inputNode: StudioNode,
  modelNode: StudioNode,
  agentNode: StudioNode,
  toolNode: StudioNode,
  controlNode: StudioNode,
};
