import { GameLanguageNotice } from '@/components/ui/GameLanguageNotice';
import { useEffect, useId, useMemo, useRef, useState, type ReactNode, type Ref } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import {
  AlertTriangle,
  CheckCircle2,
  Copy,
  Play,
  RefreshCw,
  RotateCcw,
  ScanLine,
  Square,
} from 'lucide-react';
import {
  applyAlbumChoices,
  type AlbumReview,
  confirmAccount,
  confirmStale,
  declineAccount,
  keepStale,
  presetAlbumSections,
  retryAlbum,
  staleCount,
  staleNames,
  startAlbum,
  stopAlbum,
  toggleAlbumSection,
  toggleCreatureTab,
  useAlbum,
} from '@/flows/album';
import { accountName } from '@/records/account';
import { ALBUM_SECTIONS, CREATURE_TABS, creatureCounts, readNothing, albumReviewChecker, type AlbumSectionKey } from '@/records/album';
import { clearCorrections, correctionCount } from '@/records/album/store';
import { useMarks } from '@/records/marks/store';
import { creatureHandbook } from '@/catalog/handbookCreatures';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { copyTextToClipboard } from '@/utils/clipboard';
import { notifyToast } from '@/utils/notifyToast';
import { Button } from '@/components/ui/Button';

/** `section`：从家具页或服饰页打开，默认只同步那一类 */
export function AlbumControls({ section }: { section?: AlbumSectionKey }) {
  const { t, i18n } = useTranslation();
  const showLanguageNotice = i18n.language !== 'zh-CN';
  const [open, setOpen] = useState(false);
  const saved = open ? correctionCount() : 0;
  const questionRef = useRef<HTMLDivElement>(null);
  const {
    busy,
    retrying,
    stopping,
    speed,
    sections,
    creatureTabs,
    skipUnchanged,
    lines,
    lastPlan,
    pendingAccount,
    pendingStale,
    review,
    saving,
  } = useAlbum();
  /** 等玩家回答的，一次问一件：先问存到哪个账号 */
  const question = pendingAccount ?? pendingStale;
  const caught = useMarks(open ? creatureHandbook : undefined);
  const counts = caught && creatureCounts(caught);
  const choices = [t('album.safe'), t('album.normal'), t('album.fast'), t('album.turbo')];
  const sectionLabels: Record<AlbumSectionKey, string> = {
    creature: t('album.sectionCreature'),
    plant: t('album.sectionPlant'),
    dishes: t('album.sectionDishes'),
    furniture: t('album.sectionFurniture'),
    clothing: t('album.sectionClothing'),
  };

  useEffect(() => {
    if (open && question) questionRef.current?.scrollIntoView?.({ block: 'nearest' });
  }, [open, question]);

  const allUnmatched = lastPlan ? lastPlan.summaries.flatMap((s) => s.unmatched) : [];
  const missingCount = lastPlan ? lastPlan.totalMissing : 0;
  const summaryIsWarning = lastPlan !== null && readNothing(lastPlan);
  const gameLanguageId = useId();
  const controlsLocked = busy || saving || !!question;

  const triggerLabel = busy
    ? retrying
      ? t('album.retrying')
      : t('album.running')
    : question
      ? t('album.pendingTrigger')
      : t('album.trigger');

  return (
    <>
      <div className="flex min-w-0 flex-wrap items-center gap-1">
        <Button
          variant={question ? 'warning' : 'quiet'}
          data-testid="album-sync-trigger"
          className={clsx(busy && '!text-accent')}
          tooltip={t('album.tip')}
          ariaLabel={triggerLabel}
          aria-describedby={showLanguageNotice ? gameLanguageId : undefined}
          icon={
            busy ? (
              <RefreshCw className="w-3.5 h-3.5 animate-spin shrink-0" />
            ) : question ? (
              <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            ) : (
              <ScanLine className="w-3.5 h-3.5 shrink-0 text-accent" />
            )
          }
          collapseLabel
          onClick={() => {
            presetAlbumSections(section);
            setOpen(true);
          }}
        >
          {triggerLabel}
        </Button>
        <GameLanguageNotice evidence="required" id={gameLanguageId} />
      </div>

      <DialogFrame
        open={open}
        onClose={() => setOpen(false)}
        title={t('album.title')}
        description={t('album.instructions')}
        width={520}
        closeLabel={t('album.close')}
        testId="album-sync-dialog"
        footer={
          <div className="flex flex-wrap items-center justify-between gap-2 w-full">
            <button
              type="button"
              className="mp-btn mp-btn-sm"
              disabled={controlsLocked}
              data-mp-tooltip={t('album.retryTip')}
              onClick={() => void retryAlbum()}
            >
              <RotateCcw className="w-3.5 h-3.5" />
              <span>{t('album.retry')}</span>
            </button>
            <div className="flex items-center gap-2 ml-auto">
              {busy && !retrying ? (
                <button
                  type="button"
                  className="mp-btn mp-btn-sm border-error/40 text-error hover:bg-error/10"
                  disabled={stopping}
                  onClick={stopAlbum}
                >
                  <Square className="w-3.5 h-3.5" />
                  <span>{stopping ? t('album.stopping') : t('album.stop')}</span>
                </button>
              ) : retrying ? (
                <button type="button" className="mp-btn mp-btn-sm" disabled>
                  <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                  <span>{t('album.retrying')}</span>
                </button>
              ) : (
                <button
                  type="button"
                  data-testid="album-sync-start"
                  aria-describedby={showLanguageNotice ? gameLanguageId + '-instructions' : undefined}
                  className="mp-btn mp-btn-sm mp-btn-primary"
                  disabled={!sections.length || !!question || saving}
                  onClick={() => void startAlbum()}
                >
                  <Play className="w-3.5 h-3.5" />
                  <span>{t('album.start')}</span>
                </button>
              )}
              <button type="button" className="mp-btn mp-btn-sm" onClick={() => setOpen(false)}>
                {t('album.close')}
              </button>
            </div>
          </div>
        }
      >
        <div className="space-y-4 text-xs text-text-primary">
          {showLanguageNotice && (
            <div className="space-y-1">
              <GameLanguageNotice evidence="required" />
              <p id={gameLanguageId + '-instructions'}>{t('common.albumGameLanguageInstructions')}</p>
            </div>
          )}
          <div className="space-y-1.5">
            <div className="font-medium text-text-secondary">{t('album.scopeLabel')}</div>
            <div className="flex flex-wrap gap-2">
              {ALBUM_SECTIONS.map(({ key }) => {
                const selected = sections.includes(key);
                const onlyOne = selected && sections.length <= 1;
                return (
                  <button
                    key={key}
                    type="button"
                    aria-pressed={selected}
                    disabled={controlsLocked || onlyOne}
                    data-mp-tooltip={onlyOne ? t('album.keepOneSection') : undefined}
                    onClick={() => toggleAlbumSection(key)}
                    className={clsx(
                      'mp-btn mp-btn-sm transition-colors',
                      selected
                        ? 'mp-btn-selected'
                        : 'text-text-secondary',
                    )}
                  >
                    {sectionLabels[key]}
                  </button>
                );
              })}
            </div>
            {sections.includes('creature') && (
              <div className="rounded-md border border-border bg-bg-canvas p-3 space-y-2">
                <div className="flex flex-wrap gap-x-4 gap-y-2">
                  {CREATURE_TABS.map((tab) => (
                    <label key={tab} className="flex items-center gap-1.5 select-none">
                      <input
                        type="checkbox"
                        checked={creatureTabs.includes(tab)}
                        disabled={controlsLocked || (creatureTabs.includes(tab) && creatureTabs.length === 1)}
                        onChange={() => toggleCreatureTab(tab)}
                      />
                      {t(`album.${tab}`)}
                      {counts && (
                        <span className="text-text-muted tabular-nums">
                          {counts[tab].owned}/{counts[tab].total}
                        </span>
                      )}
                    </label>
                  ))}
                </div>
                <label className="flex items-center gap-1.5 select-none">
                  <input
                    type="checkbox"
                    checked={skipUnchanged}
                    disabled={controlsLocked}
                    onChange={(event) => useAlbum.setState({ skipUnchanged: event.target.checked })}
                  />
                  {t('album.skipUnchanged')}
                </label>
                <p className="text-text-muted leading-relaxed">{t('album.skipHint')}</p>
              </div>
            )}
          </div>

          <div className="space-y-1.5">
            <div className="font-medium text-text-secondary">{t('album.speed')}</div>
            <div className="grid grid-cols-4 gap-1.5">
              {choices.map((label, index) => (
                <button
                  key={label}
                  type="button"
                  aria-pressed={speed === index}
                  disabled={busy}
                  onClick={() => useAlbum.setState({ speed: index })}
                  className={clsx(
                    'mp-btn mp-btn-sm justify-center',
                    speed === index
                      ? 'mp-btn-selected'
                      : 'text-text-secondary',
                  )}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {saved > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 text-text-secondary">
              <span>{t('album.memoryCount', { count: saved })}</span>
              <button type="button" className="mp-btn mp-btn-sm" disabled={controlsLocked}
                onClick={() => {
                  if (clearCorrections()) useAlbum.setState({ review: null, lines: [...lines, t('album.memoryCleared')] });
                }}>
                {t('album.clearMemory')}
              </button>
            </div>
          )}

          {review && !busy && !question && <AlbumReviewPanel review={review} />}

          {pendingAccount ? (
            <AlbumQuestion
              ref={questionRef}
              testId="album-account"
              text={t('album.account', { account: accountName(pendingAccount.account) })}
              no={t('album.accountSkip')}
              onNo={declineAccount}
              yes={t('album.accountSave')}
              onYes={() => void confirmAccount()}
            />
          ) : pendingStale && (
            <AlbumQuestion
              ref={questionRef}
              testId="album-stale"
              text={t('album.stale', { count: staleCount(pendingStale.stale) })}
              no={t('album.staleKeep')}
              onNo={keepStale}
              yes={t('album.staleUnmark')}
              onYes={() => void confirmStale()}
            >
              <p className="max-h-32 overflow-y-auto break-words leading-relaxed" data-album-stale-names>{staleNames(pendingStale.stale)}</p>
            </AlbumQuestion>
          )}

          {lastPlan && lastPlan.summaries.length > 0 && (
            <div
              data-testid="album-sync-summary"
              className="rounded-md border border-border bg-bg-canvas p-3 space-y-2"
            >
              <div className="flex items-center gap-1.5 font-medium text-text-primary">
                {summaryIsWarning ? (
                  <AlertTriangle className="w-3.5 h-3.5 text-warning shrink-0" />
                ) : (
                  <CheckCircle2 className="w-3.5 h-3.5 text-success shrink-0" />
                )}
                <span>{t('album.summaryTitle')}</span>
                {!pendingAccount && lastPlan.radiant && lastPlan.radiant.length > 0 && (
                  <span className="mp-pill mp-pill-accent">{t('album.radiantAdded', { count: lastPlan.radiant.length })}</span>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {lastPlan.summaries.map((item) => (
                  <span
                    key={item.tab}
                    className={clsx(
                      'mp-pill tabular-nums',
                      item.matched === item.expected ? 'mp-pill-accent' : 'mp-pill-warn',
                    )}
                  >
                    {t(`album.${item.tab}`)} {item.matched}/{item.expected}
                  </span>
                ))}
              </div>
              {missingCount > 0 && (
                <div className="text-text-muted space-y-1 pt-1 border-t border-dashed border-border">
                  <div className="font-medium text-warning">
                    {allUnmatched.length > 0
                      ? t('album.unmatchedHint', { count: missingCount })
                      : t('album.blankUnmatchedHint', { count: missingCount })}
                  </div>
                  {allUnmatched.length > 0 && (
                    <p className="break-words leading-relaxed">
                      {allUnmatched.slice(0, 20).join('、')}
                      {allUnmatched.length > 20
                        ? ` ……（${t('album.unmatchedMore', { count: allUnmatched.length - 20 })}）`
                        : ''}
                    </p>
                  )}
                </div>
              )}
            </div>
          )}

          <div className="space-y-1.5">
            <div className="font-medium text-text-secondary">{t('album.logs')}</div>
            <span className="sr-only" aria-live="polite">
              {lines[lines.length - 1] ?? ''}
            </span>
            <pre className="max-h-32 overflow-auto rounded-md border border-border bg-bg-canvas p-2.5 font-mono text-caption leading-5 text-text-secondary whitespace-pre-wrap break-words">
              {lines.length ? [...lines].reverse().join('\n') : t('album.idle')}
            </pre>
          </div>
        </div>
      </DialogFrame>
    </>
  );
}

function AlbumQuestion({ ref, testId, text, children, no, onNo, yes, onYes }: {
  ref: Ref<HTMLDivElement>;
  testId: string;
  text: string;
  children?: ReactNode;
  no: string;
  onNo: () => void;
  yes: string;
  onYes: () => void;
}) {
  const saving = useAlbum((state) => state.saving);
  return (
    <div
      ref={ref}
      role="alert"
      data-testid={testId}
      className="rounded-md border border-warning/50 bg-warning/10 p-3 space-y-2.5"
    >
      <div className="flex items-start gap-2 text-warning font-semibold">
        <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
        <span>{text}</span>
      </div>
      {children}
      <div className="flex items-center justify-end gap-2">
        <button type="button" className="mp-btn mp-btn-sm" disabled={saving} onClick={onNo}>
          {no}
        </button>
        <button
          type="button"
          data-testid={`${testId}-confirm`}
          className="mp-btn mp-btn-sm mp-btn-warn font-semibold"
          disabled={saving}
          onClick={onYes}
        >
          {yes}
        </button>
      </div>
    </div>
  );
}

function AlbumReviewPanel({ review }: { review: AlbumReview }) {
  const { t } = useTranslation();
  const saving = useAlbum((state) => state.saving);
  const [remember, setRemember] = useState(false);
  const [inputs, setInputs] = useState(new Map<number, string>());
  const check = useMemo(() => albumReviewChecker(review.report.results ?? {}, review.rows), [review]);
  const { labels, errors } = check(inputs);
  const prefix = useId();
  const [composing, setComposing] = useState<number | null>(null);
  const change = (i: number, name: string) => setInputs(previous => new Map(previous).set(i, name));
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    setRemember(false);
    setInputs(new Map(review.rows.map((row, i) => [i, row.prefill ?? ''])));
    setComposing(null);
    panel.current?.scrollIntoView?.({ block: 'nearest' });
  }, [review]);

  return (
    <div ref={panel} className="rounded-md border border-warning/50 bg-bg-canvas p-3 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold">{t('album.reviewTitle', { count: review.rows.length })}</span>
        <button
          type="button"
          className="mp-btn mp-btn-sm mp-btn-primary"
          disabled={!labels.size || !!errors.size || composing !== null || saving}
          onClick={() => void applyAlbumChoices(review, labels, remember)}
        >
          {t('album.reviewApply', { count: labels.size })}
        </button>
      </div>
      <p className="text-text-muted leading-relaxed">{t(review.report.status === 'failed' ? 'album.reviewFailedHint' : 'album.reviewHint')}</p>
      {review.report.status === 'succeeded' && (
        <label className="flex items-start gap-2 cursor-pointer select-none">
          <input type="checkbox" className="mt-0.5" checked={remember}
            onChange={(event) => setRemember(event.target.checked)} />
          {t('album.rememberChoices')}
        </label>
      )}
      <div className="max-h-72 overflow-y-auto divide-y divide-border">
        {review.rows.map(({ tab, raw, index, candidates, image, prefill }, i) => {
          const error = composing === i ? undefined : errors.get(i);
          const selected = labels.get(i);
          const inputId = `${prefix}-name-${i}`;
          return (
            <fieldset key={`${tab}:${index}`} className="min-w-0 py-2">
              <legend className="sr-only">{t(`album.${tab}`)} · {raw}</legend>
              <div className="flex flex-wrap items-center gap-3">
                {image && (
                  <img className="w-40 max-w-full rounded-lg border border-border" width="180" height="160"
                    src={image} alt={t('album.reviewImage')} loading="lazy" decoding="async"
                    onError={({ currentTarget }) => { currentTarget.hidden = true; }} />
                )}
                <div className="min-w-0 flex-1 basis-44 space-y-2">
                  <div className="flex flex-wrap items-center gap-1 text-text-secondary">
                    <span>{t(`album.${tab}`)} · {t('album.reviewRead')}</span>
                    <strong className="cursor-text select-text break-all text-text-primary">{raw}</strong>
                    <button type="button" className="mp-btn mp-btn-xs mp-btn-ghost"
                      aria-label={t('album.reviewCopy')} data-mp-tooltip={t('album.reviewCopy')}
                      onClick={async () => {
                        const copied = await copyTextToClipboard(raw);
                        notifyToast(copied ? 'success' : 'error', t(copied ? 'aggregator.copied' : 'aggregator.copyFailed'));
                      }}>
                      <Copy size={14} />
                    </button>
                  </div>
                  {prefill && <p className="text-warning">{t('album.reviewMax')}</p>}
                  <input id={inputId} type="text" autoComplete="off" spellCheck={false} disabled={saving}
                    className={clsx('mp-input mp-control-sm w-full min-w-0', error && 'border-error')}
                    placeholder={t('album.reviewEnter')} aria-label={t('album.reviewEnter')}
                    aria-invalid={!!error} aria-describedby={error ? `${inputId}-error` : undefined}
                    value={inputs.get(i) ?? ''} onChange={event => change(i, event.currentTarget.value)}
                    onCompositionStart={() => setComposing(i)} onCompositionEnd={() => setComposing(null)} />
                  {error && (
                    <p id={`${inputId}-error`} role="status" className="text-error">
                      {error === 'duplicate' ? t('album.reviewDuplicate')
                        : CREATURE_TABS.some(key => key === tab)
                          ? t('album.reviewUnknownCreature', { tab: t(`album.${tab}`) })
                          : t('album.reviewUnknown')}
                    </p>
                  )}
                  {candidates.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {candidates.map(name => (
                        <button type="button" key={name} disabled={saving} aria-pressed={name === selected}
                          className={clsx(
                            'flex max-w-full cursor-pointer items-center gap-1.5 rounded-lg border px-2 py-1 transition-colors',
                            name === selected ? 'border-accent bg-accent/10' : 'border-border bg-bg-secondary hover:border-accent',
                          )}
                          onClick={() => change(i, name === selected ? '' : name)}>
                          <span className="break-all font-medium">{name}</span>
                          {name === selected && <CheckCircle2 className="size-4 shrink-0 text-accent" />}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </fieldset>
          );
        })}
      </div>
    </div>
  );
}
