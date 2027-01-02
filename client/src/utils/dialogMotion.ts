import { dialogOrigin, motionAllowed } from './controlMotion';

const returning = new WeakMap<HTMLElement, () => void>();

// Keep the panel focusable for the trap and Escape, but don't activate controls
// behind the moving shell before the real panel becomes visible.
export function guardDialogEntry(panel: HTMLElement) {
  panel.dataset.mpEntering = 'true';
  const block = (event: Event) => {
    event.preventDefault();
    event.stopPropagation();
  };
  const keydown = (event: KeyboardEvent) => {
    if (event.key === 'Enter' || event.key === ' ') block(event);
  };
  const capture = { capture: true };
  panel.addEventListener('click', block, capture);
  panel.addEventListener('keydown', keydown, capture);
  return () => {
    delete panel.dataset.mpEntering;
    panel.removeEventListener('click', block, capture);
    panel.removeEventListener('keydown', keydown, capture);
  };
}

export function interpolateRect(a: DOMRect, b: DOMRect, p: number) {
  const lerp = (x: number, y: number) => x + (y - x) * p;
  return {
    x: lerp(a.left, b.left), y: lerp(a.top, b.top),
    width: lerp(a.width, b.width), height: lerp(a.height, b.height),
  };
}

function visible(rect: DOMRect) {
  return rect.width > 0 && rect.height > 0 && rect.bottom > 0 && rect.right > 0
    && rect.top < window.innerHeight && rect.left < window.innerWidth;
}

/** Only the shell survives unmount. Never copy form values, IDs or interactive children. */
export function animateDialog(panel: HTMLElement) {
  if (!panel.isConnected || !motionAllowed()) return;
  const source = dialogOrigin();
  const backdrop = panel.parentElement;
  const reveal = guardDialogEntry(panel);
  if (!source || !backdrop || panel.contains(source) || !visible(source.getBoundingClientRect())) {
    const fade = panel.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 145 });
    fade.onfinish = reveal;
    return () => {
      fade.onfinish = null;
      fade.cancel();
      reveal();
    };
  }

  returning.get(source)?.();
  const layer = document.createElement('div');
  layer.inert = true;
  layer.setAttribute('aria-hidden', 'true');
  const shade = getComputedStyle(backdrop);
  Object.assign(layer.style, {
    position: 'fixed', inset: '0', pointerEvents: 'none', zIndex: shade.zIndex,
  });
  const shell = document.createElement('div');
  const start = getComputedStyle(source);
  const end = getComputedStyle(panel);
  const startColor = start.backgroundColor === 'rgba(0, 0, 0, 0)' ? end.backgroundColor : start.backgroundColor;
  const endColor = end.backgroundColor;
  const fromRadius = parseFloat(start.borderTopLeftRadius) || 0;
  const toRadius = parseFloat(end.borderTopLeftRadius) || 0;
  const shadow = end.boxShadow;
  Object.assign(shell.style, { position: 'absolute', transformOrigin: '0 0', top: '0', left: '0' });
  layer.append(shell);

  const heading = panel.querySelector<HTMLElement>('h2,h3');
  // Some triggers contain a trailing arrow or extra status text, not a dialog title.
  const titleTrigger = source.hasAttribute('data-mp-title-trigger');
  const text = source.innerText.trim();
  const matched = !!text && heading?.innerText.trim() === text;
  const surfaceOnly = panel.dataset.mpExpand === 'surface' ||
    (titleTrigger && (!matched || text.length > 48 || source.scrollWidth > source.clientWidth + 1));
  const label = document.createElement('span');
  if (!surfaceOnly && text && text.length <= 48 && !text.includes('\n')) {
    label.textContent = text;
    Object.assign(label.style, {
      position: 'absolute', top: '0', left: '0', whiteSpace: 'nowrap',
      transformOrigin: 'left center', font: start.font, color: start.color,
    });
    // Computed font shorthand may be empty, leaving the moving title in the body font.
    if (titleTrigger) Object.assign(label.style, {
      fontFamily: start.fontFamily, fontWeight: start.fontWeight, fontSize: start.fontSize,
      letterSpacing: start.letterSpacing, lineHeight: start.lineHeight,
    });
    layer.append(label);
  }
  const ink = start.color;
  const titleInk = heading ? getComputedStyle(heading).color : ink;
  const titleScale = heading ? parseFloat(getComputedStyle(heading).fontSize) / parseFloat(start.fontSize) : 1;
  let frame = 0;
  let progress = 0;
  // React may remove a portal before the parent's layout cleanup runs.
  let bounds: DOMRect;
  let titleBounds: DOMRect | undefined;
  const measure = () => {
    if (!panel.isConnected) return;
    bounds = panel.getBoundingClientRect();
    titleBounds = heading?.getBoundingClientRect();
    shell.style.width = bounds.width + 'px';
    shell.style.height = bounds.height + 'px';
  };
  measure();
  const observer = new ResizeObserver(measure);
  observer.observe(panel);
  window.addEventListener('resize', measure);
  panel.addEventListener('mp-dialog-drag', measure);
  const shadeColor = shade.backgroundColor;
  const shadeTop = backdrop.getBoundingClientRect().top;
  const clean = () => {
    cancelAnimationFrame(frame);
    layer.remove();
    delete source.dataset.mpOrigin;
    returning.delete(source);
  };

  function run(reverse: boolean) {
    cancelAnimationFrame(frame);
    const a = source!.getBoundingClientRect();
    if (!motionAllowed() || !visible(a) || !visible(bounds)) {
      reveal();
      clean();
      return;
    }
    source!.dataset.mpOrigin = surfaceOnly ? 'surface' : 'true';
    document.body.append(layer);
    const labelWidth = label.offsetWidth;
    const labelHeight = label.offsetHeight;
    const initial = progress;
    const duration = (innerWidth < 600 ? 465 : 350) * (reverse ? Math.sqrt(initial) * .84 : 1);
    // The panel must cover the backdrop before the shell starts to dissolve.
    const handoff = .76;
    const fade = reverse ? null : panel.animate([
      { opacity: 0 }, { opacity: 0, offset: .54 }, { opacity: 1, offset: handoff }, { opacity: 1 },
    ], { duration });
    if (reverse) {
      const veil = document.createElement('div');
      Object.assign(veil.style, { position: 'absolute', inset: '0', top: shadeTop + 'px', background: shadeColor });
      layer.prepend(veil);
      veil.animate([{ opacity: initial }, { opacity: 0 }], { duration, fill: 'forwards' });
    }
    const started = performance.now();
    function draw(now: number) {
      // Use the panel's animation clock even when its first frame was delayed.
      const elapsed = fade ? Number(fade.currentTime ?? 0) : now - started;
      const t = duration ? Math.min(1, Math.max(0, elapsed / duration)) : 1;
      if (!reverse && t >= .86 && panel.dataset.mpEntering) reveal();
      const p = progress = reverse ? initial * (1 - t * t * (3 - 2 * t)) : 1 - (1 - t) ** 4;
      // Layout can settle after opening. Use the latest observer measurements
      // for both the surface and its title, without forcing layout per frame.
      const b = bounds;
      const title = titleBounds;
      const rect = interpolateRect(a, b, p);
      const sx = rect.width / b.width;
      const sy = rect.height / b.height;
      const radius = Math.min(a.height / 2, fromRadius) * (1 - p) + toRadius * p;
      shell.style.transform = `translate(${rect.x}px,${rect.y}px) scale(${sx},${sy})`;
      shell.style.borderRadius = `${radius / sx}px / ${radius / sy}px`;
      shell.style.background = `color-mix(in srgb, ${endColor} ${100 * p}%, ${startColor})`;
      shell.style.boxShadow = p > .65 ? shadow : 'none';
      if (surfaceOnly) shell.style.opacity = String(Math.min(1, p * 3));
      if (labelWidth) {
        const x = (a.width - labelWidth) / 2;
        const y = (a.height - labelHeight) / 2;
        const tx = matched && title ? title.left - b.left : x;
        const ty = matched && title ? title.top - b.top + (title.height - labelHeight) / 2 : y;
        label.style.transform = `translate(${rect.x + x + (tx - x) * p}px,${rect.y + y + (ty - y) * p}px) scale(${matched ? 1 + (titleScale - 1) * p : 1})`;
        label.style.color = `color-mix(in srgb, ${titleInk} ${100 * p}%, ${ink})`;
        label.style.opacity = String(Math.max(0, matched ? 1 : 1 - p * 3));
      }
      layer.style.opacity = String(reverse ? 1 : Math.min(1, (1 - t) / (1 - handoff)));
      if (t < 1) frame = requestAnimationFrame(draw);
      else if (reverse) clean();
      else layer.remove();
    }
    draw(started);
    return fade;
  }

  const entry = run(false);
  const dim = backdrop.animate([{ backgroundColor: 'transparent' }, { backgroundColor: shade.backgroundColor }], { duration: 240 });
  return () => {
    reveal();
    observer.disconnect();
    window.removeEventListener('resize', measure);
    panel.removeEventListener('mp-dialog-drag', measure);
    measure();
    entry?.cancel();
    dim.cancel();
    if (!source.isConnected || !progress || !entry) return clean();
    returning.set(source, clean);
    run(true);
  };
}
