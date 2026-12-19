import { FloatingScroll } from './FloatingScroll';
import { useCallback, type ComponentPropsWithoutRef, type ReactNode } from 'react';
import clsx from 'clsx';

type PageFrameProps = ComponentPropsWithoutRef<'section'> & {
  as?: 'div' | 'section';
  split?: boolean;
  scrollKey?: string;
};

/** A single scroll surface by default. Split views keep independent pane scroll positions. */
export function PageFrame({ as: Root = 'div', split, scrollKey, className, onScroll, ...props }: PageFrameProps) {
  const resetScroll = useCallback((frame: HTMLElement | null) => {
    if (scrollKey !== undefined && frame) frame.scrollTop = 0;
  }, [scrollKey]);

  if (split) {
    return <Root ref={resetScroll} onScroll={onScroll} className={clsx('mp-page mp-page-split', className)} {...props} />;
  }

  return (
    <FloatingScroll
      as={Root}
      ref={resetScroll}
      onScroll={(event) => {
        const page = event.currentTarget;
        page.toggleAttribute('data-scrolled', page.scrollTop > 0);
        onScroll?.(event);
      }}
      className={clsx('mp-page', className)}
      {...props}
    />
  );
}

interface PageHeaderProps {
  children: ReactNode;
  backBanner?: ReactNode;
  className?: string;
}

export function PageHeader({ children, backBanner, className }: PageHeaderProps) {
  // Tauri stops at the nearest drag attribute. A bare attribute on a layout
  // wrapper would mask "deep" for its descendants. Buttons and tabs opt out automatically.
  return (
    <>
      <header data-tauri-drag-region="deep" className={clsx('mp-page-header', className)}>
        {backBanner && <span className="hidden md:inline-flex shrink-0">{backBanner}</span>}
        {children}
      </header>
      {backBanner && (
        <div className="md:hidden shrink-0 h-[34px] px-3 bg-[var(--mp-accent-soft)] flex items-center">
          {backBanner}
        </div>
      )}
    </>
  );
}
