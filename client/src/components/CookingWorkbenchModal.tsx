import { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useSaveWorkbenchProgress } from '@/hooks/useSaveWorkbenchProgress';
import clsx from 'clsx';
import {
  BookOpen,
  Check,
  ChefHat,
  Coins,
  Flame,
  RotateCcw,
  Search,
  Sparkles,
  UtensilsCrossed,
  X,
  Zap,
} from 'lucide-react';
import {
  BUFF_FAMILIES,
  COOKING_APPLIANCES,
  CUISINE_RECIPES,
  DISH_CATEGORIES,
  DISH_QUALITIES,
  LEGACY_RECIPE_ID_MAP,
  PANTRY_GROUPS,
  PANTRY_OPTIONS,
  QUICK_PANTRY_PRESETS,
  filterRecipes,
  findCraftableRecipes,
  formatMaterialCost,
  formatStaminaPerCoin,
  getApplianceLabel,
  getBuffFamilyLabel,
  getBuffFamilySummary,
  getCategoryHint,
  getCategoryLabel,
  getPantryGroupLabel,
  getPantryOptionLabel,
  getPantryPresetDescription,
  getPantryPresetLabel,
  getQualityLabel,
  getRecipeBuffLabel,
  getRecipeMaterialCost,
  getRecipeMaterialCostBreakdown,
  getRecipeName,
  getRecipeNote,
  getRecipeTagLabel,
  getSlotLabel,
  getStaminaPerCoin,
  isZeroRareRecipe,
  type BuffFamilyId,
  type CookingApplianceId,
  type CuisineRecipe,
  type DishCategoryId,
  type DishQuality,
  type IngredientId,
  type IngredientSlot,
  type PantryQualityMode,
  type RecipeSortMode,
} from '@/utils/cuisineRecipes';
import { useCuisineCustomStore } from '@/stores/cuisineCustomStore';
import {
  getMaterialCookingCost,
  getSlotCandidateMaterials,
  type MaterialPriceEntry,
  type SlotSelections,
} from '@/utils/materialPrices';
import { CookingSlotPicker } from './CookingSlotPicker';

const OWNED_STORAGE_KEY = 'maapetit-cuisine-owned-v1';

const VALID_RECIPE_IDS = new Set(CUISINE_RECIPES.map((r) => r.id));

function loadOwnedRecipes(): Set<string> {
  try {
    const raw = localStorage.getItem(OWNED_STORAGE_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      const migrated: string[] = [];
      for (const v of parsed) {
        if (typeof v !== 'string') continue;
        const resolved = LEGACY_RECIPE_ID_MAP[v] ?? v;
        if (VALID_RECIPE_IDS.has(resolved)) {
          migrated.push(resolved);
        }
      }
      return new Set(migrated);
    }
  } catch {
    // 忽略本地存储读取异常，回退为空进度
  }
  return new Set();
}

function QualityBadge({ quality }: { quality: DishQuality }) {
  return (
    <span
      className={clsx(
        'inline-flex items-center rounded-md border px-1.5 py-0.5 text-[11px] font-semibold leading-none',
        quality === 'gold' &&
          'border-amber-500/40 bg-amber-500/15 text-amber-700 dark:text-amber-300',
        quality === 'purple' &&
          'border-purple-500/35 bg-purple-500/14 text-purple-700 dark:text-purple-300',
        quality === 'normal' &&
          'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
      )}
    >
      {getQualityLabel(quality)}
    </span>
  );
}

function BuffBadge({ recipe }: { recipe: CuisineRecipe }) {
  const { t } = useTranslation();
  if (recipe.buffFamily === 'none') {
    return (
      <span className="inline-flex items-center gap-1 rounded-md border border-border/70 bg-bg-tertiary/70 px-2 py-0.5 text-xs text-text-muted">
        {t('cookingWorkbench.pureStamina')}
      </span>
    );
  }
  return (
    <span
      className={clsx(
        'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-semibold',
        recipe.buffFamily === 'fishing' &&
          'border-sky-500/35 bg-sky-500/12 text-sky-700 dark:text-sky-300',
        recipe.buffFamily === 'stealth' &&
          'border-indigo-500/35 bg-indigo-500/12 text-indigo-700 dark:text-indigo-300',
        recipe.buffFamily === 'chop' &&
          'border-orange-500/35 bg-orange-500/12 text-orange-700 dark:text-orange-300',
        recipe.buffFamily === 'sow' &&
          'border-emerald-500/35 bg-emerald-500/12 text-emerald-700 dark:text-emerald-300',
        recipe.buffFamily === 'till' &&
          'border-teal-500/35 bg-teal-500/12 text-teal-700 dark:text-teal-300',
        recipe.buffFamily === 'happy' &&
          'border-pink-500/35 bg-pink-500/12 text-pink-700 dark:text-pink-300',
        recipe.buffFamily === 'mystery' &&
          'border-slate-500/35 bg-slate-500/12 text-slate-600 dark:text-slate-300',
      )}
    >
      <Sparkles className="h-3 w-3 shrink-0" />
      <span>{getRecipeBuffLabel(recipe)}</span>
      {recipe.buffChance !== null && (
        <span className="ml-0.5 rounded bg-black/8 dark:bg-white/12 px-1 py-0.5 text-[10px] font-semibold leading-none tabular-nums">
          {recipe.buffChance === 100
            ? t('cookingWorkbench.buffGuaranteed')
            : `${recipe.buffChance}%`}
        </span>
      )}
    </span>
  );
}

function RecipeCard({
  recipe,
  isOwned,
  onToggleOwned,
  missingSlots,
  slotSelections,
  onSlotSelect,
}: {
  recipe: CuisineRecipe;
  isOwned: boolean;
  onToggleOwned: (id: string) => void;
  missingSlots?: IngredientSlot[];
  slotSelections: SlotSelections;
  onSlotSelect: (slotIndex: number, materialId: number | null) => void;
}) {
  const { t } = useTranslation();
  const materialCost = getRecipeMaterialCost(recipe, slotSelections);
  const costBreakdown = useMemo(
    () => getRecipeMaterialCostBreakdown(recipe, slotSelections),
    [recipe, slotSelections],
  );
  const efficiency = getStaminaPerCoin(recipe, slotSelections);
  const slotCandidates = useMemo(
    () => recipe.ingredients.map((slot) => getSlotCandidateMaterials(slot) as readonly MaterialPriceEntry[]),
    [recipe],
  );
  const missingSet = useMemo(() => new Set(missingSlots ?? []), [missingSlots]);
  const displayName = getRecipeName(recipe);
  const displayNote = getRecipeNote(recipe);
  const priceTooltip = useMemo(() => {
    if (materialCost === null || costBreakdown.length === 0) return undefined;
    const detail = costBreakdown
      .map((d) => {
        const qSuffix =
          d.slot.quality === 'purple'
            ? `·${t('cookingWorkbench.purpleShort')}`
            : d.slot.quality === 'gold'
              ? `·${t('cookingWorkbench.goldShort')}`
              : '';
        if (d.price === null || d.minPrice === null) {
          return `${getSlotLabel(d.slot)}${qSuffix}: ?`;
        }
        const cheapestNames = d.candidates
          .filter((c) => getMaterialCookingCost(c) === d.minPrice)
          .map((c) => c.name);
        return `${getSlotLabel(d.slot)}${qSuffix}(${formatMaterialCost(d.price)})：${cheapestNames.join('、')}`;
      })
      .join('\n');
    return t('cookingWorkbench.priceBreakdownTitle', { detail });
  }, [costBreakdown, materialCost, t]);

  return (
    <div className="flex flex-col justify-between gap-3 rounded-2xl border border-border bg-bg-primary p-4 transition-colors hover:border-accent/40">
      <div className="space-y-2.5">
        {/* 顶行：菜名、品质、厨具、回复力气 */}
        <div className="flex items-start justify-between gap-2.5">
          <div className="min-w-0 space-y-1.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <h4 className="text-[15px] font-bold text-text-primary leading-snug">
                {displayName}
              </h4>
              <QualityBadge quality={recipe.quality} />
            </div>
            <div className="flex flex-wrap items-center gap-1.5 text-xs text-text-secondary">
              <span className="inline-flex items-center gap-1 rounded-md bg-bg-tertiary px-2 py-0.5 font-medium text-text-primary">
                <Flame className="h-3 w-3 text-accent" />
                {getApplianceLabel(recipe.appliance)}
              </span>
              <span className="rounded-md bg-bg-secondary px-2 py-0.5 border border-border/60">
                {getCategoryLabel(recipe.category)}
              </span>
              {materialCost !== null && (
                <span
                  title={priceTooltip}
                  className="inline-flex items-center gap-1 rounded-md bg-amber-500/10 border border-amber-500/25 px-1.5 py-0.5 font-medium text-amber-700 dark:text-amber-300 tabular-nums"
                >
                  <Coins className="h-3 w-3 shrink-0" />
                  {t('cookingWorkbench.priceLabel', { price: formatMaterialCost(materialCost) })}
                </span>
              )}
              {recipe.tags.map((tag) => (
                <span key={tag} className="text-text-muted">
                  #{getRecipeTagLabel(tag)}
                </span>
              ))}
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <div className="text-right">
              {recipe.stamina !== null ? (
                <>
                  <div className="inline-flex items-center gap-1 rounded-lg bg-accent/12 px-2.5 py-1 text-sm font-bold text-accent tabular-nums">
                    <Zap className="h-3.5 w-3.5 shrink-0" />
                    +{recipe.stamina}
                  </div>
                  {efficiency !== null && (
                    <div className="mt-0.5 text-[11px] text-text-muted tabular-nums">
                      {t('cookingWorkbench.staminaPerCoin', {
                        ratio: formatStaminaPerCoin(efficiency),
                      })}
                    </div>
                  )}
                </>
              ) : (
                <span className="inline-flex items-center rounded-lg border border-dashed border-border px-2 py-1 text-xs text-text-muted">
                  {t('cookingWorkbench.staminaTbd')}
                </span>
              )}
            </div>

            <button
              type="button"
              onClick={() => onToggleOwned(recipe.id)}
              className={clsx(
                'flex h-8 w-8 items-center justify-center rounded-lg border transition-colors',
                isOwned
                  ? 'border-success/50 bg-success/15 text-success hover:bg-success/25'
                  : 'border-border bg-bg-secondary text-text-muted hover:border-accent/40 hover:text-text-primary',
              )}
              title={
                isOwned
                  ? t('cookingWorkbench.ownedTooltip')
                  : t('cookingWorkbench.markOwnedTooltip')
              }
              aria-label={
                isOwned
                  ? t('cookingWorkbench.unmarkOwnedAria', { name: displayName })
                  : t('cookingWorkbench.markOwnedAria', { name: displayName })
              }
            >
              <Check className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* 食材行：槽位可点击指定具体材料 */}
        <div className="flex flex-wrap items-center gap-1.5">
          {recipe.ingredients.length > 0 ? (
            recipe.ingredients.map((slot, idx) => (
              <div key={`${recipe.id}-slot-${idx}`} className="inline-flex items-center gap-1.5">
                {idx > 0 && <span className="text-xs font-bold text-text-muted">+</span>}
                <CookingSlotPicker
                  slot={slot}
                  candidates={slotCandidates[idx]}
                  selectedId={slotSelections[String(idx)] ?? null}
                  missing={missingSet.has(slot)}
                  onSelect={(materialId) => onSlotSelect(idx, materialId)}
                />
              </div>
            ))
          ) : (
            <span className="inline-flex items-center rounded-lg border border-dashed border-border bg-bg-tertiary/50 px-2.5 py-1 text-xs text-text-muted">
              {t('cookingWorkbench.noFixedIngredients')}
            </span>
          )}
        </div>
      </div>

      {/* 底行：Buff 词条与来源备注 */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/60 pt-2.5">
        <BuffBadge recipe={recipe} />
        {displayNote && (
          <span className="text-xs text-text-secondary leading-relaxed">{displayNote}</span>
        )}
      </div>
    </div>
  );
}

interface CookingWorkbenchModalProps {
  open: boolean;
  onClose: () => void;
}

export function CookingWorkbenchModal({ open, onClose }: CookingWorkbenchModalProps) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<'catalog' | 'pantry' | 'collection'>('catalog');

  // Tab 1: 食谱与 Buff 速查状态
  const [query, setQuery] = useState('');
  const [appliance, setAppliance] = useState<CookingApplianceId | 'all'>('all');
  const [category, setCategory] = useState<DishCategoryId | 'all'>('all');
  const [buffFamily, setBuffFamily] = useState<BuffFamilyId | 'all'>('all');
  const [quality, setQuality] = useState<DishQuality | 'all'>('all');
  const [zeroRareOnly, setZeroRareOnly] = useState(false);
  const [unownedOnly, setUnownedOnly] = useState(false);
  const [sortBy, setSortBy] = useState<RecipeSortMode>('default');

  // Tab 2: 手头食材反查状态
  const [selectedPantry, setSelectedPantry] = useState<Set<IngredientId>>(
    () => new Set<IngredientId>(['any_fish', 'freshwater_fish', 'sea_fish']),
  );
  const [pantryQualityMode, setPantryQualityMode] = useState<PantryQualityMode>('normal_only');
  const [pantryAppliance, setPantryAppliance] = useState<CookingApplianceId | 'all'>('all');
  const [pantrySort, setPantrySort] = useState<RecipeSortMode>('stamina_desc');
  const [showAllAlmostReady, setShowAllAlmostReady] = useState(false);

  // Tab 3: 图鉴收集进度状态
  const [owned, setOwned] = useState<Set<string>>(() => loadOwnedRecipes());
  const [collectionCategory, setCollectionCategory] = useState<DishCategoryId | 'all'>('all');
  const [collectionUnownedOnly, setCollectionUnownedOnly] = useState(false);

  // 用户自定义槽位材料（config/cuisine-custom.json，全 Tab 共享）
  // 应用启动后由常驻的模态预热一次，卡片渲染时同步取 store，不再异步读盘
  const cuisineCustom = useCuisineCustomStore((state) => state.data);
  const selectCuisineMaterial = useCuisineCustomStore((state) => state.selectMaterial);

  useEffect(() => {
    void useCuisineCustomStore.getState().initialize();
  }, []);

  const saveFailed = useSaveWorkbenchProgress(OWNED_STORAGE_KEY, owned, open);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const r of CUISINE_RECIPES) {
      counts[r.category] = (counts[r.category] ?? 0) + 1;
    }
    return counts;
  }, []);

  const filteredRecipes = useMemo(() => {
    const base = filterRecipes({
      query,
      appliance,
      category,
      buffFamily,
      quality,
      zeroRareOnly,
      sortBy,
      slotSelections: cuisineCustom.dishes,
    });
    return unownedOnly ? base.filter((r) => !owned.has(r.id)) : base;
  }, [
    query,
    appliance,
    category,
    buffFamily,
    quality,
    zeroRareOnly,
    unownedOnly,
    sortBy,
    owned,
    cuisineCustom.dishes,
  ]);

  const hasActiveCatalogFilter =
    query.trim().length > 0 ||
    appliance !== 'all' ||
    category !== 'all' ||
    buffFamily !== 'all' ||
    quality !== 'all' ||
    zeroRareOnly ||
    unownedOnly ||
    sortBy !== 'default';

  const resetCatalogFilters = () => {
    setQuery('');
    setAppliance('all');
    setCategory('all');
    setBuffFamily('all');
    setQuality('all');
    setZeroRareOnly(false);
    setUnownedOnly(false);
    setSortBy('default');
  };

  const selectedBuffDef = useMemo(
    () => (buffFamily === 'all' ? null : BUFF_FAMILIES.find((b) => b.id === buffFamily) ?? null),
    [buffFamily],
  );

  const pantryResult = useMemo(
    () =>
      findCraftableRecipes(
        selectedPantry,
        pantryQualityMode,
        pantrySort,
        pantryAppliance,
        cuisineCustom.dishes,
      ),
    [selectedPantry, pantryQualityMode, pantrySort, pantryAppliance, cuisineCustom.dishes],
  );

  const togglePantryItem = (id: IngredientId) => {
    setSelectedPantry((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const applyPantryPreset = (presetId: string) => {
    const preset = QUICK_PANTRY_PRESETS.find((p) => p.id === presetId);
    if (!preset) return;
    setSelectedPantry(new Set(preset.ingredients));
    setPantryQualityMode(preset.qualityMode);
    setShowAllAlmostReady(false);
  };

  const toggleOwned = (id: string) => {
    setOwned((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const setCategoryOwnedAll = (catId: DishCategoryId, selectAll: boolean) => {
    const ids = CUISINE_RECIPES.filter((r) => r.category === catId).map((r) => r.id);
    setOwned((prev) => {
      const next = new Set(prev);
      for (const id of ids) {
        if (selectAll) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  };

  const markZeroRareOwned = () => {
    setOwned((prev) => {
      const next = new Set(prev);
      for (const recipe of CUISINE_RECIPES) {
        if (isZeroRareRecipe(recipe)) next.add(recipe.id);
      }
      return next;
    });
  };

  const totalRecipes = CUISINE_RECIPES.length;
  const ownedPercent = Math.round((owned.size / Math.max(1, totalRecipes)) * 100);

  const applianceStats = useMemo(
    () =>
      COOKING_APPLIANCES.map((app) => {
        const list = CUISINE_RECIPES.filter((r) => r.appliance === app.id);
        const count = list.filter((r) => owned.has(r.id)).length;
        return {
          ...app,
          owned: count,
          total: list.length,
          percent: Math.round((count / Math.max(1, list.length)) * 100),
        };
      }),
    [owned],
  );

  const collectionCategories = useMemo(
    () =>
      collectionCategory === 'all'
        ? DISH_CATEGORIES
        : DISH_CATEGORIES.filter((c) => c.id === collectionCategory),
    [collectionCategory],
  );

  const visibleAlmostReady = showAllAlmostReady
    ? pantryResult.almostReady
    : pantryResult.almostReady.slice(0, 8);

  if (!open) return null;

  return createPortal(
    <div
      className="fixed inset-0 z-[130] flex items-center justify-center bg-black/60 backdrop-blur-[3px] p-4 sm:p-6"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex max-h-[90vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl border border-border bg-bg-secondary shadow-2xl">
        {saveFailed && (
          <p role="alert" className="border-b border-warning/30 bg-warning/10 px-6 py-2 text-sm text-warning">
            {t('common.workbenchSaveFailed')}
          </p>
        )}
        {/* 顶部标题栏与页签切换 */}
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-border bg-bg-secondary px-6 py-4">
          <div className="flex items-center gap-3.5 min-w-0">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-accent/15 text-accent shrink-0 border border-accent/25">
              <ChefHat className="h-6 w-6" />
            </div>
            <div className="min-w-0">
              <h2 className="text-lg font-bold tracking-tight text-text-primary">
                {t('cookingWorkbench.title')}
              </h2>
              <p className="mt-0.5 text-xs text-text-secondary truncate">
                {t('cookingWorkbench.subtitle', { count: totalRecipes })}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div className="flex items-center gap-1 rounded-xl border border-border/80 bg-bg-tertiary/70 p-1">
              {(
                [
                  { id: 'catalog', label: t('cookingWorkbench.tabCatalog'), icon: BookOpen },
                  {
                    id: 'pantry',
                    label: t('cookingWorkbench.tabPantry'),
                    badge: selectedPantry.size > 0 ? `${selectedPantry.size}` : undefined,
                    icon: UtensilsCrossed,
                  },
                  {
                    id: 'collection',
                    label: t('cookingWorkbench.tabCollection'),
                    badge: `${owned.size}/${totalRecipes}`,
                    icon: Sparkles,
                  },
                ] as const
              ).map((item) => {
                const Icon = item.icon;
                const active = tab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setTab(item.id)}
                    className={clsx(
                      'inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold transition-all',
                      active
                        ? 'bg-accent text-on-accent shadow-xs'
                        : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                    )}
                  >
                    <Icon className="h-4 w-4" />
                    <span>{item.label}</span>
                    {'badge' in item && item.badge && (
                      <span
                        className={clsx(
                          'rounded-full px-2 py-0.5 text-xs font-semibold tabular-nums',
                          active
                            ? 'bg-current/15 text-on-accent'
                            : 'bg-bg-primary text-text-secondary',
                        )}
                      >
                        {item.badge}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-transparent p-2 text-text-muted hover:border-border hover:bg-bg-hover hover:text-text-primary transition-colors"
              aria-label={t('cookingWorkbench.closeAria')}
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* 主体滚动区 */}
        <div className="flex-1 overflow-y-auto p-6 space-y-5">
          {/* ── Tab 1: 食谱与 Buff 速查 ── */}
          {tab === 'catalog' && (
            <div className="space-y-5">
              {/* 筛选条件卡片 */}
              <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3.5">
                {/* 搜索框 + 排序 + 零稀有材料开关 */}
                <div className="flex flex-wrap items-center gap-2.5">
                  <div className="relative flex-1 min-w-[220px]">
                    <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-text-muted" />
                    <input
                      type="text"
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      placeholder={t('cookingWorkbench.searchPlaceholder')}
                      className="w-full rounded-xl border border-border bg-bg-secondary py-2 pl-9 pr-8 text-sm text-text-primary placeholder:text-text-muted focus:border-accent focus:outline-none"
                    />
                    {query && (
                      <button
                        type="button"
                        onClick={() => setQuery('')}
                        className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-text-muted hover:text-text-primary"
                        aria-label={t('cookingWorkbench.clearSearch')}
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>

                  <div className="flex items-center gap-1 rounded-xl border border-border/80 bg-bg-secondary p-1">
                    {(
                      [
                        { id: 'default', label: t('cookingWorkbench.sortDefault') },
                        { id: 'stamina_desc', label: t('cookingWorkbench.sortStamina') },
                        { id: 'efficiency_desc', label: t('cookingWorkbench.sortEfficiency') },
                        { id: 'price_desc', label: t('cookingWorkbench.sortPrice') },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setSortBy(opt.id)}
                        className={clsx(
                          'rounded-lg px-2.5 py-1 text-xs font-medium transition-colors',
                          sortBy === opt.id
                            ? 'bg-accent text-on-accent font-semibold'
                            : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                        )}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>

                  <button
                    type="button"
                    onClick={() => setZeroRareOnly((v) => !v)}
                    className={clsx(
                      'rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors',
                      zeroRareOnly
                        ? 'border-accent/50 bg-accent/15 text-accent font-semibold'
                        : 'border-border bg-bg-secondary text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                    )}
                    title={t('cookingWorkbench.zeroRareTooltip')}
                  >
                    {t('cookingWorkbench.zeroRareOnly')}
                  </button>

                  <button
                    type="button"
                    onClick={() => setUnownedOnly((v) => !v)}
                    className={clsx(
                      'rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors',
                      unownedOnly
                        ? 'border-accent/50 bg-accent/15 text-accent font-semibold'
                        : 'border-border bg-bg-secondary text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                    )}
                    title={t('cookingWorkbench.unownedOnlyTooltip')}
                  >
                    {t('cookingWorkbench.unownedOnly')}
                  </button>

                  {hasActiveCatalogFilter && (
                    <button
                      type="button"
                      onClick={resetCatalogFilters}
                      className="inline-flex items-center gap-1 rounded-xl border border-border bg-bg-secondary px-2.5 py-1.5 text-xs font-medium text-text-secondary hover:bg-bg-hover hover:text-text-primary transition-colors"
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      {t('cookingWorkbench.reset')}
                    </button>
                  )}
                </div>

                {/* 分类筛选（独立成行并展示每类数量） */}
                <div className="flex flex-wrap items-center gap-1.5 border-t border-border/60 pt-3">
                  <span className="text-xs font-medium text-text-muted mr-1">
                    {t('cookingWorkbench.category')}
                  </span>
                  <button
                    type="button"
                    onClick={() => setCategory('all')}
                    className={clsx(
                      'inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors',
                      category === 'all'
                        ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                        : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover hover:text-text-primary',
                    )}
                  >
                    <span>{t('cookingWorkbench.all')}</span>
                    <span className="text-[11px] opacity-70 tabular-nums">{totalRecipes}</span>
                  </button>
                  {DISH_CATEGORIES.map((cat) => (
                    <button
                      key={cat.id}
                      type="button"
                      onClick={() => setCategory(cat.id)}
                      title={getCategoryHint(cat.id)}
                      className={clsx(
                        'inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors',
                        category === cat.id
                          ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                          : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover hover:text-text-primary',
                      )}
                    >
                      <span>{getCategoryLabel(cat.id)}</span>
                      <span className="text-[11px] opacity-70 tabular-nums">
                        {categoryCounts[cat.id] ?? 0}
                      </span>
                    </button>
                  ))}
                </div>

                {/* 厨具 + 品质 */}
                <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-border/60 pt-3">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs font-medium text-text-muted mr-1">
                      {t('cookingWorkbench.appliance')}
                    </span>
                    <button
                      type="button"
                      onClick={() => setAppliance('all')}
                      className={clsx(
                        'rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors',
                        appliance === 'all'
                          ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                          : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover hover:text-text-primary',
                      )}
                    >
                      {t('cookingWorkbench.all')}
                    </button>
                    {COOKING_APPLIANCES.map((app) => (
                      <button
                        key={app.id}
                        type="button"
                        onClick={() => setAppliance(app.id)}
                        className={clsx(
                          'rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors',
                          appliance === app.id
                            ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                            : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover hover:text-text-primary',
                        )}
                      >
                        {getApplianceLabel(app.id)}
                      </button>
                    ))}
                  </div>

                  <div className="hidden h-4 w-px bg-border/70 sm:block" />

                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs font-medium text-text-muted mr-1">
                      {t('cookingWorkbench.quality')}
                    </span>
                    <button
                      type="button"
                      onClick={() => setQuality('all')}
                      className={clsx(
                        'rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors',
                        quality === 'all'
                          ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                          : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover hover:text-text-primary',
                      )}
                    >
                      {t('cookingWorkbench.all')}
                    </button>
                    {DISH_QUALITIES.map((q) => (
                      <button
                        key={q.id}
                        type="button"
                        onClick={() => setQuality(q.id)}
                        className={clsx(
                          'rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors',
                          quality === q.id
                            ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                            : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover hover:text-text-primary',
                        )}
                      >
                        {getQualityLabel(q.id)}
                      </button>
                    ))}
                  </div>
                </div>

                {/* Buff 词条筛选 */}
                <div className="flex flex-wrap items-center gap-1.5 border-t border-border/60 pt-3">
                  <span className="text-xs font-medium text-text-muted mr-1">
                    {t('cookingWorkbench.buff')}
                  </span>
                  <button
                    type="button"
                    onClick={() => setBuffFamily('all')}
                    className={clsx(
                      'rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors',
                      buffFamily === 'all'
                        ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                        : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover hover:text-text-primary',
                    )}
                  >
                    {t('cookingWorkbench.allBuffs')}
                  </button>
                  {BUFF_FAMILIES.map((b) => (
                    <button
                      key={b.id}
                      type="button"
                      onClick={() => setBuffFamily(b.id)}
                      title={getBuffFamilySummary(b.id)}
                      className={clsx(
                        'rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors',
                        buffFamily === b.id
                          ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                          : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover hover:text-text-primary',
                      )}
                    >
                      {getBuffFamilyLabel(b.id)}
                    </button>
                  ))}
                </div>

                {selectedBuffDef && (
                  <p className="rounded-xl border border-accent/25 bg-accent/8 px-3 py-2 text-xs text-text-secondary">
                    <span className="font-semibold text-accent">
                      {getBuffFamilyLabel(selectedBuffDef.id)}:{' '}
                    </span>
                    {getBuffFamilySummary(selectedBuffDef.id)}
                  </p>
                )}
              </div>

              {/* 结果统计栏 */}
              <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-text-secondary">
                <span className="tabular-nums">
                  {t('cookingWorkbench.matchCountPrefix')}{' '}
                  <strong className="text-text-primary">{filteredRecipes.length}</strong>{' '}
                  {t('cookingWorkbench.matchCountSuffix', { total: totalRecipes })}
                </span>
                <span>
                  {t('cookingWorkbench.syncHintPrefix')}{' '}
                  <Check className="inline h-3.5 w-3.5 text-success" />{' '}
                  {t('cookingWorkbench.syncHintSuffix')}
                </span>
              </div>

              {/* 菜谱网格 */}
              {filteredRecipes.length > 0 ? (
                <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2">
                  {filteredRecipes.map((recipe) => (
                    <RecipeCard
                      key={recipe.id}
                      recipe={recipe}
                      isOwned={owned.has(recipe.id)}
                      onToggleOwned={toggleOwned}
                      slotSelections={cuisineCustom.dishes[recipe.id] ?? {}}
                      onSlotSelect={(slotIndex, materialId) =>
                        selectCuisineMaterial(recipe.id, slotIndex, materialId)
                      }
                    />
                  ))}
                </div>
              ) : (
                <div className="flex flex-col items-center justify-center gap-3 rounded-2xl border border-dashed border-border bg-bg-primary py-12 text-center">
                  <p className="text-sm font-medium text-text-secondary">
                    {t('cookingWorkbench.noMatch')}
                  </p>
                  <button
                    type="button"
                    onClick={resetCatalogFilters}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3.5 py-1.5 text-xs font-semibold text-on-accent hover:opacity-90 transition-opacity"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    {t('cookingWorkbench.clearFilters')}
                  </button>
                </div>
              )}
            </div>
          )}

          {/* ── Tab 2: 手头食材反查（宽屏左选食材、右实时看结果） ── */}
          {tab === 'pantry' && (
            <div className="space-y-4">
              {/* 顶部控制条：标题 + 快捷预设 + 品质/厨具/排序 */}
              <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h3 className="text-base font-bold text-text-primary">
                      {t('cookingWorkbench.pantryTitle')}
                    </h3>
                    <p className="mt-0.5 text-xs text-text-secondary">
                      {t('cookingWorkbench.pantryDesc')}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setSelectedPantry(new Set())}
                    disabled={selectedPantry.size === 0}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-bg-secondary px-3 py-1.5 text-xs font-medium text-text-secondary hover:bg-bg-hover hover:text-text-primary disabled:opacity-40 transition-colors"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    {t('cookingWorkbench.clearSelected', { count: selectedPantry.size })}
                  </button>
                </div>

                {/* 一键场景预设 */}
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-medium text-text-muted">
                    {t('cookingWorkbench.quickPresets')}
                  </span>
                  {QUICK_PANTRY_PRESETS.map((preset) => (
                    <button
                      key={preset.id}
                      type="button"
                      onClick={() => applyPantryPreset(preset.id)}
                      title={getPantryPresetDescription(preset)}
                      className="rounded-lg border border-accent/35 bg-accent/10 px-3 py-1.5 text-xs font-semibold text-accent hover:bg-accent/20 transition-colors"
                    >
                      {getPantryPresetLabel(preset)}
                    </button>
                  ))}
                </div>

                {/* 品质模式 + 厨具 + 排序 */}
                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/60 pt-3">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs font-medium text-text-muted mr-1">
                      {t('cookingWorkbench.ingredientQuality')}
                    </span>
                    {(
                      [
                        { id: 'normal_only', label: t('cookingWorkbench.qualityNormalOnly') },
                        { id: 'up_to_purple', label: t('cookingWorkbench.qualityUpToPurple') },
                        { id: 'ignore', label: t('cookingWorkbench.qualityIgnore') },
                      ] as const
                    ).map((m) => (
                      <button
                        key={m.id}
                        type="button"
                        onClick={() => setPantryQualityMode(m.id)}
                        className={clsx(
                          'rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors',
                          pantryQualityMode === m.id
                            ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                            : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover hover:text-text-primary',
                        )}
                      >
                        {m.label}
                      </button>
                    ))}
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setPantryAppliance('all')}
                        className={clsx(
                          'rounded-lg px-2 py-1 text-xs font-medium border transition-colors',
                          pantryAppliance === 'all'
                            ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                            : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover',
                        )}
                      >
                        {t('cookingWorkbench.allAppliances')}
                      </button>
                      {COOKING_APPLIANCES.filter((app) => app.id !== 'any').map((app) => (
                        <button
                          key={app.id}
                          type="button"
                          onClick={() => setPantryAppliance(app.id)}
                          className={clsx(
                            'rounded-lg px-2 py-1 text-xs font-medium border transition-colors',
                            pantryAppliance === app.id
                              ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                              : 'bg-bg-secondary text-text-secondary border-border/60 hover:bg-bg-hover',
                          )}
                        >
                          {getApplianceLabel(app.id)}
                        </button>
                      ))}
                    </div>

                    <div className="flex items-center gap-1 rounded-lg border border-border/70 bg-bg-secondary p-0.5">
                      {(
                        [
                          { id: 'stamina_desc', label: t('cookingWorkbench.sortStaminaFirst') },
                          { id: 'efficiency_desc', label: t('cookingWorkbench.sortEfficiencyFirst') },
                          { id: 'price_desc', label: t('cookingWorkbench.sortPriceFirst') },
                        ] as const
                      ).map((s) => (
                        <button
                          key={s.id}
                          type="button"
                          onClick={() => setPantrySort(s.id)}
                          className={clsx(
                            'rounded-md px-2 py-1 text-xs font-medium transition-colors',
                            pantrySort === s.id
                              ? 'bg-accent text-on-accent font-semibold'
                              : 'text-text-secondary hover:text-text-primary',
                          )}
                        >
                          {s.label}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              </div>

              {/* 左右双栏：左侧选食材（宽屏吸附），右侧实时呈现匹配料理 */}
              <div className="grid grid-cols-1 gap-5 lg:grid-cols-12 items-start">
                {/* 左侧：食材分组勾选 */}
                <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3 lg:col-span-5 lg:sticky lg:top-0 lg:max-h-[calc(90vh-220px)] lg:overflow-y-auto">
                  {PANTRY_GROUPS.map((group) => {
                    const opts = PANTRY_OPTIONS.filter((o) => o.group === group.id);
                    return (
                      <div key={group.id} className="space-y-1.5">
                        <div className="text-xs font-semibold text-text-secondary">
                          {getPantryGroupLabel(group.id)}
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {opts.map((opt) => {
                            const active = selectedPantry.has(opt.id);
                            return (
                              <button
                                key={opt.id}
                                type="button"
                                onClick={() => togglePantryItem(opt.id)}
                                className={clsx(
                                  'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors',
                                  active
                                    ? 'border-accent bg-accent text-on-accent font-semibold'
                                    : opt.isCategory
                                      ? 'border-dashed border-border bg-bg-secondary text-text-primary hover:border-accent/45 hover:bg-bg-hover'
                                      : 'border-border/70 bg-bg-secondary text-text-secondary hover:border-accent/45 hover:bg-bg-hover hover:text-text-primary',
                                )}
                              >
                                {active && <Check className="h-3 w-3 shrink-0" />}
                                <span>{getPantryOptionLabel(opt)}</span>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* 右侧：实时结果区 */}
                <div className="space-y-4 lg:col-span-7">
                  {/* 立即可做结果 */}
                  <div className="rounded-2xl border border-accent/35 bg-accent/8 p-4 space-y-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <UtensilsCrossed className="h-4.5 w-4.5 text-accent" />
                        <h3 className="text-base font-bold text-text-primary">
                          {t('cookingWorkbench.craftableTitle', {
                            count: pantryResult.craftable.length,
                          })}
                        </h3>
                      </div>
                      {pantryQualityMode === 'normal_only' && pantryResult.craftable.length > 0 && (
                        <span className="text-xs text-text-secondary">
                          {t('cookingWorkbench.normalSupplyNote')}
                        </span>
                      )}
                    </div>

                    {selectedPantry.size === 0 ? (
                      <p className="text-sm text-text-secondary">
                        {t('cookingWorkbench.pantryEmptyPrompt')}
                      </p>
                    ) : pantryResult.craftable.length > 0 ? (
                      <div className="grid grid-cols-1 gap-3">
                        {pantryResult.craftable.map((recipe) => (
                          <RecipeCard
                            key={recipe.id}
                            recipe={recipe}
                            isOwned={owned.has(recipe.id)}
                            onToggleOwned={toggleOwned}
                            slotSelections={cuisineCustom.dishes[recipe.id] ?? {}}
                            onSlotSelect={(slotIndex, materialId) =>
                              selectCuisineMaterial(recipe.id, slotIndex, materialId)
                            }
                          />
                        ))}
                      </div>
                    ) : (
                      <p className="text-sm text-text-secondary">
                        {t('cookingWorkbench.pantryNoMatch')}
                      </p>
                    )}
                  </div>

                  {/* 只差 1 种食材即可制作 */}
                  {selectedPantry.size > 0 && pantryResult.almostReady.length > 0 && (
                    <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <h3 className="text-base font-bold text-text-primary">
                            {t('cookingWorkbench.almostReadyTitle', {
                              count: pantryResult.almostReady.length,
                            })}
                          </h3>
                          <p className="mt-0.5 text-xs text-text-secondary">
                            {t('cookingWorkbench.almostReadyDesc')}
                          </p>
                        </div>
                        {pantryResult.almostReady.length > 8 && (
                          <button
                            type="button"
                            onClick={() => setShowAllAlmostReady((v) => !v)}
                            className="text-xs font-semibold text-accent hover:underline"
                          >
                            {showAllAlmostReady
                              ? t('cookingWorkbench.collapsePartial')
                              : t('cookingWorkbench.expandAllCount', {
                                  count: pantryResult.almostReady.length,
                                })}
                          </button>
                        )}
                      </div>

                      <div className="grid grid-cols-1 gap-3">
                        {visibleAlmostReady.map(({ recipe, missingSlots }) => (
                          <RecipeCard
                            key={recipe.id}
                            recipe={recipe}
                            isOwned={owned.has(recipe.id)}
                            onToggleOwned={toggleOwned}
                            missingSlots={missingSlots}
                            slotSelections={cuisineCustom.dishes[recipe.id] ?? {}}
                            onSlotSelect={(slotIndex, materialId) =>
                              selectCuisineMaterial(recipe.id, slotIndex, materialId)
                            }
                          />
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* ── Tab 3: 图鉴收集进度 ── */}
          {tab === 'collection' && (
            <div className="space-y-5">
              {/* 总进度横幅 */}
              <div className="rounded-2xl border border-border bg-bg-primary p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-base font-bold text-text-primary">
                      {t('cookingWorkbench.collectionTitle')}
                    </h3>
                    <p className="mt-0.5 text-xs text-text-secondary">
                      {t('cookingWorkbench.collectionDesc')}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2.5">
                    <span className="text-lg font-bold text-accent tabular-nums">
                      {owned.size} / {totalRecipes}
                      <span className="ml-1.5 text-sm font-semibold text-text-secondary">
                        ({ownedPercent}%)
                      </span>
                    </span>
                    <button
                      type="button"
                      onClick={markZeroRareOwned}
                      className="rounded-lg border border-accent/35 bg-accent/10 px-3 py-1.5 text-xs font-semibold text-accent hover:bg-accent/20 transition-colors"
                    >
                      {t('cookingWorkbench.selectZeroRare')}
                    </button>
                    <button
                      type="button"
                      onClick={() => setOwned(new Set())}
                      disabled={owned.size === 0}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-bg-secondary px-3 py-1.5 text-xs font-medium text-text-secondary hover:bg-bg-hover hover:text-text-primary disabled:opacity-40 transition-colors"
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      {t('cookingWorkbench.clearProgress')}
                    </button>
                  </div>
                </div>
                <div className="h-2.5 w-full overflow-hidden rounded-full bg-bg-tertiary">
                  <div
                    className="h-full rounded-full bg-accent transition-all duration-300"
                    style={{ width: `${ownedPercent}%` }}
                  />
                </div>

                {/* 按厨具汇总 */}
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4 pt-1">
                  {applianceStats.map((stat) => (
                    <div
                      key={stat.id}
                      className="rounded-xl border border-border/70 bg-bg-secondary/70 p-3 space-y-2"
                    >
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-semibold text-text-primary">
                          {getApplianceLabel(stat.id)}
                        </span>
                        <span className="tabular-nums text-text-secondary">
                          {stat.owned} / {stat.total} ({stat.percent}%)
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-bg-tertiary">
                        <div
                          className={clsx(
                            'h-full rounded-full transition-all duration-200',
                            stat.owned === stat.total ? 'bg-success' : 'bg-accent',
                          )}
                          style={{ width: `${stat.percent}%` }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* 分类筛选 + 仅看未收集 */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setCollectionCategory('all')}
                    className={clsx(
                      'rounded-lg px-3.5 py-1.5 text-sm font-medium transition-colors border',
                      collectionCategory === 'all'
                        ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                        : 'bg-bg-primary text-text-secondary border-border hover:bg-bg-hover hover:text-text-primary',
                    )}
                  >
                    {t('cookingWorkbench.allCategories')}
                  </button>
                  {DISH_CATEGORIES.map((cat) => (
                    <button
                      key={cat.id}
                      type="button"
                      onClick={() => setCollectionCategory(cat.id)}
                      className={clsx(
                        'rounded-lg px-3.5 py-1.5 text-sm font-medium transition-colors border',
                        collectionCategory === cat.id
                          ? 'bg-accent/15 text-accent border-accent/45 font-semibold'
                          : 'bg-bg-primary text-text-secondary border-border hover:bg-bg-hover hover:text-text-primary',
                      )}
                    >
                      {getCategoryLabel(cat.id)}
                    </button>
                  ))}
                </div>

                <button
                  type="button"
                  onClick={() => setCollectionUnownedOnly((v) => !v)}
                  className={clsx(
                    'rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors',
                    collectionUnownedOnly
                      ? 'border-accent/50 bg-accent/15 text-accent font-semibold'
                      : 'border-border bg-bg-primary text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                  )}
                >
                  {t('cookingWorkbench.unownedOnly')}
                </button>
              </div>

              {/* 分组勾选表 */}
              <div className="space-y-4">
                {collectionCategories.map((cat) => {
                  const list = CUISINE_RECIPES.filter((r) => r.category === cat.id);
                  const catOwned = list.filter((r) => owned.has(r.id)).length;
                  const allOwned = catOwned === list.length;
                  const pct = Math.round((catOwned / Math.max(1, list.length)) * 100);
                  const visibleList = collectionUnownedOnly
                    ? list.filter((r) => !owned.has(r.id))
                    : list;

                  return (
                    <div
                      key={cat.id}
                      className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2.5">
                          <span className="text-base font-semibold text-text-primary">
                            {getCategoryLabel(cat.id)}
                          </span>
                          <span
                            className={clsx(
                              'rounded-full px-2.5 py-0.5 text-xs font-semibold tabular-nums',
                              allOwned
                                ? 'bg-success/15 text-success'
                                : 'bg-bg-tertiary text-text-secondary',
                            )}
                          >
                            {catOwned} / {list.length}
                          </span>
                          <span className="text-xs text-text-muted hidden sm:inline">
                            {getCategoryHint(cat.id)}
                          </span>
                        </div>
                        <button
                          type="button"
                          onClick={() => setCategoryOwnedAll(cat.id, !allOwned)}
                          className="text-xs font-semibold text-accent hover:underline"
                        >
                          {allOwned
                            ? t('cookingWorkbench.unselectAll')
                            : t('cookingWorkbench.selectAllCategory')}
                        </button>
                      </div>

                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-bg-tertiary">
                        <div
                          className={clsx(
                            'h-full rounded-full transition-all duration-200',
                            allOwned ? 'bg-success' : 'bg-accent',
                          )}
                          style={{ width: `${pct}%` }}
                        />
                      </div>

                      {visibleList.length > 0 ? (
                        <div className="flex flex-wrap gap-2">
                          {visibleList.map((recipe) => {
                            const checked = owned.has(recipe.id);
                            const displayNote = getRecipeNote(recipe);
                            return (
                              <button
                                key={recipe.id}
                                type="button"
                                onClick={() => toggleOwned(recipe.id)}
                                title={`${getApplianceLabel(recipe.appliance)} · ${
                                  recipe.stamina !== null
                                    ? t('cookingWorkbench.staminaTooltip', {
                                        stamina: recipe.stamina,
                                      })
                                    : t('cookingWorkbench.staminaTbd')
                                } · ${
                                  recipe.ingredients.length > 0
                                    ? recipe.ingredients.map((s) => getSlotLabel(s)).join(' + ')
                                    : t('cookingWorkbench.noFixedIngredients')
                                }${displayNote ? ` (${displayNote})` : ''}`}
                                className={clsx(
                                  'inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs transition-all',
                                  checked
                                    ? 'border-success/55 bg-success/12 text-text-primary font-semibold'
                                    : 'border-border bg-bg-secondary text-text-secondary hover:border-accent/40 hover:text-text-primary',
                                )}
                              >
                                <span
                                  className={clsx(
                                    'h-2 w-2 rounded-full shrink-0',
                                    recipe.quality === 'gold' && 'bg-amber-400',
                                    recipe.quality === 'purple' && 'bg-purple-400',
                                    recipe.quality === 'normal' && 'bg-emerald-400',
                                  )}
                                />
                                <span>{getRecipeName(recipe)}</span>
                                <span className="text-[11px] text-text-muted">
                                  {getApplianceLabel(recipe.appliance)}
                                </span>
                                {checked && <Check className="h-3.5 w-3.5 text-success shrink-0" />}
                              </button>
                            );
                          })}
                        </div>
                      ) : (
                        <p className="text-xs text-success font-medium">
                          {t('cookingWorkbench.categoryCompleted')}
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
