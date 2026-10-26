import React from 'react';
import { useLocalMind } from '../../context/LocalMindContext';
import { CheckCircle2, AlertTriangle, AlertCircle, Info, X } from 'lucide-react';

export const ToastContainer: React.FC = () => {
  const { toasts, removeToast } = useLocalMind();

  if (toasts.length === 0) return null;

  return (
    <div className="toast-container" aria-live="polite" aria-atomic="false"
      style={{
        position: 'fixed',
        bottom: 24,
        right: 24,
        zIndex: 9999,
        display: 'flex',
        flexDirection: 'column',
        gap: 8,
        maxWidth: 380,
      }}
    >
      {toasts.map((toast) => {
        let border = 'var(--border-default)';
        const bg = 'var(--bg-surface-elevated)';
        let icon = <Info size={16} color="var(--accent-cyan)" />;

        if (toast.type === 'success') {
          border = 'rgba(16, 185, 129, 0.4)';
          icon = <CheckCircle2 size={16} color="var(--accent-mint)" />;
        } else if (toast.type === 'warning') {
          border = 'rgba(245, 158, 11, 0.4)';
          icon = <AlertTriangle size={16} color="var(--accent-amber)" />;
        } else if (toast.type === 'error') {
          border = 'rgba(244, 63, 94, 0.4)';
          icon = <AlertCircle size={16} color="var(--accent-rose)" />;
        }

        return (
          <div
            role={toast.type === 'error' ? 'alert' : 'status'} key={toast.id}
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
              padding: '10px 14px',
              borderRadius: 8,
              background: bg,
              border: `1px solid ${border}`,
              boxShadow: '0 8px 24px rgba(0, 0, 0, 0.5)',
              fontSize: 12,
              color: 'var(--text-primary)',
              animation: 'fadeIn 0.2s ease',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              {icon}
              <span>{toast.message}</span>
            </div>
            <button
              aria-label="Dismiss notification" onClick={() => removeToast(toast.id)}
              style={{
                background: 'transparent',
                border: 'none',
                color: 'var(--text-muted)',
                cursor: 'pointer',
                padding: 2,
              }}
            >
              <X size={14} />
            </button>
          </div>
        );
      })}
    </div>
  );
};
