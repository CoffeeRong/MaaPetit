import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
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

/** 列表上方共用一行。左侧可放统计，右侧只在图标可操作时说明用法。 */
export function CollectIconHint({ known, count, total, kind = 'owned', hint, children, spacing }: {
  known: boolean;
  count?: number;
  total?: number;
  kind?: keyof typeof iconStates;
  /** Tailwind space-y uses sibling margins, while flex and grid use gaps. */
  spacing?: 'stack' | 'region';
  hint?: ReactNode;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const showHint = known && count !== 0;
  const summary = children ?? (count !== undefined && total !== undefined && (showHint || count !== total) &&
    <span aria-live="polite">{t('filters.summary', { count, total })}</span>);
  if (!showHint && !summary) return null;
  return (
    <div className={clsx('flex flex-wrap items-center gap-x-4 gap-y-1 px-0.5 text-caption text-text-secondary tabular-nums',
      spacing === 'stack' ? '-mt-1 !mb-2' : spacing === 'region' ? '-my-1.5' : '-my-1')}
      data-handbook-caption>
      {summary}
      {showHint && <span className="ml-auto text-right" data-collect-icon-hint>
        {hint ?? t('handbook.collectIconHint', { state: t(iconStates[kind]) })}
      </span>}
    </div>
  );
}
