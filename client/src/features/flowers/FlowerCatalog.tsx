import { useCallback, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ArrowRight, Check, ChevronDown, Droplets, Eraser, RotateCcw, Sparkles, Sprout, Wand2,
} from 'lucide-react';
import clsx from 'clsx';
import { WATER_BONUS_INFO } from '@/catalog/flowerGarden';
import {
  FLOWER_FAMILIES, buildBreedingTree, flowerColorSummary, flowerKey, getFamilyColorTiers, getFamilyRecipes, getFlowerIconName,
  type FlowerColorId, type FlowerFamilyId, type FlowerRecipe,
} from '@/catalog/flowerHybrid';
import { buildBreedRecommendations, nextNewFlowers } from '@/records/flowerBreeding';
import type { FlowerInventory } from '@/records/flowerInventory';
import { getFamilyName, getFlowerCategoryLabel, getFlowerDisplayName } from '@/catalog/flowerLabels';
import { matchesHandbookQuery } from '@/catalog/gameNames';
import { countMarked, isMarked, matchesProgress, type Marked } from '@/records/marks';
import { countText } from '@/utils/uiText';
import { flowerIsletName, flowerPinyin, getFlowerDetails, localizeFlowerText, SHOP_FLOWER_KEYS } from '@/catalog/handbookFlowers';
import { flowerGiftReactions } from '@/catalog/giftReactions';
import { neighbors } from '@/catalog/handbookNeighbors';
import { countGifts, EMPTY_NEIGHBOR_GIFT_FILTER, matchesGiftFilter } from '@/catalog/neighborGifts';
import { ColorChip } from './FlowerColorChip';
import { FlowerScanButton } from './FlowerPlacementPanel';
import { RouteDetails } from './FlowerStock';
import { HandbookBatchMarkButton } from '@/components/items/HandbookBatchMarkButton';
import { CollectIconHint } from '@/components/items/CollectIcon';
import { HandbookItemIcon } from '@/components/items/HandbookItemIcon';
import {
  HandbookFilterRow,
  HandbookLayoutToggle,
  HandbookSearch,
  handbookSelected,
  type HandbookLayout,
  type ProgressFilter,
} from '@/components/ui/HandbookUI';
import { NeighborGiftSelect } from '@/components/items/NeighborGiftSelect';
import { SelectDropdown } from '@/components/ui/SelectDropdown';
import { BreedingTreeView, FlowerRecipeCard, FlowerRecipeListRow } from './RecipeItems';

/** 花系点选按这三类各占一行 */
const FLOWER_FAMILY_GROUPS = ['permanent', 'starsea', 'seasonal'] as const;

// 入口持有筛选和反查目标，切回图鉴时恢复选择。
export function useCatalogFilters() {
  // 「能直接杂交出的新花」和「手头能配」两个列表，默认都收起，同时只展开一个
  const [nextView, setNextView] = useState<'new' | 'stock' | null>(null);
  const [selectedFamily, setSelectedFamily] = useState<FlowerFamilyId>('moon_rose');
  const [selectedTargetColor, setSelectedTargetColor] = useState<FlowerColorId>('black_velvet');
  const [query, setQuery] = useState('');
  const [progressFilter, setProgressFilter] = useState<ProgressFilter>('all');
  const [neighborGift, setNeighborGift] = useState(EMPTY_NEIGHBOR_GIFT_FILTER);
  const [layout, setLayout] = useState<HandbookLayout>('grid');

  // 切换花系时自动选中该花系最高代的稀有色作为默认反查目标
  const handleSelectFamily = useCallback((fam: FlowerFamilyId) => {
    setSelectedFamily(fam);
    const tiers = getFamilyColorTiers(fam);
    const rarest = tiers[tiers.length - 1];
    if (rarest) setSelectedTargetColor(rarest.color);
  }, []);

  const resetForTarget = useCallback((family: FlowerFamilyId, color?: FlowerColorId) => {
    setQuery('');
    setProgressFilter('all');
    setNeighborGift(EMPTY_NEIGHBOR_GIFT_FILTER);
    // 从排阵进入时只指定花系，沿用手动选花系时的默认反查花色。
    if (color === undefined) return handleSelectFamily(family);
    setSelectedFamily(family);
    setSelectedTargetColor(color);
  }, [handleSelectFamily]);

  return {
    selectedFamily, handleSelectFamily, selectedTargetColor, setSelectedTargetColor, resetForTarget,
    nextView, setNextView, query, setQuery, progressFilter, setProgressFilter,
    neighborGift, setNeighborGift, layout, setLayout,
  };
}

interface FlowerCatalogProps {
  filters: ReturnType<typeof useCatalogFilters>;
  owned: Marked;
  markOwned: (keys: readonly string[], checked: boolean) => Promise<boolean>;
  resetOwned: () => void;
  inventory: FlowerInventory;
  available: FlowerInventory;
  toggleOwned: (family: FlowerFamilyId, color: FlowerColorId) => void;
  setStock: (family: FlowerFamilyId, color: FlowerColorId, count: number) => void;
  setFamilyOwnedAll: (family: FlowerFamilyId, selectAll: boolean) => void;
  clearInventory: () => void;
  onSearchAggregator?: (query: string) => void;
  onDetail: (target: { family: FlowerFamilyId; color: FlowerColorId }) => void;
  onSimulate: (recipe: FlowerRecipe) => void;
}

export function FlowerCatalog({
  filters, owned, markOwned, resetOwned, inventory, available, toggleOwned, setStock, setFamilyOwnedAll,
  clearInventory, onSearchAggregator, onDetail, onSimulate,
}: FlowerCatalogProps) {
  const { t, i18n } = useTranslation();
  const {
    selectedFamily, handleSelectFamily, selectedTargetColor, setSelectedTargetColor,
    nextView, setNextView, query, setQuery, progressFilter, setProgressFilter,
    neighborGift, setNeighborGift, layout, setLayout,
  } = filters;

  /** First seed shop or islet, translated; Chinese-only sources are hidden in other UI languages. */
  const flowerSourceLabel = (info: ReturnType<typeof getFlowerDetails>) => {
    const shop = info?.seed?.shops?.[0]?.name;
    if (shop) return localizeFlowerText(shop, t, i18n.language);
    const islet = info?.acquisition[0];
    return islet && flowerIsletName(islet, i18n.language);
  };
  const familyTiers = useMemo(() => getFamilyColorTiers(selectedFamily), [selectedFamily]);
  const familyRecipes = useMemo(() => getFamilyRecipes(selectedFamily), [selectedFamily]);
  const matchesFamily = (family: FlowerFamilyId, color: FlowerColorId, search = query) =>
    matchesHandbookQuery(search, getFamilyName(family), flowerPinyin[family], getFlowerDisplayName(family, color), getFlowerIconName(family, color));
  const matchesGift = (family: FlowerFamilyId, color: FlowerColorId, gift = neighborGift) =>
    matchesGiftFilter(gift, (neighborId) => flowerGiftReactions(family, color, neighborId));
  const matchingFamilies = (search: string, gift = neighborGift) =>
    FLOWER_FAMILIES.filter(({ id }) =>
      getFamilyColorTiers(id).some(({ color }) => matchesFamily(id, color, search) && matchesGift(id, color, gift)));
  const giftCounts = useMemo(
    () => countGifts(
      FLOWER_FAMILIES.flatMap(({ id: family }) => getFamilyColorTiers(family).map(({ color }) => ({ family, color }))),
      neighbors.map(({ id }) => id),
      ({ family, color }, neighborId) => flowerGiftReactions(family, color, neighborId),
    ),
    [],
  );
  const visibleFamilies = matchingFamilies(query);
  const visibleColors = familyTiers.filter(({ color }) => matchesFamily(selectedFamily, color) &&
    matchesGift(selectedFamily, color) && matchesProgress(progressFilter, isMarked(owned, flowerKey(selectedFamily, color))));
  const breedingTree = useMemo(
    () => buildBreedingTree(selectedFamily, selectedTargetColor),
    [selectedFamily, selectedTargetColor],
  );
  const nextUnlockables = useMemo(() => nextNewFlowers(owned, inventory, available), [owned, inventory, available]);
  /** 手头的花现在能配的全部组合（原「种花看板」的「现在能配」）：两个父本各 1 朵，自交要 2 朵 */
  const stockCombos = useMemo(() => buildBreedRecommendations(available), [available]);
  const selectedTargetOwned = isMarked(owned, flowerKey(selectedFamily, selectedTargetColor));

  const RecipeItem = layout === 'list' ? FlowerRecipeListRow : FlowerRecipeCard;
  const recipeItems = visibleColors.map(({ color, generation }) => {
    const info = getFlowerDetails(selectedFamily, color);
    return (
      <RecipeItem
        key={color}
        family={selectedFamily}
        color={color}
        generation={generation}
        name={getFlowerDisplayName(selectedFamily, color)}
        quality={info?.quality ?? (generation ? 'blue' : 'common')}
        genText={
          generation === 0
            ? t('flowerWorkbench.baseParent')
            : t('flowerWorkbench.genHybrid', { generation })
        }
        price={info?.price}
        source={flowerSourceLabel(info)}
        recipe={familyRecipes.find((entry) => entry.result === color)}
        isOwned={isMarked(owned, flowerKey(selectedFamily, color))}
        stock={inventory[flowerKey(selectedFamily, color)] ?? 0}
        onStock={(count) => setStock(selectedFamily, color, count)}
        onOpen={() => {
          setSelectedTargetColor(color);
          onDetail({ family: selectedFamily, color });
        }}
        onToggleOwned={() => toggleOwned(selectedFamily, color)}
        onSimulate={onSimulate}
        onShopSearch={onSearchAggregator}
      />
    );
  });

  return (
    <div className="space-y-3">
      {/* 统一筛选浮层卡片：工具行 + 花系芯片行 */}
      <div className="mp-surface px-3.5 py-3 flex flex-col gap-2.5">
        <HandbookFilterRow className="gap-2">
          <HandbookSearch
            value={query}
            placeholder={t('flowerWorkbench.searchPlaceholder')}
            onChange={(value) => {
              setQuery(value);
              const matches = matchingFamilies(value);
              if (matches.length && (value.trim() || !matches.some(f => f.id === selectedFamily))) {
                handleSelectFamily(matches[0].id);
              }
            }}
          />
          <SelectDropdown
            triggerClassName="mp-control-sm"
            value={owned ? progressFilter : 'all'}
            disabled={!owned}
            onChange={(id) => {
              if (id === 'all' || id === 'owned' || id === 'missing') setProgressFilter(id);
            }}
            ariaLabel={t('handbook.progress')}
            options={['all', 'missing', 'owned'].map((id) => ({
              value: id,
              label: id === 'all' ? `${t('handbook.progress')}：${t('handbook.labels.all')}` : t(`handbook.labels.${id}`),
            }))}
          />
          <NeighborGiftSelect
            value={neighborGift}
            counts={giftCounts}
            onChange={(next) => {
              setNeighborGift(next);
              // 当前花系里没有对方喜欢的花时，跳到第一个有的花系
              const matches = matchingFamilies(query, next);
              if (matches.length && !matches.some((family) => family.id === selectedFamily)) {
                handleSelectFamily(matches[0].id);
              }
            }}
          />
          <HandbookBatchMarkButton
            ids={visibleColors.map(({ color }) => flowerKey(selectedFamily, color))}
            owned={owned}
            onApply={markOwned}
            className="ml-auto"
            showWhenEmpty
          />
          <HandbookLayoutToggle value={layout} onChange={setLayout} />
        </HandbookFilterRow>

        {/* 花系按常驻 / 星海 / 赛季分三行，每行自动换行，不用横向滚动 */}
        <div className="pt-2 border-t border-border/60 flex flex-col gap-1.5" data-flower-family-rows>
          {FLOWER_FAMILY_GROUPS.map((group) => {
            const families = visibleFamilies.filter((fam) => fam.category === group);
            if (families.length === 0) return null;
            return (
              <div key={group} className="flex items-start gap-2" data-flower-family-group={group}>
                <span className="w-16 shrink-0 pt-1 text-caption font-semibold text-text-muted">
                  {getFlowerCategoryLabel(group)}
                </span>
                <div className="flex min-w-0 flex-1 flex-wrap gap-1.5">
                  {families.map((fam) => {
                    const active = fam.id === selectedFamily;
                    const tiers = getFamilyColorTiers(fam.id);
                    const famOwned = countMarked(owned, tiers.map((item) => flowerKey(fam.id, item.color)));
                    return (
                      <button
                        key={fam.id}
                        aria-pressed={active}
                        type="button"
                        onClick={() => handleSelectFamily(fam.id)}
                        className={clsx('mp-dex-chip sm', active && 'active')}
                      >
                        {tiers[0] && (
                          <HandbookItemIcon
                            name={getFlowerIconName(fam.id, tiers[0].color)}
                            size={15}
                          />
                        )}
                        <span>{getFamilyName(fam.id)}</span>
                        <span className="opacity-70 tabular-nums text-caption">
                          {countText(famOwned)}/{tiers.length}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* 收集（原「收集进度」页签）：总数在页头或页签上，这里是当前花系和下一步能直接杂交出的新花 */}
      <div className="mp-surface px-3.5 py-2.5 space-y-2.5" data-flower-progress>
        {(() => {
          const famOwned = countMarked(owned, familyTiers.map((item) => flowerKey(selectedFamily, item.color)));
          const allOwned = famOwned === familyTiers.length;
          return (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs text-text-secondary">
              <span className="text-sm font-semibold text-text-primary">
                {t('flowerWorkbench.familyProgress', {
                  family: getFamilyName(selectedFamily),
                  owned: countText(famOwned),
                  total: familyTiers.length,
                })}
              </span>
              <button
                type="button"
                onClick={() => setFamilyOwnedAll(selectedFamily, !allOwned)}
                disabled={!owned}
                className="font-semibold text-text-primary hover:underline disabled:opacity-40"
              >
                {allOwned ? t('flowerWorkbench.keepBaseOnly') : t('flowerWorkbench.selectAllFamily')}
              </button>
              <span className="ml-auto inline-flex flex-wrap items-center gap-2">
                <FlowerScanButton />
                {/* 商店花的数量不计，只剩它们时没有可清空的 */}
                {Object.keys(inventory).some((key) => !SHOP_FLOWER_KEYS.has(key)) && (
                  <button
                    type="button"
                    onClick={clearInventory}
                    className="mp-btn mp-btn-sm mp-btn-ghost"
                    data-flower-stock-clear
                  >
                    <Eraser className="h-3.5 w-3.5" />
                    {t('flowerWorkbench.stockClear')}
                  </button>
                )}
                {nextUnlockables && (
                  <button
                    type="button"
                    onClick={() => setNextView((view) => (view === 'new' ? null : 'new'))}
                    aria-expanded={nextView === 'new'}
                    className="mp-btn mp-btn-sm"
                    data-flower-next-toggle
                  >
                    <Sparkles className="h-3.5 w-3.5 text-accent" />
                    {t('flowerWorkbench.nextUnlockablesShort', { count: nextUnlockables.length })}
                    <ChevronDown className={clsx('h-3.5 w-3.5 transition-transform', nextView === 'new' && 'rotate-180')} />
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setNextView((view) => (view === 'stock' ? null : 'stock'))}
                  aria-expanded={nextView === 'stock'}
                  className="mp-btn mp-btn-sm"
                  data-flower-stock-toggle
                >
                  <Sprout className="h-3.5 w-3.5 text-accent" />
                  {t('flowerWorkbench.stockCombos', { count: stockCombos.length })}
                  <ChevronDown className={clsx('h-3.5 w-3.5 transition-transform', nextView === 'stock' && 'rotate-180')} />
                </button>
                <button
                  type="button"
                  onClick={resetOwned}
                  disabled={!owned}
                  className="mp-btn mp-btn-sm mp-btn-ghost"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  {t('flowerWorkbench.resetToBase')}
                </button>
              </span>
            </div>
          );
        })()}
        {nextView === 'stock' && (
          // 商店花不限量，任何时候都至少配得出一组，列表不会空
          <div className="grid grid-cols-1 gap-x-3 md:grid-cols-2" data-flower-stock-list>
            {stockCombos.map((item) => (
              <div
                key={item.id}
                className="flex items-center justify-between gap-3 border-b border-border px-1 py-2"
              >
                <div className="flex flex-wrap items-center gap-1.5 text-sm">
                  <span className="font-semibold text-text-primary mr-1">
                    {getFamilyName(item.family)}
                  </span>
                  <ColorChip family={item.family} color={item.parentA} size="sm" />
                  {item.selfCross ? (
                    <span className="text-text-secondary font-bold">×2</span>
                  ) : (
                    <>
                      <span className="text-text-secondary font-bold">+</span>
                      <ColorChip family={item.family} color={item.parentB} size="sm" />
                    </>
                  )}
                  <ArrowRight className="h-4 w-4 text-text-secondary" />
                  <ColorChip family={item.family} color={item.result} size="sm" />
                </div>
                <button
                  type="button"
                  onClick={() => onSimulate(item.recipe)}
                  className="mp-btn mp-btn-sm shrink-0"
                >
                  <Wand2 className="h-3.5 w-3.5" />
                  {t('flowerWorkbench.goLayout')}
                </button>
              </div>
            ))}
          </div>
        )}
        {nextView === 'new' && nextUnlockables && (
          nextUnlockables.length > 0 ? (
            <div className="grid grid-cols-1 gap-x-3 md:grid-cols-2" data-flower-next-list>
              {nextUnlockables.map((recipe) => (
                <div
                  key={recipe.id}
                  className="flex items-center justify-between gap-3 border-b border-border px-1 py-2"
                >
                  <div className="flex flex-wrap items-center gap-1.5 text-sm">
                    <span className="font-semibold text-text-primary mr-1">
                      {getFamilyName(recipe.family)}
                    </span>
                    <ColorChip family={recipe.family} color={recipe.parentA} size="sm" />
                    <span className="text-text-secondary font-bold">+</span>
                    <ColorChip family={recipe.family} color={recipe.parentB} size="sm" />
                    <ArrowRight className="h-4 w-4 text-text-secondary" />
                    <ColorChip family={recipe.family} color={recipe.result} size="sm" />
                    <RouteDetails recipe={recipe} stock={available} />
                  </div>
                  <button
                    type="button"
                    onClick={() => onSimulate(recipe)}
                    className="mp-btn mp-btn-sm shrink-0"
                  >
                    <Wand2 className="h-3.5 w-3.5" />
                    {t('flowerWorkbench.goLayout')}
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-sm text-text-secondary">{t('flowerWorkbench.noNextUnlockables')}</p>
          )
        )}
      </div>

      {/* 自适应网格 / 容器响应列表；先说明卡片图标的用法，不然看不出能点 */}
      <CollectIconHint known={owned !== null} count={visibleColors.length} hint={t('flowerWorkbench.cardHint')} spacing="stack">
        {visibleColors.length > 0 && <span aria-live="polite">
          {t('handbook.flowerSummary', flowerColorSummary(visibleColors))}
        </span>}
      </CollectIconHint>
      {visibleColors.length > 0 ? (
        layout === 'list' ? (
          <div className="@container w-full" data-flower-list-stage="true">
            <div className="hidden @[940px]:grid @[940px]:grid-cols-[262px_minmax(0,1fr)_96px_88px] @[1120px]:grid-cols-[292px_minmax(0,1fr)_110px_96px] @[1400px]:grid-cols-[332px_minmax(0,1fr)_124px_108px] items-center gap-3 @[1120px]:gap-3.5 @[1400px]:gap-5 px-3.5 @[1120px]:px-4 @[1400px]:px-5 pt-0.5 pb-1.5 text-caption font-semibold text-text-muted">
              <span>{t('flowerWorkbench.listColFlower')}</span>
              <span>{t('flowerWorkbench.listColFormulaSource')}</span>
              <span className="text-right">{t('flowerWorkbench.listColPrice')}</span>
              <span className="text-right">{t('flowerWorkbench.listColAction')}</span>
            </div>
            <div className="flex flex-col gap-3 @[940px]:gap-2">
              {recipeItems}
            </div>
          </div>
        ) : (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(285px,1fr))] gap-3 items-stretch" data-flower-grid="true">
            {recipeItems}
          </div>
        )
      ) : (
        <p className="text-sm text-text-secondary">{t('handbook.noResults')}</p>
      )}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* 左侧：目标花色 + 浇水速查（配方都在右侧的繁育路线里） */}
        <div className="lg:col-span-5 space-y-5">
          <div className="mp-surface p-5 space-y-4">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-base font-semibold text-text-primary">
                {t('flowerWorkbench.selectTargetTitle', {
                  family: getFamilyName(selectedFamily),
                })}
              </h3>
              <span className="rounded-full bg-bg-tertiary px-2.5 py-0.5 text-xs font-medium text-text-secondary">
                {t('flowerWorkbench.totalColors', { count: familyTiers.length })}
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              {familyTiers.map(({ color, generation }) => {
                const isTarget = selectedTargetColor === color;
                const isColorOwned = isMarked(owned, flowerKey(selectedFamily, color));
                return (
                  <button
                    key={color}
                    type="button"
                    onClick={() => setSelectedTargetColor(color)}
                    className={clsx(
                      'flex items-center justify-between gap-2 rounded-xl border px-3 py-2.5 text-left transition-all',
                      isTarget
                        ? handbookSelected
                        : 'border-border bg-bg-secondary hover:border-accent/40 hover:bg-bg-hover',
                    )}
                  >
                    <ColorChip family={selectedFamily} color={color} size="sm" />
                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="text-xs font-medium text-text-secondary">
                        {generation === 0
                          ? t('flowerWorkbench.genBase')
                          : t('flowerWorkbench.genN', { n: generation })}
                      </span>
                      {isColorOwned && <Check className="h-3.5 w-3.5 text-success" />}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* 官方浇水杂交加成速查 */}
          <div className="mp-surface p-5 space-y-3.5">
            <div className="flex items-center gap-2">
              <Droplets className="h-4.5 w-4.5 text-accent" />
              <h3 className="text-base font-semibold text-text-primary">
                {t('flowerWorkbench.waterBonusTitle')}
              </h3>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-1">
              <div className="p-3.5 space-y-2">
                <p className="text-sm font-semibold text-text-primary">
                  {t('flowerWorkbench.friendWater')}
                </p>
                <div className="grid grid-cols-4 gap-1.5">
                  {WATER_BONUS_INFO.guest.map((g) => (
                    <div
                      key={g.count}
                      className="px-2 py-1.5 text-center"
                    >
                      <div className="text-xs text-text-secondary">
                        {t('flowerWorkbench.waterCount', { count: g.count })}
                      </div>
                      <div className="text-sm font-bold text-text-primary tabular-nums">
                        +{g.percent}%
                      </div>
                    </div>
                  ))}
                </div>
              </div>
              <div className="p-3.5 space-y-2">
                <p className="text-sm font-semibold text-text-primary">
                  {t('flowerWorkbench.npcWater')}
                </p>
                <div className="grid grid-cols-4 gap-1.5">
                  {WATER_BONUS_INFO.npc.map((n) => (
                    <div
                      key={n.count}
                      className="px-2 py-1.5 text-center"
                    >
                      <div className="text-xs text-text-secondary">
                        {t('flowerWorkbench.waterCount', { count: n.count })}
                      </div>
                      <div className="text-sm font-bold text-text-primary tabular-nums">
                        +{n.percent}%
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* 右侧：递归多代反查路线树 */}
        <div className="lg:col-span-7 space-y-5">
          <div className="mp-surface p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border/70 pb-3.5">
              <div className="flex items-center gap-2.5">
                <h3 className="text-base font-bold text-text-primary">
                  {t('flowerWorkbench.breedingTreeTitle')}
                </h3>
                <span className="text-text-secondary">·</span>
                <span className="text-base font-semibold text-text-primary">
                  {getFlowerDisplayName(selectedFamily, selectedTargetColor)}
                </span>
              </div>
              <button
                type="button"
                onClick={() => toggleOwned(selectedFamily, selectedTargetColor)}
                disabled={!owned}
                className={clsx(
                  'inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-40',
                  selectedTargetOwned
                    ? 'border-success/50 bg-success/15 text-text-primary hover:bg-success/20'
                    : 'border-border bg-bg-secondary text-text-secondary hover:border-accent/40 hover:text-text-primary',
                )}
              >
                <Check className="h-3.5 w-3.5" />
                {selectedTargetOwned
                  ? t('flowerWorkbench.markedOwned')
                  : t('flowerWorkbench.markOwned')}
              </button>
            </div>

            <BreedingTreeView
              node={breedingTree}
              owned={owned}
              onSimulateRecipe={onSimulate}
            />
          </div>

        </div>
      </div>
    </div>
  );
}
