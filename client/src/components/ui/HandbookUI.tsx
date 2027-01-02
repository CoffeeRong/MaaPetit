import { useTabEntry } from './useTabEntry';
import { SearchInput } from './SearchInput';
import { DisclosureChevron } from './Disclosure';
import { SegmentedButton } from './Segmented';
import { SelectDropdown } from './SelectDropdown';
import { PageFrame, PageHeader } from './PageFrame';
import { PageNotices, type PageNotice } from './PageNotices';
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode, type Ref } from 'react';
import { ArrowLeft, Grid2X2, List, SearchX, SlidersHorizontal, X, type LucideIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { ModalPortal, useModalFocusTrap } from './Modal';
import { ProgressSummary } from './StatusBadge';

export type HandbookLayout = 'grid' | 'list';
export type ProgressFilter = 'all' | 'missing' | 'owned';

export const handbookControl = 'mp-btn mp-btn-sm';
export const handbookSelected = 'mp-btn-selected text-choice';
export const handbookGrid = 'grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4';

/** 只排有数量的候选项。同数沿用原顺序，固定操作由调用方放在它们之前。 */
export function countedOptions(items: readonly { value: string; label: string; count: number; description?: string }[]) {
  return [...items].sort((a, b) => b.count - a.count)
    .map(({ count, label, ...option }) => ({ ...option, label: `${label} (${count})` }));
}

export function WorkbenchBackPill({
  label,
  onClick,
}: {
  label: string;
  onClick: () => void;
}) {
  const { t } = useTranslation();
  return (
    <button type="button" onClick={onClick} className="mp-dex-crumb">
      <ArrowLeft className="h-3.5 w-3.5 shrink-0" />
      <span>{t('handbook.backTo', { label })}</span>
    </button>
  );
}

export function WorkbenchNavigationBack({ onBack }: { onBack: () => void }) {
  const { t } = useTranslation();
  const label = t('handbook.backToPreviousWorkbench');
  return (
    <button
      type="button"
      onClick={onBack}
      className={clsx(handbookControl, 'inline-flex shrink-0 items-center gap-1.5 px-2')}
      aria-label={label}
      data-mp-tooltip={label}
    >
      <ArrowLeft className="h-4 w-4" />
      <span className="hidden sm:inline">{label}</span>
    </button>
  );
}

export function HandbookProgressPill({
  label,
  current,
  total,
  onClick,
  expanded,
}: {
  label: string;
  /** null when nobody knows */
  current: number | null;
  total: number;
  /** 传入时渲染成按钮（例如点开收集明细），expanded 表示明细是否展开 */
  onClick?: () => void;
  expanded?: boolean;
}) {
  const summary = <ProgressSummary label={label} current={current} total={total} />;
  if (!onClick) return summary;
  return (
    <button
      type="button"
      className="mp-btn mp-btn-sm mp-btn-ghost"
      aria-haspopup="dialog"
      aria-expanded={expanded}
      onClick={onClick}
    >
      {summary}
      <DisclosureChevron expanded={Boolean(expanded)} />
    </button>
  );
}

export function HandbookModal({
  open,
  onClose,
  onBack,
  navigationBack,
  title,
  children,
  notices = [],
  variant = 'modal',
  navigation,
  context,
  actions,
  tabKey,
  noBodyPadding = false,
}: {
  open: boolean;
  onClose: () => void;
  onBack?: () => void;
  navigationBack?: () => void;
  title: string;
  children: ReactNode;
  /** What there is to say of the records that the page shows */
  notices?: readonly (PageNotice | null)[];
  variant?: 'modal' | 'page';
  navigation?: ReactNode;
  context?: ReactNode;
  actions?: ReactNode;
  tabKey?: string;
  noBodyPadding?: boolean;
}) {
  const { t } = useTranslation();
  const tabBody = useTabEntry(tabKey);
  const titleId = useId();
  const dialog = useRef<HTMLDivElement>(null);
  const isPage = variant === 'page';

  useModalFocusTrap({
    active: open && !isPage,
    containerRef: dialog,
    onEscape: onBack ?? navigationBack ?? onClose,
  });
  if (!open) return null;

  if (isPage) {
    return (
      <PageFrame>
        <PageHeader
          title={title}
          navigation={navigation}
          context={context}
          actions={actions}
        />
        <PageNotices notices={notices} />
        <div
          ref={tabBody}
          className={clsx(
            'grow shrink-0 flex flex-col',
            !noBodyPadding && 'px-3 py-3 md:px-6 md:py-5',
          )}
        >
          {children}
        </div>
      </PageFrame>
    );
  }

  return (
    <ModalPortal>
      <div
        data-mp-blocking-modal="true"
        className="fixed inset-x-0 bottom-0 top-[var(--mp-titlebar-height,0px)] z-[130] grid place-items-center p-4 sm:p-6"
        style={{ backgroundColor: 'var(--color-backdrop, rgba(15, 23, 42, 0.36))' }}
        onMouseDown={(event) => {
          if (event.target === event.currentTarget) onClose();
        }}
      >
        <div
          ref={dialog}
          role="dialog"
          data-mp-expand=""
          aria-modal="true"
          aria-labelledby={titleId}
          tabIndex={-1}
          className="mxu-overlay-surface flex max-h-[92vh] w-full max-w-6xl min-w-0 flex-col overflow-hidden rounded-xl border border-border bg-bg-elevated text-text-primary shadow-[var(--mp-shadow-dialog)] outline-none"
        >
          <header className="flex items-center justify-between gap-3 border-b border-border p-4 sm:px-6">
            <div className="flex min-w-0 items-center gap-3">
              {navigationBack && <WorkbenchNavigationBack onBack={navigationBack} />}
              <h2 id={titleId} className="min-w-0 text-choice text-title font-semibold">
                {title}
              </h2>
            </div>
            <button
              type="button"
              onClick={onClose}
              className={handbookControl}
              aria-label={t('handbook.close')}
            >
              <X size={18} />
            </button>
          </header>
          <PageNotices notices={notices} className="px-6 text-sm" />
          <div className="min-h-0 overflow-y-auto p-4 sm:p-6">
            {onBack && <HandbookBack onBack={onBack} />}
            {children}
          </div>
        </div>
      </div>
    </ModalPortal>
  );
}

export function HandbookBack({ onBack }: { onBack: () => void }) {
  const { t } = useTranslation();
  const back = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const frame = requestAnimationFrame(() => back.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, []);
  return (
    <button
      ref={back}
      type="button"
      className={clsx(handbookControl, 'mb-4 inline-flex items-center gap-2')}
      onClick={onBack}
    >
      <ArrowLeft size={16} /> {t('handbook.back')}
    </button>
  );
}

/** Keep filter groups on one line and use the shared mouse-wheel handler. */
export function HandbookFilterRow({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div
      data-tab-wheel-scroll="true"
      className={clsx(
        'flex min-w-0 items-center gap-1.5 overflow-x-auto overflow-y-hidden overscroll-x-contain whitespace-nowrap [scrollbar-width:none] [&::-webkit-scrollbar]:hidden [&>*]:shrink-0',
        className,
      )}
    >
      {children}
    </div>
  );
}

export function HandbookEmpty({ children, icon: Icon = SearchX }: { children?: ReactNode; icon?: LucideIcon }) {
  const { t } = useTranslation();
  return (
    <div role="status" className="flex flex-col items-center gap-2 px-4 py-10 text-center text-body text-text-secondary">
      <Icon aria-hidden size={28} strokeWidth={1.5} className="text-text-muted" />
      <p>{children ?? t('handbook.noResults')}</p>
    </div>
  );
}

export function HandbookSearch({
  value,
  onChange,
  placeholder,
  className,
}: {
  value: string;
  onChange: (query: string) => void;
  placeholder?: string;
  className?: string;
}) {
  const { t } = useTranslation();
  const label = placeholder ?? t('handbook.search');
  return (
    <SearchInput
      value={value}
      onChange={onChange}
      placeholder={label}
      className={clsx('min-w-[180px] flex-1 max-w-[280px]', className)}
    />
  );
}

/** 一排分段按钮；`collapse` 时，上一层放不下整排就换成下拉，不撑宽页面 */
export function HandbookChoice<T extends string>({
  value,
  options,
  onChange,
  label,
  collapse = false,
  ref,
}: {
  ref?: Ref<HTMLDivElement>;
  value: T;
  options: ReadonlyArray<{ id: T; label: string }>;
  onChange: (value: T) => void;
  label: string;
  collapse?: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const labels = options.map((option) => option.label).join('|');
  /** 整排有多宽。换成下拉后量不到，用换之前量的；换了语言要重新量 */
  const full = useRef({ labels: '', width: 0 });
  const [collapsed, setCollapsed] = useState(false);
  useLayoutEffect(() => {
    const parent = box.current?.parentElement;
    if (!collapse || !parent || typeof ResizeObserver === 'undefined') return undefined;
    const measure = () => {
      if (!collapsed) full.current = { labels, width: box.current!.scrollWidth };
      setCollapsed(full.current.labels === labels && full.current.width > parent.clientWidth);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(parent);
    return () => observer.disconnect();
  }, [collapse, collapsed, labels]);

  const row = (
    <div ref={ref} role="group" aria-label={label} className="mp-segmented">
      {options.map((option) => (
        <SegmentedButton
          key={option.id}
          onClick={() => onChange(option.id)}
          active={option.id === value}
        >
          {option.label}
        </SegmentedButton>
      ))}
    </div>
  );
  if (!collapse) return row;
  return (
    <div ref={box}>
      {collapsed ? (
        <SelectDropdown
          ariaLabel={label}
          value={value}
          onChange={(next) => onChange(next as T)}
          align="start"
          minMenuWidth={132}
          triggerClassName="mp-control-sm"
          options={options.map((option) => ({ value: option.id, label: option.label }))}
        />
      ) : row}
    </div>
  );
}

/** 页头页签的名字，后面可以带一个灰色的小数字 */
export function HandbookTabLabel({ label, count = 0 }: { label: string; count?: number }) {
  return (
    <>
      <span>{label}</span>
      {count > 0 && <span className="text-xs tabular-nums opacity-75">({count})</span>}
    </>
  );
}

/** 「高级筛选」：开关下面一行不常用的筛选，收起时显示有几项生效 */
export function HandbookFilterToggle({ open, count, onToggle, label, ...props }: {
  label?: string;
  open: boolean;
  count: number;
  onToggle: () => void;
} & Record<`data-${string}`, boolean>) {
  const { t } = useTranslation();
  return (
    <button {...props} type="button" className="mp-btn mp-btn-sm" aria-expanded={open} onClick={onToggle}>
      <SlidersHorizontal className="size-3.5" />
      {label ?? t('handbook.filters')}
      {count > 0 && <span className="text-accent">{count}</span>}
    </button>
  );
}

/**
 * 网格/列表切换，只显示图标。别的视图（星海的地图、生物的游戏图鉴）用 `leading` 放在前面或
 * `children` 放在后面，也只放图标（`HandbookViewButton`）。
 */
export function HandbookLayoutToggle({
  value,
  onChange,
  leading,
  children,
}: {
  value: HandbookLayout | null;
  leading?: ReactNode;
  children?: ReactNode;
  onChange: (layout: HandbookLayout) => void;
}) {
  const { t } = useTranslation();
  return (
    <div role="group" aria-label={t('handbook.layout')} className="mp-segmented">
      {leading}
      {(
        [
          ['grid', Grid2X2],
          ['list', List],
        ] as const
      ).map(([mode, Icon]) => (
        <HandbookViewButton key={mode} label={t(`handbook.${mode}`)} active={value === mode} onClick={() => onChange(mode)}>
          <Icon size={14} />
        </HandbookViewButton>
      ))}
      {children}
    </div>
  );
}

/** 视图切换里的一个只有图标的按钮，名字放在无障碍标签和悬停提示里 */
export function HandbookViewButton({ label, active, onClick, children }: {
  label: string;
  active: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <SegmentedButton aria-label={label} data-mp-tooltip={label} active={active} className="!px-2" onClick={onClick}>
      {children}
    </SegmentedButton>
  );
}

export function HandbookSection({
  title,
  children,
  id,
  actions,
}: {
  title: string;
  children: ReactNode;
  id?: string;
  /** 标题右边的按钮，只管这一块的内容 */
  actions?: ReactNode;
}) {
  return (
    <section
      id={id}
      className="min-w-0 space-y-3 mp-surface p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-text-primary">{title}</h3>
        {actions}
      </div>
      {children}
    </section>
  );
}
