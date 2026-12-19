import { autoUpdate } from '@floating-ui/dom';
import { useEffect, useLayoutEffect, useRef, type ReactNode, type RefObject } from 'react';
import clsx from 'clsx';
import { ModalPortal } from '../ui/Modal';
import { computeAnchoredPopoverStyle } from './popoverPosition';

export const sidebarSurface = 'mxu-overlay-surface fixed rounded-lg border border-border bg-bg-elevated shadow-[var(--mp-shadow-popover)]';

export function positionSidebarPopover(anchor: HTMLElement, panel: HTMLElement, collapsed: boolean) {
  const sidebar = anchor.closest('#desktop-sidebar');
  return autoUpdate(anchor, panel, () => {
    const rect = anchor.getBoundingClientRect();
    const width = panel.offsetWidth;
    const height = panel.offsetHeight;
    const left = (sidebar?.getBoundingClientRect().right ?? rect.right) + 8;
    panel.style.inset = 'auto';
    if (collapsed && left + width <= window.innerWidth - 8) {
      const center = (rect.top + rect.bottom) / 2;
      panel.style.left = `${left}px`;
      panel.style.top = `${Math.max(8, Math.min(center - height / 2, window.innerHeight - height - 8))}px`;
    } else {
      const style = computeAnchoredPopoverStyle(rect, { panelWidth: width, estimatedHeight: height, margin: 8 });
      for (const [key, value] of Object.entries(style)) panel.style.setProperty(key, `${value}px`);
    }
  });
}

export function SidebarPopover({ anchorRef, collapsed, label, className, onClose, children }: {
  anchorRef: RefObject<HTMLButtonElement | null>;
  collapsed: boolean;
  label: string;
  className: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (anchorRef.current && panelRef.current) {
      return positionSidebarPopover(anchorRef.current, panelRef.current, collapsed);
    }
  }, [anchorRef, collapsed]);

  useEffect(() => {
    const outside = (event: MouseEvent) => {
      const target = event.target as Node;
      if (!anchorRef.current?.contains(target) && !panelRef.current?.contains(target)) onClose();
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        anchorRef.current?.focus();
        onClose();
      }
    };
    document.addEventListener('mousedown', outside);
    document.addEventListener('keydown', escape);
    // Click-through windows lose focus without receiving a mouse event.
    window.addEventListener('blur', onClose);
    return () => {
      document.removeEventListener('mousedown', outside);
      document.removeEventListener('keydown', escape);
      window.removeEventListener('blur', onClose);
    };
  }, [anchorRef, onClose]);

  return (
    <ModalPortal>
      <div ref={panelRef} role="dialog" aria-label={label}
        className={clsx(sidebarSurface, 'z-[300] max-w-[calc(100vw-16px)] max-h-[calc(100vh-16px)] overflow-y-auto', className)}>
        {children}
      </div>
    </ModalPortal>
  );
}
