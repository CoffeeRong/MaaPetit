import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import {
  cancelStarVisitCopy,
  confirmStarVisitCopy,
  useStarVisitCopyConfirm,
} from '@/services/starVisitCopyConfirm';

/** 「一键前往」前的确认：会把星空码复制到剪贴板并覆盖原有内容 */
export function StarVisitCopyDialog() {
  const { t } = useTranslation();
  const request = useStarVisitCopyConfirm((state) => state.request);
  const [skipToday, setSkipToday] = useState(false);

  useEffect(() => {
    if (request) setSkipToday(false);
  }, [request]);

  return (
    <ConfirmDialog
      open={request !== null}
      title={t('aggregator.starVisit.copyConfirmTitle')}
      message={t('aggregator.starVisit.copyConfirmMessage', { code: request?.code ?? '' })}
      confirmText={t('common.confirm')}
      cancelText={t('common.cancel')}
      onConfirm={() => confirmStarVisitCopy(skipToday)}
      onCancel={cancelStarVisitCopy}
      footerStart={
        <label className="flex items-center gap-2 text-sm text-text-secondary cursor-pointer select-none" data-star-visit-skip-today>
          <input
            type="checkbox"
            checked={skipToday}
            onChange={(event) => setSkipToday(event.target.checked)}
            className="h-4 w-4 shrink-0 accent-accent"
          />
          {t('aggregator.starVisit.copyConfirmSkipToday')}
        </label>
      }
    />
  );
}
