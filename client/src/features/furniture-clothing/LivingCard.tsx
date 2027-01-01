import type { ReactNode } from 'react';
import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import { entryOf, type Inventory } from '@/records/inventory';
import { livingItemName, livingLabel, type LivingCatalog, type LivingItem } from '@/catalog/livingCatalog';
import { neighborVersionId } from '@/catalog/neighborVersion';
import { ShopSearchButton } from '@/components/items/ShopSearchButton';
import type { HandbookLayout } from '@/components/ui/HandbookUI';
import { CraftButton } from '@/components/items/CraftButton';
import { livingPlace, livingWaySummary, neighborWay } from '@/components/items/livingCardInfo';
import { LivingThumb } from '@/components/items/LivingThumb';
import { WishButton } from '@/components/items/WishButton';

const CARD = 'relative min-w-0 rounded-panel border border-border bg-bg-elevated px-3.5 shadow-[var(--mp-card-shadow)] transition-colors hover:border-border-strong';
/** 列表的一行：宽时分成名称、套组、来源、操作四列，窄时依次换行 */
const LIST_ROW = 'flex flex-wrap items-center gap-x-3 gap-y-1 @min-[760px]:grid @min-[760px]:grid-cols-[minmax(0,1.4fr)_150px_minmax(0,1.1fr)_minmax(0,1.2fr)]';

/** 家具和服饰图鉴共用的卡片：图标、名称、怎么获得，最后是「想要」「自动制作」和「聚合站」。分类和套组在详情里 */
export function LivingCard({ catalog, item, checked, inventory, layout, onOpen, onToggle, onSearchAggregator, neighborVersion, reactions }: {
  reactions?: ReactNode;
  catalog: LivingCatalog;
  item: LivingItem;
  /** null 是不知道 */
  checked: boolean | null;
  inventory: Inventory | null;
  layout: HandbookLayout;
  onOpen: (id: string) => void;
  onToggle: (id: string) => void;
  onSearchAggregator?: (query: string) => void;
  /** 在挑送友邻的：写友邻版在哪买、背包里有几件。「想要」和「聚合站」是普通款的，要先有它，友邻衣橱才会刷出友邻版 */
  neighborVersion: boolean;
}) {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? i18n.language;
  const id = String(item.id);
  const name = livingItemName(item, language);
  const place = livingPlace(catalog, item, language);
  const icon = (size: 48 | 72) => (
    <LivingThumb item={item} size={size} checked={checked} onToggle={() => onToggle(id)} bag={entryOf(inventory, neighborVersion ? neighborVersionId(id) : id)} />
  );
  const title = (
    <span className="flex min-w-0 flex-wrap items-baseline gap-x-2">
      <button
        type="button"
        onClick={() => onOpen(id)}
        className="min-w-0 text-left text-body font-bold text-text-primary [overflow-wrap:anywhere] after:absolute after:inset-0 after:rounded-panel"
      >
        {name}
      </button>
      {place && <span className="text-caption text-text-secondary" data-living-place>{place}</span>}
    </span>
  );
  const way = <span className="text-caption text-text-secondary" data-living-way>
      {neighborVersion ? neighborWay(item, t) : livingWaySummary(item, language, t)}
    </span>;
  const actions = (
    <span className="flex flex-wrap items-center gap-1.5">
      <WishButton id={id} name={name} />
      <CraftButton item={item} name={name} />
      {item.glenn !== undefined && onSearchAggregator && (
        <ShopSearchButton name={item.name} onSearch={onSearchAggregator} />
      )}
    </span>
  );
  if (layout === 'list') {
    return (
      <article data-living-card={id} className={clsx(CARD, LIST_ROW, 'py-2')}>
        <span className="flex min-w-0 basis-full items-center gap-3">{icon(48)}{title}{reactions}</span>
        <span className="text-caption text-text-secondary empty:hidden @min-[760px]:empty:block">{item.set && livingLabel(item.set, language)}</span>
        {way}
        <span className="ml-auto">{actions}</span>
      </article>
    );
  }
  return (
    <article data-living-card={id} className={clsx(CARD, 'flex items-center gap-3 py-3')}>
      {icon(72)}
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        {title}{reactions}
        {way}
        <span className="mt-0.5">{actions}</span>
      </div>
    </article>
  );
}

/** 列表的表头，和每一行的列对齐；放不下几列时不显示 */
export function LivingListHead() {
  const { t } = useTranslation();
  return (
    <div className={clsx(LIST_ROW, 'px-3.5 text-caption font-semibold text-text-muted @max-[760px]:hidden')} data-living-list-head>
      <span>{t('handbook.living.name')}</span>
      <span>{t('handbook.living.set')}</span>
      <span>{t('handbook.living.way')}</span>
    </div>
  );
}
