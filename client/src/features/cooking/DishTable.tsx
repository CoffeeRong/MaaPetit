import { Fragment, useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronRight, LockKeyhole, RotateCcw } from 'lucide-react';
import { useDishShop } from '@/flows/dishShop';
import { dishRows, editDishLevels, type DishLevel, type planDishes } from '@/records/dishShop';
import { recipeById } from '@/catalog/handbookCooking';
import { getRecipeName } from '@/catalog/recipes';
import { Cutoff, fraction, RatioScale, type PolicyControl } from './DishPolicy';
import { HandbookItemIcon } from '@/components/items/HandbookItemIcon';

const columns = ['name', 'energy', 'price', 'ratio', 'sale', 'coins'] as const;
type Column = typeof columns[number];
type Plan = ReturnType<typeof planDishes>;

function range(low: number, high: number, threshold?: number) {
  const format = (n: number) => {
    if (threshold === undefined) return String(n);
    // Never round a sale up to the displayed cutoff.
    const rounded = n.toFixed(2);
    if ((Number(rounded) >= threshold) === (n >= threshold)) return rounded;
    const precise = n.toFixed(3);
    return (Number(precise) >= threshold) === (n >= threshold) ? precise : String(n);
  };
  const start = format(low);
  const end = format(high);
  return start === end ? start : start + ' – ' + end;
}

function Distribution({ levels, control, max }: {
  levels: DishLevel[]; control: PolicyControl; max: number;
}) {
  const threshold = control.mode === 'ratio' ? control.value : undefined;
  const split = useId();
  const partial = levels.filter(level => level.sell > 0 && level.sell < level.owned);
  const x = (ratio: number) => fraction(ratio, max) * 100 + '%';
  return (
    <div className="dish-scale">
      <div className="relative">
        <svg aria-hidden width="100%" height="24" className="overflow-visible">
          <line x1="0" x2="100%" y1="12" y2="12" className="stroke-border" />
          {threshold !== undefined && threshold <= max && (
            <line x1={x(threshold)} x2={x(threshold)} y1="-10" y2="34"
              className="stroke-text-muted" strokeDasharray="2 3" />
          )}
          {partial.length > 0 && (
            <defs>
              <linearGradient id={split}>
                <stop offset="50%" stopColor="var(--color-warning)" />
                <stop offset="50%" stopColor="var(--color-success)" />
              </linearGradient>
            </defs>
          )}
          {levels.map(({ price, ratio, owned, sell }) => (sell === 0 || sell === owned) && (
            <circle key={price} cx={x(ratio)} cy="12" r={Math.min(5, 2 + Math.log2(owned) / 2)}
              className={sell ? 'fill-warning' : 'fill-success'} />
          ))}
          {partial.map(({ price, ratio }) => (
            <circle key={price} cx={x(ratio)} cy="12" r="5" fill={`url(#${split})`} className="stroke-bg-secondary" />
          ))}
        </svg>
        {threshold !== undefined && threshold <= max && !control.disabled && <Cutoff control={control} max={max} />}
      </div>
    </div>
  );
}

function Quantity({ levels, name, disabled, lock }: {
  levels: DishLevel[]; name: string; disabled: boolean; lock?: string;
}) {
  const { t } = useTranslation();
  const edits = useDishShop(state => state.draft.edits);
  const editPlan = useDishShop(state => state.editPlan);
  const [empty, setEmpty] = useState(false);
  const level = levels[0];
  const manual = levels.some(l => l.parts.some(part => edits.has(part.key)));
  const sold = levels.reduce((sum, l) => sum + l.sell, 0);
  const owned = levels.reduce((sum, l) => sum + l.owned, 0);
  const change = (n?: number) => editPlan({ edits: editDishLevels(edits, levels, n) });
  return (
    <div className="inline-flex items-center justify-end gap-1">
      {manual && <button type="button" disabled={disabled} aria-label={t('dishShop.restore')}
        data-mp-tooltip={t('dishShop.restore')} className="grid size-6 place-items-center rounded text-accent hover:bg-bg-hover"
        onClick={e => { e.stopPropagation(); change(); }}>
        <RotateCcw size={14} />
      </button>}
      {lock ? <span tabIndex={0} aria-label={lock} data-mp-tooltip={lock}><LockKeyhole size={14} /></span>
        : levels.length === 1 ? (
          <input type="number" min="0" max={owned} step="1" disabled={disabled}
            aria-label={[name, level.price, t('dishShop.sale')].join(' ')}
            data-mp-tooltip={manual ? t('dishShop.manual') : undefined}
            className={'dish-quantity w-14 rounded-md text-right font-semibold ' +
              (level.sell || manual ? 'text-accent' : 'text-text-muted')}
            value={empty ? '' : level.sell} onFocus={e => e.currentTarget.select()}
            onBlur={() => setEmpty(false)} onChange={e => {
              const raw = e.target.value;
              setEmpty(raw === '');
              change(raw === '' ? undefined : Math.min(owned, Math.max(0, Math.floor(Number(raw)))));
            }} />
        ) : <span className={sold ? 'pr-1 font-semibold text-accent' : 'pr-1 text-text-muted'}>{sold || '—'}</span>}
      <span className="text-text-muted">/</span>
      <span className="min-w-7 text-right">{owned}</span>
    </div>
  );
}

export function DishTable({ plan, baseline, control, protection }: {
  plan: Plan; baseline: Plan; control: PolicyControl; protection: ReadonlyMap<number, string>;
}) {
  const { disabled } = control;
  const threshold = control.mode === 'ratio' ? control.value : undefined;
  const { t, i18n } = useTranslation();
  const [editingOrder, setEditingOrder] = useState<Map<string, number> | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [sort, setSort] = useState<{ column: Column; ascending: boolean }>({ column: 'coins', ascending: false });
  const rows = useMemo(() => dishRows(baseline.groups).map(row => {
    const recipe = recipeById.get(row.dish.name);
    const name = recipe ? getRecipeName(recipe) : row.dish.name;
    const first = row.levels[0];
    const last = row.levels[row.levels.length - 1];
    return { ...row, name, first, last, energy: row.dish.stamina, price: first.price, ratio: last.ratio, sale: row.sell };
  }), [baseline.groups, i18n.language]);
  const max = Math.ceil((baseline.groups[0]?.ratio ?? 1) * 1000) / 1000;
  const projected = plan === baseline ? null : new Map(dishRows(plan.groups).map(row => [row.key, row]));
  const { column, ascending } = sort;
  // Keep the active editor in place even when its count reaches zero.
  const visible = rows.slice().sort((a, b) => {
    if (editingOrder) return editingOrder.get(a.key)! - editingOrder.get(b.key)!;
    const diff = column === 'name' ? a.name.localeCompare(b.name, i18n.language) : a[column] - b[column];
    return (ascending ? diff : -diff) || b.owned - a.owned;
  });
  return (
    <div className="overflow-x-auto @min-[62rem]:overflow-visible rounded-lg bg-bg-elevated/35">
      <table className="mp-table mp-table-compact whitespace-nowrap tabular-nums">
        <thead className="@min-[62rem]:sticky top-[var(--mp-page-inset,0px)] z-10 bg-[var(--color-bg-secondary)]"><tr>
          {columns.map(key => (
            <th key={key} className={key === 'name' ? '' : 'r'}
              aria-sort={key === column ? ascending ? 'ascending' : 'descending' : undefined}>
              <div className="flex items-center justify-between gap-1">
                {key === 'ratio' && <RatioScale control={control} max={max}
                  stamina={plan.stamina - baseline.stamina} coins={plan.coins - baseline.coins} />}
                <button type="button" className={'inline-flex items-center gap-1 hover:text-text-primary ' +
                  (key === 'ratio' ? 'size-6 shrink-0 justify-center' : key === 'name' ? 'grow' : 'grow justify-end')}
                  aria-label={key === 'ratio' ? t('dishShop.lowest') : undefined}
                  data-mp-tooltip={key === 'ratio' ? t('dishShop.lowest') : undefined}
                  onClick={() => setSort({ column: key, ascending: key === column ? !ascending : key === 'name' })}>
                  {key === column && (ascending ? <ArrowUp size={14} /> : <ArrowDown size={14} />)}
                  {key === 'ratio' ? key !== column && <ArrowUpDown size={14} /> : t('dishShop.' + key)}
                  {key === 'sale' && ' / ' + t('dishShop.owned')}
                </button>
              </div>
            </th>
          ))}
        </tr></thead>
        <tbody onFocus={event => {
          if (event.target instanceof HTMLInputElement && !editingOrder) {
            setEditingOrder(new Map(visible.map((row, index) => [row.key, index])));
          }
        }} onBlur={event => {
          if (!event.currentTarget.contains(event.relatedTarget)) setEditingOrder(null);
        }}>
          {visible.map(row => {
            const { key, dish, name, first, last } = row;
            const { levels, coins } = projected?.get(key) ?? row;
            const open = expanded === key;
            const multiple = levels.length > 1;
            const lock = protection.get(dish.slot);
            const toggle = () => setExpanded(open ? null : key);
            const descending = open ? levels.slice().reverse() : [];
            const peak = open ? Math.max(...levels.map(l => l.owned)) : 0;
            return (
              <Fragment key={key}>
                <tr className={open ? 'mp-tr-selected cursor-pointer' : multiple ? 'cursor-pointer' : ''}
                  onClick={multiple ? toggle : undefined}>
                  <td>
                    <div className="flex items-center gap-2 font-medium">
                      {multiple ? <button type="button" aria-expanded={open} aria-label={name}
                        className="grid size-6 place-items-center" onClick={e => { e.stopPropagation(); toggle(); }}>
                        <ChevronRight size={16} className={open ? 'rotate-90' : ''} />
                      </button> : <span className="w-6" />}
                      <HandbookItemIcon name={dish.name} size={32} className="!bg-transparent !p-0" />
                      <span className="min-w-28 max-w-64 whitespace-normal">{name}</span>
                      {dish.perfect && <span className="mp-pill mp-pill-neutral">{t('dishShop.perfect')}</span>}
                      {dish.buff && <span className="mp-pill mp-accent-tint">{t('dishShop.buff')}</span>}
                    </div>
                  </td>
                  <td className="r">{dish.stamina}</td>
                  <td className="r">{range(first.price, last.price)}</td>
                  <td className="r">
                    <div className="pr-7" data-mp-tooltip={t('dishShop.ratio') + '  ' + range(last.ratio, first.ratio, threshold ?? 0)}>
                      <Distribution levels={levels} control={control} max={max} />
                    </div>
                  </td>
                  <td className="r"><Quantity {...{ levels, name, disabled, lock }} /></td>
                  <td className="r font-semibold">{coins ? coins.toLocaleString() : '—'}</td>
                </tr>
                {descending.map((level, index) => {
                  const boundary = threshold !== undefined && index > 0 &&
                    descending[index - 1].ratio < threshold && level.ratio >= threshold;
                  return (
                    <tr key={level.price} className={'bg-bg-secondary/50 text-xs' + (boundary ? ' border-t-2 border-warning' : '')}>
                      <td colSpan={2}>
                        <div className="ml-9 flex items-center gap-3">
                          <span className="w-20 text-right text-text-secondary">{t('dishShop.owned')} {level.owned}</span>
                          <span className="flex-1"><span className="block h-1.5 rounded-full bg-accent/50"
                            style={{ width: (level.owned / peak * 100) + '%' }} /></span>
                        </div>
                      </td>
                      <td className="r">{level.price}</td>
                      <td className="r"><span className="pr-7">{range(level.ratio, level.ratio, threshold ?? 0)}</span></td>
                      <td className="r"><Quantity levels={[level]} {...{ name, disabled, lock }} /></td>
                      <td className="r">{level.sell ? (level.sell * level.price).toLocaleString() : '—'}</td>
                    </tr>
                  );
                })}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
