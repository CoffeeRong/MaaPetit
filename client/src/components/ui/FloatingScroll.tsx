import { useCallback, useImperativeHandle, useLayoutEffect, useRef, type ComponentPropsWithoutRef, type Ref } from 'react';
import clsx from 'clsx';
import './FloatingScroll.css';

type Props = ComponentPropsWithoutRef<'section'> & {
  as?: 'div' | 'nav' | 'section';
  frameClassName?: string;
  ref?: Ref<HTMLElement>;
};

/** Layout belongs to the frame. Props and the ref target the native scroll viewport. */
export function FloatingScroll({ as: Viewport = 'div', frameClassName = 'flex-1', ref, className, ...props }: Props) {
  const viewport = useRef<HTMLElement>(null);
  const attach = useCallback((element: HTMLElement | null) => {
    viewport.current = element;
  }, []);
  useImperativeHandle(ref, () => viewport.current!, [Viewport]);
  const thumbRef = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const pane = viewport.current;
    const thumb = thumbRef.current;
    if (!pane || !thumb || typeof ResizeObserver === 'undefined') return;
    pane.dataset.floating = '';

    let ratio = 0;
    let range = 0;
    let idle: number;
    const position = () => {
      pane.toggleAttribute('data-scrolled', pane.scrollTop > 0);
      pane.toggleAttribute('data-scroll-more', pane.scrollTop + 1 < range);
      thumb.style.transform = 'translateY(' + pane.scrollTop * ratio + 'px)';
    };
    const measure = () => {
      const height = pane.clientHeight;
      range = pane.scrollHeight - height;
      // Keep the thumb below sticky page headers and queue controls.
      const inset = parseFloat(getComputedStyle(pane).scrollPaddingTop) || 0;
      const track = Math.max(0, height - inset);
      thumb.style.top = inset + 'px';
      const size = Math.min(track, Math.max(24, track * track / (track + range)));
      thumb.hidden = range <= 0 || track <= size;
      ratio = thumb.hidden ? 0 : (track - size) / range;
      thumb.style.height = size + 'px';
      position();
    };
    const onScroll = () => {
      position();
      thumb.classList.add('scrolling');
      window.clearTimeout(idle);
      idle = window.setTimeout(() => thumb.classList.remove('scrolling'), 800);
    };

    const resize = new ResizeObserver(measure);
    const observeContent = () => {
      resize.disconnect();
      resize.observe(pane);
      for (const child of pane.children) resize.observe(child);
      measure();
    };
    const mutations = new MutationObserver(observeContent);
    mutations.observe(pane, { childList: true });
    observeContent();
    pane.addEventListener('scroll', onScroll);

    let offset = 0;
    thumb.onpointerdown = event => {
      if (event.button !== 0 || !event.isPrimary) return;
      thumb.setPointerCapture(event.pointerId);
      offset = event.clientY - pane.scrollTop * ratio;
    };
    thumb.onpointermove = event => {
      if (thumb.hasPointerCapture(event.pointerId) && ratio) {
        pane.scrollTop = (event.clientY - offset) / ratio;
      }
    };
    thumb.onwheel = event => {
      if (event.ctrlKey || !event.deltaY) return;
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? pane.clientHeight : 1;
      const previous = pane.scrollTop;
      pane.scrollTop += event.deltaY * unit;
      if (pane.scrollTop !== previous) event.preventDefault();
    };
    return () => {
      delete pane.dataset.floating;
      pane.removeAttribute('data-scroll-more');
      window.clearTimeout(idle);
      resize.disconnect();
      mutations.disconnect();
      pane.removeEventListener('scroll', onScroll);
      thumb.onpointerdown = thumb.onpointermove = thumb.onwheel = null;
    };
  }, [Viewport]);

  return (
    <div className={clsx('mp-floating-scroll', frameClassName)}>
      <Viewport {...props} ref={attach} className={clsx('mp-scroll-pane', className)} />
      <div ref={thumbRef} hidden aria-hidden="true" className="mp-scroll-thumb" />
    </div>
  );
}
