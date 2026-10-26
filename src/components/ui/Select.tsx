import React, { Children, isValidElement, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown } from 'lucide-react';

interface SelectProps {
  value: string;
  onValueChange: (value: string) => void;
  children: React.ReactNode;
  style?: React.CSSProperties;
  className?: string;
  id?: string;
  disabled?: boolean;
  title?: string;
  'aria-label'?: string;
}
interface Option { value: string; label: React.ReactNode; disabled: boolean }

export function Select({ value, onValueChange, children, style, className = '', id, disabled, title, 'aria-label': label }: SelectProps) {
  const listId = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [focused, setFocused] = useState(0);
  const [bounds, setBounds] = useState({ left: 0, top: 0, width: 200, maxHeight: 300 });
  const options: Option[] = Children.toArray(children).flatMap(child => {
    if (!isValidElement<{ value: string; children: React.ReactNode; disabled?: boolean }>(child)) return [];
    return [{ value: String(child.props.value), label: child.props.children, disabled: !!child.props.disabled }];
  });
  const selected = options.findIndex(option => option.value === value);
  const enabled = options.map((option, index) => option.disabled ? -1 : index).filter(index => index >= 0);
  const choose = (index: number) => {
    if (!options[index] || options[index].disabled) return;
    onValueChange(options[index].value);
    setOpen(false);
    trigger.current?.focus();
  };
  const move = (direction: number) => {
    const position = enabled.indexOf(focused);
    setFocused(enabled[(position + direction + enabled.length) % enabled.length] ?? 0);
  };

  useLayoutEffect(() => {
    if (!open) return;
    const rect = trigger.current!.getBoundingClientRect();
    const width = Math.min(Math.max(rect.width, 210), window.innerWidth - 24);
    const below = window.innerHeight - rect.bottom - 12;
    const above = rect.top - 12;
    const placeAbove = below < 160 && above > below;
    const height = Math.max(40, Math.min(options.length * 40 + 10, 320, placeAbove ? above : below));
    setBounds({ left: Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)), top: placeAbove ? rect.top - height - 6 : rect.bottom + 6, width, maxHeight: height });
    const outside = (event: PointerEvent) => {
      if (!trigger.current?.contains(event.target as Node) && !menu.current?.contains(event.target as Node)) setOpen(false);
    };
    const close = (event: Event) => { if (!menu.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener('pointerdown', outside);
    window.addEventListener('resize', close);
    window.addEventListener('scroll', close, true);
    return () => { document.removeEventListener('pointerdown', outside); window.removeEventListener('resize', close); window.removeEventListener('scroll', close, true); };
  }, [open, options.length]);

  useLayoutEffect(() => {
    if (open) menu.current?.querySelector(`[data-index="${focused}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [focused, open]);

  return <>
    <button ref={trigger} type="button" id={id} role="combobox" className={`select-trigger ${className}`} style={style} disabled={disabled} title={title}
      aria-label={label} aria-expanded={open} aria-haspopup="listbox" aria-controls={open ? listId : undefined} aria-activedescendant={open ? `${listId}-${focused}` : undefined}
      onClick={() => { setFocused(selected >= 0 ? selected : enabled[0] ?? 0); setOpen(!open); }}
      onBlur={event => { if (!menu.current?.contains(event.relatedTarget)) setOpen(false); }}
      onKeyDown={event => {
        if (['ArrowDown', 'ArrowUp', 'Home', 'End', 'Enter', ' '].includes(event.key)) {
          event.preventDefault();
          if (!open) { setFocused(selected >= 0 ? selected : enabled[0] ?? 0); setOpen(true); }
          else if (event.key === 'Enter' || event.key === ' ') choose(focused);
          else if (event.key === 'Home') setFocused(enabled[0] ?? 0);
          else if (event.key === 'End') setFocused(enabled.at(-1) ?? 0);
          else move(event.key === 'ArrowDown' ? 1 : -1);
        } else if (event.key === 'Escape') { event.stopPropagation(); setOpen(false); }
        else if (event.key === 'Tab') setOpen(false);
        else if (event.key.length === 1 && !event.ctrlKey && !event.metaKey) {
          const index = enabled.find(index => String(options[index].label).toLowerCase().startsWith(event.key.toLowerCase()));
          if (index !== undefined) { setFocused(index); setOpen(true); }
        }
      }}><span>{options[selected]?.label ?? 'Select an option'}</span><ChevronDown size={14} aria-hidden="true" /></button>
    {open && createPortal(<div ref={menu} id={listId} role="listbox" aria-label={label} className="select-menu" style={bounds}>
      {options.map((option, index) => <div role="option" id={`${listId}-${index}`} key={option.value} aria-selected={option.value === value} aria-disabled={option.disabled || undefined}
        className={`select-option ${focused === index ? 'highlighted' : ''}`} data-index={index}
        onPointerDown={event => event.preventDefault()} onPointerMove={() => { if (!option.disabled) setFocused(index); }} onClick={() => choose(index)}>
        <span>{option.label}</span>{option.value === value && <Check size={14} aria-hidden="true" />}
      </div>)}
    </div>, document.body)}
  </>;
}
