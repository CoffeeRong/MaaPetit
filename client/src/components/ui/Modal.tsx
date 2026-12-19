import { useCallback, useEffect, useLayoutEffect, useRef, type ReactNode, type RefObject } from 'react';
import { animateDialog } from '../../utils/dialogMotion';
import { createPortal } from 'react-dom';

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

interface ModalFocusTrapOptions {
  active?: boolean;
  containerRef: RefObject<HTMLElement | null>;
  initialFocusRef?: RefObject<HTMLElement | null>;
  onEscape: () => void;
}

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
    (element) =>
      element.getAttribute('aria-hidden') !== 'true' && element.getClientRects().length > 0,
  );
}

/** 全局活跃模态焦点陷阱栈：仅栈顶模态框处理 Escape / Tab，避免嵌套确认框与父弹窗冲突。 */
const activeTrapStack: symbol[] = [];

function isTopTrap(token: symbol): boolean {
  return activeTrapStack.length > 0 && activeTrapStack[activeTrapStack.length - 1] === token;
}

/** 为模态框提供 Escape 关闭、Tab 循环、初始焦点和关闭后的焦点恢复。返回当前是否为栈顶模态框的稳定查询函数。 */
export function useModalFocusTrap({
  active = true,
  containerRef,
  initialFocusRef,
  onEscape,
}: ModalFocusTrapOptions): () => boolean {
  const onEscapeRef = useRef(onEscape);
  const tokenRef = useRef<symbol>(Symbol('modal-trap'));

  useLayoutEffect(() => {
    const panel = containerRef.current;
    if (active && panel?.dataset?.mpExpand !== undefined) return animateDialog(panel);
  }, [active, containerRef]);

  useEffect(() => {
    onEscapeRef.current = onEscape;
  }, [onEscape]);

  useEffect(() => {
    if (!active) return;

    const token = tokenRef.current;
    activeTrapStack.push(token);

    const previouslyFocused = document.activeElement as HTMLElement | null;
    const container = containerRef.current;
    const initialFocus =
      initialFocusRef?.current ?? (container && getFocusableElements(container)[0]);
    initialFocus?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (!isTopTrap(token)) return;

      if (event.key === 'Escape') {
        if (event.defaultPrevented) return;
        event.preventDefault();
        event.stopPropagation();
        onEscapeRef.current();
        return;
      }

      if (event.key !== 'Tab') return;

      const currentContainer = containerRef.current;
      if (!currentContainer) return;

      const focusableElements = getFocusableElements(currentContainer);
      if (focusableElements.length === 0) {
        event.preventDefault();
        return;
      }

      const first = focusableElements[0];
      const last = focusableElements[focusableElements.length - 1];
      const focused = document.activeElement as HTMLElement | null;

      if (event.shiftKey) {
        if (!focused || focused === first || focused === currentContainer || !currentContainer.contains(focused)) {
          event.preventDefault();
          last.focus();
        }
      } else if (!focused || focused === last || !currentContainer.contains(focused)) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      const idx = activeTrapStack.lastIndexOf(token);
      if (idx !== -1) activeTrapStack.splice(idx, 1);
      if (previouslyFocused?.isConnected) previouslyFocused.focus();
    };
  }, [active, containerRef, initialFocusRef]);

  return useCallback(() => isTopTrap(tokenRef.current), []);
}

/** 将模态框脱离局部 transform、overflow 和 stacking context。 */
export function ModalPortal({ children }: { children: ReactNode }) {
  if (typeof document === 'undefined') return null;
  return createPortal(children, document.body);
}
