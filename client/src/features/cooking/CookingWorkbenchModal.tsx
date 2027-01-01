import { useEffect, useRef, useState } from 'react';
import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import {
  BookOpen,
  ChefHat,
  Compass,
  Flame,
  Sparkles,
  UtensilsCrossed,
  X,
  type LucideIcon,
} from 'lucide-react';
import { AlbumControls } from '@/components/items/AlbumControls';
import {
  HandbookBack,
  HandbookProgressPill,
  HandbookTabLabel,
  WorkbenchBackPill,
  WorkbenchNavigationBack,
  handbookSelected,
} from '@/components/ui/HandbookUI';
import { PlanButton } from '@/components/items/PlanButton';
import { AccountPicker } from '@/components/ui/AccountPicker';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { useModalFocusTrap } from '@/components/ui/Modal';
import { PageFrame, PageHeader, PageHeaderTabs } from '@/components/ui/PageFrame';
import { PageNotices } from '@/components/ui/PageNotices';
import { useTabEntry } from '@/components/ui/useTabEntry';
import { WorkbenchModalShell } from '@/components/ui/WorkbenchModalShell';
import { CookingAutoCookPanel } from './CookingAutoCookPanel';
import { CookingHandbookDetail } from './CookingHandbookDetail';
import { CookingInventoryPanel } from './CookingInventoryPanel';
import { CookingHandbook } from './CookingHandbook';
import { CookingRecipeCollection } from './CookingRecipeCollection';
import { CookingAccountBar, RecipeStatusControl, SyncCookingStationButton } from './CookingRecipeStatus';
import { useRecipeFilters } from './useRecipeFilters';
import { useRecipeNavigation, type CookingTab } from './useRecipeNavigation';
import { RECIPES, getRecipeBuffLabel, getRecipeName, type Recipe } from '@/catalog/recipes';
import { lastRead } from '@/records/account';
import { together, useOtherAccount, useRecordNotice } from '@/records/account/store';
import { useAutoCookPlanStore, useExplorePlanStore } from '@/records/cookingPlan/store';
import { markDishes, useCookingRecordStore } from '@/records/cooking/store';
import { useIngredientGroupStore } from '@/records/ingredientGroups/store';
import { ingredientsThere } from '@/records/inventory';
import { loadBackpack, useBackpack, useNoStock, useStockNotice } from '@/records/inventory/store';
import { isMarked } from '@/records/marks';
import { useRecipeStatuses } from '@/records/recipeStatus/store';

interface TabItem {
  id: CookingTab;
  label: string;
  icon: LucideIcon;
  badge?: number;
}

function BuffBadge({ recipe }: { recipe: Recipe }) {
  const { t } = useTranslation();
  if (recipe.buffFamily === 'none') {
    return (
      <span className="mp-pill mp-pill-neutral">
        {t('cookingWorkbench.pureStamina')}
      </span>
    );
  }
  return (
    <span className="mp-pill mp-accent-tint">
      <Sparkles className="h-3 w-3 shrink-0" />
      <span>{getRecipeBuffLabel(recipe)}</span>
      {recipe.buffChance !== null && (
        <span className="ml-0.5 rounded bg-bg-hover px-1.5 py-0.5 text-xs font-semibold leading-none tabular-nums">
          {recipe.buffChance === 100
            ? t('cookingWorkbench.buffGuaranteed')
            : `${recipe.buffChance}%`}
        </span>
      )}
    </span>
  );
}

function ModalHeader({ tabs, tab, onSelect, onClose, navigationBack }: {
  tabs: readonly TabItem[];
  tab: CookingTab;
  onSelect: (tab: CookingTab) => void;
  onClose: () => void;
  navigationBack?: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap items-center justify-between gap-4 border-b border-border bg-bg-secondary px-6 py-4">
      <div className="flex items-center gap-3.5 min-w-0">
        {navigationBack && <WorkbenchNavigationBack onBack={navigationBack} />}
        <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-accent/15 text-accent shrink-0 border border-accent/25">
          <ChefHat className="h-6 w-6" />
        </div>
        <div className="min-w-0">
          <h2 className="text-lg font-bold tracking-tight text-text-primary">
            {t('cookingWorkbench.title')}
          </h2>
          <p className="mt-0.5 text-xs text-text-secondary truncate">
            {t('cookingWorkbench.subtitle', { count: RECIPES.length })}
          </p>
        </div>
      </div>

      <div className="flex items-center gap-2.5">
        <div className="flex items-center gap-1 rounded-xl border border-border/80 bg-bg-tertiary/70 p-1">
          {tabs.map(({ id, label, icon: Icon, badge }) => {
            const active = tab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => onSelect(id)}
                className={clsx(
                  'inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold transition-all',
                  active
                    ? handbookSelected
                    : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                )}
              >
                <Icon className="h-4 w-4" />
                <span>{label}</span>
                {badge !== undefined && (
                  <span
                    className={clsx(
                      'rounded-full px-2 py-0.5 text-xs font-semibold tabular-nums',
                      active
                        ? 'bg-[var(--mp-selected-bg)] text-text-primary'
                        : 'bg-bg-primary text-text-secondary',
                    )}
                  >
                    {badge}
                  </span>
                )}
              </button>
            );
          })}
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-xl border border-transparent p-2 text-text-secondary hover:border-border hover:bg-bg-hover hover:text-text-primary transition-colors"
          aria-label={t('cookingWorkbench.closeAria')}
        >
          <X className="h-5 w-5" />
        </button>
      </div>
    </div>
  );
}

interface CookingWorkbenchModalProps {
  open: boolean;
  onClose: () => void;
  navigationBack?: () => void;
  variant?: 'modal' | 'page';
  initialRecipeId?: string | null;
  jumpSeq?: number;
  onJumpToNeighbor?: (id: string) => void;
}

export function CookingWorkbenchModal({
  open,
  onClose,
  navigationBack,
  variant = 'modal',
  initialRecipeId,
  jumpSeq,
  onJumpToNeighbor,
}: CookingWorkbenchModalProps) {
  const { t } = useTranslation();
  const isPage = variant === 'page';
  const { tab, openTab, detailRecipe, previousDetailRecipe, openDetail, pushDetail, popDetail, closeDetail } =
    useRecipeNavigation(open, isPage, initialRecipeId, jumpSeq);
  const body = useTabEntry(isPage ? tab : undefined);

  const dialog = useRef<HTMLDivElement>(null);
  const [showCollection, setShowCollection] = useState(false);

  // 按账号的两份记录：料理的烹饪等级、每道菜的状态和图鉴收集，背包里的食材（切换账号时跟着换）
  const backpackState = useBackpack();
  const backpack = lastRead(backpackState);
  const noStock = useNoStock();
  const otherAccount = useOtherAccount(useCookingRecordStore(lastRead)?.accounts ?? backpack?.accounts);
  const statuses = useRecipeStatuses();
  const { inventory, collected, statusById } = statuses;
  const known = useCookingRecordStore(state => state.record !== null);
  const owned = known ? statuses.owned : null;
  const toggleOwned = (id: string) => void markDishes([id], !isMarked(owned, id));
  useEffect(() => {
    if (!open) return;
    void useCookingRecordStore.getState().load();
    void loadBackpack();
  }, [open]);
  const filterState = useRecipeFilters(noStock);
  const [cookingNotice, stockNotice, groupsNotice] = [useRecordNotice(useCookingRecordStore), useStockNotice(), useRecordNotice(useIngredientGroupStore)];
  const autoCookCount = useAutoCookPlanStore((state) => state.plan.entries.length);
  const exploreCount = useExplorePlanStore((state) => state.plan.entries.length);

  useModalFocusTrap({
    active: open && !isPage,
    containerRef: dialog,
    onEscape: detailRecipe ? closeDetail : navigationBack ?? onClose,
  });

  if (!open) return null;

  const tabs: TabItem[] = [
    { id: 'recipes', label: t('cookingWorkbench.tabRecipes'), icon: BookOpen },
    {
      id: 'inventory',
      label: t('cookingWorkbench.tabInventory'),
      badge: inventory ? ingredientsThere(inventory) : undefined,
      icon: UtensilsCrossed,
    },
    { id: 'autoCook', label: t('cookingWorkbench.tabAutoCook'), badge: autoCookCount || undefined, icon: Flame },
    { id: 'explore', label: t('cookingWorkbench.tabExplore'), badge: exploreCount || undefined, icon: Compass },
  ];

  // 食谱收集进度，点击展开收集明细（页面放在页头，弹窗放在菜谱页顶部）
  const collectionPill = (
    <HandbookProgressPill
      label={t('handbook.recipeCollectionPill', '食谱收集')}
      current={owned && owned.size}
      total={RECIPES.length}
      expanded={showCollection}
      onClick={owned ? () => {
        openTab('recipes');
        setShowCollection((value) => !value);
      } : undefined}
    />
  );

  const detail = detailRecipe && (
    <CookingHandbookDetail
      key={detailRecipe.id}
      recipe={detailRecipe}
      owned={owned}
      buff={<BuffBadge recipe={detailRecipe} />}
      onToggleOwned={() => toggleOwned(detailRecipe.id)}
      statusSlot={<RecipeStatusControl recipeId={detailRecipe.id} {...statuses.of(detailRecipe.id)} />}
      actionSlot={known && <PlanButton recipe={detailRecipe} info={statusById.get(detailRecipe.id)} />}
      onRecipe={pushDetail}
      onNeighbor={onJumpToNeighbor}
      onIngredient={(id) => {
        filterState.byIngredient(id);
        openTab('recipes');
      }}
    />
  );

  const backToPrevious = previousDetailRecipe && <WorkbenchBackPill label={getRecipeName(previousDetailRecipe)} onClick={popDetail} />;

  const active = !isPage && detail ? null : tab;
  /** 不是当前账号的数量，写明是谁的；图鉴页签里总有选账号的框 */
  const whose = tab !== 'recipes' && otherAccount && <AccountPicker {...otherAccount} />;
  const planning = active === 'autoCook' || active === 'explore';
  const workbenchContent = (
    <>
      {isPage ? (
        <PageHeader
          title={t('redesign.nav.cooking')}
          navigation={
            <PageHeaderTabs
              overflowLabel={t('common.more')}
              ariaLabel={t('cookingWorkbench.title')}
              activeId={tab}
              items={tabs.map(({ id, label, badge }) => ({ id, content: <HandbookTabLabel label={label} count={badge} /> }))}
              layoutKey={tabs.map(({ label, badge }) => `${label}${badge ?? ''}`).join('|')}
              onSelect={openTab}
            />
          }
          account={whose}
          context={collectionPill}
          actions={<AlbumControls />}
        />
      ) : (
        <ModalHeader tabs={tabs} tab={tab} onSelect={openTab} onClose={onClose} navigationBack={navigationBack} />
      )}
      <PageNotices notices={together([cookingNotice, stockNotice, planning ? groupsNotice : null])} className={isPage ? undefined : 'px-6 text-sm'} />

      {/* 主体滚动区 */}
      <div ref={body} className={clsx(isPage ? 'grow shrink-0' : 'flex-1 min-h-0 overflow-y-auto', 'flex flex-col px-3 py-3 md:px-6 md:py-5 space-y-4 md:space-y-5')}>
        {!isPage && detailRecipe && (
          <div key={detailRecipe.id}>
            <div className="flex flex-wrap items-center gap-2">
              <HandbookBack onBack={closeDetail} />
              {backToPrevious && <div className="mb-4">{backToPrevious}</div>}
            </div>
            {detail}
          </div>
        )}
        {!isPage && active !== null && whose && <div>{whose}</div>}
        {active === 'recipes' && (
          <div className="flex-1 flex flex-col gap-3">
            {/* 账号与烹饪等级、同步烹饪台；弹窗里没有页头，食谱收集和同步万象收藏也放在这里 */}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-cooking-recipes-toolbar>
              <CookingAccountBar />
              <div className="ml-auto flex flex-wrap items-center gap-2">
                {!isPage && collectionPill}
                <SyncCookingStationButton />
                {!isPage && <AlbumControls />}
              </div>
            </div>
            {showCollection && owned && <CookingRecipeCollection owned={owned} onClose={() => setShowCollection(false)} />}
            <CookingHandbook filterState={filterState} statuses={statuses} known={known} onOpen={openDetail} onToggleOwned={toggleOwned} />
          </div>
        )}

        {/* 只列库存材料 */}
        {active === 'inventory' && backpack && <CookingInventoryPanel account={backpack.accountKey} inventory={backpack.inventory} />}

        {/* 只在这里发起时用这里的方案 */}
        {active === 'autoCook' && (
          <CookingAutoCookPanel key="cook" statusById={statusById} inventory={inventory} noStock={noStock} collected={collected} />
        )}

        {/* 只放还没学会的菜，每道只探索；菜谱页卡片右下角的「+自动探索」也加到这里 */}
        {active === 'explore' && (
          <CookingAutoCookPanel key="explore" mode="explore" statusById={statusById} inventory={inventory} noStock={noStock} collected={collected} />
        )}
      </div>
      {isPage && detailRecipe && (
        <DialogFrame open onClose={closeDetail} title={getRecipeName(detailRecipe)} headerMeta={backToPrevious} width={780} closeLabel={t('common.close')}>
          {detail}
        </DialogFrame>
      )}
    </>
  );

  if (isPage) return <PageFrame scrollKey={tab}>{workbenchContent}</PageFrame>;
  return (
    <WorkbenchModalShell title={t('cookingWorkbench.title')} onClose={onClose} dialogRef={dialog}>
      {workbenchContent}
    </WorkbenchModalShell>
  );
}
