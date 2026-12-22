/**
 * 家具和服饰两个页面共用的骨架：页头、图鉴页签（搜索、筛选、卡片、详情）。
 *
 * 两边只传自己的资料和名字（FurnitureWorkbenchModal、ClothingWorkbenchModal）。以后某一边单独加的页签
 * 通过 `extraTabs` 传进来，不影响另一边。
 */
import { useDeferredValue, useEffect, useMemo, useState, type ReactNode } from 'react';
import clsx from 'clsx';
import { RotateCcw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useHandbookProgress } from '@/hooks/useHandbookProgress';
import { neighbors } from '@/utils/handbookNeighbors';
import { countGifts, EMPTY_NEIGHBOR_GIFT_FILTER, type NeighborGiftFilter } from '@/utils/neighborGifts';
import {
  ANY,
  countLiving,
  DEFAULT_LIVING_FILTERS,
  filterLiving,
  LIVING_SORTS,
  livingGiftReactions,
  livingItemName,
  livingLabel,
  livingWays,
  type LivingCatalog,
  type LivingFilters,
  type LivingSort,
} from '@/utils/livingCatalog';
import { DialogFrame } from '../ui/DialogFrame';
import { PageHeaderTabs } from '../ui/PageFrame';
import { SelectDropdown } from '../ui/SelectDropdown';
import { CollectIconHint } from '../handbook/CollectIcon';
import { AlbumControls } from '../handbook/AlbumControls';
import { HandbookBatchMarkButton } from '../handbook/HandbookBatchMarkButton';
import { NeighborGiftSelect } from '../handbook/NeighborGiftSelect';
import {
  HandbookChoice,
  HandbookLayoutToggle,
  HandbookModal,
  HandbookProgressPill,
  HandbookSearch,
  handbookControl,
  type HandbookLayout,
} from '../handbook/HandbookUI';
import { LivingCard } from './LivingCard';
import { LivingDetail } from './LivingDetail';
import { livingWayLabel } from './livingCardInfo';

const PAGE_SIZE = 48;
const SELECT_CLASS =
  'h-8 rounded-md border border-border bg-bg-elevated px-2.5 text-xs text-text-primary hover:border-border-strong transition-colors';
const SORT_KEYS: Readonly<Record<LivingSort, string>> = {
  default: 'handbook.sortDefault',
  missingFirst: 'handbook.sortMissingFirst',
  qualityDesc: 'handbook.living.sortQualityDesc',
  priceAsc: 'handbook.living.sortPriceAsc',
};

export interface LivingPageProps {
  open: boolean;
  onClose: () => void;
  navigationBack?: () => void;
  variant?: 'modal' | 'page';
  backBanner?: ReactNode;
  onSearchAggregator?: (query: string) => void;
  onJumpToNeighbor?: (id: string) => void;
}

export interface LivingTab {
  id: string;
  label: string;
  content: ReactNode;
}

const BROWSE = 'browse';

export function LivingHandbook({
  catalog, title, browseLabel, pillLabel, extraTabs = [],
  open, onClose, navigationBack, variant = 'modal', backBanner, onSearchAggregator, onJumpToNeighbor,
}: LivingPageProps & {
  catalog: LivingCatalog;
  /** 页面名，和侧边栏一致 */
  title: string;
  /** 第一个页签的名字 */
  browseLabel: string;
  pillLabel: string;
  extraTabs?: readonly LivingTab[];
}) {
  const { t } = useTranslation();
  const isPage = variant === 'page';
  const { owned, saveFailed, toggle, mark } = useHandbookProgress(catalog.progressKey, catalog.ids, open);
  const [tab, setTab] = useState<string>(BROWSE);
  const [itemId, setItemId] = useState<string | null>(null);
  const item = itemId ? catalog.byId.get(itemId) ?? null : null;
  const tabs = [{ id: BROWSE, label: browseLabel }, ...extraTabs];
  const detail = item && (
    <LivingDetail
      catalog={catalog}
      item={item}
      owned={owned}
      onToggle={toggle}
      onOpen={setItemId}
      onSearchAggregator={onSearchAggregator}
      onJumpToNeighbor={onJumpToNeighbor}
    />
  );
  const { i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? i18n.language;

  return (
    <HandbookModal
      open={open}
      onClose={onClose}
      variant={variant}
      backBanner={backBanner}
      navigationBack={navigationBack}
      onBack={!isPage && item ? () => setItemId(null) : undefined}
      title={title}
      saveFailed={saveFailed}
      navigation={isPage ? (
        <PageHeaderTabs
          overflowLabel={t('common.more')}
          ariaLabel={title}
          activeId={tab}
          items={tabs.map(({ id, label }) => ({ id, content: label }))}
          layoutKey={tabs.map(({ label }) => label).join('|')}
          onSelect={setTab}
        />
      ) : undefined}
      context={isPage ? (
        <HandbookProgressPill label={pillLabel} current={owned.size} total={catalog.items.length} />
      ) : undefined}
      actions={isPage ? <AlbumControls section={catalog.id} /> : undefined}
    >
      {!isPage && detail ? detail : (
        extraTabs.find(({ id }) => id === tab)?.content
          ?? <LivingBrowser catalog={catalog} owned={owned} onToggle={toggle} onMark={mark} onOpen={setItemId} />
      )}
      {isPage && item && (
        <DialogFrame open onClose={() => setItemId(null)} title={livingItemName(item, language)} width={760} closeLabel={t('common.close')}>
          {detail}
        </DialogFrame>
      )}
    </HandbookModal>
  );
}

/** 图鉴页签：搜索和筛选、卡片、翻页 */
function LivingBrowser({ catalog, owned, onToggle, onMark, onOpen }: {
  catalog: LivingCatalog;
  owned: ReadonlySet<string>;
  onToggle: (id: string) => void;
  onMark: (ids: readonly string[], checked: boolean) => void;
  onOpen: (id: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? i18n.language;
  const [filters, setFilters] = useState<LivingFilters>(DEFAULT_LIVING_FILTERS);
  const [gifts, setGifts] = useState<NeighborGiftFilter>(EMPTY_NEIGHBOR_GIFT_FILTER);
  const [layout, setLayout] = useState<HandbookLayout>('grid');
  const [page, setPage] = useState(0);
  const query = useDeferredValue(filters.query);
  const text = (value: string) => livingLabel(value, language);

  function change<K extends keyof LivingFilters>(key: K, value: LivingFilters[K]) {
    // 换大类时，不属于它的分类不再生效
    setFilters((previous) => ({ ...previous, ...(key === 'group' ? { kind: ANY } : {}), [key]: value }));
    setPage(0);
  }

  const visible = useMemo(
    () => filterLiving(catalog, { ...filters, query }, owned, language, gifts),
    [catalog, filters, query, owned, language, gifts],
  );
  const options = useMemo(() => {
    const group = catalog.groups.find(({ id }) => id === filters.group);
    const inGroup = group ? catalog.items.filter((item) => group.kinds.includes(item.kind)) : catalog.items;
    return {
      kind: countLiving(inGroup, (item) => [item.kind]),
      way: countLiving(catalog.items, livingWays),
      color: countLiving(catalog.items, (item) => item.colors ?? []),
      style: countLiving(catalog.items, (item) => item.styles ?? []),
      quality: countLiving(catalog.items, (item) => [String(item.quality)]).sort((a, b) => Number(a[0]) - Number(b[0])),
    };
  }, [catalog, filters.group]);
  const giftCounts = useMemo(
    () => countGifts(catalog.items, neighbors.map(({ id }) => id), (item, neighborId) => livingGiftReactions(catalog, item, neighborId)),
    [catalog],
  );
  const maxPage = Math.max(0, Math.ceil(visible.length / PAGE_SIZE) - 1);
  const shownPage = Math.min(page, maxPage);
  useEffect(() => setPage(0), [catalog]);

  const missing = visible.reduce((sum, item) => sum + Number(!owned.has(String(item.id))), 0);
  const changed = gifts.neighbor !== null
    || (Object.keys(filters) as (keyof LivingFilters)[]).some((key) => filters[key] !== DEFAULT_LIVING_FILTERS[key]);
  const select = <K extends 'kind' | 'way' | 'color' | 'style' | 'quality'>(key: K, name: (value: string) => string) =>
    options[key].length > 1 && (
      <SelectDropdown
        ariaLabel={t(`handbook.living.${key}`)}
        value={filters[key]}
        onChange={(value) => change(key, value as LivingFilters[K])}
        align="start"
        minMenuWidth={150}
        triggerClassName={SELECT_CLASS}
        options={[
          { value: ANY, label: `${t(`handbook.living.${key}`)}：${t('handbook.labels.any')}` },
          ...options[key].map(([value, count]) => ({ value, label: `${name(value)} (${count})` })),
        ]}
      />
    );

  return (
    <div className="flex flex-1 flex-col gap-3" data-living-browser={catalog.id}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-[260px] flex-1 flex-wrap items-center gap-2">
          <HandbookSearch
            value={filters.query}
            onChange={(value) => change('query', value)}
            placeholder={t('handbook.living.searchPlaceholder')}
          />
          <HandbookChoice
            value={filters.group}
            onChange={(value) => change('group', value)}
            label={t('handbook.category')}
            options={[
              { id: ANY, label: t('handbook.labels.all') },
              ...catalog.groups.map(({ id }) => ({
                id,
                label: catalog.id === 'clothing' ? t(`handbook.living.groups.${id}`) : text(id),
              })),
            ]}
          />
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2">
          <HandbookBatchMarkButton
            ids={visible.map((item) => String(item.id))}
            owned={owned}
            onApply={onMark}
            pending={query !== filters.query}
          />
          <HandbookLayoutToggle value={layout} onChange={setLayout} />
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        {select('kind', (value) => text(catalog.kindName(value)))}
        <SelectDropdown
          ariaLabel={t('handbook.living.set')}
          value={filters.set}
          onChange={(value) => change('set', value)}
          align="start"
          minMenuWidth={180}
          triggerClassName={SELECT_CLASS}
          options={[
            { value: ANY, label: `${t('handbook.living.set')}：${t('handbook.labels.any')}` },
            ...[...catalog.sets].map(([name, items]) => ({
              value: name,
              label: `${text(name)} (${items.filter((item) => owned.has(String(item.id))).length}/${items.length})`,
            })),
          ]}
        />
        {select('way', (value) => livingWayLabel(value, language, t))}
        {select('color', text)}
        {select('style', text)}
        {select('quality', (value) => t(`handbook.living.qualities.${value}`))}
        <NeighborGiftSelect
          value={gifts}
          counts={giftCounts}
          onChange={(next) => {
            setGifts(next);
            setPage(0);
          }}
          triggerClassName={SELECT_CLASS}
        />
        <SelectDropdown
          ariaLabel={t('handbook.progress')}
          value={filters.progress}
          onChange={(value) => change('progress', value as LivingFilters['progress'])}
          align="start"
          minMenuWidth={132}
          triggerClassName={SELECT_CLASS}
          options={(['all', 'missing', 'owned'] as const).map((value) => ({
            value,
            label: value === 'all' ? `${t('handbook.progress')}：${t('handbook.labels.all')}` : t(`handbook.labels.${value}`),
          }))}
        />
        <SelectDropdown
          ariaLabel={t('handbook.sortBy')}
          value={filters.sortBy}
          onChange={(value) => change('sortBy', value as LivingSort)}
          align="start"
          minMenuWidth={150}
          triggerClassName={SELECT_CLASS}
          options={LIVING_SORTS.map((value) => ({ value, label: t(SORT_KEYS[value]) }))}
        />
        {changed && (
          <button
            type="button"
            className="mp-btn mp-btn-sm"
            onClick={() => {
              setFilters(DEFAULT_LIVING_FILTERS);
              setGifts(EMPTY_NEIGHBOR_GIFT_FILTER);
              setPage(0);
            }}
          >
            <RotateCcw size={13} />
            <span>{t('handbook.resetFilters')}</span>
          </button>
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <p className="tabular-nums text-text-secondary">
          {t('handbook.living.summary', { total: visible.length, missing })}
        </p>
        <p className="text-text-muted">{t('handbook.living.dataNote')}</p>
      </div>
      <CollectIconHint>{t('handbook.collectIconHint', { state: t('handbook.labels.owned') })}</CollectIconHint>

      {visible.length ? (
        <div className={clsx(
          layout === 'grid' ? 'grid grid-cols-[repeat(auto-fill,minmax(270px,1fr))] gap-3' : 'flex flex-col gap-2',
        )}>
          {visible.slice(shownPage * PAGE_SIZE, (shownPage + 1) * PAGE_SIZE).map((item) => (
            <LivingCard
              key={item.id}
              catalog={catalog}
              item={item}
              checked={owned.has(String(item.id))}
              layout={layout}
              onOpen={onOpen}
              onToggle={onToggle}
            />
          ))}
        </div>
      ) : (
        <div className="flex min-h-[200px] flex-1 items-center justify-center rounded-md border border-dashed border-border bg-bg-elevated text-sm text-text-secondary">
          {t('handbook.noResults')}
        </div>
      )}

      {maxPage > 0 && (
        <nav
          aria-label={t('handbook.pagination')}
          className="mt-auto flex flex-wrap items-center justify-center gap-3 border-t border-border pt-3 text-sm"
        >
          <button className={clsx(handbookControl, 'disabled:opacity-40')} type="button" disabled={shownPage === 0} onClick={() => setPage(shownPage - 1)}>
            {t('handbook.previous')}
          </button>
          <span aria-live="polite" className="text-xs tabular-nums text-text-secondary">{shownPage + 1} / {maxPage + 1}</span>
          <button className={clsx(handbookControl, 'disabled:opacity-40')} type="button" disabled={shownPage >= maxPage} onClick={() => setPage(shownPage + 1)}>
            {t('handbook.next')}
          </button>
        </nav>
      )}
    </div>
  );
}
