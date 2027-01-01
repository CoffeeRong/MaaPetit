import clsx from 'clsx';
import type { LivingCatalogId } from '@/catalog/livingCatalog';
import { catalogTagLabel } from '@/i18n/catalogLabels';
import { Button } from '@/components/ui/Button';
import { DisclosureChevron } from '@/components/ui/Disclosure';
import { Loader2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  listActiveShopFilterChips,
  SHOP_COLOR_SWATCHES,
  type AggregatorShopFacets,
  type AggregatorShopFilters,
  type ShopFilterGroupKey,
} from '@/catalog/shopTags';

interface AggregatorShopFilterBarProps {
  filters: AggregatorShopFilters;
  facets: AggregatorShopFacets;
  expanded: boolean;
  isMobile: boolean;
  loading: boolean;
  aggregated: boolean;
  scannedCount: number;
  upstreamTotal: number;
  matchedCount: number;
  onToggleExpanded: () => void;
  onToggleTag: (group: ShopFilterGroupKey, value: string) => void;
  onClearGroup: (group: ShopFilterGroupKey) => void;
  onRemoveChip: (group: ShopFilterGroupKey, value: string) => void;
  uncollectedOnly?: boolean;
  unmarkedCatalogs?: readonly LivingCatalogId[];
  onToggleUncollected?: () => void;
  extraChips: { key: string; label: string; remove: () => void }[];
}

const pillBase = 'inline-flex items-center gap-1.5 h-6 px-2.5 rounded-full border text-xs transition-colors whitespace-nowrap shrink-0 cursor-pointer';
const pillActive = 'mp-btn-selected';
const pillIdle = 'border-border bg-bg-canvas text-text-secondary hover:text-text-primary hover:border-border-strong';

function ColorDot({ color }: { color: string }) {
  const swatch = SHOP_COLOR_SWATCHES[color];
  if (!swatch) return null;
  const needsRing = color === '白色' || color === '银色';
  return (
    <span
      aria-hidden="true"
      className={`w-2.5 h-2.5 rounded-full shrink-0 ${needsRing ? 'ring-1 ring-border-strong' : 'ring-1 ring-black/15 dark:ring-white/20'}`}
      style={{ background: swatch }}
    />
  );
}

export function AggregatorShopFilterBar({
  filters,
  facets,
  expanded,
  isMobile,
  loading,
  aggregated,
  scannedCount,
  upstreamTotal,
  matchedCount,
  onToggleExpanded,
  onToggleTag,
  onClearGroup,
  onRemoveChip,
  uncollectedOnly = false,
  unmarkedCatalogs = [],
  onToggleUncollected,
  extraChips,
}: AggregatorShopFilterBarProps) {
  const { t, i18n } = useTranslation();
  const activeChips = [
    ...(uncollectedOnly && onToggleUncollected ? [{
      key: 'uncollected', label: t('aggregator.itemFilter.uncollected'), prefix: '', color: '', remove: onToggleUncollected,
    }] : []),
    ...extraChips.map(chip => ({ ...chip, prefix: '', color: '' })),
    ...listActiveShopFilterChips(filters).map(({ group, value }) => ({
      key: `${group}:${value}`,
      prefix: group === 'categories' ? '' : t(`aggregator.itemFilter.groups.${group}`),
      label: catalogTagLabel(value, i18n.language),
      color: group === 'colors' ? value : '',
      remove: () => onRemoveChip(group, value),
    })),
  ];
  const toggleLabel = t(expanded ? 'aggregator.itemFilter.collapse' : 'aggregator.itemFilter.expand');

  const detailRows: { group: ShopFilterGroupKey; options: string[] }[] = [];
  if (facets.showSubcategories && facets.subcategories.length > 0) {
    detailRows.push({ group: 'subcategories', options: facets.subcategories });
  }
  if (facets.showItemTypes && facets.itemTypes.length > 0) {
    detailRows.push({ group: 'itemTypes', options: facets.itemTypes });
  }
  if (facets.colors.length > 0) {
    detailRows.push({ group: 'colors', options: facets.colors });
  }
  if (facets.materials.length > 0) {
    detailRows.push({ group: 'materials', options: facets.materials });
  }
  if (facets.styles.length > 0) {
    detailRows.push({ group: 'styles', options: facets.styles });
  }
  if (facets.qualities.length > 0) {
    detailRows.push({ group: 'qualities', options: facets.qualities });
  }

  const hasAnyContent = facets.categories.length > 0 || detailRows.length > 0 || activeChips.length > 0 || expanded;
  if (!hasAnyContent && !onToggleUncollected) return null;

  const isTruncatedScope = aggregated && upstreamTotal > scannedCount && scannedCount > 0;

  return (
    <section
      data-testid="aggregator-shop-filter-bar"
      aria-label={t('aggregator.itemFilter.title')}
      className="flex flex-col gap-2 min-w-0"
    >
      {/* Row 1: Primary category tabs + attribute drawer toggle */}
      <div className="flex items-center justify-between gap-2 min-w-0">
        <div
          data-tab-wheel-scroll={isMobile ? 'true' : undefined}
          role="group"
          aria-label={t('aggregator.itemFilter.groups.categories')}
          className={`flex items-center gap-1.5 min-w-0 flex-1 ${isMobile ? 'overflow-x-auto overflow-y-hidden overscroll-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden' : 'flex-wrap'}`}
        >
          <button
            type="button"
            data-shop-filter-group="categories"
            data-shop-filter-value="__all__"
            aria-pressed={filters.categories.length === 0}
            className={`${pillBase} ${filters.categories.length === 0 ? pillActive : pillIdle}`}
            onClick={() => onClearGroup('categories')}
          >
            {t('aggregator.all')}
          </button>
          {facets.categories.map((cat) => {
            const selected = filters.categories.includes(cat);
            return (
              <button
                key={cat}
                type="button"
                data-shop-filter-group="categories"
                data-shop-filter-value={cat}
                aria-pressed={selected}
                className={`${pillBase} ${selected ? pillActive : pillIdle}`}
                onClick={() => onToggleTag('categories', cat)}
              >
                {catalogTagLabel(cat, i18n.language)}
              </button>
            );
          })}
        </div>
        {onToggleUncollected && (
          <button
            type="button"
            data-testid="shop-filter-uncollected"
            aria-pressed={uncollectedOnly}
            data-mp-tooltip={t('aggregator.itemFilter.uncollectedHint')}
            className={clsx(pillBase, uncollectedOnly ? pillActive : pillIdle)}
            onClick={onToggleUncollected}
          >
            {t('aggregator.itemFilter.uncollected')}
          </button>
        )}
        <Button
          data-testid="shop-filter-expand-btn"
          variant="quiet"
          size="sm"
          iconOnly
          icon={<DisclosureChevron expanded={expanded} />}
          aria-expanded={expanded}
          tooltip={toggleLabel}
          onClick={onToggleExpanded}
        />
      </div>

      {/* Row 2: Dynamic hierarchical subcategories & attribute tags */}
      {expanded && detailRows.length > 0 && (
        <div
          data-testid="shop-filter-details"
          className="pt-2 border-t border-border/70 flex flex-col gap-2 min-w-0"
        >
          {detailRows.map(({ group, options }) => {
            const selectedValues = filters[group];
            const groupLabel = t(`aggregator.itemFilter.groups.${group}`);
            return (
              <div
                key={group}
                data-shop-filter-row={group}
                aria-label={groupLabel}
                className="flex flex-col sm:flex-row sm:items-start gap-1.5 sm:gap-2 min-w-0"
              >
                <span className="text-caption font-medium text-text-muted sm:w-[60px] sm:pt-0.5 shrink-0 whitespace-nowrap">
                  {groupLabel}
                </span>
                <div
                  data-tab-wheel-scroll={isMobile ? 'true' : undefined}
                  className={`flex items-center gap-1.5 min-w-0 flex-1 ${isMobile ? 'overflow-x-auto overflow-y-hidden overscroll-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden' : 'flex-wrap'}`}
                >
                  <button
                    type="button"
                    data-shop-filter-group={group}
                    data-shop-filter-value="__all__"
                    aria-pressed={selectedValues.length === 0}
                    className={`${pillBase} ${selectedValues.length === 0 ? pillActive : pillIdle}`}
                    onClick={() => onClearGroup(group)}
                  >
                    {t('aggregator.all')}
                  </button>
                  {options.map((tag) => {
                    const selected = selectedValues.includes(tag);
                    return (
                      <button
                        key={tag}
                        type="button"
                        data-shop-filter-group={group}
                        data-shop-filter-value={tag}
                        aria-pressed={selected}
                        className={`${pillBase} ${selected ? pillActive : pillIdle}`}
                        onClick={() => onToggleTag(group, tag)}
                      >
                        {group === 'colors' && <ColorDot color={tag} />}
                        <span>{catalogTagLabel(tag, i18n.language)}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {loading && (expanded || activeChips.length > 0) && (
        <div role="status" className="flex items-center gap-1 text-caption text-text-muted">
          <Loader2 className="w-3 h-3 animate-spin text-accent shrink-0" />
          <span>{t('aggregator.itemFilter.scanning')}</span>
        </div>
      )}

      {/* Active filter chips stay interactive while the results are loading. */}
      {(activeChips.length > 0 || (expanded && !loading && isTruncatedScope)) && (
        <div
          data-testid="shop-filter-active-bar"
          className="flex flex-wrap items-center justify-between gap-2 min-w-0"
        >
          <div className="flex flex-wrap items-center gap-1.5 min-w-0 empty:hidden">
            {activeChips.length > 0 && (
              <>
                <span className="text-caption font-medium text-text-muted shrink-0">
                  {t('aggregator.itemFilter.activeSummary')}
                </span>
                {activeChips.map(({ key, label, prefix, color, remove }) => (
                  <button
                    key={key}
                    type="button"
                    data-shop-active-chip={key}
                    aria-label={t('aggregator.itemFilter.removeFilter', { label: prefix ? `${prefix}: ${label}` : label })}
                    className="inline-flex items-center gap-1 h-6 max-w-full pl-2 pr-1.5 rounded-full border border-transparent bg-[var(--mp-selected-bg)] text-text-primary text-caption font-medium hover:bg-bg-hover transition-colors cursor-pointer"
                    onClick={remove}
                  >
                    {color && <ColorDot color={color} />}
                    {prefix && <span className="text-text-secondary font-normal">{prefix}</span>}
                    <span className="truncate">{label}</span>
                    <X className="w-3 h-3 shrink-0 opacity-75" />
                  </button>
                ))}
              </>
            )}
          </div>
          {!loading && (
            <div className="text-caption text-text-muted tabular-nums" role="status">
              {isTruncatedScope
                ? t('aggregator.itemFilter.scopeHint', { scanned: scannedCount, total: upstreamTotal })
                : t('aggregator.itemFilter.scopeExact', { matched: matchedCount })}
            </div>
          )}
        </div>
      )}
      {uncollectedOnly && unmarkedCatalogs.map(catalog => (
        <p key={catalog} role="note" data-shop-unmarked={catalog} className="text-caption text-text-secondary">
          {t('aggregator.itemFilter.unmarked.' + catalog)}
        </p>
      ))}
    </section>
  );
}
