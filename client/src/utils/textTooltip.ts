import { autoUpdate, computePosition, flip, offset, shift } from '@floating-ui/dom';

export const tooltipSurface = 'z-[9999] rounded-lg border border-border bg-bg-tertiary shadow-lg px-3 py-2 text-xs text-text-primary break-words whitespace-pre-line animate-in fade-in-0 zoom-in-95';

const clippedSelector = '.truncate, .text-ellipsis, [class*="line-clamp-"], .mp-action-label';
const triggerSelector = `[data-mp-tooltip], ${clippedSelector}, .mp-action`;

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
    const text = tooltipText(target);
    if (!text) return hide();
    const tip = document.createElement('div');
    tip.id = 'mp-text-tooltip';
    tip.setAttribute('role', 'tooltip');
    const help = target.hasAttribute('data-mp-help');
    // Keep adjacent rows of a wrapped toolbar visible while inspecting a control.
    const group = target.closest('[data-mp-tooltip-group]');
    const gap = group ? offset(({ placement, rects: { reference } }) => {
      const bounds = group.getBoundingClientRect();
      if (reference.y < bounds.top || reference.y >= bounds.bottom) return 6;
      const space = placement.startsWith('top')
        ? reference.y - bounds.top
        : bounds.bottom - reference.y - reference.height;
      return Math.max(0, space) + 6;
    }) : offset(6);
    tip.className = `${tooltipSurface} fixed pointer-events-none w-max ${help ? 'max-w-[min(var(--container-sm),calc(100vw-20px))] leading-relaxed' : 'max-w-xs'}`;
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
        placement: help ? 'top-start' : 'top',
        middleware: [gap, flip({ padding: 10 }), shift({ padding: 10, crossAxis: !!group })],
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
    // Prefer a clipped child to its surrounding action. Resolve the owner
    // before starting the delay so moving across rich text keeps the same timer.
    let candidate = el.closest<HTMLElement>(triggerSelector);
    while (candidate && candidate !== anchor && !tooltipText(candidate)) {
      candidate = candidate.parentElement?.closest<HTMLElement>(triggerSelector) ?? null;
    }
    if (candidate === anchor) return;
    hide();
    if (!candidate) return;
    const target = candidate;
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
  document.addEventListener('scroll', event => {
    if (anchor && event.target instanceof Node && event.target.contains(anchor)) hide();
  }, options);
  window.addEventListener('blur', hide, options);
  return () => {
    controller.abort();
    hide();
  };
}
