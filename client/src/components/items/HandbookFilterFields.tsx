import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { Check, ChevronDown, CornerDownRight, Minus } from 'lucide-react';
import { matchesHandbookQuery } from '@/catalog/gameNames';
import {
  menuChoices, replaceRow, rowOf, toggleTag, type Breakdown, type Selection,
} from '@/records/handbookFilters';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { countedOptions, HandbookChoice } from '@/components/ui/HandbookUI';
import { SelectDropdown } from '@/components/ui/SelectDropdown';

export interface Field {
  key: string;
  title: string;
  parent?: string;
  hint?: string;
  optionHint?: (id: string) => string;
  label?: (value: string) => string;
  order?: readonly string[];
  multiple?: boolean;
  /** 独立开关可以跟在分类后，仍按自己的字段筛选。 */
  flag?: boolean | 'category';
  allLabel?: string;
  quickTags?: boolean;
  presets?: readonly { id: string; label: string; include: readonly string[]; count: number }[];
  single?: boolean;
  hideEmpty?: boolean;
  hidden?: boolean;
  /** 未记录可选，但不占一个等级。 */
  ungraded?: string;
}
export interface Controls {
  value: Selection;
  result: Breakdown;
  onChange: (value: Selection, field: string, removing?: boolean) => void;
}
type Props = Controls & { field: Field };
export const handbookFilterChip = 'mp-dex-chip h-[var(--mp-control-sm)] max-w-full gap-1.5 px-2.5';
const countStyle = 'text-caption font-normal tabular-nums text-text-muted';
const optionIds = (field: Field, result: Breakdown) =>
  field.order ?? [...(result.counts[field.key]?.keys() ?? [])];

function visibleIds({ field, result, value }: Props) {
  const ids = optionIds(field, result);
  if (!field.hideEmpty) return ids;
  const { include, exclude } = rowOf(value, field.key);
  return ids.filter(id => result.counts[field.key]?.get(id) || include.includes(id) || exclude.includes(id));
}

/** 先按主项分组。选项总数来自完整候选，搜索、进度或隐藏零项不会改变入口。 */
export function arrangeFields(fields: readonly Field[], result: Breakdown, value: Selection) {
  const visible = fields.filter(f => !f.hidden && (result.counts[f.key] || value.tags[f.key]));
  const status: Field[] = [];
  const categoryFlags: Field[] = [];
  const dropdowns: Field[][] = [];
  const more: Field[] = [];
  for (const field of visible) {
    if (field.parent) continue;
    if (field.flag || field.quickTags) {
      if (field.flag === 'category') categoryFlags.push(field);
      else status.push(field);
      continue;
    }
    const group = [field, ...visible.filter(item => item.parent === field.key)];
    const ids = optionIds(field, result).filter(id => id !== field.ungraded);
    const { options } = menuChoices(value, field.key, ids, field.presets);
    if (options.length + (field.presets?.length ?? 0) > 5) more.push(...group);
    else dropdowns.push(group);
  }
  return { status, categoryFlags, dropdowns, more };
}

export function Rule({ field, value, onChange }: Props) {
  const { t } = useTranslation();
  return <HandbookChoice label={field.title} value={value.together[field.key] ? 'all' : 'any'}
    options={[{ id: 'any', label: t('filters.any') }, { id: 'all', label: t('filters.all') }]}
    onChange={rule => onChange({ ...value, together: { ...value.together, [field.key]: rule === 'all' } }, field.key)} />;
}

export function Tag({ value, result, onChange, field, id, compact }: Props & { id: string; compact?: boolean }) {
  const key = field.key;
  const row = rowOf(value, key);
  const selected = row.include.includes(id);
  const excluded = row.exclude.includes(id);
  const label = field.flag ? field.title : field.label?.(id) ?? id;
  const count = result.counts[key]?.get(id) ?? 0;
  const Mark = excluded ? Minus : selected ? Check : null;
  const apply = (negative: boolean) => onChange(toggleTag(value, key, id, negative, field.single), key);
  const { t } = useTranslation();
  return <button type="button" aria-pressed={selected || excluded} aria-label={excluded ? t('filters.exclude', { label }) : label}
    data-facet={key} data-value={id} data-mp-tooltip={field.optionHint?.(id) ?? (field.flag ? field.hint : undefined)}
    className={clsx(handbookFilterChip, compact && 'min-w-0 grow justify-center !gap-1 !px-1.5', selected && 'active',
      excluded && '!text-red-600 dark:!text-red-300 !border-red-400/50 !bg-red-400/10')}
    onClick={e => apply(e.shiftKey)}
    onContextMenu={e => { e.preventDefault(); apply(true); }}
    onKeyDown={e => {
      if (e.shiftKey && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); apply(true); }
    }}>
    {Mark && !compact && <Mark size={12} />}
    <span className={clsx('truncate', compact && excluded && 'line-through')}>{label}</span>
    <span className={countStyle}>{result.waiting?.length ? '—' : count}</span>
  </button>;
}

export function StatusTags({ divided, ...props }: Props & { divided?: boolean }) {
  const ids = props.field.flag ? ['yes'] : visibleIds(props);
  return ids.map((id, i) => divided && i === 0
    ? <span key={id} className="inline-flex max-w-full items-center gap-3">
        <span aria-hidden className="ml-1 h-4 w-px shrink-0 bg-border" />
        <Tag {...props} id={id} />
      </span>
    : <Tag {...props} id={id} key={id} />);
}

function All({ field, value, result, onChange }: Props) {
  const { t } = useTranslation();
  const category = field.key === 'category';
  return <button type="button" data-clear-filter={field.key} aria-pressed={!value.tags[field.key]}
    className={clsx(handbookFilterChip, !value.tags[field.key] && 'active')}
    onClick={() => onChange(replaceRow(value, field.key), field.key, true)}>
    {field.allLabel ?? t(category ? 'handbook.labels.all' : 'handbook.labels.any')}
    {category && <span className={countStyle}>{result.waiting?.length ? '—' : result.totals.category ?? 0}</span>}
  </button>;
}

export function Categories({ flags, ...props }: Props & { flags: Field[] }) {
  return <div className="flex flex-wrap gap-2" data-handbook-categories>
    <All {...props} />
    {visibleIds(props).map(id => <Tag {...props} key={id} id={id} />)}
    {flags.map((field, index) => <StatusTags key={field.key} {...props} field={field} divided={index === 0} />)}
  </div>;
}

function OptionsDialog({ close, ...props }: Props & { close: () => void }) {
  const { field, value } = props;
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const ids = visibleIds(props);
  const name = (id: string) => field.label?.(id) ?? id;
  const filtered = query ? ids.filter(id => matchesHandbookQuery(query, id, name(id))) : ids;
  const { selected } = menuChoices(value, field.key, ids, field.presets);
  const preset = field.presets?.find(p => p.id === selected);
  return <DialogFrame open onClose={close} title={field.title} closeLabel={t('common.close')}
    description={t('filters.hint')} testId={'filter-options-' + field.key}
    footer={<button type="button" className="mp-btn mp-btn-sm mp-btn-primary" onClick={close}>{t('common.done')}</button>}>
    <div className="flex flex-wrap items-center gap-2 mb-2">
      <All {...props} />
      {field.multiple && <Rule {...props} />}
      {preset && preset.include.length > 1 && <span className="text-caption text-text-secondary">
        {preset.label} = {preset.include.map(name).join(' + ')}
      </span>}
      {ids.length > 12 && <input type="search" className="mp-input mp-control-sm min-w-0 flex-1" aria-label={field.title}
        placeholder={field.title} value={query} onChange={event => setQuery(event.target.value)} />}
    </div>
    <div className="flex flex-wrap gap-2">
      {filtered.map(id => <Tag key={id} {...props} id={id} />)}
      {!filtered.length && <span className="text-caption text-text-muted">{t('handbook.noResults')}</span>}
    </div>
    {field.hint && <p className="mt-2 text-caption text-text-muted">{field.hint}</p>}
  </DialogFrame>;
}

export function MoreRow(props: Props) {
  const { field, value, result } = props;
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const { include, exclude } = rowOf(value, field.key);
  const counts = result.counts[field.key];
  const ids = [...visibleIds(props)].sort((a, b) => (counts?.get(b) ?? 0) - (counts?.get(a) ?? 0));
  const shown = ids.filter((id, i) => i < 6 || include.includes(id) || exclude.includes(id));
  if (!shown.length && !value.tags[field.key]) return null;
  return <div data-filter-row={field.key} className="col-span-full grid grid-cols-subgrid items-start gap-y-1.5">
    <div className="flex items-center gap-1 pt-1 text-body text-text-secondary">
      {field.parent && <CornerDownRight size={14} aria-hidden className="shrink-0 text-text-muted" />}
      {field.title}
    </div>
    <div className="order-last col-span-full flex min-w-0 flex-wrap gap-1.5 @[640px]:order-none @[640px]:col-auto">
      <All {...props} />
      {shown.map(id => <Tag {...props} key={id} id={id} />)}
      {shown.length < ids.length && <button type="button" className="mp-btn mp-btn-sm mp-btn-ghost text-accent" onClick={() => setOpen(true)}>
        {t('filters.more', { count: ids.length })}<ChevronDown size={14} />
      </button>}
    </div>
    <div>{field.multiple && <Rule {...props} />}</div>
    {open && <OptionsDialog {...props} close={() => setOpen(false)} />}
  </div>;
}

export function QuickSelect(props: Props) {
  const { field, result, value, onChange } = props;
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const { key, title, presets = [] } = field;
  const ids = visibleIds(props);
  const name = (id: string) => field.label?.(id) ?? id;
  const { options, selected, pick } = menuChoices(value, key, ids, presets);
  if (!ids.length && !selected) return null;
  const choices = [
    ...presets.map(p => ({ value: p.id, label: p.label, count: p.count,
      description: p.include.length > 1 ? p.include.map(name).join(' + ') : undefined })),
    ...options.map(({ id, value }) => ({ value, label: name(id), count: result.singleCounts[key]?.get(id) ?? 0,
      description: field.optionHint?.(id) })),
  ];
  return <>
    <SelectDropdown ariaLabel={title} triggerLabel={title} value={selected === '*' ? '__edit' : selected}
      minMenuWidth={presets.length ? 204 : 180} align="start" maxMenuHeight={360}
      className="max-w-48" triggerClassName={clsx('mp-control-sm', selected && 'mp-btn-selected')}
      onReselect={id => { if (id === '__edit') setEditing(true); }}
      onChange={id => id === '__edit' ? setEditing(true) : onChange(pick(id), key, !id)}
      options={[
        { value: '', label: t('handbook.labels.any') },
        { value: '__edit', label: t('filters.editSelection') },
        ...(result.waiting?.length ? choices : countedOptions(choices)),
      ]} />
    {editing && <OptionsDialog {...props} close={() => setEditing(false)} />}
  </>;
}
