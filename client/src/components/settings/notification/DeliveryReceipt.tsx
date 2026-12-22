import { channelLabels as historyChannelLabels } from './channelLabels';
import { DisclosureSummary } from '@/components/ui/Disclosure';
import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import type { ChannelDeliveryResult, DeliveryHistory, DeliveryStatus } from '@/stores/types';
import { HelpTip } from '@/components/ui/HelpTip';
import { deliveryStatuses, type NotificationHistorySnapshot, type NotificationRequest } from '@/notifications/delivery';

const deliveryStatusPill: Record<DeliveryStatus, string> = {
  accepted: 'mp-pill-ok',
  failed: 'mp-pill-danger',
  partial: 'mp-pill-warn',
  unknown: 'mp-pill-warn',
  not_attempted: '',
};

function formatClock(timestamp: number): string {
  const date = new Date(timestamp);
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

export function DeliveryReceipt({ result, feedback }: {
  result: Pick<ChannelDeliveryResult, 'status' | 'phase' | 'acceptedSegments' | 'totalSegments'>
    & Partial<Pick<ChannelDeliveryResult, 'safeErrorCode' | 'currentSegment'>>;
  feedback?: string;
}) {
  const { t } = useTranslation();
  const segment = result.currentSegment;
  const reason = result.safeErrorCode;
  const hint = reason === 'weixin_too_long' ? t('notification.weixinTooLong')
    : reason === 'private_webhook_denied' ? t('notification.lanDenied')
    : reason === 'weixin_candidate' ? feedback || t('notification.confirmOnPhone')
    : reason === 'telegram_rate_limited' ? t('notification.telegramRateLimited')
    : reason === 'telegram_rejected' ? t('notification.telegramRejected')
    : segment?.index != null && segment.state === 'rejected' ? t('notification.segmentRejected', { index: segment.index })
    : segment?.index != null && segment.state === 'unknown' ? t('notification.segmentUnknown', { index: segment.index })
    : undefined;
  return (
    <>
      <span className={clsx('mp-pill', deliveryStatusPill[result.status])}>
        {t(`notification.deliveryStatus.${result.status}`)}
      </span>
      {result.phase && <> · {t(`notification.deliveryPhase.${result.phase}`)}</>}
      {result.totalSegments !== null && (
        <> · {t('notification.deliverySegments', { accepted: result.acceptedSegments, total: result.totalSegments })}</>
      )}
      {hint && <> · {hint}</>}
    </>
  );
}

export function LatestDelivery({ latest }: Pick<DeliveryHistory, 'latest'>) {
  const { t } = useTranslation();
  if (!latest) return null;
  return (
    <div className="space-y-2">
      <div className="inline-flex items-center gap-1 text-sm font-bold text-text-primary">
        <span>{t('notification.lastSend')}</span>
        <HelpTip
          alwaysVisible
          content={t('notification.historyHint')}
        />
      </div>
      <div className="mp-card px-4 py-3 text-xs space-y-1">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {deliveryStatuses.map((status) => {
              const count = latest.results.filter((result) => result.status === status).length;
              return count > 0 && (
                <span key={status} className={clsx('mp-pill', deliveryStatusPill[status])}>
                  {t(`notification.deliveryStatus.${status}`)} {count}
                </span>
              );
            })}
            {latest.source === 'test' && (
              <>
                <span className="text-text-muted">·</span>
                <span className="text-text-secondary">{t('notification.lastSendTest')}</span>
              </>
            )}
          </div>
          <span className="font-mono text-text-muted tabular-nums">
            {formatClock(latest.at)}
          </span>
        </div>
      </div>
    </div>
  );
}

function RequestList({ requests }: { requests: NotificationRequest[] }) {
  const { t } = useTranslation();
  return (
    <ul className="max-h-80 space-y-2 overflow-auto">
      {requests.map(request => (
        <li key={request.requestId} className="mp-card px-4 py-3 text-xs space-y-1">
          <div className="flex flex-wrap justify-between gap-2">
            <span>{t(`notification.historySource.${request.source}`)}</span>
            <time dateTime={new Date(request.startedAt).toISOString()}>
              {new Date(request.startedAt).toLocaleString()}
            </time>
          </div>
          <ul className="space-y-1">
            {request.channels.map((channel, index) => (
              <li key={`${channel.id}:${index}`} className="flex flex-wrap items-center gap-2">
                <span>{t(historyChannelLabels[channel.type] ?? historyChannelLabels.other)} {channel.id.slice(0, 8)}</span>
                {channel.status ? <DeliveryReceipt result={channel} /> : (
                  <span className="text-text-muted">{t('notification.historyPending')}</span>
                )}
              </li>
            ))}
          </ul>
          {Boolean(request.omittedChannels) && (
            <p className="text-text-muted">{t('notification.historyOmittedChannels', { count: request.omittedChannels })}</p>
          )}
        </li>
      ))}
    </ul>
  );
}

export function NotificationHistory({ snapshot }: { snapshot: NotificationHistorySnapshot }) {
  const { t } = useTranslation();
  return (
    <div className="space-y-3">
      <div className="inline-flex items-center gap-1 text-sm font-bold text-text-primary">
        {t('notification.historyTitle')}
        <HelpTip alwaysVisible content={t('notification.hostHistoryHint')} />
      </div>
      {!snapshot.automatic.length && !snapshot.tests.length && (
        <p className="text-xs text-text-muted">{t('notification.historyEmpty')}</p>
      )}
      {snapshot.automatic.length > 0 && (
        <details open>
          <DisclosureSummary className="text-xs">{t('notification.historyAutomatic')}</DisclosureSummary>
          <RequestList requests={snapshot.automatic} />
        </details>
      )}
      {snapshot.tests.length > 0 && (
        <details open>
          <DisclosureSummary className="text-xs">{t('notification.lastSendTest')}</DisclosureSummary>
          <RequestList requests={snapshot.tests} />
        </details>
      )}
    </div>
  );
}
