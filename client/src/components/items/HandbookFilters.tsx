import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { Gift, X } from 'lucide-react';
import { handbookName, matchesHandbookQuery } from '@/catalog/gameNames';
import { neighbors } from '@/catalog/handbookNeighbors';
import { GIFT_REACTIONS, type ReactionTable } from '@/catalog/neighborGifts';
import {
  avoidDislikes, emptySelection, giftField, hasGifts, hasMultiplePositiveGifts, pickedTags, removeTag, replaceRow, rowOf,
  type Selection,
} from '@/records/handbookFilters';
import { HandbookFilterToggle } from '@/components/ui/HandbookUI';
import { undoToast } from '@/components/ui/undoToast';
import {
  arrangeFields, Categories, MoreRow, QuickSelect, Rule, StatusTags, Tag,
  handbookFilterChip, type Controls, type Field,
} from './HandbookFilterFields';

export { handbookFilterChip, type Field };

interface Snapshot {
  value: Selection;
  query: string;
  extra: boolean;
}
interface FilterProps extends Controls {
  fields: readonly Field[];
  category: Field;
  query: string;
  search: ReactNode;
  tools: ReactNode;
  leading?: ReactNode;
  extra?: string;
  /** 足迹等非物品图鉴没有送礼条件。 */
  showGifts?: boolean;
  giftHint?: ReactNode;
  toggleProps?: Record<`data-${string}`, boolean>;
  onRestore: (snapshot: Snapshot) => void;
}

function GiftRows(props: Controls) {
  const { t, i18n } = useTranslation();
  const { value, result, onChange } = props;
  const [query, setQuery] = useState('');
  const title = t('filters.friends');
  const visible = neighbors.filter(n => (result.counts[giftField(n.id)] || value.gifts[n.id]) &&
    (!query.trim() || matchesHandbookQuery(query, ...Object.values(n.names))));
  return <>
    <div className="flex items-center flex-wrap gap-2" data-neighbor-filter>
      <input type="search" className="mp-input mp-control-sm w-40 max-w-full" placeholder={t('filters.findFriend')}
        aria-label={t('filters.findFriend')} value={query} onChange={e => setQuery(e.target.value)} />
      <span className="text-body">{title}</span>
      <Rule {...props} field={{ key: 'gifts', title }} />
      {hasGifts(value) && <button type="button" className="mp-btn mp-btn-sm mp-btn-ghost ml-auto"
        onClick={() => onChange(replaceRow(value, 'gifts'), 'gifts')}>{t('filters.clearGifts')}</button>}
    </div>
    <p className="text-caption text-text-secondary">{t('filters.sameFriend')}</p>
    <div className="grid max-h-64 overflow-y-auto grid-cols-[repeat(auto-fill,minmax(min(100%,18rem),1fr))] gap-x-4 gap-y-2">
      {visible.map(n => {
        const key = giftField(n.id);
        const name = handbookName(n.names, i18n.resolvedLanguage ?? i18n.language);
        return <div key={key} role="group" aria-label={name} className="flex items-center gap-2 border-t border-border/60 pt-2">
          <span className="w-[4em] shrink-0 text-body font-medium break-words">{name}</span>
          <div className="flex min-w-0 flex-1 flex-wrap gap-1">
            {GIFT_REACTIONS.map(id => <Tag key={id} id={id} compact field={{ key, title: name, label: v => t('handbook.' + v) }} {...props} />)}
          </div>
        </div>;
      })}
      {!visible.length && <span className="text-caption text-text-muted">{t('handbook.noResults')}</span>}
    </div>
    {result.conflicts > 0 && <div className="text-caption text-amber-600 dark:text-amber-300">
      {t('filters.conflicts', { count: result.conflicts })}
      <button type="button" className="mp-btn mp-btn-xs mp-btn-ghost ml-2" onClick={() => onChange(avoidDislikes(value), 'gifts')}>
        {t('filters.avoid')}
      </button>
    </div>}
  </>;
}

function Selected({ value, query, extra, category, fields, onChange, onRestore }: FilterProps) {
  const { t, i18n } = useTranslation();
  const dismiss = useRef(() => {});
  const restore = useRef(onRestore);
  restore.current = onRestore;
  useEffect(() => () => dismiss.current(), []);
  const snapshot = { value, query, extra: !!extra };
  const change = (apply: () => void, message: string) => {
    dismiss.current();
    apply();
    dismiss.current = undoToast(message, () => restore.current(snapshot), t);
  };
  const chip = (key: string, id: string, label: string, remove: () => void, negative = false, rule?: string) =>
    <button type="button" key={key + ':' + id} data-remove-filter={key} data-value={id}
      aria-label={t('filters.remove', { label })} title={label}
      className={clsx(handbookFilterChip, negative ? '!text-red-600 dark:!text-red-300 !border-red-400/50 !bg-red-400/10' : 'active')}
      onClick={() => change(remove, t('filters.removed', { label }))}>
      {rule && <span className="text-caption">{rule}</span>}
      <span className="truncate">{label}</span><X size={12} className="shrink-0" />
    </button>;
  const giftFields = neighbors.filter(n => value.gifts[n.id]).map(n => ({
    key: giftField(n.id), title: handbookName(n.names, i18n.resolvedLanguage ?? i18n.language),
    label: (id: string) => t('handbook.' + id),
  }));
  const chips: ReactNode[] = [];
  if (query.trim()) chips.push(chip('query', query, t('filters.search', { query }), () => onRestore({ ...snapshot, query: '' })));
  if (extra) chips.push(chip('now', 'now', extra, () => onRestore({ ...snapshot, extra: false })));
  const showGiftRule = hasMultiplePositiveGifts(value);
  let giftRuleShown = false;
  const allFields: Field[] = [category, ...fields, ...giftFields];
  for (const field of allFields) {
    const key = field.key;
    const tags = pickedTags(value, key, field.presets);
    const gifts = key.startsWith('gift:');
    for (const tag of tags) {
      const preset = tag.preset && field.presets?.find(p => p.id === tag.id);
      const name = preset ? preset.label : field.label?.(tag.id) ?? tag.id;
      const label = field.flag ? field.title : preset || field.quickTags || field === category ? name : field.title + ' · ' + name;
      const rule = tag.negative ? undefined : gifts ? showGiftRule && !giftRuleShown && 'gifts'
        : field.multiple && tag === tags[0] && rowOf(value, key).include.length > 1 && key;
      if (rule === 'gifts') giftRuleShown = true;
      chips.push(chip(key, tag.id, tag.negative ? t('filters.exclude', { label }) : label,
        () => onChange(removeTag(value, tag), key, true), tag.negative,
        rule ? t(value.together[rule] ? 'filters.all' : 'filters.any') : undefined));
    }
  }
  if (!chips.length) return null;
  return <div className="flex flex-wrap items-center gap-1.5" data-selected-filters>
    <span className="text-caption text-text-secondary">{t('filters.selected')}</span>
    {chips}
    <button type="button" data-clear-filters className="mp-btn mp-btn-sm mp-btn-ghost ml-auto"
      onClick={() => change(() => onRestore({ value: emptySelection(), query: '', extra: false }), t('filters.cleared'))}>
      {t('filters.clear')}
    </button>
  </div>;
}

/** 面板开关只影响布局。筛选、撤销和联动都使用页面提供的同一份选择。 */
export function HandbookFilters(props: FilterProps) {
  const { t } = useTranslation();
  const { value, result, onChange, fields, category } = props;
  const controls = { value, result, onChange };
  const [panel, setPanel] = useState<'more' | 'gifts' | null>(null);
  const { status, categoryFlags, dropdowns, more } = arrangeFields(fields, result, value);
  const moreCount = more.filter(field => value.tags[field.key]).length;
  const giftCount = Object.keys(value.gifts).length;
  const gifts = panel === 'gifts';
  return <>
    <div className="flex flex-wrap items-center gap-2" data-handbook-toolbar>
      {props.search}
      {!!more.length && <HandbookFilterToggle {...props.toggleProps} open={panel === 'more'} label={t('filters.moreFilters')}
        count={moreCount} onToggle={() => setPanel(panel === 'more' ? null : 'more')} />}
      {props.showGifts !== false && <button type="button" data-handbook-gifts-toggle aria-expanded={gifts}
        className={clsx('mp-btn mp-btn-sm', gifts && 'mp-btn-selected')} onClick={() => setPanel(gifts ? null : 'gifts')}>
        <Gift size={14} />{t('filters.gifts')}{giftCount > 0 && <span className="text-accent">{giftCount}</span>}
      </button>}
      {props.tools}
    </div>
    <Categories {...controls} flags={categoryFlags} field={{ hideEmpty: true, ...category, single: true }} />
    <div className="flex flex-wrap items-center gap-2 empty:hidden" data-handbook-status>
      {props.leading}
      {status.map((field, i) => <StatusTags key={field.key} {...controls} field={field}
        divided={i === 0 ? !!props.leading : !!(field.quickTags || status[i - 1].quickTags)} />)}
    </div>
    <div className="flex flex-wrap items-center gap-2 empty:hidden" data-handbook-dropdowns>
      {dropdowns.map(group => <div key={group[0].key} className="inline-flex flex-wrap items-center max-w-full gap-2"
        data-filter-group={group[0].key}>
        {group.map(field => <QuickSelect key={field.key} {...controls} field={field} />)}
      </div>)}
    </div>
    {panel && (gifts || more.length > 0) && <section className="@container bg-bg-elevated rounded-lg border border-border p-3 space-y-2.5"
      data-advanced-filters={!gifts || undefined} data-gift-filters={gifts || undefined}>
      <div className="flex items-center gap-2">
        <strong className="text-body">{t(gifts ? 'filters.gifts' : 'filters.moreFilters')}</strong>
        <span className="ml-auto text-caption text-text-secondary">{t('filters.hint')}</span>
        <button className="mp-btn mp-btn-sm mp-btn-ghost shrink-0" type="button" aria-label={t('filters.less')} onClick={() => setPanel(null)}>
          <X size={14} />
        </button>
      </div>
      {gifts ? <><GiftRows {...controls} />{props.giftHint}</> :
        <div className="grid grid-cols-[minmax(0,1fr)_auto] @[640px]:grid-cols-[fit-content(8em)_minmax(0,1fr)_auto] gap-x-3 gap-y-2">
          {more.map(field => <MoreRow key={field.key} field={field} {...controls} />)}
        </div>}
    </section>}
    <Selected {...props} />
    {!!result.waiting?.length && <p role="status" className="text-caption text-text-secondary" data-filter-waiting>
      {t('filters.waiting', { fields: result.waiting.map(key => fields.find(f => f.key === key)?.title).join(' · ') })}
    </p>}
  </>;
}

export function GiftMatches({ selection, gifts }: { selection: Selection; gifts: ReactionTable }) {
  const { t, i18n } = useTranslation();
  if (!hasGifts(selection)) return null;
  const labels = neighbors.filter(n => selection.gifts[n.id]).map(n => {
    const reactions = gifts[n.id];
    return handbookName(n.names, i18n.resolvedLanguage ?? i18n.language) + ' · ' +
      (reactions?.map(r => t('handbook.' + r)).join(' / ') ?? t('filters.unmatched'));
  });
  return <span className="min-w-0 text-caption text-accent whitespace-normal line-clamp-2" title={labels.join(' · ')}>{labels.join('　')}</span>;
}
