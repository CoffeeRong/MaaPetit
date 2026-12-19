import { useEffect, useReducer, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { invoke } from '@tauri-apps/api/core';
import { ShieldCheck, X } from 'lucide-react';
import type { ChannelDeliveryResult } from '@/stores/types';
import { advance, blocked, initial, replies, type Reply } from '@/components/settings/notification/weixin/labState';

const stageKey = {
  unbound: 'chrome.clawbot.stageUnbound',
  scan: 'chrome.clawbot.stageScan',
  pin: 'chrome.clawbot.stagePin',
  context: 'chrome.clawbot.stageContext',
  ready: 'chrome.clawbot.stageReady',
  stopped: 'chrome.clawbot.stageStopped',
} as const;
const button = 'mp-btn mp-btn-sm';

export function ClawbotLab({ preview, onClose }: {
  preview: { title: string; content: string }; onClose: () => void;
}) {
  const { t } = useTranslation();
  const [session, dispatch] = useReducer(advance, initial);
  const [consent, setConsent] = useState(false);
  const [reply, setReply] = useState<Reply>('zero');
  const [result, setResult] = useState('');
  const [pending, setPending] = useState(false);
  const generation = useRef(0);
  const card = useRef<HTMLDivElement>(null);
  const { stage, note } = session;
  const binding = stage === 'scan' || stage === 'pin';
  const bound = stage === 'context' || stage === 'ready';

  useEffect(() => {
    card.current?.scrollIntoView({ block: 'nearest' });
    return () => { generation.current++; };
  }, [stage]);

  useEffect(() => {
    if (!binding) return;
    const timer = setTimeout(() => dispatch('expired'), 120_000);
    return () => clearTimeout(timer);
  }, [binding]);

  function reset() {
    generation.current++;
    dispatch('cancel');
    setConsent(false);
    setResult('');
    setReply('zero');
    setPending(false);
  }

  async function test() {
    if (pending || stage !== 'ready') return;
    const seq = ++generation.current;
    setPending(true);
    setResult('');
    try {
      const response = await invoke<ChannelDeliveryResult>('test_external_notification_v2', {
        config: { id: reply, type: 'clawbotOffline' },
      });
      if (seq !== generation.current) return;
      if (reply === 'no_context') dispatch('expiredContext');
      const message = response.status === 'unknown'
        ? t('chrome.clawbot.pendingConfirm')
        : response.status === 'not_attempted' ? t('chrome.clawbot.notAttempted') : t('chrome.clawbot.prepareFailed');
      setResult(`${message} ${t('chrome.clawbot.accepted', { accepted: response.acceptedSegments, total: response.totalSegments ?? '—' })}`);
    } catch {
      if (seq === generation.current) setResult(t('chrome.clawbot.commandUnavailable'));
    } finally {
      if (seq === generation.current) setPending(false);
    }
  }

  return (
    <div ref={card} className="mp-card space-y-3 p-4 text-sm text-text-primary" aria-label={t('chrome.clawbot.aria')}>
      <div className="flex items-center gap-2">
        <ShieldCheck className="h-4 w-4 text-accent" />
        <strong>{t('chrome.clawbot.title')}</strong>
        <span className="text-xs text-accent">{t('chrome.clawbot.offlineOnly')}</span>
        <button type="button" className="ml-auto p-1" aria-label={t('chrome.clawbot.close')} onClick={onClose}>
          <X className="h-4 w-4" />
        </button>
      </div>
      <p className="text-xs text-text-secondary">{t('chrome.clawbot.intro')}</p>
      <div className="rounded-lg border border-border-strong bg-bg-elevated p-3 space-y-3">
        <div role="status" className="space-y-1">
          <div className="font-semibold">{t(stageKey[stage])}</div>
          {note && <p className="text-xs text-text-secondary">{t(note)}</p>}
          {result && <p className="text-xs text-text-secondary">{t('chrome.clawbot.resultPrefix', { text: result })}</p>}
        </div>
        {!bound && !binding && <>
          <label className="flex items-center gap-2 text-xs">
            <input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} />
            {t('chrome.clawbot.consent')}
          </label>
          <button type="button" className={button} disabled={!consent} onClick={() => dispatch('start')}>{t('chrome.clawbot.start')}</button>
        </>}
        {binding && <>
          <p className="text-xs text-text-secondary">{t('chrome.clawbot.drill', { detail: stage === 'scan' ? t('chrome.clawbot.drillScan') : t('chrome.clawbot.drillPin') })}</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={button} onClick={() => dispatch(stage === 'scan' ? 'scaned' : 'confirmed')}>
              {stage === 'scan' ? t('chrome.clawbot.scanned') : t('chrome.clawbot.pinOk')}
            </button>
            <select aria-label={t('chrome.clawbot.faultAria')} value="" className="rounded-md bg-bg-elevated text-xs"
              onChange={e => dispatch(e.target.value as keyof typeof blocked)}>
              <option value="" disabled>{t('chrome.clawbot.faultPlaceholder')}</option>
              <option value="expired">{t('chrome.clawbot.faultExpired')}</option>
              <option value="verify_code_blocked">{t('chrome.clawbot.faultPin')}</option>
              <option value="scaned_but_redirect">{t('chrome.clawbot.faultHost')}</option>
              <option value="binded_redirect">{t('chrome.clawbot.faultBound')}</option>
              <option value="realname">{t('chrome.clawbot.faultRealname')}</option>
            </select>
          </div>
        </>}
        {stage === 'context' && <>
          <p className="text-xs text-text-secondary">{t('chrome.clawbot.inbound')}</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={button} onClick={() => { setResult(''); dispatch('ownerFixture'); }}>{t('chrome.clawbot.owner')}</button>
            <button type="button" className={button} onClick={() => dispatch('group')}>{t('chrome.clawbot.group')}</button>
            <button type="button" className={button} onClick={() => dispatch('stranger')}>{t('chrome.clawbot.stranger')}</button>
            <button type="button" className={button} onClick={() => dispatch('unverified')}>{t('chrome.clawbot.unverified')}</button>
          </div>
        </>}
        {stage === 'ready' && <>
          <details className="text-xs text-text-secondary">
            <summary className="cursor-pointer">{t('chrome.clawbot.sample')}</summary>
            <div className="mt-2 whitespace-pre-wrap break-words">{preview.title}{'\n'}{preview.content}</div>
          </details>
          <div className="flex flex-wrap items-center gap-2">
            <select aria-label={t('chrome.clawbot.sceneAria')} className="rounded-lg border border-border-strong bg-bg-elevated p-2 text-xs"
              value={reply} disabled={pending} onChange={e => { setReply(e.target.value as Reply); setResult(''); }}>
              {Object.keys(replies).map((key) => <option value={key} key={key}>{t(`chrome.clawbot.reply.${key}`)}</option>)}
            </select>
            <button type="button" className={button} disabled={pending} onClick={test}>{t('chrome.clawbot.testSend')}</button>
          </div>
        </>}
        {(binding || bound) && <button type="button" className="text-xs text-text-secondary hover:text-accent" onClick={reset}>
          {binding ? t('chrome.clawbot.cancelBind') : t('chrome.clawbot.unlink')}
        </button>}
      </div>
    </div>
  );
}
