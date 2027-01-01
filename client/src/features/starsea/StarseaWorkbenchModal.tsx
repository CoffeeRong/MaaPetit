import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { uiLanguage } from '@/i18n';
import { Check, Map as MapIcon, UsersRound } from 'lucide-react';
import { HandbookProgress, ProgressGrid } from '@/components/items/HandbookProgress';
import { HandbookBatchMarkButton } from '@/components/items/HandbookBatchMarkButton';
import { CollectIcon, CollectIconHint } from '@/components/items/CollectIcon';
import { IsletChestBadge, IsletChestCardLabel, IsletChestFilter } from './IsletChest';
import clsx from 'clsx';
import { handbookName } from '@/catalog/gameNames';
import { countMarked, isMarked } from '@/records/marks';
import { AlbumControls } from '@/components/items/AlbumControls';
import { useOldMarksNotice } from '@/components/items/oldMarksNotice';
import { filterIslets, getIsletChestCard, regions, starItems } from '@/catalog/handbookStarsea';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { PageHeaderTabs } from '@/components/ui/PageFrame';
import { useIsMobile } from '@/hooks/useIsMobile';
import { MobileSheet } from '@/components/ui/MobileSheet';
import {
  HandbookChoice,
  HandbookLayoutToggle,
  HandbookModal,
  HandbookSearch,
  HandbookViewButton,
  handbookControl,
  handbookGrid,
} from '@/components/ui/HandbookUI';
import { HandbookCard } from '@/components/items/HandbookItem';
import { HandbookItemIcon } from '@/components/items/HandbookItemIcon';
import { StarseaMap } from './StarseaMap';
import { IsletDetails, type StarseaLinks } from '@/features/starsea/IsletDetails';
import { chestSummary, isletResults } from '@/records/isletFilters';
import { useStarseaProgress } from '@/features/starsea/useStarseaProgress';
import { useStarseaNavigation, type StarView } from '@/features/starsea/useStarseaNavigation';

/** 地图、网格、列表切换：和别的图鉴一样只显示图标，地图放在最前面 */
function StarViewToggle({ value, withMap, onChange }: {
  value: StarView;
  withMap: boolean;
  onChange: (view: StarView) => void;
}) {
  const { t } = useTranslation();
  return (
    <HandbookLayoutToggle
      value={value === 'map' ? null : value}
      onChange={onChange}
      leading={withMap && (
        <HandbookViewButton label={t('handbook.map')} active={value === 'map'} onClick={() => onChange('map')}>
          <MapIcon size={14} />
        </HandbookViewButton>
      )}
    />
  );
}

function starseaThumbClass(plus: boolean | undefined, highlighted: boolean) {
  if (highlighted) {
    return 'bg-[var(--mp-accent-soft)] border-[var(--mp-selected-border)]';
  }
  if (plus) {
    return 'mp-chip-gold';
  }
  return 'mp-chip-blue';
}

interface Props extends StarseaLinks {
  open: boolean;
  onClose: () => void;
  navigationBack?: () => void;
  variant?: 'modal' | 'page';
  initialIsletId?: string | null;
  initialHighlightCreatureId?: string | null;
  jumpSeq?: number;
}

export function StarseaWorkbenchModal({
  open,
  onClose,
  navigationBack,
  variant = 'modal',
  initialIsletId,
  initialHighlightCreatureId,
  jumpSeq,
  ...links
}: Props) {
  const { t, i18n } = useTranslation();
  const locale = uiLanguage(i18n.resolvedLanguage ?? i18n.language);
  const isPage = variant === 'page';
  const isMobile = useIsMobile();
  const {
    selected, setSelected, setHighlight, region, setView, query, setQuery,
    detailSectionId, map, effectiveView, islet, highlightCreature,
    highlighted, changeRegion, selectIslet, showHighlight,
  } = useStarseaNavigation({ open, isPage, initialIsletId, initialHighlightCreatureId, jumpSeq });
  const {
    owned, notice, toggle, mark, caught, opened, chestOf, caughtLabel, caughtShort, visitedText, batch, isletIds,
  } = useStarseaProgress(open, locale);
  const oldMarks = useOldMarksNotice();
  const [unopenedOnly, setUnopenedOnly] = useState(false);
  const { visible, fullRegion, hasChests } = isletResults(region, query, unopenedOnly, opened);
  const visitedHere = countMarked(owned, fullRegion.map((item) => item.id));
  const chests = chestSummary(visible, owned, opened);
  const visitedVisible = countMarked(owned, visible.map(item => item.id));
  const caption = chests ? t('handbook.chestSummary', chests)
    : visitedVisible !== null && visible.length ? t('handbook.visitedCount', { count: visitedVisible, total: visible.length }) : null;
  // 列表已显示整区到访数时，筛选栏不重复。地图没有信息行，筛选后两个统计范围也可能不同。
  const regionVisits = visitedHere !== null && (effectiveView === 'map' || chests || visible.length !== fullRegion.length)
    ? t('handbook.visitedCount', { count: visitedHere, total: fullRegion.length }) : null;
  const chestFilter = hasChests && opened && (
    <IsletChestFilter active={unopenedOnly} onToggle={() => setUnopenedOnly((only) => !only)} />
  );
  const detailMode = !isPage && Boolean(islet && effectiveView !== 'map');

  const getRegion = (id: string) => {
    const definition = regions.find((entry) => entry.id === id);
    return definition ? handbookName(definition.names, locale) : t('handbook.encounters');
  };
  const regionTabs = [...regions.map((entry) => entry.id), 'encounter'].map((id) => {
    const members = filterIslets(id, '');
    const name = getRegion(id);
    return { id, members, name, label: `${name} (${members.length})` };
  });
  if (isPage) {
    const regionRailLayoutKey = `${locale}|${regionTabs
      .map(({ id, members }) => `${id}:${members.length}`)
      .join('|')}`;
    return (
      <HandbookModal
        open={open}
        onClose={onClose}
        variant="page"
        tabKey={region}
        noBodyPadding
        title={t('handbook.starsea')}
        notices={[notice, oldMarks]}
        navigation={
          <PageHeaderTabs
            overflowLabel={t('common.more')}
            ariaLabel={t('handbook.labels.area')}
            activeId={region}
            items={regionTabs.map(({ id, label }) => ({ id, content: <span>{label}</span> }))}
            layoutKey={regionRailLayoutKey}
            onSelect={changeRegion}
          />
        }
        context={
          <HandbookProgress label={t('handbook.isletVisitPill')} marked={owned} total={isletIds.length} batch={batch} ids={isletIds}>
            {(marked) => <ProgressGrid marked={marked} batch={batch} columns={2} rows={regionTabs.map(({ id, name, members }) => ({
              id,
              label: name,
              icon: id === 'encounter' ? <UsersRound size={18} /> : <MapIcon size={18} />,
              ids: members.map((item) => item.id),
            }))} />}
          </HandbookProgress>
        }
        actions={<AlbumControls />}
      >
        <div className="grow shrink-0 flex">
          {/* Left Stage: Search + Region visited count + Option B Map (or Grid/List for encounters) */}
          <div className="flex-1 min-w-0 flex flex-col px-3 py-3 md:px-6 md:py-4 gap-3.5">
            <div className="mp-surface px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 shrink-0">
              <div className="flex items-center gap-2.5 flex-1 min-w-[200px] max-w-[360px]">
                <HandbookSearch
                  value={query}
                  onChange={(value) => {
                    setQuery(value);
                    setSelected(null);
                  }}
                />
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {regionVisits && (
                  <span className="text-xs text-text-muted tabular-nums whitespace-nowrap">
                    {regionVisits}
                  </span>
                )}
                {chestFilter}
                <HandbookBatchMarkButton ids={visible.map((item) => item.id)} owned={owned} onApply={mark} />
                <StarViewToggle
                  value={effectiveView}
                  withMap={!!map}
                  onChange={(id) => {
                    setView(id);
                    setSelected(null);
                  }}
                />
              </div>
            </div>

            {highlightCreature && (
              <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 rounded-md border border-accent/35 bg-[var(--mp-accent-soft)] px-3 py-2 text-xs">
                <span>
                  {t('handbook.highlighting', {
                    name: handbookName(highlightCreature.names, locale),
                    count: highlighted.size,
                  })}
                </span>
                <button
                  type="button"
                  className={handbookControl}
                  onClick={() => setHighlight(null)}
                >
                  {t('handbook.clear')}
                </button>
              </div>
            )}

            {effectiveView !== 'map' && (
              <CollectIconHint known={owned !== null} count={visible.length} kind="visited" spacing="region">{caption && <span aria-live="polite">{caption}</span>}</CollectIconHint>
            )}

            {map && effectiveView === 'map' ? (
              <StarseaMap
                map={map}
                regionId={region}
                name={getRegion(region)}
                stationLabel={t('handbook.station')}
                islets={visible}
                selected={selected}
                visited={owned}
                highlighted={highlighted}
                getName={(item) => handbookName(item.names, locale)}
                getRegion={getRegion}
                onSelect={(id) => setSelected((prev) => (prev === id ? null : id))}
                onGate={changeRegion}
              />
            ) : visible.length ? (
              effectiveView === 'grid' ? (
                <div className="grid grid-cols-[repeat(auto-fill,minmax(285px,1fr))] gap-4 pr-2 items-stretch" data-starsea-grid="true">
                  {visible.map((item) => {
                    const displayName = handbookName(item.names, locale);
                    const iconName = starItems[item.specialties[0]?.itemId]?.['zh-CN'] ?? item.names['zh-CN'];
                    const isVisited = isMarked(owned, item.id);
                    const isHl = highlighted.has(item.id);
                    const chestCard = getIsletChestCard(item.id);
                    const typeLabel = isHl
                      ? t('handbook.highlightMap')
                      : t(`handbook.labels.${item.type}`, { defaultValue: item.type });
                    const specialtyNames = item.specialties
                      .slice(0, 2)
                      .map((spec) => {
                        const entry = starItems[spec.itemId];
                        return entry ? handbookName(entry, locale) : '';
                      })
                      .filter(Boolean);

                    return (
                      <div key={item.id} className="relative @container min-w-0 flex flex-col">
                        <article
                          data-starsea-card={item.id}
                          className={clsx(
                            'mp-starsea-aurora flex-1 min-w-0 rounded-panel border border-border py-3.5 px-[clamp(14px,5cqi,18px)] shadow-[var(--mp-card-shadow)] flex flex-col gap-3',
                            isHl && '!border-accent ring-1 ring-accent/35',
                          )}
                          onMouseMove={(e) => {
                            const rect = e.currentTarget.getBoundingClientRect();
                            e.currentTarget.style.setProperty('--mx', `${e.clientX - rect.left}px`);
                            e.currentTarget.style.setProperty('--my', `${e.clientY - rect.top}px`);
                          }}
                        >
                          <div className="flex items-start gap-[clamp(16px,5.5cqi,20px)] min-w-0">
                            <CollectIcon
                              checked={isVisited}
                              label={`${t('handbook.markVisited')} · ${displayName}`}
                              onToggle={() => toggle(item.id, displayName)}
                              className={clsx(
                                'w-[72px] h-[72px] rounded-panel p-1 border shrink-0 inline-flex items-center justify-center overflow-hidden',
                                starseaThumbClass(item.plus, isHl),
                              )}
                            >
                              <HandbookItemIcon name={iconName} size={64} className="!bg-transparent" />
                            </CollectIcon>
                            <div className="flex-1 min-w-0 min-h-[72px] pt-[1px] flex flex-col gap-[5px]">
                              <button
                                type="button"
                                onClick={() => setSelected(item.id)}
                                className="text-heading font-bold text-text-primary pr-3.5 truncate text-left after:absolute after:inset-0 after:rounded-panel"
                              >
                                {displayName}
                              </button>
                              <div className="flex items-center gap-1 whitespace-nowrap overflow-hidden">
                                <span
                                  className={clsx(
                                    'mp-badge shrink-0',
                                    isHl
                                      ? 'bg-[var(--mp-accent-soft)] text-accent font-semibold'
                                      : 'bg-bg-panel text-text-secondary font-medium',
                                  )}
                                >
                                  {typeLabel}
                                </span>
                                {item.plus && (
                                  <span className="mp-badge mp-chip-gold font-semibold shrink-0">
                                    {t('handbook.advancedIslet')}
                                  </span>
                                )}
                                {isMarked(opened, item.id) && <IsletChestBadge />}
                              </div>
                              <div className="flex items-center gap-1 min-h-[18px] whitespace-nowrap overflow-hidden">
                                {specialtyNames.length > 0 ? (
                                  specialtyNames.map((specName) => (
                                    <span
                                      key={specName}
                                      className="mp-badge border border-border/80 bg-bg-canvas/80 text-text-secondary truncate max-w-[110px]"
                                    >
                                      {specName}
                                    </span>
                                  ))
                                ) : (
                                  <span className="text-caption text-text-muted truncate">
                                    {getRegion(item.region ?? 'encounter')}
                                  </span>
                                )}
                              </div>
                              {chestCard && <IsletChestCardLabel card={chestCard} />}
                            </div>
                          </div>

                          <div className="mt-auto pt-1.5 flex flex-col gap-2">
                            <div className="flex items-center justify-between gap-2 text-caption leading-4 text-text-secondary tabular-nums">
                              <span className="font-semibold text-text-primary">
                                {caughtLabel(item)}
                              </span>
                              <span
                                className={clsx(
                                  'inline-flex items-center h-6 px-2 rounded-xs text-caption font-semibold shrink-0',
                                  isVisited
                                    ? 'bg-success/15 text-success'
                                    : 'bg-bg-panel text-text-muted font-medium',
                                )}
                              >
                                {visitedText(isVisited)}
                              </span>
                            </div>

                            <div className="h-1.5 w-full overflow-hidden rounded-full bg-bg-tertiary">
                              <div
                                className="h-full rounded-full transition-all duration-300"
                                style={{
                                  width: isVisited === null ? 0 : isVisited ? '100%' : '18%',
                                  background: isVisited
                                    ? 'var(--color-success, #10b981)'
                                    : 'linear-gradient(90deg, var(--color-accent), #a855f7)',
                                }}
                              />
                            </div>
                          </div>
                        </article>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div className="@container w-full" data-starsea-list-stage="true">
                  <div className="hidden @[940px]:grid @[940px]:grid-cols-[262px_minmax(0,1fr)_110px_92px] @[1120px]:grid-cols-[292px_minmax(0,1fr)_124px_104px] @[1400px]:grid-cols-[332px_minmax(0,1fr)_140px_116px] items-center gap-3 @[1120px]:gap-3.5 @[1400px]:gap-5 px-3.5 @[1120px]:px-4 @[1400px]:px-5 pt-0.5 pb-1.5 text-caption font-semibold text-text-muted">
                    <span>{t('handbook.starsea')}</span>
                    <span>{t('handbook.specialties')}</span>
                    <span className="text-right">{t('handbook.creatures')}</span>
                    <span className="text-right">{t('handbook.starseaColStatus')}</span>
                  </div>
                  <div className="flex flex-col gap-3.5 @[940px]:gap-2 pt-2 pr-2 @[940px]:pt-0 @[940px]:pr-0">
                    {visible.map((item) => {
                      const displayName = handbookName(item.names, locale);
                      const iconName = starItems[item.specialties[0]?.itemId]?.['zh-CN'] ?? item.names['zh-CN'];
                      const isVisited = isMarked(owned, item.id);
                      const isHl = highlighted.has(item.id);
                      const chestCard = getIsletChestCard(item.id);
                      const typeLabel = isHl
                        ? t('handbook.highlightMap')
                        : t(`handbook.labels.${item.type}`, { defaultValue: item.type });
                      const specialtyNames = item.specialties
                        .slice(0, 3)
                        .map((spec) => {
                          const entry = starItems[spec.itemId];
                          return entry ? handbookName(entry, locale) : '';
                        })
                        .filter(Boolean);

                      return (
                        <article
                          key={item.id}
                          data-starsea-list-row={item.id}
                          className={clsx(
                            'relative min-w-0 mp-surface hover:border-border-strong transition-colors py-3.5 px-4 @[940px]:py-2.5 @[940px]:px-3.5 @[1120px]:px-4 @[1400px]:px-5 flex flex-col gap-3 @[940px]:grid @[940px]:grid-cols-[262px_minmax(0,1fr)_110px_92px] @[1120px]:grid-cols-[292px_minmax(0,1fr)_124px_104px] @[1400px]:grid-cols-[332px_minmax(0,1fr)_140px_116px] @[940px]:items-center @[940px]:gap-3 @[1120px]:gap-3.5 @[1400px]:gap-5',
                            isHl && '!border-accent ring-1 ring-accent/35',
                          )}
                        >
                          <div className="flex items-start gap-4 @[940px]:gap-3 min-w-0">
                            <CollectIcon
                              checked={isVisited}
                              label={`${t('handbook.markVisited')} · ${displayName}`}
                              onToggle={() => toggle(item.id, displayName)}
                              className={clsx(
                                'w-[72px] h-[72px] rounded-panel p-1 @[940px]:w-[50px] @[940px]:h-[50px] @[1120px]:w-[54px] @[1120px]:h-[54px] @[1400px]:w-[58px] @[1400px]:h-[58px] @[940px]:rounded-md @[940px]:p-[3px] shrink-0 border inline-flex items-center justify-center overflow-hidden',
                                starseaThumbClass(item.plus, isHl),
                              )}
                            >
                              <HandbookItemIcon name={iconName} size={64} className="!w-full !h-full !bg-transparent" />
                            </CollectIcon>
                            <div className="flex-1 min-w-0 pt-[1px] flex flex-col gap-[5px]">
                              <button
                                type="button"
                                onClick={() => setSelected(item.id)}
                                className="text-heading @[940px]:text-heading font-bold @[940px]:leading-5 text-text-primary pr-3.5 @[940px]:pr-0 truncate text-left after:absolute after:inset-0 after:rounded-panel"
                              >
                                {displayName}
                              </button>
                              <div className="flex flex-wrap items-center gap-1">
                                <span
                                  className={clsx(
                                    'mp-badge',
                                    isHl
                                      ? 'bg-[var(--mp-accent-soft)] text-accent font-semibold'
                                      : 'bg-bg-panel text-text-secondary font-medium',
                                  )}
                                >
                                  {typeLabel}
                                </span>
                                {item.plus && (
                                  <span className="mp-badge mp-chip-gold font-semibold">
                                    {t('handbook.advancedIslet')}
                                  </span>
                                )}
                                {isMarked(opened, item.id) && <IsletChestBadge />}
                              </div>
                              {chestCard && <IsletChestCardLabel card={chestCard} />}
                              {specialtyNames.length > 0 && (
                                <div
                                  data-starsea-l2-specs={item.id}
                                  className="flex @[940px]:hidden flex-wrap items-center gap-1"
                                >
                                  {specialtyNames.slice(0, 2).map((specName) => (
                                    <span
                                      key={specName}
                                      className="mp-badge border border-border/80 bg-bg-canvas/80 text-text-secondary truncate max-w-[110px]"
                                    >
                                      {specName}
                                    </span>
                                  ))}
                                </div>
                              )}
                            </div>
                          </div>

                          <div className="hidden @[940px]:flex items-center flex-wrap gap-1.5 min-w-0">
                            {specialtyNames.length > 0 ? (
                              specialtyNames.map((specName) => (
                                <span
                                  key={specName}
                                  className="inline-flex items-center h-6 px-2 rounded-xs border border-border bg-bg-canvas text-caption font-medium text-text-primary whitespace-nowrap"
                                >
                                  {specName}
                                </span>
                              ))
                            ) : (
                              <span className="text-caption text-text-muted">—</span>
                            )}
                          </div>

                          <div
                            className="hidden @[940px]:block text-right text-body font-semibold text-text-primary tabular-nums whitespace-nowrap"
                            data-mp-tooltip={caughtLabel(item)}
                            data-islet-caught={item.id}
                          >
                            {caughtShort(item)}
                          </div>

                          <div className="hidden @[940px]:flex justify-end">
                            <span
                              className={clsx(
                                'inline-flex items-center h-6 px-2 rounded-xs text-caption whitespace-nowrap',
                                isVisited
                                  ? 'bg-success/15 text-success font-semibold'
                                  : 'bg-bg-panel text-text-muted font-medium',
                              )}
                            >
                              {visitedText(isVisited)}
                            </span>
                          </div>

                          <div className="mt-auto pt-1.5 flex @[940px]:hidden items-center justify-between gap-2 text-caption leading-4 text-text-secondary tabular-nums">
                            <span className="font-semibold text-text-primary">
                              {caughtLabel(item)}
                            </span>
                            <span
                              className={clsx(
                                'inline-flex items-center h-6 px-2 rounded-xs text-caption shrink-0',
                                isVisited
                                  ? 'bg-success/15 text-success font-semibold'
                                  : 'bg-bg-panel text-text-muted font-medium',
                              )}
                            >
                              {visitedText(isVisited)}
                            </span>
                          </div>
                        </article>
                      );
                    })}
                  </div>
                </div>
              )
            ) : (
              <div className="flex-1 min-h-[200px] flex items-center justify-center rounded-md border border-dashed border-border bg-bg-elevated text-sm text-text-secondary">
                {t('handbook.noResults')}
              </div>
            )}
          </div>

          {/* Non-blocking right compact data-only drawer on desktop; Mobile uses bottom MobileSheet so star map stays full-width */}
          {!isMobile && map && effectiveView === 'map' && islet && (
            <aside
              aria-label={handbookName(islet.names, locale)}
              className="w-[360px] max-w-[42vw] [contain:size] shrink-0 border-l border-border bg-bg-elevated flex flex-col overflow-hidden"
            >
              <IsletDetails
                key={islet.id}
                islet={islet}
                visited={isMarked(owned, islet.id)}
                compact
                getRegion={getRegion}
                onVisit={() => toggle(islet.id, handbookName(islet.names, locale))}
                onSelect={selectIslet}
                onHighlight={showHighlight}
                onCloseDrawer={() => setSelected(null)}
                caught={caught}
                chest={chestOf(islet.id)}
                {...links}
              />
            </aside>
          )}
        </div>

        {/* Mobile bottom sheet for all islet details (unified single-layer header + body) */}
        {isMobile && islet && (
          <MobileSheet
            open
            onClose={() => setSelected(null)}
            title={handbookName(islet.names, locale)}
            subtitle={
              <span className="font-semibold text-accent">
                {getRegion(islet.region ?? 'encounter')} ·{' '}
                {t(`handbook.labels.${islet.type}`, { defaultValue: islet.type })}
                {islet.plus ? t('handbook.plusSuffix') : ''}
              </span>
            }
            headerRight={
              <button
                type="button"
                aria-pressed={isMarked(owned, islet.id) ?? undefined}
                disabled={!owned}
                onClick={() => toggle(islet.id, handbookName(islet.names, locale))}
                className={clsx(
                  'mp-btn mp-btn-sm',
                  isMarked(owned, islet.id) &&
                    '!border-success/45 !bg-success/12 !text-success font-semibold',
                )}
              >
                {isMarked(owned, islet.id) && <Check className="w-3.5 h-3.5 shrink-0" />}
                <span>{t(isMarked(owned, islet.id) ? 'handbook.visited' : 'handbook.markVisited')}</span>
              </button>
            }
            maxHeight="72dvh"
            bodyClassName="overflow-hidden"
          >
            <IsletDetails
              key={islet.id}
              islet={islet}
              visited={isMarked(owned, islet.id)}
              compact
              hideHeader
              getRegion={getRegion}
              onVisit={() => toggle(islet.id, handbookName(islet.names, locale))}
              onSelect={selectIslet}
              onHighlight={showHighlight}
              caught={caught}
              chest={chestOf(islet.id)}
              {...links}
            />
          </MobileSheet>
        )}

        {/* Centered DialogFrame for Desktop Grid/List/Encounter islet details */}
        {!isMobile && effectiveView !== 'map' && islet && (
          <DialogFrame
            open
            onClose={() => setSelected(null)}
            title={handbookName(islet.names, locale)}
            width={760}
            closeLabel={t('common.close')}
          >
            <IsletDetails
              key={islet.id}
              islet={islet}
              visited={isMarked(owned, islet.id)}
              getRegion={getRegion}
              onVisit={() => toggle(islet.id, handbookName(islet.names, locale))}
              onSelect={selectIslet}
              onHighlight={showHighlight}
              caught={caught}
              chest={chestOf(islet.id)}
              {...links}
            />
          </DialogFrame>
        )}
      </HandbookModal>
    );
  }

  // Modal fallback (preserves 100% of upstream modal/test behavior)
  return (
    <HandbookModal
      open={open}
      onClose={onClose}
      navigationBack={navigationBack}
      onBack={selected ? () => setSelected(null) : undefined}
      title={t('handbook.starsea')}
      notices={[notice, oldMarks]}
    >
      <div className="space-y-4">
        {!detailMode && (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <HandbookSearch
                value={query}
                onChange={(value) => {
                  setQuery(value);
                  setSelected(null);
                }}
              />
              <StarViewToggle
                value={effectiveView}
                withMap={!!map}
                onChange={(next) => {
                  setView(next);
                  setSelected(null);
                }}
              />
            </div>
            <HandbookChoice
              value={region}
              onChange={changeRegion}
              label={t('handbook.labels.area')}
              options={regionTabs}
            />
            <div className="flex flex-wrap items-center justify-end gap-2 empty:hidden">
              {regionVisits && <p className="mr-auto text-sm text-text-secondary">{regionVisits}</p>}
              {chestFilter}
              <HandbookBatchMarkButton ids={visible.map((item) => item.id)} owned={owned} onApply={mark} />
            </div>
          </>
        )}
        {highlightCreature && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-accent/10 p-3 text-sm">
            {t('handbook.highlighting', {
              name: handbookName(highlightCreature.names, locale),
              count: highlighted.size,
            })}
            <button type="button" className={handbookControl} onClick={() => setHighlight(null)}>
              {t('handbook.clear')}
            </button>
          </div>
        )}
        {!detailMode &&
          (map && effectiveView === 'map' ? (
            <>
              {!map.verified && (
                <p className="text-sm text-text-secondary">{t('handbook.coordinatesPending')}</p>
              )}
              <StarseaMap
                map={map}
                regionId={region}
                name={getRegion(region)}
                stationLabel={t('handbook.station')}
                islets={visible}
                selected={selected}
                visited={owned}
                highlighted={highlighted}
                getName={(item) => handbookName(item.names, locale)}
                getRegion={getRegion}
                onSelect={(id) => {
                  setSelected(id);
                  requestAnimationFrame(() =>
                    document.getElementById(detailSectionId)?.scrollIntoView({ block: 'nearest' }),
                  );
                }}
                onGate={changeRegion}
              />
            </>
          ) : (
            <>
              <CollectIconHint known={owned !== null} count={visible.length} kind="visited">{caption && <span aria-live="polite">{caption}</span>}</CollectIconHint>
              <div className={effectiveView === 'grid' ? handbookGrid : 'space-y-2'}>
                {visible.map((item) => (
                  <HandbookCard
                    key={item.id}
                    name={handbookName(item.names, locale)}
                    icon={starItems[item.specialties[0]?.itemId]?.['zh-CN'] ?? item.names['zh-CN']}
                    layout={effectiveView === 'list' ? 'list' : 'grid'}
                    badge={
                      highlighted.has(item.id)
                        ? t('handbook.highlightMap')
                        : t(`handbook.labels.${item.type}`, { defaultValue: item.type })
                    }
                    subtitle={caughtLabel(item)}
                    onOpen={() => setSelected(item.id)}
                    mark={{
                      checked: isMarked(owned, item.id),
                      label: `${t('handbook.markVisited')} · ${handbookName(item.names, locale)}`,
                      onToggle: () => toggle(item.id, handbookName(item.names, locale)),
                    }}
                  />
                ))}
              </div>
            </>
          ))}
        {!detailMode && !visible.length && (
          <p className="text-sm text-text-secondary">{t('handbook.noResults')}</p>
        )}
        {islet && (
          <div id={detailSectionId}>
            <IsletDetails
              key={islet.id}
              islet={islet}
              visited={isMarked(owned, islet.id)}
              getRegion={getRegion}
              onVisit={() => toggle(islet.id, handbookName(islet.names, locale))}
              onSelect={selectIslet}
              onHighlight={showHighlight}
              caught={caught}
              chest={chestOf(islet.id)}
              {...links}
            />
          </div>
        )}
      </div>
    </HandbookModal>
  );
}
