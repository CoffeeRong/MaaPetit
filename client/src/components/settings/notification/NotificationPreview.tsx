import type { ReactNode } from 'react';
import { Eye } from 'lucide-react';
import { DisclosureSummary } from '@/components/ui/Disclosure';

interface NotificationPreviewProps {
  id?: string;
  title: string;
  children: ReactNode;
}

export function NotificationPreview({ id, title, children }: NotificationPreviewProps) {
  return (
    <details id={id} className="border-t border-border">
      <DisclosureSummary className="min-h-[42px] px-4 py-2 text-reading font-medium text-text-primary transition-colors hover:bg-bg-hover [&>.mp-details-chevron]:order-last">
        <Eye size={16} className="shrink-0 text-text-secondary" aria-hidden="true" />
        <span className="flex-1">{title}</span>
      </DisclosureSummary>
      <div className="flex min-w-0 flex-col gap-3 px-4 pb-4">{children}</div>
    </details>
  );
}
