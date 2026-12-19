import { useCallback, useLayoutEffect, useRef, type ComponentPropsWithoutRef, type ReactNode } from 'react';
import clsx from 'clsx';

type PageFrameProps = ComponentPropsWithoutRef<'div'> & {
  as?: 'div' | 'section';
  split?: boolean;
  scrollKey?: string;
};

/** A single scroll surface by default. Split views keep independent pane scroll positions. */
export function PageFrame({ as: Root = 'div', split, scrollKey, className, ...props }: PageFrameProps) {
  const resetScroll = useCallback((frame: HTMLElement | null) => {
    if (scrollKey !== undefined && frame) frame.scrollTop = 0;
  }, [scrollKey]);

  return (
    <Root
      ref={resetScroll}
      className={clsx('mp-page', split && 'mp-page-split', className)}
      {...props}
    />
  );
}

interface PageHeaderProps {
  children: ReactNode;
  backBanner?: ReactNode;
  toolbar?: ReactNode;
  className?: string;
}

export function PageHeader({ children, backBanner, toolbar, className }: PageHeaderProps) {
  const header = useRef<HTMLDivElement>(null);
  // Toolbars can wrap with window size, locale and the current selection.
  useLayoutEffect(() => {
    const node = header.current;
    const frame = node?.parentElement;
    if (!node || !frame || typeof ResizeObserver === 'undefined') return;
    const update = () => frame.style.setProperty('--mp-page-inset', `${node.offsetHeight}px`);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(node);
    return () => {
      observer.disconnect();
      frame.style.removeProperty('--mp-page-inset');
    };
  }, []);

  return (
    <div ref={header} className="mp-frosted-header">
      <header data-tauri-drag-region className={clsx('mp-page-header', className)}>
        {backBanner && <span className="hidden md:inline-flex shrink-0">{backBanner}</span>}
        {children}
      </header>
      {backBanner && (
        <div className="md:hidden h-[34px] px-3 bg-[var(--mp-accent-soft)] flex items-center">
          {backBanner}
        </div>
      )}
      {toolbar}
    </div>
  );
}
