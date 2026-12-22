/**
 * 自动做菜的方案编辑组件：选菜加入清单、每道菜的份数、轮数提示、每格食材、上下移和删除，
 * 以及「单独保留」（每种食材每个星级留几个，或者全部保留）。都是受控组件（value + onChange），
 * 工作台「自动做菜」页签用 store 驱动，自动流里「自动做菜（重构版）」的「菜谱清单」「单独保留」选项用选项值驱动，
 * 两边外观和能设的内容一样。
 *
 * 有库存记录时显示「库存约够 N 份」、每种食材每个星级的库存和还能用几个；inventory 为 null 时显示「没有库存记录」，不估算。
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import { ArrowDown, ArrowUp, ChevronDown, Plus, Trash2, X } from 'lucide-react';
import { HandbookItemIcon } from './handbook/HandbookItemIcon';
import { SearchInput } from './ui/SearchInput';
import { SelectDropdown } from './ui/SelectDropdown';
import { CookingSlotIngredients } from './CookingSlotIngredients';
import { useProficiencyLabel } from './CookingRecipeStatus';
import type { CuisineInventory } from '@/services/cuisineRecordService';
import {
  AUTO_COOK_CATEGORIES,
  AUTO_COOK_MAX_DISHES,
  AUTO_COOK_MAX_PORTIONS,
  NO_STAR_LEVEL,
  addPlanEntry,
  addReserve,
  chosenMaterials,
  estimateServings,
  explorable,
  materialShortages,
  movePlanEntry,
  needsUnlock,
  recipeRounds,
  removePlanEntry,
  removeReserve,
  parseReserveCount,
  reserveLevels,
  reserveStars,
  reserveStock,
  setPlanMaterial,
  setPlanPortions,
  setReserveLevel,
  slotCandidates,
  slotMaterials,
  isLegacyReserve,
  totalStock,
  usableStock,
  type AutoCookPlanEntry,
  type SlotMaterials,
  type ReserveLevel,
  type ReserveValue,
  type StockLimits,
} from '@/utils/cookingAutoCookPlan';
import { cookingItems } from '@/utils/handbookCooking';
import { localizedItemName } from '@/utils/handbook';
import { CUISINE_RECIPES, getCategoryLabel, getRecipeName, getSlotLabel, type CuisineRecipe, type DishCategoryId } from '@/utils/cuisineRecipes';
import type { RecipeStatusInfo } from '@/utils/cuisineRecipeStatus';

const recipeById = new Map(CUISINE_RECIPES.map((recipe) => [recipe.id, recipe]));

/** 解锁和熟练度。菜谱列表外的菜（什锦类）没有这两项，写「不适用」会被看成做不了，所以不写 */
const hasStatus = (info: RecipeStatusInfo | undefined) => info !== undefined && info.status !== 'na';

function StatusText({ info }: { info: RecipeStatusInfo | undefined }) {
  const { t } = useTranslation();
  const tierLabel = useProficiencyLabel();
  if (!info || !hasStatus(info)) return null;
  const text =
    info.status === 'unlocked'
      ? info.proficiency !== null
        ? tierLabel(info.proficiency)
        : t('cookingWorkbench.statusUnlocked')
      : t(info.status === 'locked' ? 'cookingWorkbench.statusLocked' : 'cookingWorkbench.statusUnknown');
  return <span className={clsx(info.status === 'locked' && 'text-warning')}>{text}</span>;
}

/** 食材名，按界面语言 */
function useItemName() {
  const { i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? i18n.language;
  return (id: string) => {
    const item = cookingItems[id];
    return item ? localizedItemName(item.name, item.enName, language) : id;
  };
}

/** 选菜：点开就是按分类排好的下拉列表，打字可以筛选；已解锁的排前面。只列菜谱列表里有分页签的菜 */
export function AutoCookAddRecipe({
  entries,
  statusById,
  onChange,
  disabled = false,
  only,
  categories = AUTO_COOK_CATEGORIES,
  onUnlearned,
  collected,
}: {
  entries: readonly AutoCookPlanEntry[];
  statusById: Map<string, RecipeStatusInfo>;
  onChange: (entries: AutoCookPlanEntry[]) => void;
  disabled?: boolean;
  /** 只列这些菜（自动探索：还没学会、自由烹饪放得下的菜） */
  only?: (recipe: CuisineRecipe) => boolean;
  /** 下拉列表里的分类（自动探索多一个自由烹饪） */
  categories?: readonly DishCategoryId[];
  /**
   * 自动做菜会跳过没学会的菜。给了这个时（工作台页签），点记录为未学会的菜交给它（弹窗问要不要先探索）；
   * 不给时（任务选项）照常加入，标出会被跳过。
   */
  onUnlearned?: (recipeId: string) => void;
  /** 图鉴已收集的菜（自由烹饪专属的菜没收集就是没学会）；不给或 null 时不知道 */
  collected?: ReadonlySet<string> | null;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const planned = useMemo(() => new Set(entries.map((entry) => entry.recipe)), [entries]);
  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const rank = (recipe: CuisineRecipe) => (statusById.get(recipe.id)?.status === 'unlocked' ? 0 : 1);
    const matches = CUISINE_RECIPES.filter(
      (recipe) =>
        categories.includes(recipe.category) &&
        (!only || only(recipe)) &&
        !planned.has(recipe.id) &&
        (!needle || recipe.name.toLowerCase().includes(needle) || getRecipeName(recipe).toLowerCase().includes(needle)),
    );
    return categories.map((category) => ({
      category,
      recipes: matches.filter((recipe) => recipe.category === category).sort((a, b) => rank(a) - rank(b)),
    })).filter((group) => group.recipes.length > 0);
  }, [query, statusById, planned, only, categories]);
  const full = planned.size >= AUTO_COOK_MAX_DISHES;
  const blocked = full || disabled;
  // A click outside closes the list. Focus alone cannot tell: a result clicked away from the
  // list leaves focus on the page, and no blur follows.
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (!box.current?.contains(event.target as Node | null)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [open]);
  // The buttons inside keep the focus on the search box, so leaving it with Tab still closes the list.
  const keepFocus = (event: { preventDefault: () => void }) => event.preventDefault();

  return (
    <div
      ref={box}
      className="relative w-full sm:w-[300px]"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false);
      }}
    >
      <div className="flex items-center gap-1">
        <SearchInput
          className="min-w-0 flex-1"
          type="text"
          value={query}
          disabled={blocked}
          onFocus={() => setOpen(true)}
          onChange={(value) => {
            setQuery(value);
            setOpen(true);
          }}
          onKeyDown={(event) => {
            if (event.key === 'Escape') setOpen(false);
          }}
          placeholder={full ? t('cookingWorkbench.autoCookFull', { count: AUTO_COOK_MAX_DISHES }) : t('cookingWorkbench.autoCookAdd')}
          clear={{ label: t('cookingWorkbench.clearSearch'), onClick: () => setQuery('') }}
          data-autocook-search
        />
        <button
          type="button"
          disabled={blocked}
          onMouseDown={keepFocus}
          onClick={() => setOpen((value) => !value)}
          aria-label={t('cookingWorkbench.autoCookBrowse')}
          aria-expanded={open}
          data-mp-tooltip=""
          className="mp-icon-btn"
          data-autocook-browse
        >
          <ChevronDown className={clsx('h-4 w-4 transition-transform', open && 'rotate-180')} />
        </button>
      </div>
      {open && !blocked && (
        <div className="absolute left-0 right-0 top-9 z-20 max-h-[360px] overflow-auto rounded-md border border-border bg-bg-elevated py-1 shadow-lg">
          {groups.length === 0 && <p className="px-3 py-2 text-xs text-text-secondary">{t('cookingWorkbench.noMatch')}</p>}
          {groups.map((group) => (
            <div key={group.category}>
              <div className="sticky top-0 bg-bg-elevated px-2.5 pb-0.5 pt-1.5 text-caption font-semibold text-text-muted">
                {getCategoryLabel(group.category)}
                <span className="ml-1 tabular-nums opacity-75">{group.recipes.length}</span>
              </div>
              {group.recipes.map((recipe) => {
                const info = statusById.get(recipe.id);
                // The agent skips a dish the game has not learned: ask first where there is 自动探索.
                const unlearned = !only && needsUnlock(info, recipe, collected ? collected.has(recipe.id) : null);
                const ask = unlearned && onUnlearned !== undefined;
                return (
                  <button
                    key={recipe.id}
                    type="button"
                    onMouseDown={keepFocus}
                    onClick={() => {
                      if (ask) {
                        setOpen(false);
                        onUnlearned(recipe.id);
                      } else onChange(addPlanEntry(entries, recipe.id));
                      setQuery('');
                    }}
                    className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left text-xs hover:bg-bg-hover"
                    data-autocook-result={recipe.id}
                    data-autocook-unlearned={unlearned ? (ask ? 'ask' : 'skip') : undefined}
                  >
                    <HandbookItemIcon name={recipe.name} size={22} />
                    <span className="min-w-0 flex-1 truncate font-semibold text-text-primary">{getRecipeName(recipe)}</span>
                    <span className="shrink-0 text-caption text-text-secondary">
                      {info?.status === 'na' ? !unlearned && getCategoryLabel(recipe.category) : <StatusText info={info} />}
                      {unlearned && (
                        <span className={clsx('text-warning', hasStatus(info) && 'ml-1')}>
                          {hasStatus(info) && '· '}
                          {t(ask ? 'cookingWorkbench.autoCookUnlearned' : 'cookingWorkbench.autoCookUnlearnedSkip')}
                        </span>
                      )}
                    </span>
                    <Plus className="h-3.5 w-3.5 shrink-0 text-accent" />
                  </button>
                );
              })}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * 每个槽位用什么食材：默认交给游戏自动放（自由烹饪专属的菜由智能体选范围内最便宜的），
 * 也可以指定一种或几种（按可用数量从多到少排）
 */
function SlotIngredientRow({ recipe, entry, inventory, limits, onSet, disabled }: {
  recipe: CuisineRecipe;
  entry: AutoCookPlanEntry;
  inventory: CuisineInventory | null;
  limits: StockLimits;
  onSet: (slot: number, material: SlotMaterials) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const itemName = useItemName();
  const slots = slotCandidates(recipe);
  if (!slots.length) return null;
  const stock = (id: string) => usableStock(inventory, id, limits);
  const shortages = inventory ? materialShortages(entry, stock) : [];
  return (
    <div className="flex basis-full flex-wrap items-center gap-x-2 gap-y-1 pl-[54px] text-caption text-text-secondary">
      {slots.map((candidates, slot) => {
        const ingredient = recipe.ingredients[slot];
        const label = ingredient ? getSlotLabel(ingredient) : `${slot + 1}`;
        const options = [...candidates]
          .sort((a, b) => stock(b) - stock(a))
          .map((id) => ({ id, name: itemName(id), stock: inventory ? stock(id) : undefined }));
        return (
          <span key={slot} className="inline-flex items-center gap-1" data-autocook-slot={slot}>
            <span className="text-text-muted">{label}</span>
            <CookingSlotIngredients
              value={chosenMaterials(entry.materials[slot])}
              options={options}
              autoLabel={t(recipe.category === 'free' ? 'cookingWorkbench.autoCookMaterialCheapest' : 'cookingWorkbench.autoCookMaterialAuto')}
              onChange={(ids) => onSet(slot, slotMaterials(ids))}
              ariaLabel={t('cookingWorkbench.autoCookMaterial', { slot: label })}
              disabled={disabled}
            />
          </span>
        );
      })}
      {shortages.map((short) => (
        <span key={short.ids.join()} className="basis-full text-warning" data-autocook-short={short.ids.join()}>
          {t('cookingWorkbench.autoCookMaterialShort', {
            name: short.ids.length === 1
              ? itemName(short.ids[0])
              : t('cookingWorkbench.autoCookMaterialGroup', { name: itemName(short.ids[0]), count: short.ids.length }),
            have: short.have,
            need: short.need,
          })}
        </span>
      ))}
    </div>
  );
}

/** 清单里的菜：份数、轮数、库存估算、每格食材、上下移、删除；没学会的菜提示会被跳过 */
export function AutoCookPlanList({
  entries,
  statusById,
  inventory,
  limits,
  onChange,
  emptyText,
  showStockUnknown = true,
  disabled = false,
  explore = false,
  onExplore,
  collected,
}: {
  entries: readonly AutoCookPlanEntry[];
  statusById: Map<string, RecipeStatusInfo>;
  inventory: CuisineInventory | null;
  limits: StockLimits;
  onChange: (entries: AutoCookPlanEntry[]) => void;
  emptyText: string;
  /** 估算不出份数时（没有库存记录或没有槽位资料）显示「没有库存记录」；false 时什么都不显示 */
  showStockUnknown?: boolean;
  disabled?: boolean;
  /** 自动探索的清单：每道菜都只探索，不显示份数 */
  explore?: boolean;
  /** 自动做菜里记录为未学会的菜：给了这个时旁边放「+自动探索」（工作台页签） */
  onExplore?: (recipeId: string) => void;
  /** 图鉴已收集的菜（自由烹饪专属的菜没收集就是没学会）；不给或 null 时不知道 */
  collected?: ReadonlySet<string> | null;
}) {
  const { t } = useTranslation();
  // The estimate only changes with the dishes, their chosen ingredients, the ranges and the record;
  // the option editor parses its value again on every render, so go by what they hold.
  const dishesKey = entries.map((entry) => `${entry.recipe}:${JSON.stringify(entry.materials)}`).join('|');
  const limitsKey = JSON.stringify([limits.maxQuality ?? null, limits.maxStars ?? null, limits.reserve ?? {}]);
  const servingsByRecipe = useMemo(() => {
    const servings = new Map<string, number | null>();
    for (const entry of entries) {
      const recipe = recipeById.get(entry.recipe);
      if (recipe) servings.set(entry.recipe, estimateServings(recipe, inventory, limits, entry.materials));
    }
    return servings;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by content, see above
  }, [dishesKey, limitsKey, inventory]);
  if (entries.length === 0) {
    return <p className="py-8 text-center text-xs text-text-secondary">{emptyText}</p>;
  }
  return (
    <ol className="space-y-1.5">
      {entries.map((entry, index) => {
        const recipe = recipeById.get(entry.recipe);
        if (!recipe) return null;
        const info = statusById.get(recipe.id);
        const servings = servingsByRecipe.get(entry.recipe) ?? null;
        const rounds = recipeRounds(recipe, entry.portions);
        const isCollected = collected ? collected.has(recipe.id) : null;
        const short = servings !== null && (servings === 0 || (entry.portions > 0 && servings < entry.portions));
        // The agent skips a dish the game has not learned; exploring it is the 自动探索 tab's job.
        const unlearned = !explore && needsUnlock(info, recipe, isCollected);
        return (
          <li
            key={entry.recipe}
            className="mp-surface flex flex-wrap items-center gap-x-3 gap-y-1.5 px-2.5 py-2"
            data-autocook-entry={entry.recipe}
          >
            <span className="w-5 shrink-0 text-center text-xs tabular-nums text-text-muted">{index + 1}</span>
            <HandbookItemIcon name={recipe.name} size={30} />
            <div className="min-w-[140px] flex-1">
              <div className="truncate text-body font-semibold text-text-primary">{getRecipeName(recipe)}</div>
              <div className="truncate text-caption text-text-secondary">
                {getCategoryLabel(recipe.category)}
                {hasStatus(info) && <> · <StatusText info={info} /></>}
              </div>
            </div>
            {unlearned && (
              <span className="inline-flex shrink-0 items-center gap-1.5 text-caption text-warning" data-autocook-unlearned={entry.recipe}>
                {t('cookingWorkbench.autoCookUnlearnedSkip')}
                {onExplore && explorable(info, recipe, isCollected) && (
                  <button
                    type="button"
                    onClick={() => onExplore(entry.recipe)}
                    disabled={disabled}
                    className="mp-btn mp-btn-xs"
                  >
                    {t('cookingWorkbench.planAddExplore')}
                  </button>
                )}
              </span>
            )}
            {(servings !== null || showStockUnknown) && (
              <div className={clsx('shrink-0 text-caption tabular-nums', short ? 'text-warning' : 'text-text-secondary')}>
                {servings === null
                  ? t('cookingWorkbench.autoCookStockUnknown')
                  : t('cookingWorkbench.autoCookStock', { count: servings })}
              </div>
            )}
            {!explore && <label
              className="inline-flex min-w-[170px] shrink-0 items-center gap-1 text-caption text-text-secondary"
              data-mp-tooltip={t('cookingWorkbench.autoCookPortionsHint')}
            >
              <input
                type="number"
                min={0}
                max={AUTO_COOK_MAX_PORTIONS}
                value={entry.portions}
                disabled={disabled}
                onChange={(event) => onChange(setPlanPortions(entries, entry.recipe, Number(event.target.value)))}
                className="mp-input mp-control-xs w-16 text-right tabular-nums"
                aria-label={t('cookingWorkbench.autoCookPortions')}
                data-autocook-portions={entry.recipe}
              />
              <span className="whitespace-nowrap">
                {rounds !== null
                  ? t('cookingWorkbench.autoCookPortionsUnit', { rounds })
                  : t('cookingWorkbench.autoCookPortionsAll')}
              </span>
            </label>}
            <div className="flex shrink-0 items-center gap-0.5">
              <button type="button" onClick={() => onChange(movePlanEntry(entries, entry.recipe, -1))} disabled={disabled || index === 0}
                className="rounded-xs p-1 text-text-muted hover:bg-bg-hover hover:text-text-primary disabled:opacity-30" aria-label={t('cookingWorkbench.autoCookMoveUp')}
                data-autocook-up={entry.recipe}>
                <ArrowUp className="h-3.5 w-3.5" />
              </button>
              <button type="button" onClick={() => onChange(movePlanEntry(entries, entry.recipe, 1))} disabled={disabled || index === entries.length - 1}
                className="rounded-xs p-1 text-text-muted hover:bg-bg-hover hover:text-text-primary disabled:opacity-30" aria-label={t('cookingWorkbench.autoCookMoveDown')}
                data-autocook-down={entry.recipe}>
                <ArrowDown className="h-3.5 w-3.5" />
              </button>
              <button type="button" onClick={() => onChange(removePlanEntry(entries, entry.recipe))} disabled={disabled}
                className="rounded-xs p-1 text-text-muted hover:bg-bg-hover hover:text-error disabled:opacity-30" aria-label={t('cookingWorkbench.autoCookRemove')}
                data-autocook-remove={entry.recipe}>
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
            <SlotIngredientRow
              recipe={recipe}
              entry={entry}
              inventory={inventory}
              limits={limits}
              disabled={disabled}
              onSet={(slot, material) => onChange(setPlanMaterial(entries, entry.recipe, slot, material))}
            />
          </li>
        );
      })}
    </ol>
  );
}

/** 星级的名字：1★～3★，没有星级的食材是「不分星级」 */
function useLevelLabel() {
  const { t } = useTranslation();
  return (level: ReserveLevel) => (level === NO_STAR_LEVEL ? t('cookingWorkbench.autoCookReserveNoStars') : `${level}★`);
}

/**
 * 一个星级留几个的输入框：填个数，或填 inf、-1 表示全部保留，显示成 ∞。
 * 没输完的（例如只有一个负号）先留在框里，离开时恢复原值；输入法还在选字时不处理。
 * `allRefused` 给了就不接受 ∞，把它显示在后面。
 */
function ReserveCountInput({
  value,
  allRefused,
  over,
  disabled,
  onChange,
  label,
  tooltip,
}: {
  value: number | 'all';
  allRefused?: string;
  over: boolean;
  disabled: boolean;
  onChange: (count: number | 'all') => void;
  label: string;
  tooltip?: string;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const refused = draft !== null && allRefused !== undefined && parseReserveCount(draft) === 'all';
  const read = (text: string, composing: boolean) => {
    const count = parseReserveCount(text);
    if (composing || count === null || (count === 'all' && allRefused !== undefined)) {
      setDraft(text);
      return;
    }
    setDraft(null);
    onChange(count);
  };
  return (
    <>
      <input
        type="text"
        autoComplete="off"
        spellCheck={false}
        value={draft ?? (value === 'all' ? '∞' : String(value))}
        disabled={disabled}
        onChange={(event) => read(event.target.value, (event.nativeEvent as InputEvent).isComposing)}
        onCompositionEnd={(event) => read(event.currentTarget.value, false)}
        onBlur={() => setDraft(null)}
        className={clsx('mp-input mp-control-xs w-14 text-right tabular-nums', (over || refused) && 'border-error text-error')}
        aria-label={label}
        aria-invalid={over || refused || undefined}
        data-mp-tooltip={tooltip}
      />
      {refused && (
        <span className="text-caption text-error" role="status" data-autocook-reserve-refused>
          {allRefused}
        </span>
      )}
    </>
  );
}

/**
 * 「单独保留」的一行：每个星级留几个，或者全部保留（∞，这个星级一个都不用），后面是还能用几个。
 * 没单独改过哪些星级全部保留时，按「默认可用星级」。某个星级留的比库存多，或者还能用 0 个时标红并说明；
 * 旧格式的一行标出来，一改就换成按星级填。
 */
function ReserveRow({
  id,
  value,
  inventory,
  limits,
  onChange,
  onRemove,
  disabled,
}: {
  id: string;
  value: ReserveValue;
  inventory: CuisineInventory | null;
  limits: Pick<StockLimits, 'maxQuality' | 'maxStars'>;
  onChange: (level: ReserveLevel, count: number | 'all') => void;
  onRemove: () => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const itemName = useItemName();
  const levelLabel = useLevelLabel();
  const name = itemName(id);
  const levels = reserveLevels(id);
  const starred = levels[0] !== NO_STAR_LEVEL;
  const legacy = isLegacyReserve(value) ? value : null;
  const own = !isLegacyReserve(value) && Boolean(value.stars?.length);
  const stock = reserveStock(inventory, id, value, limits);
  const allowed = reserveStars(id, value, limits.maxStars);
  const levelStock = (level: ReserveLevel) => stock?.levels.find((entry) => entry.level === level);
  const overs = stock?.levels.filter((entry) => entry.over) ?? [];
  const zero = stock !== null && stock.usable === 0;
  const flagged = zero || overs.length > 0;
  return (
    <li
      className={clsx('rounded-md border bg-bg-elevated px-2 py-1.5', flagged ? 'border-error/60' : 'border-border')}
      data-autocook-reserve-item={id}
      data-autocook-reserve-flag={flagged ? (zero ? 'zero' : 'over') : undefined}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="inline-flex min-w-[96px] items-center gap-1.5 font-semibold text-text-primary">
          <HandbookItemIcon name={cookingItems[id]?.name ?? id} size={20} />
          {name}
        </span>
        {legacy !== null && (
          <span
            className="rounded-xs bg-warning/15 px-1.5 py-0.5 text-caption text-warning"
            data-mp-tooltip={t('cookingWorkbench.autoCookReserveLegacyHint', { count: legacy })}
            data-autocook-reserve-legacy={legacy}
          >
            {t('cookingWorkbench.autoCookReserveLegacy', { count: legacy })}
          </span>
        )}
        <span className="inline-flex flex-wrap items-center gap-x-2.5 gap-y-1">
          {levels.map((level) => {
            const entry = levelStock(level);
            const keep = isLegacyReserve(value) ? 0 : (value.keep[String(level) as '0' | '1' | '2' | '3'] ?? 0);
            const over = entry?.over ?? false;
            const unused = !allowed.includes(level);
            return (
              <span
                key={level}
                className="inline-flex items-center gap-1"
                data-autocook-reserve-level={level}
              >
                <span className="whitespace-nowrap">
                  {level === NO_STAR_LEVEL
                    ? t('cookingWorkbench.autoCookReserveLevelNone')
                    : t('cookingWorkbench.autoCookReserveLevel', { level: levelLabel(level) })}
                </span>
                <ReserveCountInput
                  value={unused ? 'all' : keep}
                  allRefused={
                    allowed.length === 1 && !unused ? t('cookingWorkbench.autoCookReserveNoneLeft', { name }) : undefined
                  }
                  over={over}
                  disabled={disabled}
                  onChange={(count) => onChange(level, count)}
                  label={t('cookingWorkbench.autoCookReserveLevelCount', { name, level: levelLabel(level) })}
                  tooltip={
                    starred
                      ? t(
                          !unused
                            ? 'cookingWorkbench.autoCookReserveLevelHint'
                            : own
                              ? 'cookingWorkbench.autoCookReserveAllKept'
                              : 'cookingWorkbench.autoCookReserveByDefault',
                          { name, level: levelLabel(level) },
                        )
                      : undefined
                  }
                />
                {entry && (
                  <span className={clsx('whitespace-nowrap text-caption tabular-nums', over ? 'font-semibold text-error' : 'text-text-muted')}>
                    {t('cookingWorkbench.autoCookReserveHave', { count: entry.have })}
                  </span>
                )}
              </span>
            );
          })}
        </span>
        <span
          className={clsx('ml-auto whitespace-nowrap text-caption tabular-nums', zero ? 'font-semibold text-error' : 'text-text-secondary')}
          data-autocook-reserve-usable={stock ? stock.usable : 'unknown'}
        >
          {stock
            ? t('cookingWorkbench.autoCookReserveUsable', { count: stock.usable })
            : t('cookingWorkbench.autoCookStockUnknown')}
        </span>
        <button
          type="button"
          onClick={onRemove}
          disabled={disabled}
          className="rounded-xs p-0.5 text-text-muted hover:bg-bg-hover hover:text-error disabled:opacity-30"
          aria-label={t('cookingWorkbench.autoCookReserveRemove', { name })}
          data-autocook-reserve-remove={id}
        >
          <X className="h-3 w-3" />
        </button>
      </div>
      {(flagged || stock?.qualityOut) && (
        <p className="mt-1 text-caption text-error" role="status" data-autocook-reserve-warning>
          {[
            ...overs.map((entry) =>
              t('cookingWorkbench.autoCookReserveOver', { level: levelLabel(entry.level), keep: entry.keep, have: entry.have }),
            ),
            ...(stock?.qualityOut ? [t('cookingWorkbench.autoCookReserveQualityOut')] : []),
            ...(zero ? [t('cookingWorkbench.autoCookReserveZero', { name })] : []),
          ].join(' ')}
        </p>
      )}
    </li>
  );
}

/**
 * 「单独保留」：给个别食材设每个星级做完后至少留几个，或者全部保留（∞），覆盖全局的「默认可用星级」。
 * 可加的食材是清单里各道菜槽位能放的，指定了的排前面。没有可加的也没有已加的时，
 * 显示 emptyText（不给就什么都不显示）。`limits` 是全局的品质和星级范围，用来算「还能用 N 个」。
 */
export function AutoCookReserveList({
  entries,
  reserve,
  inventory,
  limits = {},
  onChange,
  label,
  emptyText,
  disabled = false,
}: {
  entries: readonly AutoCookPlanEntry[];
  reserve: Readonly<Record<string, ReserveValue>>;
  inventory: CuisineInventory | null;
  limits?: Pick<StockLimits, 'maxQuality' | 'maxStars'>;
  onChange: (reserve: Record<string, ReserveValue>) => void;
  /** 行首的标题；不给时不显示（任务选项里由选项名充当） */
  label?: ReactNode;
  emptyText?: string;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  const itemName = useItemName();
  const candidates = useMemo(() => {
    const chosen = new Set(entries.flatMap((entry) => entry.materials.flatMap(chosenMaterials)));
    const accepted = new Set<string>();
    for (const entry of entries) {
      const recipe = recipeById.get(entry.recipe);
      if (recipe) for (const slot of slotCandidates(recipe)) for (const id of slot) accepted.add(id);
    }
    return [...accepted]
      .filter((id) => cookingItems[id] && !(id in reserve))
      .sort((a, b) => Number(chosen.has(b)) - Number(chosen.has(a)) || totalStock(inventory, b) - totalStock(inventory, a));
  }, [entries, reserve, inventory]);
  const reserved = Object.keys(reserve).filter((id) => cookingItems[id]);
  if (!reserved.length && !candidates.length) {
    return emptyText ? <p className="text-xs text-text-secondary" data-autocook-reserve="empty">{emptyText}</p> : null;
  }
  const options = candidates.map((id) => {
    const name = itemName(id);
    return { value: id, label: inventory ? t('cookingWorkbench.autoCookReserveOption', { name, count: totalStock(inventory, id) }) : name };
  });
  return (
    <div className="space-y-1.5 text-xs text-text-secondary" data-autocook-reserve>
      {(label || candidates.length > 0) && (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          {label}
          {candidates.length > 0 && (
            <SelectDropdown
              value=""
              options={options}
              onChange={(id) => {
                if (id) onChange(addReserve(reserve, id));
              }}
              placeholder={t('cookingWorkbench.autoCookReserveAdd')}
              ariaLabel={t('cookingWorkbench.autoCookReserveAdd')}
              disabled={disabled}
              triggerClassName="mp-control-sm"
              minMenuWidth={200}
              maxMenuHeight={300}
              align="start"
            />
          )}
        </div>
      )}
      {reserved.some((id) => reserveLevels(id)[0] !== NO_STAR_LEVEL) && (
        <p className="text-caption text-text-muted" data-autocook-reserve-note>
          {t('cookingWorkbench.autoCookReserveNote')}
        </p>
      )}
      {reserved.length > 0 && (
        <ul className="space-y-1">
          {reserved.map((id) => (
            <ReserveRow
              key={id}
              id={id}
              value={reserve[id]}
              inventory={inventory}
              limits={limits}
              disabled={disabled}
              onRemove={() => onChange(removeReserve(reserve, id))}
              onChange={(level, count) => onChange(setReserveLevel(reserve, id, level, count, limits.maxStars))}
            />
          ))}
        </ul>
      )}
    </div>
  );
}
