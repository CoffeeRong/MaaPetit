import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { invoke } from '@tauri-apps/api/core';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { flushSaveConfigAsync } from '@/stores/appStore';
import type { CustomWebhookNotificationConfig } from '@/types/config';

type Spec = Pick<CustomWebhookNotificationConfig, 'id' | 'url' | 'headers' | 'body'>;

export function WebhookAccess({ config, preventGrant }: { config: Spec; preventGrant?: boolean }) {
  const { t } = useTranslation();
  const { id, url, headers, body } = config;
  const spec = useMemo(() => ({ id, url, headers, body }), [id, url, headers, body]);
  const [status, setStatus] = useState<{ spec: Spec; allowed: boolean }>();
  const [review, setReview] = useState<Spec>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const generation = useRef(0);

  useEffect(() => {
    const current = ++generation.current;
    setBusy(false);
    setFailed(false);
    void invoke<boolean>('private_webhook_access', { spec }).then(
      allowed => { if (current === generation.current) setStatus({ spec, allowed }); },
      () => { if (current === generation.current) setFailed(true); },
    );
    return () => { generation.current++; };
  }, [spec]);

  async function update(allow: boolean) {
    const current = ++generation.current;
    setReview(undefined);
    setBusy(true);
    setFailed(false);
    try {
      if (allow) await flushSaveConfigAsync();
      if (current !== generation.current) return;
      const allowed = await invoke<boolean>('private_webhook_access', { spec, allow });
      if (current === generation.current) setStatus({ spec, allowed });
    } catch {
      if (current === generation.current) setFailed(true);
    } finally {
      if (current === generation.current) setBusy(false);
    }
  }

  const allowed = status?.spec === spec && status.allowed;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="flex-1 min-w-48 text-xs text-text-secondary">
        <p>{t(allowed ? 'notification.lanGranted' : 'notification.lanDefault')}</p>
        {failed && <p role="alert" className="text-error">{t('notification.lanError')}</p>}
      </div>
      <button type="button" className="mp-btn mp-btn-sm" disabled={busy || (!allowed && preventGrant) || status?.spec !== spec}
        onClick={() => allowed ? void update(false) : setReview(spec)}>
        {t(allowed ? 'notification.lanRevoke' : 'notification.lanAllow')}
      </button>
      <ConfirmDialog open={!preventGrant && review === spec} title={t('notification.lanAllow')}
        message={t('notification.lanConfirm')} confirmOnEnter={false}
        confirmText={t('notification.lanAllow')} cancelText={t('common.cancel')}
        onConfirm={() => void update(true)} onCancel={() => setReview(undefined)}>
        <p className="break-all font-mono text-sm" dir="ltr">{new URL(url.trim()).origin}</p>
      </ConfirmDialog>
    </div>
  );
}
