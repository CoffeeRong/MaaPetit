import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { DialogFrame } from '@/components/ui/DialogFrame';

export const inputClass = 'mp-input w-full min-w-0';
export const buttonClass = 'mp-btn';
export const primaryClass = 'mp-btn mp-btn-primary';

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-1.5 min-w-0 text-xs font-medium text-text-secondary">
      {label}
      {children}
    </label>
  );
}
export function AggregatorDialog({
  title,
  children,
  footer,
  onClose,
  busy = false,
  closeOnBackdrop = true,
  onBackdropBlocked,
  width = 620,
}: {
  title: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  onClose: () => void;
  busy?: boolean;
  closeOnBackdrop?: boolean;
  onBackdropBlocked?: () => void;
  width?: number;
}) {
  const { t } = useTranslation();
  return (
    <DialogFrame
      open
      onClose={onClose}
      busy={busy}
      closeOnBackdrop={closeOnBackdrop}
      onBackdropBlocked={onBackdropBlocked}
      width={width}
      title={title}
      closeLabel={t('common.close')}
      bodyClassName="space-y-4"
      footer={footer}
    >
      {children}
    </DialogFrame>
  );
}
