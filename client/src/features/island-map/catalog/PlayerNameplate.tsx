import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { invoke } from '@tauri-apps/api/core';
import { IdCard } from 'lucide-react';

export default function PlayerNameplate() {
  const { t } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');

  async function sync(name?: string) {
    if (pending) return;
    setPending(true);
    setMessage('');
    try {
      const result = await invoke<{ name: string }>('island_scan_workspace', {
        request: name === undefined ? { action: 'nameplate' } : { action: 'nameplate', name },
      });
      setDraft(result.name);
      if (name !== undefined) {
        setMessage(t(result.name ? 'islandMap.plateSaved' : 'islandMap.plateAutomatic'));
      }
    } catch (error) {
      setMessage(t(String(error) === 'InvalidNameplate' ? 'islandMap.plateInvalid' : 'islandMap.plateFailed'));
    } finally {
      setPending(false);
      input.current?.focus();
    }
  }

  const title = t('islandMap.nameplate');
  return <>
    <button aria-haspopup="dialog" title={title} aria-label={title} onClick={() => {
      setDraft('');
      dialog.current?.showModal();
      void sync();
    }}>
      <IdCard /><span className="max-xl:hidden">{title}</span>
    </button>
    <dialog className="atlas-scan-options" aria-labelledby="nameplate-title" ref={dialog}
      onCancel={event => { if (pending) event.preventDefault(); }}>
      <form onSubmit={event => { event.preventDefault(); void sync(draft.trim()); }}>
        <h2 className="font-semibold" id="nameplate-title">{title}</h2>
        <p id="plate-help">{t('islandMap.plateHelp')}</p>
        <label>
          {t('islandMap.plateNickname')}
          <input ref={input} aria-describedby="plate-help" readOnly={pending} autoComplete="off"
            spellCheck={false} value={draft} onChange={event => { setDraft(event.target.value); setMessage(''); }} />
        </label>
        <p role="status">{pending ? t('islandMap.working') : message}</p>
        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" disabled={pending} onClick={() => void sync('')}>{t('islandMap.plateClear')}</button>
          <button type="button" className="ml-auto" disabled={pending} onClick={() => dialog.current?.close()}>{t('islandMap.plateClose')}</button>
          <button type="submit" className="atlas-primary" disabled={pending}>{t('islandMap.save')}</button>
        </div>
      </form>
    </dialog>
  </>;
}
