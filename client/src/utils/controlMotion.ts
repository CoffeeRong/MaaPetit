const actionable = 'button, [role="button"], [role="combobox"], [role="menuitem"], a[href]';
let activation: HTMLElement | null = null;

export function motionAllowed() {
  return typeof document !== 'undefined' && typeof window !== 'undefined'
    && document.documentElement?.dataset?.mpMotion !== 'off'
    && typeof HTMLElement !== 'undefined'
    && typeof window.matchMedia === 'function'
    && !window.matchMedia('(prefers-reduced-motion: reduce)').matches
    && typeof HTMLElement.prototype.animate === 'function';
}

// Only associate a dialog with its activating event, never stale keyboard focus.
export function dialogOrigin() {
  return activation?.isConnected ? activation : null;
}

function handleActivation(event: MouseEvent) {
  const el = event.target instanceof Element ? event.target.closest<HTMLElement>(actionable) : null;
  if (!(el instanceof HTMLElement) || el.matches(':disabled,[aria-disabled=true]') ||
      el.closest('[data-mp-entering]') || !motionAllowed()) return;
  activation = el;
  window.setTimeout(() => { if (activation === el) activation = null; }, 0);
  if (!el.matches('button') || el.matches('[role=switch],[role=checkbox],[data-selection-key]')) return;
  const rect = el.getBoundingClientRect();
  if (!rect.width || !rect.height || rect.height > 80 || el.closest('[data-tauri-drag-region]')) return;

  const x = event.detail ? event.clientX - rect.left : rect.width / 2;
  const y = event.detail ? event.clientY - rect.top : rect.height / 2;
  const radius = Math.hypot(rect.width, rect.height);
  const style = getComputedStyle(el);
  const wave = document.createElement('span');
  wave.setAttribute('aria-hidden', 'true');
  Object.assign(wave.style, {
    position: 'fixed', pointerEvents: 'none', zIndex: '9999',
    left: rect.left + 'px', top: rect.top + 'px',
    width: rect.width + 'px', height: rect.height + 'px',
    borderRadius: style.borderRadius, background: style.color,
  });
  document.body.append(wave);
  const at = ' at ' + x + 'px ' + y + 'px)';
  const ripple = wave.animate([
    { clipPath: 'circle(0px' + at, opacity: 0.22 },
    { clipPath: 'circle(' + radius + 'px' + at, opacity: 0 },
  ], { duration: 360, easing: 'ease-out', fill: 'forwards' });
  const clear = () => {
    wave.remove();
    window.removeEventListener('scroll', clear, true);
  };
  window.addEventListener('scroll', clear, true);
  ripple.onfinish = ripple.oncancel = clear;
  requestAnimationFrame(() => {
    // Let portaled menus measure the unscaled trigger before applying feedback.
    if (!el.isConnected || el.dataset.mpOrigin || !motionAllowed()) {
      clear();
      return;
    }
    el.animate([{ scale: '.94' }, { scale: '1.035' }, { scale: '1' }],
      { duration: 290, easing: 'ease-out' });
  });
}

export function installControlMotion() {
  document.addEventListener('click', handleActivation, true);
  return () => document.removeEventListener('click', handleActivation, true);
}
