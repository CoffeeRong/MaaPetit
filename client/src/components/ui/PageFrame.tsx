import { useCallback, type ComponentPropsWithoutRef, type ReactNode } from 'react';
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
  className?: string;
}

export function PageHeader({ children, backBanner, className }: PageHeaderProps) {
  return (
    <>
      <header data-tauri-drag-region className={clsx('mp-page-header', className)}>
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
