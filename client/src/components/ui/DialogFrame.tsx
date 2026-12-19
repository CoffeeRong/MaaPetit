import { useId, useRef, type CSSProperties, type MouseEvent, type PointerEvent, type ReactNode, type RefObject } from 'react';
import { motionAllowed } from '../../utils/controlMotion';
import clsx from 'clsx';
import { X } from 'lucide-react';
import { ModalPortal, useModalFocusTrap } from './Modal';

export interface DialogFrameProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  /** Optional non-truncating inline metadata placed next to the title (e.g. expiry badge). */
  headerMeta?: ReactNode;
  /** Optional compact action controls placed immediately left of the close button. */
  headerActions?: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  /** Right-aligned action bar (conventionally `.mp-btn.mp-btn-sm` buttons). */
  footer?: ReactNode;
  /** When true, blocks Escape, backdrop click and close button dismissal. */
  busy?: boolean;
  /** Whether clicking directly on the backdrop dismisses the dialog. Defaults to true. */
  closeOnBackdrop?: boolean;
  /** Called when a backdrop click is blocked because closeOnBackdrop is false. */
  onBackdropBlocked?: () => void;
  /** Target desktop dialog width in pixels (clamped automatically to calc(100vw - 32px)). */
  width?: number;
  /** Optional portal scope class such as `aggregator-surface`. */
  surfaceClassName?: string;
  className?: string;
  bodyClassName?: string;
  initialFocusRef?: RefObject<HTMLElement | null>;
  hideCloseButton?: boolean;
  closeLabel?: string;
  testId?: string;
}

export function DialogFrame({
  open,
  onClose,
  title,
  headerMeta,
  headerActions,
  description,
  children,
  footer,
  busy = false,
  closeOnBackdrop = true,
  onBackdropBlocked,
  width = 480,
  surfaceClassName,
  className,
  bodyClassName,
  initialFocusRef,
  hideCloseButton = false,
  closeLabel = 'Close',
  testId,
}: DialogFrameProps) {
  const titleId = useId();
  const descriptionId = useId();
  const containerRef = useRef<HTMLDivElement>(null);
  const backdropMouseDownRef = useRef(false);
  const drag = useRef<{ id: number; start: number; time: number } | null>(null);
  const draggable = !busy && closeOnBackdrop && !hideCloseButton;

  const beginDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (!draggable || !event.isPrimary || event.button !== 0 || !motionAllowed()) return;
    if ((event.target as Element).closest('button,a,input,select,textarea,p,[role="button"],[contenteditable]')) return;
    // Prevent native text selection/drag from stealing a second pull after rebound.
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { id: event.pointerId, start: event.clientY, time: event.timeStamp };
  };

  const moveDrag = (event: PointerEvent<HTMLDivElement>) => {
    const panel = containerRef.current;
    if (!panel || drag.current?.id !== event.pointerId) return;
    // An unmounted portal may never deliver lostpointercapture. A reopened
    // header must not follow the same mouse pointer without a new press.
    if (!event.currentTarget.hasPointerCapture(event.pointerId)) {
      drag.current = null;
      return;
    }
    const y = Math.max(0, event.clientY - drag.current.start);
    if (y <= 4 && !panel.style.transform) return;
    panel.style.transform = `translateY(${y}px) scale(${1 - Math.min(.18, y * .0009)})`;
  };

  const endDrag = (event: PointerEvent<HTMLDivElement>) => {
    const panel = containerRef.current;
    if (!panel || drag.current?.id !== event.pointerId) return;
    const y = event.clientY - drag.current.start;
    const speed = y / Math.max(1, event.timeStamp - drag.current.time);
    drag.current = null;
    const transform = panel.style.transform;
    if (!transform) return;
    if (draggable && event.type === 'pointerup' && (y > 96 || (y > 24 && speed > .6))) {
      panel.dispatchEvent(new Event('mp-dialog-drag'));
      onClose();
    }
    requestAnimationFrame(() => {
      if (!panel.isConnected || drag.current) return;
      panel.style.transform = '';
      if (motionAllowed()) panel.animate([{ transform }, { transform: 'none' }],
        { duration: 285, easing: 'cubic-bezier(.22,1.4,.4,1)' });
    });
  };

  const handleClose = () => {
    if (drag.current && !busy) {
      containerRef.current?.dispatchEvent(new Event('mp-dialog-drag'));
    }
    if (!busy) onClose();
  };

  const handleBackdropMouseDown = (event: MouseEvent<HTMLDivElement>) => {
    backdropMouseDownRef.current = event.target === event.currentTarget;
  };

  const handleBackdropClick = (event: MouseEvent<HTMLDivElement>) => {
    const beganOnBackdrop = backdropMouseDownRef.current;
    backdropMouseDownRef.current = false;
    if (!beganOnBackdrop || event.target !== event.currentTarget || busy) return;
    if (closeOnBackdrop) onClose();
    else onBackdropBlocked?.();
  };

  useModalFocusTrap({
    active: open,
    containerRef,
    initialFocusRef: initialFocusRef ?? containerRef,
    onEscape: handleClose,
  });

  if (!open) return null;

  const panelStyle = {
    '--mp-dialog-width': `${width}px`,
  } as CSSProperties;

  return (
    <ModalPortal>
      <div
        data-mp-blocking-modal="true"
        data-testid={testId}
        className={clsx(
          'fixed inset-x-0 bottom-0 top-[var(--mp-titlebar-height,0px)] z-[150] flex items-center justify-center p-4',
          surfaceClassName,
        )}
        style={{ backgroundColor: 'var(--color-backdrop, rgba(15, 23, 42, 0.36))' }}
        onMouseDown={handleBackdropMouseDown}
        onClick={handleBackdropClick}
      >
        <div
          ref={containerRef}
          tabIndex={-1}
          role="dialog"
          data-mp-expand=""
          aria-modal="true"
          aria-busy={busy || undefined}
          aria-labelledby={titleId}
          aria-describedby={description ? descriptionId : undefined}
          style={panelStyle}
          className={clsx(
            'mp-dialog-panel mxu-overlay-surface flex flex-col overflow-hidden outline-none focus:outline-none',
            className,
          )}
        >
          <div
            className={clsx('flex items-start justify-between gap-4 px-5 pt-4 pb-3 border-b border-border shrink-0', draggable && 'mp-drag-header')}
            onPointerDown={beginDrag}
            onPointerMove={moveDrag}
            onPointerUp={endDrag}
            onPointerCancel={endDrag}
            onLostPointerCapture={endDrag}
          >
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 min-w-0">
                <h2
                  id={titleId}
                  className="text-[16px] font-semibold leading-6 text-text-primary truncate min-w-0"
                >
                  {title}
                </h2>
                {headerMeta && <div className="shrink-0">{headerMeta}</div>}
              </div>
              {description && (
                <p id={descriptionId} className="mt-1 text-xs leading-5 text-text-secondary">
                  {description}
                </p>
              )}
            </div>
            {(headerActions || !hideCloseButton) && (
              <div className="flex items-center gap-1 shrink-0">
                {headerActions}
                {!hideCloseButton && (
                  <button
                    type="button"
                    onClick={handleClose}
                    disabled={busy}
                    aria-label={closeLabel}
                    className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-text-secondary transition-colors hover:bg-bg-hover hover:text-text-primary disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    <X className="h-4 w-4" />
                  </button>
                )}
              </div>
            )}
          </div>

          <div className={clsx('flex-1 min-h-0 overflow-y-auto px-5 py-4', bodyClassName)}>
            {children}
          </div>

          {footer && (
            <div className="flex items-center justify-end gap-2 px-5 py-3 border-t border-border bg-bg-panel/60 shrink-0">
              {footer}
            </div>
          )}
        </div>
      </div>
    </ModalPortal>
  );
}
