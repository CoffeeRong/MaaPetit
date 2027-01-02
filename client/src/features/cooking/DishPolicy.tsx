import { autoUpdate, computePosition, offset, shift } from '@floating-ui/dom';
import { createPortal } from 'react-dom';
import { useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronsLeftRight, Coins, Zap } from 'lucide-react';
import { tooltipSurface } from '@/utils/textTooltip';
import type { Policy } from '@/records/dishShop';

export interface PolicyControl extends Policy {
  disabled: boolean;
  preview: (value: number | null) => void;
  commit: (value: number) => void;
}

function step(control: PolicyControl, event: KeyboardEvent) {
  const direction = ['ArrowRight', 'ArrowUp'].includes(event.key) ? 1
    : ['ArrowLeft', 'ArrowDown'].includes(event.key) ? -1 : 0;
  if (!direction || control.disabled) return false;
  event.preventDefault();
  const increment = control.mode === 'ratio' ? 0.1 : 100;
  const value = control.value + direction * increment * (event.shiftKey ? 0.1 : 1);
  control.commit(Math.max(0, Number(value.toFixed(3))));
  return true;
}

// Pointer capture keeps both controls usable outside their bounds. Write the
// preference only on release, so Escape and pointer cancellation are reversible.
function useDrag(control: PolicyControl, axisMax?: number) {
  const drag = useRef<{
    id: number; start: number; last: number; value: number; moved: boolean;
    axis?: { width: number; position: number; max: number };
  } | null>(null);
  const round = (n: number) => Number(n.toFixed(control.mode === 'ratio' ? 3 : 0));
  const [active, setActive] = useState(false);
  const update = (event: PointerEvent<HTMLElement>) => {
    const d = drag.current;
    if (!d || event.pointerId !== d.id) return;
    const dx = (event.clientX - d.last) * (event.shiftKey ? 0.1 : 1);
    if (d.axis) {
      const axis = d.axis;
      axis.position = Math.max(0, Math.min(1, axis.position + dx / axis.width));
      d.value = Math.expm1(axis.position * Math.log1p(axis.max));
    } else {
      if (!d.moved && Math.abs(event.clientX - d.start) < 3) return;
      d.value = Math.max(0, d.value + dx * (control.mode === 'ratio' ? 0.01 : 10));
    }
    d.last = event.clientX;
    d.moved = true;
    setActive(true);
    control.preview(round(d.value));
  };
  const cancel = () => {
    if (!drag.current) return;
    drag.current = null;
    setActive(false);
    control.preview(null);
  };
  return {
    active,
    handlers: {
      onPointerDown(event: PointerEvent<HTMLElement>) {
        if (!event.isPrimary || event.button !== 0 || control.disabled || drag.current) return;
        event.preventDefault();
        const target = event.currentTarget;
        target.focus({ preventScroll: true });
        target.setPointerCapture(event.pointerId);
        drag.current = { id: event.pointerId, start: event.clientX, last: event.clientX, value: control.value, moved: false };
        if (axisMax !== undefined) {
          const rect = (target.closest('.dish-scale') ?? target).getBoundingClientRect();
          const width = rect.width - 16;
          const handle = event.target instanceof Element && event.target.closest('[data-cutoff]');
          const position = handle ? Math.min(1, fraction(control.value, axisMax)) : (event.clientX - rect.left - 8) / width;
          drag.current.axis = { width, position, max: axisMax };
          if (!handle) update(event);
        }
      },
      onPointerMove: update,
      onPointerUp(event: PointerEvent<HTMLElement>) {
        const d = drag.current;
        if (!d || event.pointerId !== d.id) return;
        drag.current = null;
        setActive(false);
        if (d.moved) {
          control.commit(round(d.value));
          if (event.currentTarget instanceof HTMLInputElement) event.currentTarget.blur();
        } else if (event.currentTarget instanceof HTMLInputElement) {
          event.currentTarget.select();
        }
      },
      onLostPointerCapture: cancel,
      onPointerCancel: cancel,
    },
    cancel,
  };
}

export function PolicyNumber({ control }: { control: PolicyControl }) {
  const { t } = useTranslation();
  const [text, setText] = useState<string | null>(null);
  const original = useRef(control.value);
  const drag = useDrag(control);
  const ratio = control.mode === 'ratio';
  return (
    <div className="relative">
      <ChevronsLeftRight size={14} className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-text-muted" />
      <input className="mp-input mp-control-sm w-24 touch-none cursor-ew-resize !pl-6 text-right tabular-nums"
        inputMode={ratio ? 'decimal' : 'numeric'} role="spinbutton" aria-valuemin={0} aria-valuenow={control.value}
        aria-label={t('dishShop.' + control.mode)} disabled={control.disabled}
        value={drag.active ? control.value : text ?? control.value}
        {...drag.handlers}
        onFocus={e => { original.current = control.value; e.currentTarget.select(); }}
        onChange={e => {
          const raw = e.target.value.replace(',', '.');
          if (!(ratio ? /^\d*\.?\d*$/ : /^\d*$/).test(raw)) return;
          setText(raw);
          if (raw && Number.isFinite(+raw)) control.commit(+raw);
        }}
        onBlur={() => { drag.cancel(); setText(null); }}
        onKeyDown={e => {
          if (e.key === 'Escape') {
            if (drag.active) drag.cancel();
            else control.commit(original.current);
            e.currentTarget.blur();
          } else if (e.key === 'Enter') e.currentTarget.blur();
          else if (!drag.active && step(control, e)) setText(null);
        }} />
    </div>
  );
}

export function fraction(ratio: number, max: number) {
  return Math.log1p(ratio) / Math.log1p(max);
}

// The labelled slider in the header supplies the keyboard equivalent for
// every segment of the same cutoff in the body.
export function Cutoff({ control, max }: { control: PolicyControl; max: number }) {
  const drag = useDrag(control, max);
  return (
    <span data-cutoff tabIndex={-1} aria-hidden {...drag.handlers} onBlur={drag.cancel}
      onClick={event => event.stopPropagation()}
      onKeyDown={event => { if (event.key === 'Escape') drag.cancel(); }}
      className="absolute -inset-y-2 w-4 -translate-x-1/2 cursor-ew-resize touch-none outline-none"
      style={{ left: fraction(control.value, max) * 100 + '%' }}>
      {drag.active && <span className="pointer-events-none absolute bottom-full left-1/2 -translate-x-1/2 rounded bg-accent px-1.5 text-xs text-on-accent">
        {control.value}
      </span>}
    </span>
  );
}

function SaleDelta({ stamina, coins }: { stamina: number; coins: number }) {
  const anchor = useRef<HTMLSpanElement>(null);
  const tip = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const marker = anchor.current!;
    const bubble = tip.current!;
    return autoUpdate(marker, bubble, () => {
      void computePosition(marker, bubble, {
        placement: 'top', strategy: 'fixed', middleware: [offset(8), shift({ padding: 4, crossAxis: true })],
      }).then(({ x, y }) => {
        bubble.style.left = x + 'px';
        bubble.style.top = y + 'px';
      });
    }, { animationFrame: true });
  }, []);
  const delta = (n: number) => n.toLocaleString(undefined, { signDisplay: 'exceptZero' });
  return (
    <span ref={anchor} className="absolute left-1/2 top-0">
      {createPortal(
        <span ref={tip} aria-hidden className={tooltipSurface + ' fixed pointer-events-none flex w-max items-center gap-1.5 tabular-nums'}>
          <Zap size={14} className="text-success" />{delta(stamina)}
          <Coins size={14} className="ml-1 text-warning" />{delta(coins)}
        </span>, document.body)}
    </span>
  );
}

export function RatioScale({ control, max, stamina, coins }: {
  control: PolicyControl; max: number; stamina: number; coins: number;
}) {
  const { t } = useTranslation();
  const drag = useDrag(control, max);
  const enabled = control.mode === 'ratio';
  const x = (n: number) => fraction(n, max) * 100;
  const cutoff = enabled ? Math.min(100, x(control.value)) : undefined;
  const ticks = [0, 1, 2, 5, 10, 20, 50].filter(tick => tick <= max &&
    (cutoff === undefined || Math.abs(x(tick) - cutoff) > 13));
  return (
    <div className={'dish-scale relative flex h-7 items-center select-none focus:not-focus-visible:outline-none ' +
      (enabled && !control.disabled ? 'cursor-ew-resize touch-none' : '')}
      {...(enabled ? drag.handlers : {})}
      role={enabled ? 'slider' : undefined} tabIndex={enabled && !control.disabled ? 0 : undefined}
      aria-label={enabled ? t('dishShop.ratio') : undefined} aria-disabled={enabled ? control.disabled : undefined}
      aria-hidden={!enabled} aria-valuemin={enabled ? 0 : undefined}
      aria-valuemax={enabled ? Math.max(max, control.value) : undefined} aria-valuenow={enabled ? control.value : undefined}
      onBlur={drag.cancel} onKeyDown={event => {
        if (event.key === 'Escape') drag.cancel();
        else if (enabled && !drag.active) step(control, event);
      }}>
      <div className="pointer-events-none relative flex w-full items-center text-xs">
        {ticks.map(tick => <span key={tick} style={{ left: x(tick) + '%' }}
          className="absolute -translate-x-1/2">{tick}</span>)}
        {cutoff !== undefined && (
          <span className="absolute flex -translate-x-1/2 items-center justify-center" style={{ left: cutoff + '%' }}>
            <span data-cutoff className="pointer-events-auto rounded bg-accent px-1.5 py-0.5 font-semibold text-on-accent">
              {control.value > max ? '›' : Number(control.value.toFixed(3))}
            </span>
            <span className="absolute top-full border-x-4 border-t-4 border-x-transparent border-t-accent" />
            {drag.active && <SaleDelta stamina={stamina} coins={coins} />}
          </span>
        )}
      </div>
    </div>
  );
}
