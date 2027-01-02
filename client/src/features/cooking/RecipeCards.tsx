import { type ReactNode } from 'react';
import { useDetailTrigger } from '@/hooks/useDetailTrigger';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { uiLanguage } from '@/i18n';
import type { TFunction } from 'i18next';
import { GAME_ICONS } from '@/assets/gameIcons';
import { HandbookItemIcon } from '@/components/items/HandbookItemIcon';
import { CollectIcon } from '@/components/items/CollectIcon';
import { isMarked, type Marked } from '@/records/marks';
import { qualityClass } from '@/components/items/qualityClass';
import {
  getApplianceLabel,
  getCategoryLabel,
  getQualityLabel,
  getRecipeBuffLabel,
  getRecipeName,
  getRecipeTagLabel,
  getSlotLabel,
  type CookingApplianceId,
  type Recipe,
  type IngredientSlot,
} from '@/catalog/recipes';
import { cookingMaterialName } from '@/catalog/cookingMaterialName';
import { cookingProfit, recipeValue, staminaPerCoin, type RecipeValue } from '@/catalog/recipeValue';
import { signed } from '@/utils/signed';

export const APPLIANCE_ICON_MAP: Partial<Record<CookingApplianceId, string>> = {
  pot: GAME_ICONS.appliancePot,
  oven: GAME_ICONS.applianceOven,
  juicer: GAME_ICONS.applianceJuicer,
};

function getZeroSlotHint(recipe: Recipe, t: TFunction): string {
  if (recipe.category === 'miracle' && recipe.tags.length > 0) {
    return t('cookingWorkbench.miracleEmptyHint', {
      tag: getRecipeTagLabel(recipe.tags[0]),
    });
  }
  if (recipe.category === 'mysterious') {
    return t('cookingWorkbench.mysteriousEmptyHint');
  }
  return t('cookingWorkbench.noFixedIngredients');
}

function CookingApplianceCell({
  appliance,
  size = 'card',
}: {
  appliance: CookingApplianceId;
  size?: 'card' | 'list';
}) {
  const { t } = useTranslation();
  const iconSrc = APPLIANCE_ICON_MAP[appliance];
  const label =
    appliance === 'any'
      ? t('cookingWorkbench.applianceAnyCard')
      : getApplianceLabel(appliance);

  const iconClass =
    size === 'card'
      ? appliance === 'oven'
        ? 'w-[28px] h-[28px] -mx-[2px] -translate-y-[1px]'
        : appliance === 'pot'
          ? 'w-[26px] h-[26px] -ml-[1px]'
          : 'w-[23px] h-[23px] -mx-[3px] translate-y-[0.5px]'
      : appliance === 'oven'
        ? 'w-[27px] h-[27px] -mx-[2px] -translate-y-[1px]'
        : appliance === 'pot'
          ? 'w-[25px] h-[25px] -ml-[1px]'
          : 'w-[22px] h-[22px] -mx-[3px] translate-y-[0.5px]';

  return (
    <span
      className={clsx(
        'inline-flex items-center justify-start gap-1 min-h-[24px] max-w-full text-body leading-4 [overflow-wrap:anywhere]',
        iconSrc ? 'font-semibold text-text-secondary' : 'font-medium text-text-muted',
      )}
    >
      {iconSrc && (
        <img
          src={iconSrc}
          alt=""
          aria-hidden="true"
          className={clsx('object-contain block shrink-0', iconClass)}
        />
      )}
      <span>{label}</span>
    </span>
  );
}

function StaticIngredientChips({
  recipe,
  onOpen,
}: {
  recipe: Recipe;
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  if (recipe.ingredients.length === 0) {
    return (
      <span className="inline-flex items-center min-h-[24px] text-caption text-text-muted">
        {getZeroSlotHint(recipe, t)}
      </span>
    );
  }
  return (
    <>
      {recipe.ingredients.map((slot: IngredientSlot, idx: number) => {
        const slotText = getSlotLabel(slot);
        const isRare = slot.quality !== 'normal';
        const title = isRare
          ? t('cookingWorkbench.slotQualityTitle', {
              slot: slotText,
              quality: getQualityLabel(slot.quality),
            })
          : undefined;
        return (
          <span
            key={`${recipe.id}-slot-${idx}`}
            data-mp-tooltip={title}
            onClick={isRare ? onOpen : undefined}
            className={clsx(
              'mp-cook-ing-chip',
              isRare && 'relative z-10 cursor-pointer',
              slot.quality === 'gold' && 'is-gold',
              slot.quality === 'purple' && 'is-purple',
            )}
          >
            {slotText}
          </span>
        );
      })}
    </>
  );
}

function CatalogBuffBadge({ recipe }: { recipe: Recipe }) {
  if (recipe.buffFamily === 'none') return null;
  return (
    <span className="inline-flex items-center h-[24px] px-2 rounded-xs bg-[var(--mp-accent-soft)] text-accent text-caption font-semibold leading-none whitespace-nowrap max-w-full truncate">
      {getRecipeBuffLabel(recipe)}
    </span>
  );
}

function StaminaReadout({
  stamina,
  className,
}: {
  stamina: number | null;
  className?: string;
}) {
  const { t } = useTranslation();
  if (stamina === null) {
    return (
      <span className={clsx('text-caption text-text-muted whitespace-nowrap', className)}>
        {t('cookingWorkbench.staminaTbd')}
      </span>
    );
  }
  return (
    <div className={clsx('inline-flex items-center gap-1 whitespace-nowrap tabular-nums', className)}>
      <span className="text-body font-semibold leading-none text-text-secondary">
        {t('cookingWorkbench.staminaShort')}
      </span>
      <span className="inline-flex items-center text-reading font-bold leading-none text-text-primary tracking-[-0.02em]">
        <span className="text-body font-bold leading-none mr-[0.5px] -translate-y-[0.5px]">+</span>
        <span>{stamina}</span>
      </span>
    </div>
  );
}

const NAMES_IN_HINT = 4;

/** 每格用的是哪种食材、多少钱，和做好卖多少 */
function valueHint({ sale, slots }: RecipeValue, language: string, t: TFunction): string {
  const detail = slots.map(({ slot, price, materials }) => {
    const names = materials.slice(0, NAMES_IN_HINT).map(({ id, name }) => cookingMaterialName(id, name, language)).join(' / ');
    const more = materials.length > NAMES_IN_HINT ? ` ${t('cookingWorkbench.valueHintMore', { count: materials.length })}` : '';
    return `${getSlotLabel(slot)} · ${price} · ${names}${more}`;
  }).join('\n');
  return t('cookingWorkbench.valueHint', { detail, sale });
}

/** 正按哪一项排序，那一项用强调色 */
export type HighlightedValue = 'efficiency' | 'profit' | null;

/** 材料价、性价比（力气/碎钱）和做好卖掉的收益；没有固定食材的菜不显示 */
function ValueReadout({ recipe, highlight = null, onOpen, className }: {
  recipe: Recipe;
  highlight?: HighlightedValue;
  onOpen: () => void;
  className?: string;
}) {
  const { t, i18n } = useTranslation();
  const value = recipeValue(recipe);
  const profit = cookingProfit(recipe);
  if (!value || profit === null) return null;
  const efficiency = staminaPerCoin(recipe);
  const parts = [
    { key: 'cost', label: t('cookingWorkbench.valueCost'), text: String(value.cost) },
    ...(efficiency === null ? [] : [{ key: 'efficiency', label: t('cookingWorkbench.valueEfficiency'), text: efficiency.toFixed(2) }]),
    { key: 'profit', label: t('cookingWorkbench.valueProfit'), text: signed(profit) },
  ];
  return (
    <div
      data-cooking-value={recipe.id}
      data-mp-tooltip={valueHint(value, uiLanguage(i18n.resolvedLanguage ?? i18n.language), t)}
      onClick={onOpen}
      className={clsx('relative z-10 flex cursor-pointer flex-wrap gap-x-3 gap-y-0.5 text-caption text-text-secondary tabular-nums', className)}
    >
      {parts.map(({ key, label, text }) => (
        <span key={key} data-value-highlight={key === highlight ? key : undefined}
          className={clsx('inline-flex items-baseline gap-1 whitespace-nowrap', key === highlight && 'text-accent')}>
          {label}
          <strong className={clsx('font-semibold', key !== highlight && 'text-text-primary')}>{text}</strong>
        </span>
      ))}
    </div>
  );
}

interface RecipeCardProps {
  recipe: Recipe;
  onOpen: () => void;
  collection?: { owned: Marked; onToggle: (id: string) => void };
  /** 当前账号下的菜谱状态（解锁、熟练度），可点击修改 */
  statusSlot?: ReactNode;
  /** 同时看多位友邻的反应时独占一行，避免挤掉解锁和库存标签。 */
  giftSlot?: ReactNode;
  highlight?: HighlightedValue;
  /** 网格卡片右下角的按钮（如「+自动探索」） */
  actionSlot?: ReactNode;
}

/** 菜的底色和游戏里一样：普通菜是蓝的，只有神秘料理是灰的 */
const dishQualityClass = ({ quality, category }: Recipe) =>
  qualityClass(quality === 'gold' ? 4 : quality === 'purple' ? 3 : category === 'mysterious' ? 1 : 2);

/** 底色表示品质，图标明暗表示图鉴收集。解锁和熟练度由状态标签单独显示。 */
function RecipeIcon({ recipe, collection, list = false }: Pick<RecipeCardProps, 'recipe' | 'collection'> & { list?: boolean }) {
  const { t } = useTranslation();
  return (
    <CollectIcon
      checked={isMarked(collection?.owned ?? null, recipe.id)}
      label={`${t('handbook.markOwned')} · ${getRecipeName(recipe)}`}
      onToggle={() => collection?.onToggle(recipe.id)}
      className={clsx(
        'border inline-flex items-center justify-center shrink-0 overflow-hidden',
        list ? 'mp-cook-row-thumb' : 'w-[72px] h-[72px] rounded-panel p-1',
        dishQualityClass(recipe),
      )}
    >
      <HandbookItemIcon name={recipe.name} size={64} className={clsx('!bg-transparent !p-0 !rounded-none', list && '!w-full !h-full')} />
    </CollectIcon>
  );
}

/** Artideck 定稿网格卡 */
export function RecipeGridCard({
  recipe,
  onOpen,
  collection,
  statusSlot,
  giftSlot,
  actionSlot,
  highlight,
}: RecipeCardProps) {
  const displayName = getRecipeName(recipe);
  const { trigger, openFromContent } = useDetailTrigger();

  return (
    <article
      data-cooking-card={recipe.id}
      className="relative [container-type:inline-size] w-full min-w-0 mp-surface py-[14px] px-[clamp(14px,5cqi,18px)] flex flex-col gap-3 transition-colors hover:border-border-strong text-text-primary"
    >
      {/* Header: 72×72 品质图框 + 固定 3 行头部 */}
      <div className="flex items-start gap-[clamp(16px,5.5cqi,20px)] min-w-0">
        <RecipeIcon recipe={recipe} collection={collection} />

        <div className="flex-1 min-w-0 min-h-[72px] pt-[1px] flex flex-col gap-[5px]">
          <button
            ref={trigger} data-mp-title-trigger=""
            type="button"
            onClick={onOpen}
            className="self-start max-w-[calc(100%-14px)] text-left text-heading font-bold text-text-primary truncate after:absolute after:inset-0 after:rounded-panel"
          >
            {displayName}
          </button>

          {/* Row 2: 分类（品质看图框底色；荤素、汤羹这些标签在详情里） */}
          <div className="flex items-center flex-wrap gap-1">
            <span className="mp-cook-tag">{getCategoryLabel(recipe.category)}</span>
          </div>

          {/* Row 3: 状态（无值仍占位保齐高度）；解锁条件在详情里 */}
          <div className="flex items-center gap-1 min-h-[18px] whitespace-nowrap overflow-hidden">
            {statusSlot}
          </div>
        </div>
      </div>

      {giftSlot}

      {/* Keep both rows aligned when a localized label exceeds the thumbnail width. */}
      <div className="grid grid-cols-[minmax(80px,max-content)_minmax(0,1fr)] items-start gap-y-3 gap-x-2">
        <CookingApplianceCell appliance={recipe.appliance} size="card" />
        <div className="flex min-w-0 flex-wrap items-center gap-[5px]">
          <StaticIngredientChips recipe={recipe} onOpen={openFromContent} />
        </div>
        <StaminaReadout stamina={recipe.stamina} className="h-[24px]" />
        <div className="flex min-w-0 items-center gap-2">
          <CatalogBuffBadge recipe={recipe} />
          {actionSlot && <span className="ml-auto shrink-0">{actionSlot}</span>}
        </div>
      </div>

      <ValueReadout recipe={recipe} highlight={highlight} onOpen={openFromContent} className="mt-auto justify-between border-t border-border/60 pt-2" />
    </article>
  );
}

/** 单 DOM 容器响应式列表行：通过 @container cooklist 在 L1(≥940) / L2(480–939) / 手机(<480) 间零重复节点切换 */
function RecipeListRow({
  recipe,
  onOpen,
  collection,
  statusSlot,
  highlight,
}: RecipeCardProps) {
  const displayName = getRecipeName(recipe);
  const { trigger, openFromContent } = useDetailTrigger();

  return (
    <article
      data-cooking-list-row={recipe.id}
      className="mp-cook-list-row relative min-w-0 mp-surface transition-colors hover:border-border-strong text-text-primary"
    >
      {/* 1. 菜品图框 + 标题与标签 */}
      <div className="mp-cook-row-dish">
        <RecipeIcon recipe={recipe} collection={collection} list />
        <div className="mp-cook-row-info">
          <div className="mp-cook-row-title-line">
            <button
              ref={trigger} data-mp-title-trigger=""
              type="button"
              onClick={onOpen}
              className="mp-cook-row-name text-left font-bold text-text-primary truncate after:absolute after:inset-0 after:rounded-panel"
            >
              {displayName}
            </button>
          </div>
          <div className="flex items-center flex-wrap gap-1">
            {statusSlot}
            <span className="mp-cook-tag">{getCategoryLabel(recipe.category)}</span>
          </div>
        </div>
      </div>

      {/* 2. 厨具 */}
      <div className="mp-cook-row-app">
        <CookingApplianceCell appliance={recipe.appliance} size="list" />
      </div>

      {/* 3. 静态食材芯片 */}
      <div className="mp-cook-row-ings">
        <StaticIngredientChips recipe={recipe} onOpen={openFromContent} />
      </div>

      {/* 4–6. 力气 / Buff / 材料价与收益（L1 下 display:contents 直入网格，L2 组成底栏，手机各占一行） */}
      <div className="mp-cook-row-bottom">
        <div className="mp-cook-row-benefit">
          <div className="mp-cook-row-stamina">
            <StaminaReadout stamina={recipe.stamina} />
          </div>
          <div className="mp-cook-row-buff">
            <CatalogBuffBadge recipe={recipe} />
          </div>
        </div>
        <ValueReadout recipe={recipe} highlight={highlight} onOpen={openFromContent} className="mp-cook-row-value" />
      </div>
    </article>
  );
}

export function RecipeList({
  recipes,
  onOpen,
  collection,
  renderStatus,
  highlight,
}: {
  recipes: readonly Recipe[];
  onOpen: (recipeId: string) => void;
  collection?: RecipeCardProps['collection'];
  renderStatus?: (recipeId: string) => ReactNode;
  highlight?: HighlightedValue;
}) {
  const { t } = useTranslation();

  return (
    <section data-cooking-list-stage="true" className="mp-cook-list-stage">
      <div className="mp-cook-l1-head text-caption font-semibold text-text-muted tracking-[0.01em]">
        <span>{t('cookingWorkbench.listColDish')}</span>
        <span>{t('cookingWorkbench.appliance')}</span>
        <span>{t('cookingWorkbench.listColIngredients')}</span>
        <span>{t('cookingWorkbench.buff')}</span>
        <span className="text-right">{t('cookingWorkbench.listColStamina')}</span>
        <span className="text-right">{t('cookingWorkbench.listColValue')}</span>
      </div>
      <div className="mp-cook-list-rows">
        {recipes.map((recipe) => {
          return (
            <RecipeListRow
              key={recipe.id}
              recipe={recipe}
              onOpen={() => onOpen(recipe.id)}
              collection={collection}
              statusSlot={renderStatus?.(recipe.id)}
              highlight={highlight}
            />
          );
        })}
      </div>
    </section>
  );
}
