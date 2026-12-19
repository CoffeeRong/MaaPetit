import { autoUpdate, computePosition, flip, offset, shift } from '@floating-ui/dom';

export const tooltipSurface = 'z-[9999] rounded-lg border border-border bg-bg-tertiary shadow-lg px-3 py-2 text-xs text-text-primary break-words whitespace-normal animate-in fade-in-0 zoom-in-95';

const clippedSelector = '.truncate, .text-ellipsis, [class*="line-clamp-"], .mp-header-action-label';
const triggerSelector = `${clippedSelector}, .mp-header-action`;

export function clippedText(el: HTMLElement): string {
  if (el.scrollWidth <= el.clientWidth + 1 && el.scrollHeight <= el.clientHeight + 1) return '';
  return el.textContent?.replace(/\s+/g, ' ').trim() ?? '';
}

// Resolve only on intent. The same button may show its label at one width and
// collapse to an icon at another. An explicit Radix tooltip owns its whole subtree.
export function tooltipText(el: HTMLElement): string {
  const hint = el.dataset.mpTooltip === '' ? el.getAttribute('aria-label') : el.dataset.mpTooltip;
  const label = el.matches(clippedSelector) ? el : el.querySelector<HTMLElement>(clippedSelector);
  const clipped = label && clippedText(label);
  if (!hint) return clipped ?? '';
  const visible = (el.innerText ?? el.textContent ?? '').replace(/\s+/g, ' ').trim();
  return !clipped && visible === hint.trim() ? '' : hint;
}

/** One delegated text tooltip for dense lists, disabled controls and clipped text. */
export function installTextTooltip(): () => void {
  let anchor: HTMLElement | null = null;
  let timer: number | undefined;
  let cleanup: (() => void) | undefined;

  function hide() {
    if (!anchor) return;
    window.clearTimeout(timer);
    cleanup?.();
    cleanup = undefined;
    anchor = null;
  }

  function show(target: HTMLElement) {
    if (!target.isConnected) return hide();
    // A rich label can be fully visible while its surrounding action has a hint.
    let text = tooltipText(target);
    while (!text) {
      const parent = target.parentElement?.closest<HTMLElement>('[data-mp-tooltip]');
      if (!parent) return hide();
      target = parent;
      text = tooltipText(target);
    }
    anchor = target;
    const tip = document.createElement('div');
    tip.id = 'mp-text-tooltip';
    tip.setAttribute('role', 'tooltip');
    tip.className = `${tooltipSurface} fixed pointer-events-none max-w-xs w-max`;
    tip.textContent = text;
    tip.style.visibility = 'hidden';
    document.body.append(tip);
    const description = target.getAttribute('aria-describedby');
    target.setAttribute('aria-describedby', description ? `${description} ${tip.id}` : tip.id);

    // Re-evaluate on resize so a label that now fits no longer has a tooltip.
    const stop = autoUpdate(target, tip, () => {
      if (!target.isConnected || tooltipText(target) !== text) return hide();
      void computePosition(target, tip, {
        strategy: 'fixed',
        placement: 'top',
        middleware: [offset(6), flip({ padding: 10 }), shift({ padding: 10 })],
      }).then(({ x, y }) => {
        Object.assign(tip.style, { left: `${x}px`, top: `${y}px`, visibility: 'visible' });
      });
    });
    cleanup = () => {
      stop();
      tip.remove();
      if (description) target.setAttribute('aria-describedby', description);
      else target.removeAttribute('aria-describedby');
    };
  }

  function enter(event: PointerEvent | FocusEvent) {
    if ('pointerType' in event && event.pointerType === 'touch') return;
    const el = event.target;
    if (!(el instanceof Element)) return;
    if (el.closest('[data-mp-tooltip-trigger]')) return hide();
    if (event.type === 'focusin' && !el.matches(':focus-visible')) return;
    const target = el.closest<HTMLElement>('[data-mp-tooltip]') ?? el.closest<HTMLElement>(triggerSelector);
    if (anchor === target) return;
    if (!target) return hide();
    hide();
    anchor = target;
    timer = window.setTimeout(() => show(target), event.type === 'focusin' ? 0 : 300);
  }

  function leave(event: PointerEvent | FocusEvent) {
    if (event.relatedTarget instanceof Node && anchor?.contains(event.relatedTarget)) return;
    hide();
  }

  const controller = new AbortController();
  const options = { capture: true, signal: controller.signal };
  document.addEventListener('pointerover', enter, options);
  document.addEventListener('pointerout', leave, options);
  document.addEventListener('focusin', enter, options);
  document.addEventListener('focusout', leave, options);
  document.addEventListener('pointerdown', hide, options);
  document.addEventListener('keydown', hide, options);
  document.addEventListener('scroll', hide, options);
  window.addEventListener('blur', hide, options);
  return () => {
    controller.abort();
    hide();
  };
}
