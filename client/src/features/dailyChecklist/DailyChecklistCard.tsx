import clsx from 'clsx';
import { Cake, Check, ChevronRight, ExternalLink, Sparkles } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { GAME_ICONS } from '@/assets/gameIcons';
import { HandbookItemIcon } from '@/components/items/HandbookItemIcon';
import { openExternalUrl } from '@/utils/externalUrl';
import {
  isItemComplete,
  type ChecklistJumpTarget,
  type ResolvedChecklistItem,
} from '@/records/dailyChecklist';

interface DailyChecklistCardProps {
  item: ResolvedChecklistItem;
  count: number;
  autoSynced: boolean;
  onToggle: () => void;
  onClickStep: (step: number) => void;
  onJump?: (target: ChecklistJumpTarget) => void;
}

export function DailyChecklistCard({
  item,
  count,
  autoSynced,
  onToggle,
  onClickStep,
  onJump,
}: DailyChecklistCardProps) {
  const { t } = useTranslation();
  const completed = isItemComplete(count, item.maxSteps);
  const steps = item.maxSteps > 1 ? Array.from({ length: item.maxSteps }, (_, i) => i + 1) : [];

  return (
    <article
      data-checklist-item={item.id}
      data-checklist-completed={completed ? 'true' : 'false'}
      className={clsx(
        'group flex flex-wrap items-center gap-3 rounded-xl border px-3.5 py-3 transition-colors',
        completed
          ? 'border-success/40 bg-[color-mix(in_srgb,var(--color-success)_12%,var(--color-bg-elevated))]'
          : 'border-border bg-bg-elevated hover:border-[var(--mp-selected-border)]',
      )}
    >
      {/* Main clickable icon + title area */}
      <button
        type="button"
        onClick={onToggle}
        aria-pressed={completed}
        className="flex min-w-0 flex-[1_1_10rem] items-center gap-3 text-left focus-visible:outline-2 focus-visible:outline-accent rounded-md"
      >
        <span
          className={clsx(
            'grid h-10 w-10 shrink-0 place-items-center rounded-lg border overflow-hidden',
            completed
              ? 'border-success/35 bg-bg-elevated/80'
              : 'border-[var(--mp-selected-border)] bg-bg-active',
          )}
        >
          {item.neighborIconName ? (
            <HandbookItemIcon name={item.neighborIconName} size={34} rounded />
          ) : item.iconKey ? (
            <img
              src={GAME_ICONS[item.iconKey]}
              alt=""
              aria-hidden="true"
              className="h-7 w-7 object-contain select-none"
            />
          ) : null}
        </span>

        <span className="min-w-0 flex-1 space-y-0.5">
          <span className="flex flex-wrap items-center gap-1.5 min-w-0">
            <span
              className={clsx(
                'break-words text-sm font-semibold leading-5',
                completed ? 'line-through text-text-secondary' : 'text-text-primary',
              )}
            >
              {item.title}
            </span>
            {item.isBirthdayToday && (
              <span className="inline-flex items-center gap-1 rounded-full bg-warning/15 border border-warning/35 px-1.5 py-0.5 text-xs font-semibold text-warning">
                <Cake className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>{t('dailyChecklist.birthdayBadge')}</span>
              </span>
            )}
            {autoSynced && completed && (
              <span className="inline-flex items-center gap-0.5 rounded-full bg-[var(--mp-accent-soft)] px-1.5 py-0.5 text-xs font-medium text-accent">
                <Sparkles className="h-2.5 w-2.5 shrink-0" aria-hidden="true" />
                <span>{t('dailyChecklist.autoSyncedBadge')}</span>
              </span>
            )}
          </span>
          {item.desc && (
            <span className="block break-words text-xs leading-4 text-text-secondary">
              {item.desc}
            </span>
          )}
        </span>
      </button>

      {/* Secondary quick-action link (external URL or in-app workbench jump) */}
      <div className="ml-auto flex shrink-0 items-center gap-1.5">
        {item.externalUrl && (
          <button
            type="button"
            onClick={() => void openExternalUrl(item.externalUrl!)}
            data-checklist-open-url={item.id}
            className="inline-flex items-center gap-1 rounded-full border border-warning/40 bg-warning/15 px-2.5 py-1 text-xs font-semibold text-text-primary transition-colors hover:bg-warning/25"
          >
            <span>{t('dailyChecklist.openExternal')}</span>
            <ExternalLink className="h-3 w-3 shrink-0" aria-hidden="true" />
          </button>
        )}

        {!item.externalUrl && item.jumpTarget && onJump && (
          <button
            type="button"
            onClick={() => onJump(item.jumpTarget!)}
            data-checklist-jump={item.id}
            aria-label={t('dailyChecklist.openRelated', { title: item.title })}
            data-mp-tooltip={t('dailyChecklist.openRelatedTip')}
            className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-transparent text-text-muted transition-colors hover:border-border hover:bg-bg-hover hover:text-text-primary"
          >
            <ChevronRight className="h-4 w-4" aria-hidden="true" />
          </button>
        )}

        {/* Right completion control: numbered step buttons OR circular checkmark */}
        {steps.length > 0 ? (
          <div
            role="group"
            aria-label={t('dailyChecklist.stepsAria', { title: item.title, count, max: item.maxSteps })}
            className="flex items-center gap-1"
          >
            {steps.map((step) => {
              const filled = count >= step;
              return (
                <button
                  key={step}
                  type="button"
                  aria-pressed={filled}
                  data-checklist-step={`${item.id}:${step}`}
                  onClick={() => onClickStep(step)}
                  className={clsx(
                    'flex h-7 w-7 items-center justify-center rounded-md border text-xs font-bold tabular-nums transition-colors',
                    filled
                      ? 'border-success bg-success text-on-success'
                      : 'border-border bg-[var(--color-bg-panel)] text-text-secondary hover:border-accent hover:bg-bg-active hover:text-text-primary',
                  )}
                >
                  {step}
                </button>
              );
            })}
          </div>
        ) : (
          <button
            type="button"
            onClick={onToggle}
            aria-pressed={completed}
            aria-label={t(
              completed ? 'dailyChecklist.markIncomplete' : 'dailyChecklist.markComplete',
              { title: item.title },
            )}
            data-checklist-toggle={item.id}
            className={clsx(
              'flex h-7 w-7 shrink-0 items-center justify-center rounded-full border-2 transition-colors',
              completed
                ? 'border-success bg-success text-on-success'
                : 'border-[var(--mp-selected-border)] bg-bg-panel text-transparent hover:border-accent hover:bg-bg-active',
            )}
          >
            <Check className="h-4 w-4" strokeWidth={2.6} aria-hidden="true" />
          </button>
        )}
      </div>
    </article>
  );
}
