import type { ComponentPropsWithoutRef } from 'react';
import { ChevronRight } from 'lucide-react';
import clsx from 'clsx';

export function DisclosureChevron({ expanded }: { expanded?: boolean }) {
  return (
    <ChevronRight
      aria-hidden="true"
      className={clsx(
        'size-4 shrink-0 text-text-secondary motion-safe:transition-transform motion-safe:duration-150',
        expanded === undefined ? 'mp-details-chevron' : expanded && 'rotate-90',
      )}
    />
  );
}

export function DisclosureSummary({ className, children, ...props }: ComponentPropsWithoutRef<'summary'>) {
  return (
    <summary
      {...props}
      className={clsx('flex cursor-pointer list-none items-center gap-2 [&::-webkit-details-marker]:hidden', className)}
    >
      <DisclosureChevron />
      {children}
    </summary>
  );
}
