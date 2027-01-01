import type { ReactNode } from 'react';
import { ProgressBar, progressState } from '@/components/ui/Progress';
import { DisclosureSummary } from '@/components/ui/Disclosure';
import { useTranslation } from 'react-i18next';
import { albumKindLabel } from '@/catalog/creatureAlbum';
import { filterCreatureAlbum } from '@/records/creaturePlan';
import { isMarked, type Marked } from '@/records/marks';
import { handbookName } from '@/catalog/gameNames';
import { countText } from '@/utils/uiText';
import type { Creature, CreatureSeason } from '@/catalog/handbookCreatures';
import { CreatureCard, type Radiance } from './CreatureCard';

interface Props {
  detailed: boolean;
  radiance: Radiance;
  reactions?: (creature: Creature) => ReactNode;
  visible: readonly Creature[];
  season: CreatureSeason;
  owned: Marked;
  onOpen: (id: string) => void;
  onToggle: (id: string) => void;
}

function AlbumProgress({ collected, total }: { collected: number | null; total: number }) {
  const { t } = useTranslation();
  const { complete } = progressState(collected, total);
  return (
    <span className="ml-auto flex flex-wrap items-center gap-2 text-xs font-semibold tabular-nums text-text-secondary">
      {collected !== null && (
        <span className={complete ? 'text-success' : 'text-accent'}>
          {complete ? t('handbook.albumComplete') : t('handbook.albumRemaining', { remaining: total - collected })}
        </span>
      )}
      <ProgressBar current={collected} total={total} className="mp-dex-prog-bar" />
      {countText(collected)} / {total}
    </span>
  );
}

export function CreatureAlbum({ detailed, reactions, radiance, visible, season, owned, onOpen, onToggle }: Props) {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? i18n.language;
  const groups = filterCreatureAlbum(visible, owned, season);
  return (
    <div className="@container flex flex-col gap-4">
      {groups.map(({ id, kind, names, collected, total, slots }) => (
        <details
          key={`${kind}:${id}`}
          open
          className="mp-surface"
        >
          <DisclosureSummary className="px-3 py-3 text-sm">
            <span className="shrink-0 rounded bg-[var(--mp-accent-soft)] px-1.5 py-0.5 text-xs font-semibold text-accent">
              {t(albumKindLabel[kind])}
            </span>
            <span className="min-w-0 font-semibold text-text-primary [overflow-wrap:anywhere]">
              {names ? handbookName(names, language) : (id ?? t('handbook.otherCreatures'))}
            </span>
            <AlbumProgress collected={collected} total={total} />
          </DisclosureSummary>
          <div className="grid grid-cols-2 @[420px]:grid-cols-3 @[780px]:grid-cols-6 gap-2 px-2 pb-2 @[520px]:px-3 @[520px]:pb-3">
            {slots.map(({ item, number }) => (
              <CreatureCard
                key={item.id}
                item={item}
                slot={number}
                compact={!detailed}
                reactions={reactions?.(item)}
                radiance={radiance}
                checked={isMarked(owned, item.id)}
                onOpen={onOpen}
                onToggle={onToggle}
              />
            ))}
          </div>
        </details>
      ))}
    </div>
  );
}
