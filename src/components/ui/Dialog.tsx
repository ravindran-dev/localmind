import React, { useEffect, useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';

export function Dialog({ title, onClose, children, busy = false, className = '' }: { title: string; onClose: () => void; children: React.ReactNode; busy?: boolean; className?: string }) {
  const titleId = useId();
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const main = document.getElementById('app-shell');
    if (main) main.inert = true;
    const first = panel.current?.querySelector<HTMLElement>('input:not([disabled]), textarea:not([disabled]), [role="combobox"]:not([disabled])');
    (first ?? panel.current)?.focus();
    return () => { if (main) main.inert = false; previous?.focus(); };
  }, []);
  return createPortal(<div className="dialog-backdrop" onPointerDown={event => { if (event.target === event.currentTarget && !busy) onClose(); }}>
    <section ref={panel} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1} className={`dialog-panel ${className}`.trim()}
      onKeyDown={event => {
        if (event.key === 'Escape' && !busy) { event.preventDefault(); event.stopPropagation(); onClose(); }
        if (event.key !== 'Tab') return;
        const tabbable = Array.from(panel.current!.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), textarea:not([disabled]), [tabindex="0"]')).filter(element => element.getClientRects().length > 0);
        const first = tabbable[0]; const last = tabbable.at(-1);
        if (!first) { event.preventDefault(); return; }
        if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) { event.preventDefault(); last?.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }}>
      <header><h2 id={titleId}>{title}</h2><button className="btn-icon" aria-label={`Close ${title.toLowerCase()}`} disabled={busy} onClick={onClose}><X size={17} /></button></header>
      {children}
    </section>
  </div>, document.body);
}
