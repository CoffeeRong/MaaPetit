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
  const [queryAttempt, setQueryAttempt] = useState(0);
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
  }, [spec, queryAttempt]);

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

  const loaded = status?.spec === spec;
  const allowed = loaded && status.allowed;
  const retryQuery = !loaded && failed;
  const dialogOpen = !preventGrant && review === spec;
  const previewOrigin = useMemo(() => {
    if (!dialogOpen) return '';
    try {
      return new URL(url.trim()).origin;
    } catch {
      return url.trim();
    }
  }, [dialogOpen, url]);
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="flex-1 min-w-48 text-xs text-text-secondary">
        <p>{t(allowed ? 'notification.lanGranted' : 'notification.lanDefault')}</p>
        {failed && <p role="alert" className="text-error">{t('notification.lanError')}</p>}
      </div>
      <button
        type="button"
        className="mp-btn mp-btn-sm"
        disabled={busy || (!retryQuery && ((!allowed && preventGrant) || !loaded))}
        onClick={() => {
          if (retryQuery) {
            setQueryAttempt(attempt => attempt + 1);
            return;
          }
          if (allowed) {
            void update(false);
          } else {
            setReview(spec);
          }
        }}
      >
        {t(allowed ? 'notification.lanRevoke' : 'notification.lanAllow')}
      </button>
      <ConfirmDialog open={dialogOpen} title={t('notification.lanAllow')}
        message={t('notification.lanConfirm')} confirmOnEnter={false}
        confirmText={t('notification.lanAllow')} cancelText={t('common.cancel')}
        onConfirm={() => void update(true)} onCancel={() => setReview(undefined)}>
        <p className="break-all font-mono text-sm" dir="ltr">{previewOrigin}</p>
      </ConfirmDialog>
    </div>
  );
}
