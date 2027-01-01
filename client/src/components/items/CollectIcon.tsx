import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import type { ReactNode } from 'react';

/**
 * 卡片上的图标兼作收集开关：亮着是已收集（已结识、已种植、已到访……），灰的是还没有，点图标切换。不知道（`null`）时是
 * 浅色的，不能点。取代原来卡片右上角的打勾按钮；`className` 沿用原来图标框的样式。
 */
export function CollectIcon({
  checked,
  label,
  tooltip = label,
  onToggle,
  className,
  children,
}: {
  checked: boolean | null;
  label: string;
  tooltip?: string;
  onToggle: () => void;
  className?: string;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={checked ?? undefined}
      disabled={checked === null}
      aria-label={label}
      data-mp-tooltip={tooltip}
      data-collect-icon={checked === null ? 'unknown' : checked ? 'yes' : 'no'}
      onClick={(event) => {
        event.stopPropagation();
        onToggle();
      }}
      className={clsx(
        className,
        'relative z-10 [&>*]:transition-[opacity,filter]',
        // 灰的图标悬停时稍微亮一点，提示能点；亮的图标悬停时稍微暗一点
        checked === null ? '[&>*]:opacity-50' : checked ? 'cursor-pointer hover:[&>*]:opacity-80' : 'cursor-pointer [&>*]:grayscale [&>*]:opacity-40 hover:[&>*]:opacity-70',
      )}
    >
      {children}
    </button>
  );
}

const iconStates = {
  owned: 'handbook.labels.owned', planted: 'handbook.planted', met: 'handbook.met', visited: 'handbook.visited',
} as const;

/** 列表紧上方，左侧放统计或本页说明，右侧说明图标。 */
export function CollectIconHint({ known, count, total, kind = 'owned', children }: {
  known: boolean;
  count?: number;
  total?: number;
  kind?: keyof typeof iconStates;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  if (count === undefined) return known && <p className="text-caption text-text-muted" data-collect-icon-hint>{children}</p>;
  const showHint = known && count > 0;
  const summary = children ?? (total !== undefined && (showHint || count !== total) &&
    <span aria-live="polite">{t('filters.summary', { count, total })}</span>);
  if (!showHint && !summary) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-text-secondary tabular-nums" data-handbook-caption>
      {summary}
      {showHint && <span className="ml-auto text-right" data-collect-icon-hint>
        {t('handbook.collectIconHint', { state: t(iconStates[kind]) })}
      </span>}
    </div>
  );
}
