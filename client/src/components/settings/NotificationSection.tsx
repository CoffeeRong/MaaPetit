import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Bell, Plus, QrCode, Send, Trash2 } from 'lucide-react';
import { invoke } from '@tauri-apps/api/core';
import { openUrl } from '@tauri-apps/plugin-opener';

import { useAppStore } from '@/stores/appStore';
import { generateId } from '@/stores/helpers';
import type { ExternalNotificationConfig, QqBotNotificationConfig } from '@/types/config';
import { isTauri } from '@/utils/paths';
import { SwitchButton } from '@/components/FormControls';

type TestState = { status: 'sending' | 'success' | 'failed'; error?: string };

type BindState = {
  phase: 'waiting' | 'scanned' | 'expired' | 'error';
  qrImage: string;
  qrUrl: string;
  message?: string;
};

const inputClassName =
  'w-full rounded-lg border border-border bg-bg-primary px-3 py-2 text-sm text-text-primary outline-none focus:border-accent';
const labelClassName = 'block text-sm font-medium text-text-primary mb-1';

function formatClock(timestamp: number): string {
  const date = new Date(timestamp);
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

export function NotificationSection() {
  const { t } = useTranslation();
  const {
    externalNotification,
    setExternalNotificationDelivery,
    addExternalNotificationConfig,
    updateExternalNotificationConfig,
    removeExternalNotificationConfig,
    lastNotificationDispatch,
  } = useAppStore();
  const { delivery, configs } = externalNotification;
  const [testStates, setTestStates] = useState<Record<string, TestState>>({});
  const [bindStates, setBindStates] = useState<Record<string, BindState>>({});
  const pollTimers = useRef<Record<string, ReturnType<typeof setInterval>>>({});
  const mountedRef = useRef(true);
  const bindSeqRef = useRef<Record<string, number>>({});

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      Object.values(pollTimers.current).forEach(clearInterval);
      pollTimers.current = {};
    };
  }, []);

  const enableDeliveryOnFirstAdd = () => {
    // 首次添加渠道时顺带打开总开关，避免配完却没生效
    if (!delivery.enable) setExternalNotificationDelivery({ enable: true });
  };

  const handleAdd = () => {
    const config: ExternalNotificationConfig = {
      id: generateId(),
      type: 'customWebhook',
      url: '',
      headers: '',
      body: '{"title":"{title}","content":"{content}"}',
    };
    addExternalNotificationConfig(config);
    enableDeliveryOnFirstAdd();
  };

  const handleAddQq = () => {
    const config: ExternalNotificationConfig = {
      id: generateId(),
      type: 'qqBot',
      appId: '',
      appSecret: '',
      userOpenid: '',
    };
    addExternalNotificationConfig(config);
    enableDeliveryOnFirstAdd();
  };

  const stopBindPolling = (id: string) => {
    bindSeqRef.current[id] = (bindSeqRef.current[id] ?? 0) + 1;
    const timer = pollTimers.current[id];
    if (timer) {
      clearInterval(timer);
      delete pollTimers.current[id];
    }
  };

  /** 发起 QQ 扫码绑定：拿到二维码后每 2.5 秒轮询，绑定成功即回填凭据到渠道配置。 */
  const startBind = async (config: QqBotNotificationConfig) => {
    stopBindPolling(config.id);
    const seq = bindSeqRef.current[config.id];
    let start: { sessionId: string; qrUrl: string; qrImage: string };
    try {
      start = await invoke('qq_bind_start');
    } catch (error) {
      if (!mountedRef.current || bindSeqRef.current[config.id] !== seq) return;
      setBindStates((prev) => ({
        ...prev,
        [config.id]: { phase: 'error', qrImage: '', qrUrl: '', message: String(error) },
      }));
      return;
    }
    const stillPresent = useAppStore
      .getState()
      .externalNotification.configs.some((c) => c.id === config.id);
    if (!mountedRef.current || bindSeqRef.current[config.id] !== seq || !stillPresent) return;
    setBindStates((prev) => ({
      ...prev,
      [config.id]: { phase: 'waiting', qrImage: start.qrImage, qrUrl: start.qrUrl },
    }));
    let polling = false;
    const timer = setInterval(() => {
      if (!mountedRef.current || bindSeqRef.current[config.id] !== seq) {
        clearInterval(timer);
        return;
      }
      // 上一轮轮询未返回时跳过本轮，避免慢网络下请求重叠、旧响应覆盖新状态
      if (polling) return;
      polling = true;
      void (async () => {
        let result: {
          state: string;
          message?: string | null;
          appId?: string | null;
          appSecret?: string | null;
          userOpenid?: string | null;
        };
        try {
          result = await invoke('qq_bind_poll', { sessionId: start.sessionId });
        } catch {
          // 单次轮询失败不中断绑定流程，等下一轮
          return;
        }
        if (!mountedRef.current || bindSeqRef.current[config.id] !== seq) return;
        if (result.state === 'bound' && result.appId && result.appSecret && result.userOpenid) {
          stopBindPolling(config.id);
          const latest = useAppStore
            .getState()
            .externalNotification.configs.find((c) => c.id === config.id);
          if (latest?.type === 'qqBot') {
            updateExternalNotificationConfig(config.id, {
              ...latest,
              appId: result.appId,
              appSecret: result.appSecret,
              userOpenid: result.userOpenid,
            });
          }
          setBindStates((prev) => {
            const next = { ...prev };
            delete next[config.id];
            return next;
          });
        } else if (result.state === 'waiting' || result.state === 'scanned') {
          setBindStates((prev) =>
            prev[config.id]
              ? {
                  ...prev,
                  [config.id]: {
                    ...prev[config.id],
                    phase: result.state as 'waiting' | 'scanned',
                    message: result.message ?? undefined,
                  },
                }
              : prev,
          );
        } else {
          stopBindPolling(config.id);
          setBindStates((prev) => ({
            ...prev,
            [config.id]: {
              phase: result.state === 'expired' ? 'expired' : 'error',
              qrImage: '',
              qrUrl: start.qrUrl,
              message: result.message ?? undefined,
            },
          }));
        }
      })().finally(() => {
        polling = false;
      });
    }, 2500);
    pollTimers.current[config.id] = timer;
  };

  const handleTest = async (config: ExternalNotificationConfig) => {
    setTestStates((prev) => ({ ...prev, [config.id]: { status: 'sending' } }));
    try {
      await invoke('test_external_notification', {
        config,
        title: t('notification.testTitle'),
        content: t('notification.testContent'),
      });
      setTestStates((prev) => ({ ...prev, [config.id]: { status: 'success' } }));
      useAppStore.getState().setLastNotificationDispatch({
        at: Date.now(),
        ok: 1,
        total: 1,
        failures: [],
        source: 'test',
      });
    } catch (error) {
      setTestStates((prev) => ({
        ...prev,
        [config.id]: { status: 'failed', error: String(error) },
      }));
      useAppStore.getState().setLastNotificationDispatch({
        at: Date.now(),
        ok: 0,
        total: 1,
        failures: [{ id: config.id, type: config.type, error: String(error) }],
        source: 'test',
      });
    }
  };

  const channelLabelByType = (type: string) =>
    t(
      type === 'customWebhook'
        ? 'notification.channelCustomWebhook'
        : type === 'qqBot'
          ? 'notification.channelQqBot'
          : 'notification.channelLegacyWebhook',
    );

  const channelName = (config: ExternalNotificationConfig) => channelLabelByType(config.type);

  // 通知发送依赖桌面端命令，Web UI 下整个分区不渲染（导航项在 SettingsPage 同步门控）
  if (!isTauri()) return null;

  return (
    <section id="section-notification" className="space-y-4 scroll-mt-4">
      <h2 className="text-sm font-semibold text-text-primary uppercase tracking-wider flex items-center gap-2">
        <Bell className="w-4 h-4" />
        {t('notification.title')}
      </h2>

      {/* 投递条件 */}
          <div className="bg-bg-secondary rounded-xl p-4 border border-border space-y-4">
            <div className="flex items-center justify-between">
              <div>
                <span className="font-medium text-text-primary">{t('notification.enable')}</span>
                <p className="text-xs text-text-muted mt-0.5">{t('notification.enableHint')}</p>
              </div>
              <SwitchButton
                value={delivery.enable}
                onChange={(v) => setExternalNotificationDelivery({ enable: v })}
              />
            </div>
            <div className="flex items-center justify-between pt-4 border-t border-border">
              <span className="text-sm font-medium text-text-primary">
                {t('notification.sendWhenComplete')}
              </span>
              <SwitchButton
                value={delivery.sendWhenComplete}
                onChange={(v) => setExternalNotificationDelivery({ sendWhenComplete: v })}
                disabled={!delivery.enable}
              />
            </div>
            <div className="flex items-center justify-between pt-4 border-t border-border">
              <span className="text-sm font-medium text-text-primary">
                {t('notification.sendWhenError')}
              </span>
              <SwitchButton
                value={delivery.sendWhenError}
                onChange={(v) => setExternalNotificationDelivery({ sendWhenError: v })}
                disabled={!delivery.enable}
              />
            </div>
          </div>

          {/* 最近一次发送结果（内存态，重启后清空） */}
          {lastNotificationDispatch && (
            <div className="bg-bg-secondary rounded-xl px-4 py-3 border border-border text-xs space-y-1">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="text-text-muted">{t('notification.lastSend')}</span>
                <span
                  className={
                    lastNotificationDispatch.ok === lastNotificationDispatch.total
                      ? 'text-green-600 dark:text-green-400 font-medium'
                      : lastNotificationDispatch.ok > 0
                        ? 'text-amber-500 font-medium'
                        : 'text-red-500 font-medium'
                  }
                >
                  {lastNotificationDispatch.ok === lastNotificationDispatch.total
                    ? t('notification.lastSendSuccess')
                    : lastNotificationDispatch.ok > 0
                      ? t('notification.lastSendPartial')
                      : t('notification.lastSendFailed')}
                </span>
                <span className="text-text-muted">
                  {t('notification.lastSendDetail', {
                    ok: lastNotificationDispatch.ok,
                    total: lastNotificationDispatch.total,
                    time: formatClock(lastNotificationDispatch.at),
                  })}
                </span>
                {lastNotificationDispatch.source === 'test' && (
                  <span className="text-text-muted">
                    · {t('notification.lastSendTest')}
                  </span>
                )}
              </div>
              {lastNotificationDispatch.failures.slice(0, 3).map((failure) => (
                <div
                  key={failure.id}
                  className="text-text-muted truncate"
                  title={failure.error ?? ''}
                >
                  {channelLabelByType(failure.type)}：{failure.error ?? ''}
                </div>
              ))}
            </div>
          )}

          {/* 渠道卡片 */}
          {configs.map((config) => {
            const testState = testStates[config.id];
            return (
              <div key={config.id} className="bg-bg-secondary rounded-xl p-4 border border-border space-y-3">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-text-primary">{channelName(config)}</span>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => void handleTest(config)}
                      disabled={testState?.status === 'sending'}
                      className="flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium bg-bg-tertiary hover:bg-bg-hover rounded-lg transition-colors disabled:opacity-60"
                    >
                      <Send className="w-3.5 h-3.5" />
                      {t('notification.sendTest')}
                    </button>
                    <button
                      onClick={() => {
                        stopBindPolling(config.id);
                        removeExternalNotificationConfig(config.id);
                      }}
                      aria-label={t('notification.removeChannel')}
                      className="p-1.5 text-text-muted hover:text-error rounded-lg transition-colors"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                </div>

                {config.type === 'customWebhook' && (
                  <>
                    <div>
                      <label className={labelClassName}>{t('notification.webhookUrl')}</label>
                      <input
                        type="url"
                        value={config.url}
                        onChange={(e) =>
                          updateExternalNotificationConfig(config.id, { ...config, url: e.target.value })
                        }
                        placeholder="https://"
                        className={inputClassName}
                      />
                    </div>
                    <div>
                      <label className={labelClassName}>{t('notification.webhookHeaders')}</label>
                      <textarea
                        value={config.headers}
                        onChange={(e) =>
                          updateExternalNotificationConfig(config.id, { ...config, headers: e.target.value })
                        }
                        placeholder={t('notification.webhookHeadersPlaceholder')}
                        rows={2}
                        className={inputClassName}
                      />
                    </div>
                    <div>
                      <label className={labelClassName}>{t('notification.webhookBody')}</label>
                      <textarea
                        value={config.body}
                        onChange={(e) =>
                          updateExternalNotificationConfig(config.id, { ...config, body: e.target.value })
                        }
                        rows={3}
                        className={inputClassName}
                      />
                      <p className="text-xs text-text-muted mt-1">{t('notification.webhookBodyHint')}</p>
                    </div>
                  </>
                )}

                {config.type === 'qqBot' &&
                  (() => {
                    const bindState = bindStates[config.id];
                    const bound = Boolean(config.appId && config.userOpenid);
                    return (
                      <div className="space-y-3">
                        <p className="text-xs text-text-muted">{t('notification.qqBindHint')}</p>
                        {bound && !bindState && (
                          <div className="flex items-center justify-between">
                            <span className="text-sm text-success">
                              {t('notification.qqBoundInfo', {
                                appId: config.appId,
                                tail: config.userOpenid.slice(-6),
                              })}
                            </span>
                            <button
                              onClick={() => void startBind(config)}
                              className="flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium bg-bg-tertiary hover:bg-bg-hover rounded-lg transition-colors"
                            >
                              <QrCode className="w-3.5 h-3.5" />
                              {t('notification.qqRebind')}
                            </button>
                          </div>
                        )}
                        {!bound && !bindState && (
                          <button
                            onClick={() => void startBind(config)}
                            className="flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium bg-bg-tertiary hover:bg-bg-hover rounded-lg transition-colors"
                          >
                            <QrCode className="w-3.5 h-3.5" />
                            {t('notification.qqBindButton')}
                          </button>
                        )}
                        {bindState && (
                          <div className="space-y-2">
                            {(bindState.phase === 'waiting' || bindState.phase === 'scanned') && (
                              <>
                                {bindState.qrImage && (
                                  <img
                                    src={bindState.qrImage}
                                    alt={t('notification.qqScanTip')}
                                    className="w-[180px] h-[180px] rounded-lg bg-white p-1"
                                  />
                                )}
                                <p className="text-xs text-text-muted">
                                  {t('notification.qqScanTip')} ·{' '}
                                  {bindState.phase === 'scanned'
                                    ? t('notification.qqBindScanned')
                                    : t('notification.qqBindWaiting')}
                                </p>
                                {bindState.qrUrl && (
                                  <button
                                    onClick={() => void openUrl(bindState.qrUrl)}
                                    className="text-xs text-accent hover:underline"
                                  >
                                    {t('notification.qqOpenBindPage')}
                                  </button>
                                )}
                              </>
                            )}
                            {bindState.phase === 'expired' && (
                              <>
                                <p className="text-xs text-error">{t('notification.qqBindExpired')}</p>
                                <button
                                  onClick={() => void startBind(config)}
                                  className="flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium bg-bg-tertiary hover:bg-bg-hover rounded-lg transition-colors"
                                >
                                  <QrCode className="w-3.5 h-3.5" />
                                  {t('notification.qqBindButton')}
                                </button>
                              </>
                            )}
                            {bindState.phase === 'error' && (
                              <>
                                <p className="text-xs text-error">
                                  {t('notification.qqBindFailed', { error: bindState.message ?? '' })}
                                </p>
                                <button
                                  onClick={() => void startBind(config)}
                                  className="flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium bg-bg-tertiary hover:bg-bg-hover rounded-lg transition-colors"
                                >
                                  <QrCode className="w-3.5 h-3.5" />
                                  {t('notification.qqBindButton')}
                                </button>
                              </>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })()}

                {config.type === 'legacyWebhook' && (
                  <div>
                    <label className={labelClassName}>{t('notification.webhookUrl')}</label>
                    <input
                      type="url"
                      value={config.url}
                      onChange={(e) =>
                        updateExternalNotificationConfig(config.id, { ...config, url: e.target.value })
                      }
                      placeholder="https://"
                      className={inputClassName}
                    />
                    <p className="text-xs text-text-muted mt-1">{t('notification.legacyHint')}</p>
                  </div>
                )}

                {testState && testState.status !== 'sending' && (
                  <p className={`text-xs ${testState.status === 'success' ? 'text-success' : 'text-error'}`}>
                    {testState.status === 'success'
                      ? t('notification.testSuccess')
                      : t('notification.testFailed', { error: testState.error ?? '' })}
                  </p>
                )}
                {testState?.status === 'sending' && (
                  <p className="text-xs text-text-muted">{t('notification.testSending')}</p>
                )}
              </div>
            );
          })}

          {/* 添加渠道 */}
          <div className="flex gap-2">
            <button
              onClick={handleAdd}
              className="flex items-center gap-1.5 px-3 py-2 text-sm font-medium bg-bg-tertiary hover:bg-bg-hover rounded-lg transition-colors"
            >
              <Plus className="w-4 h-4" />
              {t('notification.channelCustomWebhook')}
            </button>
            <button
              onClick={handleAddQq}
              className="flex items-center gap-1.5 px-3 py-2 text-sm font-medium bg-bg-tertiary hover:bg-bg-hover rounded-lg transition-colors"
            >
              <Plus className="w-4 h-4" />
              {t('notification.channelQqBot')}
            </button>
          </div>
    </section>
  );
}
