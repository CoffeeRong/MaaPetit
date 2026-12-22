import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type MouseEvent,
  type ReactNode,
} from 'react';
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Clock,
  Info,
  Loader2,
  ShieldAlert,
  Sparkles,
} from 'lucide-react';
import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import { openUrl } from '@tauri-apps/plugin-opener';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { useMultiTabScrollToBottom } from '@/hooks/useMultiTabScrollToBottom';
import { markdownToHtml } from '@/services/contentResolver';
import { isTauri, loggers } from '@/utils';
import {
  isConfirmationPhraseMatched,
  resolveAnnouncementMinReadSeconds,
  type AnnouncementOptions,
  type AnnouncementResult,
  type AnnouncementType,
} from '@/types/announcement';

const TYPE_STYLES: Record<
  AnnouncementType,
  {
    icon: typeof Info;
    badgeClass: string;
    iconClass: string;
    confirmClass: string;
  }
> = {
  info: {
    icon: Info,
    badgeClass: 'bg-accent/12 text-accent border-accent/25',
    iconClass: 'text-accent',
    confirmClass: 'mp-btn mp-btn-sm mp-btn-primary',
  },
  update: {
    icon: Sparkles,
    badgeClass: 'bg-accent/15 text-accent border-accent/30',
    iconClass: 'text-accent',
    confirmClass: 'mp-btn mp-btn-sm mp-btn-primary',
  },
  important: {
    icon: AlertTriangle,
    badgeClass: 'bg-warning/15 text-warning border-warning/30',
    iconClass: 'text-warning',
    confirmClass: 'mp-btn mp-btn-sm mp-btn-primary',
  },
  risk: {
    icon: ShieldAlert,
    badgeClass: 'bg-error/12 text-error border-error/30',
    iconClass: 'text-error',
    confirmClass: 'mp-btn mp-btn-sm mp-btn-danger',
  },
};

export interface AnnouncementModalProps
  extends Omit<AnnouncementOptions, 'onConfirm' | 'onDismiss'> {
  open?: boolean;
  isLoading?: boolean;
  showTypeBadge?: boolean;
  /** Optional custom slot rendered above the markdown/tab body. */
  headerContent?: ReactNode;
  /** Optional custom slot rendered below the markdown/tab body. */
  extraContent?: ReactNode;
  onConfirm: (result: AnnouncementResult) => void;
  onDismiss?: () => void;
}

export function openAnnouncementExternalLink(href: string): void {
  if (!/^https?:\/\//i.test(href)) return;
  if (isTauri()) {
    void openUrl(href).catch((err) => {
      loggers.ui.error('打开公告外链失败:', err);
    });
  } else {
    window.open(href, '_blank', 'noopener,noreferrer');
  }
}

export function AnnouncementModal({
  open = true,
  isLoading = false,
  showTypeBadge = true,
  type = 'info',
  title,
  subtitle,
  content,
  html,
  tabs,
  initialTabId,
  minReadSeconds,
  autoMinReadSeconds,
  requireScrollToBottom = false,
  requireConfirmation = false,
  allowSkip,
  confirmationPhrase,
  confirmLabel,
  footerHint,
  width,
  headerContent,
  extraContent,
  onInternalLinkClick,
  onConfirm,
  onDismiss,
}: AnnouncementModalProps) {
  const { t } = useTranslation();
  const effectiveAllowSkip = allowSkip ?? !requireConfirmation;
  const totalSeconds = useMemo(
    () =>
      resolveAnnouncementMinReadSeconds({
        minReadSeconds,
        autoMinReadSeconds,
        content,
        html,
        tabs,
      }),
    [minReadSeconds, autoMinReadSeconds, content, html, tabs],
  );

  const [remainingSeconds, setRemainingSeconds] = useState(totalSeconds);
  const [activeTabId, setActiveTabId] = useState<string>(
    () => initialTabId || tabs?.[0]?.id || '',
  );
  const [pledgeInput, setPledgeInput] = useState('');
  const [pasteBlocked, setPasteBlocked] = useState(false);
  const contentScrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setRemainingSeconds(totalSeconds);
  }, [totalSeconds, open]);

  useEffect(() => {
    if (tabs && tabs.length > 0) {
      const target = initialTabId && tabs.some((tab) => tab.id === initialTabId)
        ? initialTabId
        : tabs[0].id;
      setActiveTabId(target);
    }
  }, [tabs, initialTabId]);

  useEffect(() => {
    if (!open || isLoading || remainingSeconds <= 0) return;
    const timer = window.setInterval(() => {
      setRemainingSeconds((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [open, isLoading, remainingSeconds]);

  const activeTab = useMemo(
    () => (tabs && tabs.length > 0 ? tabs.find((tab) => tab.id === activeTabId) ?? tabs[0] : null),
    [tabs, activeTabId],
  );

  const scrollKeys = useMemo<string[]>(
    () => (tabs && tabs.length > 0 ? tabs.map((tab) => tab.id) : ['__single__']),
    [tabs],
  );
  const activeScrollKey = activeTab?.id ?? '__single__';
  const {
    scrolledMap,
    allScrolled: scrollSatisfied,
    handleScroll: handleContentScroll,
  } = useMultiTabScrollToBottom({
    enabled: open && !isLoading && requireScrollToBottom,
    keys: scrollKeys,
    activeKey: activeScrollKey,
    containerRef: contentScrollRef,
    resetKey: open,
    contentKey: `${activeScrollKey}:${tabs?.length ?? 0}`,
  });

  const renderedHtml = useMemo(() => {
    if (activeTab) {
      return activeTab.html ?? markdownToHtml(activeTab.content ?? '');
    }
    if (html !== undefined) return html;
    return markdownToHtml(content ?? '');
  }, [activeTab, html, content]);

  const phraseRequired = Boolean(confirmationPhrase && confirmationPhrase.trim().length > 0);
  const phraseMatched = !phraseRequired || isConfirmationPhraseMatched(pledgeInput, confirmationPhrase!);
  const canConfirm = !isLoading && remainingSeconds === 0 && scrollSatisfied && phraseMatched;
  const canSkipNow = effectiveAllowSkip && remainingSeconds === 0;

  const style = TYPE_STYLES[type] ?? TYPE_STYLES.info;
  const TypeIcon = style.icon;
  const resolvedConfirmLabel = confirmLabel ?? t('announcement.defaultConfirm');

  const handleClose = useCallback(() => {
    if (!canSkipNow) return;
    if (onDismiss) {
      onDismiss();
    } else {
      onConfirm({ shown: true, confirmed: true, skipped: true });
    }
  }, [canSkipNow, onDismiss, onConfirm]);

  const handleConfirmClick = useCallback(() => {
    if (!canConfirm) return;
    onConfirm({
      shown: true,
      confirmed: true,
      skipped: false,
      ...(phraseRequired ? { typedPledge: pledgeInput.trim() } : {}),
    });
  }, [canConfirm, onConfirm, phraseRequired, pledgeInput]);

  const handleProseClick = useCallback(
    (event: MouseEvent<HTMLDivElement>) => {
      const target = event.target as HTMLElement | null;
      const anchor = target?.closest('a');
      const href = anchor?.getAttribute('href');
      if (!href) return;
      if (/^https?:\/\//i.test(href)) {
        if (isTauri()) {
          event.preventDefault();
          openAnnouncementExternalLink(href);
        }
        return;
      }
      if (onInternalLinkClick && onInternalLinkClick(href, setActiveTabId)) {
        event.preventDefault();
      }
    },
    [onInternalLinkClick],
  );

  const handlePledgePaste = (event: ClipboardEvent<HTMLInputElement>) => {
    event.preventDefault();
    setPasteBlocked(true);
  };

  const handlePledgeDrop = (event: DragEvent<HTMLInputElement>) => {
    event.preventDefault();
    setPasteBlocked(true);
  };

  const resolvedWidth = width ?? (tabs && tabs.length > 0 ? 680 : 580);
  const progressPercent =
    totalSeconds > 0
      ? Math.min(100, Math.max(0, Math.round(((totalSeconds - remainingSeconds) / totalSeconds) * 100)))
      : 100;

  return (
    <DialogFrame
      open={open}
      onClose={handleClose}
      width={resolvedWidth}
      title={
        <span className="inline-flex items-center gap-2 min-w-0">
          <TypeIcon className={clsx('w-4 h-4 shrink-0', style.iconClass)} aria-hidden="true" />
          <span className="truncate">{title}</span>
        </span>
      }
      headerMeta={
        showTypeBadge ? (
          <span
            className={clsx(
              'inline-flex items-center px-2 py-0.5 rounded-md border text-caption font-medium shrink-0',
              style.badgeClass,
            )}
          >
            {t(`announcement.types.${type}`)}
          </span>
        ) : undefined
      }
      description={subtitle}
      busy={!canSkipNow}
      closeOnBackdrop={canSkipNow}
      hideCloseButton={!canSkipNow}
      closeLabel={t('common.close')}
      testId="announcement-modal"
      footer={
        !isLoading ? (
          <div className="flex w-full flex-wrap items-center justify-between gap-3">
            <div className="text-xs text-text-muted min-w-0 flex items-center gap-1.5">
              {remainingSeconds > 0 ? (
                <>
                  <Clock className="w-3.5 h-3.5 text-warning shrink-0" aria-hidden="true" />
                  <span>{t('announcement.countdownHint', { seconds: remainingSeconds })}</span>
                </>
              ) : !scrollSatisfied ? (
                <span>{t('announcement.scrollToBottomHint')}</span>
              ) : footerHint ? (
                <span>{footerHint}</span>
              ) : !effectiveAllowSkip ? (
                <span>{t('announcement.blockingHint')}</span>
              ) : null}
            </div>
            <button
              type="button"
              disabled={!canConfirm}
              onClick={handleConfirmClick}
              data-testid="announcement-confirm-btn"
              className={clsx(
                style.confirmClass,
                'shrink-0 disabled:opacity-50 disabled:cursor-not-allowed tabular-nums',
              )}
            >
              {remainingSeconds > 0
                ? t('announcement.countdownConfirm', {
                    label: resolvedConfirmLabel,
                    seconds: remainingSeconds,
                  })
                : resolvedConfirmLabel}
            </button>
          </div>
        ) : undefined
      }
    >
      {isLoading ? (
        <div className="min-h-32 flex items-center justify-center gap-2 text-text-secondary">
          <Loader2 className="w-5 h-5 animate-spin text-accent" />
          <span className="text-sm">{t('common.loading')}</span>
        </div>
      ) : (
        <div className="flex flex-col gap-3">
          {totalSeconds > 0 && (
            <div className="space-y-1">
              <div className="flex items-center justify-between text-xs text-text-muted tabular-nums">
                <span>
                  {remainingSeconds > 0
                    ? t('announcement.countdownHint', { seconds: remainingSeconds })
                    : t('announcement.readingComplete')}
                </span>
                <span>{progressPercent}%</span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-bg-tertiary overflow-hidden">
                <div
                  className={clsx(
                    'h-full rounded-full transition-all duration-300',
                    remainingSeconds > 0 ? 'bg-accent' : 'bg-success',
                  )}
                  style={{ width: `${progressPercent}%` }}
                />
              </div>
            </div>
          )}

          {headerContent}

          {tabs && tabs.length > 0 && (
            <div
              role="tablist"
              className="flex flex-wrap items-center gap-1.5 pb-1 border-b border-border"
            >
              {tabs.map((tab) => {
                const isActive = activeTab?.id === tab.id;
                const tabRead = requireScrollToBottom && Boolean(scrolledMap[tab.id]);
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={isActive}
                    data-testid={`announcement-tab-${tab.id}`}
                    onClick={() => {
                      setActiveTabId(tab.id);
                      contentScrollRef.current?.scrollTo?.({ top: 0 });
                    }}
                    className={clsx(
                      'inline-flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors',
                      isActive
                        ? 'bg-accent/15 text-accent border border-accent/30'
                        : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary border border-transparent',
                    )}
                  >
                    <span>{tab.label}</span>
                    {tabRead && (
                      <Check className="w-3 h-3 text-success shrink-0" aria-hidden="true" />
                    )}
                  </button>
                );
              })}
            </div>
          )}

          <div
            ref={contentScrollRef}
            onScroll={handleContentScroll}
            data-testid="announcement-scroll-body"
            className={clsx(
              'max-w-none mp-welcome-prose',
              requireScrollToBottom && 'max-h-[320px] overflow-y-auto pr-1',
            )}
            onClick={handleProseClick}
            dangerouslySetInnerHTML={{ __html: renderedHtml }}
          />

          {extraContent}

          {phraseRequired && (
            <div className="rounded-lg border border-border bg-bg-secondary p-3 space-y-2">
              <div className="text-xs font-medium text-text-primary">
                {t('announcement.pledgeLabel')}
              </div>
              <div
                className="rounded-md border border-warning/30 bg-warning/8 px-3 py-2 text-xs font-medium text-text-primary select-none leading-relaxed"
                data-testid="announcement-pledge-target"
              >
                {confirmationPhrase}
              </div>
              <input
                type="text"
                value={pledgeInput}
                onChange={(e) => {
                  setPledgeInput(e.target.value);
                  if (pasteBlocked) setPasteBlocked(false);
                }}
                onPaste={handlePledgePaste}
                onDrop={handlePledgeDrop}
                placeholder={t('announcement.pledgePlaceholder')}
                autoComplete="off"
                spellCheck={false}
                data-testid="announcement-pledge-input"
                className="w-full h-9 rounded-md border border-border bg-bg-primary px-3 text-xs text-text-primary placeholder:text-text-muted focus:outline-none focus:border-accent"
              />
              {pasteBlocked ? (
                <p className="text-xs text-warning">{t('announcement.pledgePasteBlocked')}</p>
              ) : pledgeInput.trim().length > 0 && !phraseMatched ? (
                <p className="text-xs text-error">{t('announcement.pledgeMismatch')}</p>
              ) : phraseMatched ? (
                <p className="inline-flex items-center gap-1 text-xs text-success">
                  <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>{t('announcement.pledgeMatched')}</span>
                </p>
              ) : null}
            </div>
          )}
        </div>
      )}
    </DialogFrame>
  );
}
