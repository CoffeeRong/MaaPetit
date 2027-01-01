import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import { handbookName } from '@/catalog/gameNames';
import type { Creature } from '@/catalog/handbookCreatures';
import { BackpackBadge, useBackpackEntry } from './BackpackControls';
import { CollectIcon } from './CollectIcon';
import { creatureCardInfo, creatureQualityClass } from './creatureCardInfo';
import { HandbookItemIcon, type IconOverlay } from './HandbookItemIcon';

/** 生物的图标：底色是品质，亮着是已收集、点它切换，右下角是背包里的件数。大小由 `className` 定 */
export function CreatureThumb({ item, checked, onToggle, className = 'size-[72px] p-1', plain = false, overlay }: {
  overlay?: IconOverlay;
  item: Creature;
  checked: boolean | null;
  onToggle: () => void;
  className?: string;
  /** 图鉴的简洁卡片：不要底色和边框 */
  plain?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? i18n.language;
  const inBag = useBackpackEntry(item.id);
  const { rankText } = creatureCardInfo(item, language, t);
  const mark = t('handbook.markOwned');
  return (
    <BackpackBadge entry={inBag}>
      <CollectIcon
        checked={checked}
        label={`${mark} · ${handbookName(item.names, language)} · ${rankText}`}
        tooltip={`${rankText} · ${mark}`}
        onToggle={onToggle}
        className={clsx(
          'inline-flex shrink-0 items-center justify-center overflow-hidden rounded-panel',
          !plain && ['border', creatureQualityClass(item.rank)],
          className,
        )}
      >
        <HandbookItemIcon overlay={overlay} name={item.names['zh-CN']} size={64} className="max-h-full max-w-full !bg-transparent" />
      </CollectIcon>
    </BackpackBadge>
  );
}

/** 季节和时段；只在一个季节、或者限时段和天气的那一部分标黄 */
export function CreatureWhen({ item }: { item: Creature }) {
  const { t, i18n } = useTranslation();
  const { seasonPart, timePart, isSeasonRestricted, isTimeRestricted } =
    creatureCardInfo(item, i18n.resolvedLanguage ?? i18n.language, t);
  const part = (text: string, limited: boolean) => (
    <span data-creature-limited={limited || undefined} className={clsx(limited && 'mp-badge mp-chip-gold font-semibold')}>{text}</span>
  );
  return (
    <span className="[overflow-wrap:anywhere]" data-creature-when={item.id}>
      {part(seasonPart, isSeasonRestricted)} · {part(timePart, isTimeRestricted)}
    </span>
  );
}
