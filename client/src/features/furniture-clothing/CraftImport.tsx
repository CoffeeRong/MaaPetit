/** 从愿望单或预设导入。选择、件数草稿只在弹窗内保留，关闭即丢弃。 */
import { useMemo, useState } from 'react';
import { Heart } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { livingItemName, type LivingCatalog } from '@/catalog/livingCatalog';
import { CheckboxMark } from '@/components/ui/TriStateCheckbox';
import { livingSummary } from '@/records/living';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { importCrafts, prepareWishImport, type CraftImport } from '@/flows/craftImport';
import { useCraftRun } from '@/flows/craftQueue';
import {
  craftWishes, fitsCraftQueue, MAX_CRAFT_COUNT, MAX_CRAFT_KINDS, sameCrafts, setCraftCount,
} from '@/records/craftQueue';
import { useCraftQueueStore } from '@/records/craftQueue/store';
import { useWishlistStore } from '@/records/wishlist/store';
import { countText } from '@/utils/uiText';
import { LivingQuantity } from './LivingList';

type Source = CraftImport & { title: string };

export function useCraftQueueStatus() {
  const entries = useCraftQueueStore(state => state.entries);
  const unsettled = useCraftQueueStore(state => state.unsettled);
  const busy = useCraftRun(state => state.busy);
  return { entries, locked: busy || !!unsettled };
}

export function WishImport({ catalog, onImported }: { catalog: LivingCatalog; onImported?: () => void }) {
  const { t } = useTranslation();
  const { locked } = useCraftQueueStatus();
  const wish = useWishlistStore(state => state.record);
  const all = useMemo(() => wish && craftWishes(catalog, wish.wishes), [catalog, wish]);
  const [source, setSource] = useState<Source | null>(null);
  // 当前账号切走时丢弃草稿，即使切回来也要重新取数。
  if (source && source.account !== wish?.accountKey) setSource(null);
  const open = () => {
    if (wish && all?.length && !locked) {
      setSource({ ...prepareWishImport(wish.accountKey, all), title: t('craftQueue.importWishes') });
    }
  };
  return (
    <>
      <button type="button" className="mp-btn mp-btn-sm" disabled={locked || !all?.length}
        onClick={open} data-craft-from-wishes>
        <Heart className="h-3.5 w-3.5 shrink-0" />
        {onImported ? t('craftQueue.sendWishes') : t('craftQueue.fromWishlist', { kinds: countText(all?.length ?? null) })}
      </button>
      {source && (
        <BatchDialog catalog={catalog} source={source} onClose={() => setSource(null)} onImported={onImported} />
      )}
    </>
  );
}

export function BatchDialog({ catalog, source, onClose, onImported }: {
  catalog: LivingCatalog;
  source: Source;
  onClose: () => void;
  onImported?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const { entries, locked } = useCraftQueueStatus();
  const { seen, missing } = source;
  // 切换扣库存时保留两种模式下各自填写的件数。取消勾选再选回也保留。
  const [deduct, setDeduct] = useState(missing !== undefined);
  const [full, setFull] = useState(source.entries);
  const [shortfall, setShortfall] = useState(missing ?? []);
  const setRows = deduct ? setShortfall : setFull;
  const [omit, setOmit] = useState<ReadonlySet<string>>(new Set());
  const [pending, setPending] = useState(false);
  const rows = deduct ? shortfall : full;
  const selected = rows.filter(({ id }) => !omit.has(id));
  const fits = fitsCraftQueue(seen, selected);
  const changed = !sameCrafts(entries, seen);
  const blocked = pending || locked || changed || !selected.length || !fitsCraftQueue([], selected);
  const apply = async (replace: boolean) => {
    setPending(true);
    if (await importCrafts(source, selected, replace)) {
      onClose();
      onImported?.();
    } else {
      setPending(false);
      toast.info(t('craftQueue.importChanged'));
    }
  };
  return (
    <DialogFrame open width={560} title={source.title} onClose={onClose} closeLabel={t('common.close')} busy={pending}
      footer={(
        <>
          <button type="button" className="mp-btn mp-btn-sm" onClick={onClose} disabled={pending} data-craft-cancel>{t('common.cancel')}</button>
          {seen.length > 0 && (
            <button type="button" className="mp-btn mp-btn-sm mp-btn-destructive" disabled={blocked}
              data-craft-replace onClick={() => void apply(true)}>{t('craftQueue.replace')}</button>
          )}
          <button type="button" className="mp-btn mp-btn-sm mp-btn-primary" disabled={blocked || !fits}
            data-craft-merge onClick={() => void apply(false)}>{t(seen.length ? 'craftQueue.merge' : 'craftQueue.load')}</button>
        </>
      )}>
      <div className="space-y-3 text-body text-text-primary">
        {missing && (
          <button type="button" role="checkbox" aria-checked={deduct} disabled={pending} data-craft-deduct
            className="flex items-center gap-2 text-left" onClick={() => setDeduct(value => !value)}>
            <CheckboxMark state={deduct ? 'on' : 'off'} />
            {t('craftQueue.deduct')}
          </button>
        )}
        {deduct && !rows.length && (
          <p role="status" className="text-text-secondary" data-craft-covered>{t('craftQueue.covered')}</p>
        )}
        <div className="flex items-center justify-between gap-2">
          <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1 tabular-nums">
            <strong data-craft-selected>
              {t('craftQueue.importSelection')} {t('handbook.living.wishSummary', livingSummary(selected))}
            </strong>
            {entries.length > 0 && (
              <span className="text-caption text-text-secondary" data-craft-current>
                {t('craftQueue.currentQueue')} {t('handbook.living.wishSummary', livingSummary(entries))}
              </span>
            )}
          </div>
          <button type="button" className="mp-btn mp-btn-xs" disabled={pending || !rows.length}
            onClick={() => setOmit(selected.length ? new Set(rows.map(row => row.id)) : new Set())}>
            {t(selected.length ? 'craftQueue.unselect' : 'craftQueue.selectAll')}
          </button>
        </div>
        <ul className="max-h-[40vh] divide-y divide-border/60 overflow-auto">
          {rows.map(({ id, count }) => {
            const item = catalog.byId.get(id);
            const name = item ? livingItemName(item, i18n.resolvedLanguage ?? i18n.language) : id;
            const checked = !omit.has(id);
            return (
              <li key={id} className="flex flex-wrap items-center gap-2 py-1" data-craft-import-row={id}>
                <button type="button" className="flex min-w-[110px] flex-1 items-center gap-2 rounded px-2 py-2 text-left hover:bg-bg-hover"
                  role="checkbox" aria-checked={checked} disabled={pending} data-craft-pick={id} onClick={() => {
                    const next = new Set(omit);
                    if (next.has(id)) next.delete(id);
                    else next.add(id);
                    setOmit(next);
                  }}>
                  <CheckboxMark state={checked ? 'on' : 'off'} />
                  <span className="break-words">{name}</span>
                </button>
                {source.account !== undefined ? (
                  <div className="ml-auto inline-flex shrink-0 items-center gap-1">
                    <LivingQuantity name={name} label={t('craftQueue.howMany')} count={count} max={MAX_CRAFT_COUNT}
                      disabled={!checked || pending} onChange={next => setRows(previous => setCraftCount(previous, id, next))} />
                  </div>
                ) : <span className="ml-auto tabular-nums">×{count}</span>}
              </li>
            );
          })}
        </ul>
        {seen.length > 0 && <p className="text-caption text-text-secondary">{t('craftQueue.mergeNote')}</p>}
        {!fits && <p className="text-caption text-warning">{t('craftQueue.full', { count: MAX_CRAFT_KINDS })}</p>}
        {changed && <p className="text-caption text-warning">{t('craftQueue.importChanged')}</p>}
      </div>
    </DialogFrame>
  );
}
