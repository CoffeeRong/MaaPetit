/** 管理本机的制作预设，载入时与愿望单共用导入弹窗。 */
import { useRef, useState } from 'react';
import { Bookmark, Save } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import type { LivingCatalog } from '@/catalog/livingCatalog';
import { livingSummary } from '@/records/living';
import { DialogFrame } from '@/components/ui/DialogFrame';
import type { CraftImport } from '@/flows/craftImport';
import type { CraftBatch } from '@/records/craftQueue';
import { craftPresets, editCraftPreset } from '@/records/craftQueue/store';
import { useDeviceRecord } from '@/records/device';
import { BatchDialog, useCraftQueueStatus } from './CraftImport';

type Confirm = { name: string; before: CraftBatch; next: CraftBatch | null };

export function CraftPresets({ catalog, saveCurrent = false }: { catalog: LivingCatalog; saveCurrent?: boolean }) {
  const { t } = useTranslation();
  const { locked } = useCraftQueueStatus();
  const [open, setOpen] = useState(false);
  return (
    <>
      {saveCurrent ? (
        <button type="button" className="mp-btn mp-btn-xs" disabled={locked} data-craft-save-current onClick={() => setOpen(true)}>
          <Save className="h-3.5 w-3.5" />{t('craftQueue.saveAs')}
        </button>
      ) : (
        <button type="button" className="mp-btn mp-btn-sm" disabled={locked} data-craft-presets onClick={() => setOpen(true)}>
          <Bookmark className="h-3.5 w-3.5" />{t('craftQueue.presets')}
        </button>
      )}
      {open && <PresetDialog catalog={catalog} saveCurrent={saveCurrent} close={() => setOpen(false)} />}
    </>
  );
}

function PresetDialog({ catalog, saveCurrent, close }: { catalog: LivingCatalog; saveCurrent: boolean; close: () => void }) {
  const nameInput = useRef<HTMLInputElement>(null);
  const { t } = useTranslation();
  const { entries, locked } = useCraftQueueStatus();
  const presets = useDeviceRecord(craftPresets);
  const [source, setSource] = useState<(CraftImport & { title: string }) | null>(null);
  const [name, setName] = useState('');
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const save = (key: string, before: CraftBatch | null, next: CraftBatch | null) => {
    const result = editCraftPreset(key, before, next);
    if (result === 'invalid') toast.info(t('craftQueue.invalidPreset'));
    if (result === 'changed') toast.info(t('craftQueue.importChanged'));
    if (result === 'saved') {
      setName('');
      if (saveCurrent) close();
    }
    setConfirm(null);
  };
  const key = name.trim();
  const exists = Object.prototype.hasOwnProperty.call(presets, key);
  if (source) return <BatchDialog catalog={catalog} source={source} onClose={close} />;
  return (
    <DialogFrame open width={560} title={t(saveCurrent ? 'craftQueue.saveAs' : 'craftQueue.presets')}
      initialFocusRef={saveCurrent && !confirm ? nameInput : undefined} onClose={close} closeLabel={t('common.close')}>
      {confirm ? (
        <div className="space-y-4 text-body">
          <p>{t(confirm.next ? 'craftQueue.updateAsk' : 'craftQueue.deleteAsk', { name: confirm.name })}</p>
          <div className="flex justify-end gap-2">
            <button type="button" className="mp-btn mp-btn-sm" onClick={() => setConfirm(null)}>{t('common.cancel')}</button>
            <button type="button" className="mp-btn mp-btn-sm mp-btn-primary" disabled={locked} data-preset-confirm
              onClick={() => save(confirm.name, confirm.before, confirm.next)}>{t('common.confirm')}</button>
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          {saveCurrent && (
            <p className="text-sm font-semibold text-text-primary" data-preset-current>
              {t('craftQueue.queue')} · {t('handbook.living.wishSummary', livingSummary(entries))}
            </p>
          )}
          <p className="text-caption text-text-secondary">{t('craftQueue.presetHint')}</p>
          <form className="flex flex-wrap items-center gap-2" onSubmit={e => {
            e.preventDefault();
            if (key && entries.length && !exists && !locked) save(key, null, entries);
          }}>
            <input ref={nameInput} type="text" className="mp-input min-w-0 flex-1"
              data-preset-name value={name} maxLength={48} onChange={e => setName(e.target.value)}
              placeholder={t('craftQueue.presetName')} aria-label={t('craftQueue.presetName')} />
            <button type="submit" className="mp-btn mp-btn-sm mp-btn-primary" data-preset-save
              disabled={locked || !key || !entries.length || exists}>{t(saveCurrent ? 'common.save' : 'craftQueue.saveAs')}</button>
          </form>
          {exists && <p className="text-caption text-warning">{t('craftQueue.duplicate')}</p>}
          <ul className="divide-y divide-border/60">
            {Object.entries(presets).map(([title, list]) => (
              <li key={title} className="flex flex-wrap items-center gap-2 py-3">
                <div className="min-w-[120px] flex-1">
                  <p className="break-all text-sm font-semibold text-text-primary">{title}</p>
                  <p className="text-caption text-text-secondary">{t('handbook.living.wishSummary', livingSummary(list))}</p>
                </div>
                {!saveCurrent && (
                  <button type="button" className="mp-btn mp-btn-sm" data-preset-load={title} disabled={locked}
                    onClick={() => setSource({ title, seen: entries, entries: list })}>{t('craftQueue.load')}</button>
                )}
                <button type="button" className="mp-btn mp-btn-sm" disabled={locked || !entries.length} data-preset-update={title}
                  onClick={() => setConfirm({ name: title, before: list, next: entries })}>{t('craftQueue.update')}</button>
                {!saveCurrent && (
                  <button type="button" className="mp-btn mp-btn-sm mp-btn-ghost mp-btn-destructive" disabled={locked} data-preset-delete={title}
                    onClick={() => setConfirm({ name: title, before: list, next: null })}>{t('common.delete')}</button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </DialogFrame>
  );
}
