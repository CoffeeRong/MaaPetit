import { useLayoutEffect, useRef, type ReactElement, type RefObject } from 'react';
import './FloatingScroll.css';

interface Props {
  viewport: RefObject<HTMLElement | null>;
  className: string;
  children: ReactElement;
}

export function FloatingScroll({ viewport, className, children }: Props) {
  const thumbRef = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const pane = viewport.current;
    const thumb = thumbRef.current;
    if (!pane || !thumb) return;

    let ratio = 0;
    let idle: number;
    const measure = () => {
      const height = pane.clientHeight;
      const range = pane.scrollHeight - height;
      const size = Math.min(height, Math.max(24, height * height / pane.scrollHeight));
      thumb.hidden = range <= 0 || height <= size || !height;
      ratio = thumb.hidden ? 0 : (height - size) / range;
      thumb.style.height = size + 'px';
      thumb.style.transform = 'translateY(' + pane.scrollTop * ratio + 'px)';
    };
    const onScroll = () => {
      measure();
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
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? pane.clientHeight : 1;
      pane.scrollTop += event.deltaY * unit;
    };
    return () => {
      window.clearTimeout(idle);
      resize.disconnect();
      mutations.disconnect();
      pane.removeEventListener('scroll', onScroll);
      thumb.onpointerdown = thumb.onpointermove = thumb.onwheel = null;
    };
  }, [viewport]);

  return (
    <div className={'mp-floating-scroll ' + className}>
      {children}
      <div ref={thumbRef} aria-hidden="true" className="mp-scroll-thumb" />
    </div>
  );
}
