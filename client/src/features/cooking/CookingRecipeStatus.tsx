import { useEffect, useState } from 'react';
import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import { ChefHat, ChevronDown, Loader2, Lock, Square } from 'lucide-react';
import { AccountPicker } from '@/components/ui/AccountPicker';
import { MultiChipGroup, type ChipOption } from '@/components/ui/MultiChipGroup';
import { SelectDropdown, type SelectDropdownOption } from '@/components/ui/SelectDropdown';
import { HandbookFilterRow } from '@/components/ui/HandbookUI';
import { DisclosureChevron } from '@/components/ui/Disclosure';
import { useProficiencyLabel } from '@/components/items/useProficiencyLabel';
import type { ProficiencyLevel, RecipeStateChange } from '@/records/cooking';
import { lastRead } from '@/records/account';
import { useAccountChoice } from '@/records/account/store';
import { useCookingRecordStore } from '@/records/cooking/store';
import { cookingRunAvailable, stopCookingRun, useCookingRun } from '@/flows/cookingRun';
import { startRecipeScan } from '@/flows/cookingScan';
import type { ProficiencyFilter } from '@/records/recipeFilters';
import { PROFICIENCY_LEVELS, isCookableNow, isInferred, type RecipeStatusInfo, type UnlockStatus } from '@/records/recipeStatus';

type StatusValue = 'auto' | 'locked' | 'unlocked' | 'p0' | 'p1' | 'p2' | 'p3' | 'p4';

function statusValue(info: RecipeStatusInfo): StatusValue {
  if (info.basis !== 'record') return 'auto';
  if (info.status === 'unlocked' && info.proficiency !== null) return `p${info.proficiency}` as StatusValue;
  return info.status === 'locked' ? 'locked' : 'unlocked';
}

function changeFor(value: StatusValue): RecipeStateChange | null {
  if (value === 'auto') return null;
  if (value === 'locked' || value === 'unlocked') return { state: value };
  return { state: 'unlocked', proficiency: Number(value.slice(1)) as ProficiencyLevel };
}

/** 卡片和详情上的状态标签；点击后改状态 */
export function RecipeStatusControl({
  recipeId,
  info,
  cookable,
  compact = false,
}: {
  recipeId: string;
  info: RecipeStatusInfo;
  cookable: boolean | null;
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const tierLabel = useProficiencyLabel();
  const change = useCookingRecordStore((state) => state.change);
  const ready = useCookingRecordStore((state) => lastRead(state) !== null);

  // 卡片上位置窄：有熟练度时只显示档位名（标签颜色表示已解锁），完整文字放在提示里
  const label =
    info.status === 'unlocked' && info.proficiency !== null
      ? compact
        ? tierLabel(info.proficiency)
        : `${t('cookingWorkbench.statusUnlocked')} · ${tierLabel(info.proficiency)}`
      : t(
          info.status === 'locked'
            ? 'cookingWorkbench.statusLocked'
            : info.status === 'unlocked'
              ? 'cookingWorkbench.statusUnlocked'
              : 'cookingWorkbench.statusUnknown',
        );
  // 料理记录还没读到时，不能说没有记录
  const tooltip = !ready
    ? undefined
    : info.basis === 'level'
      ? t('cookingWorkbench.statusInferredTooltip', { level: info.unlockLevel ?? '' })
      : info.basis === 'album'
        ? t('cookingWorkbench.statusAlbumTooltip')
        : info.basis === 'none'
          ? t('cookingWorkbench.statusUnknownTooltip')
          : info.proficiency !== null
            ? t('cookingWorkbench.proficiencyTooltip', { tier: tierLabel(info.proficiency) })
            : undefined;
  const options: SelectDropdownOption[] = [
    { value: 'auto', label: t('cookingWorkbench.statusAuto') },
    { value: 'locked', label: t('cookingWorkbench.statusLocked') },
    { value: 'unlocked', label: t('cookingWorkbench.statusUnlockedNoTier') },
    ...PROFICIENCY_LEVELS.map((level) => ({
      value: `p${level}`,
      label: `${t('cookingWorkbench.statusUnlocked')} · ${tierLabel(level)}`,
    })),
  ];

  if (info.status === 'na') {
    return (
      <span className={clsx('relative z-10 inline-flex items-center', compact ? 'shrink-0 gap-0.5' : 'gap-1')}>
        <span className={clsx('mp-pill mp-pill-neutral opacity-75 shrink-0', compact && 'mp-pill-sm')} data-mp-tooltip={t('cookingWorkbench.statusNotApplicableTooltip')}>
          {t('cookingWorkbench.statusNotApplicable')}
        </span>
        {isCookableNow(info, cookable) && (
          <span className={clsx('mp-pill mp-pill-warn shrink-0', compact && 'mp-pill-sm')} data-mp-tooltip={t('cookingWorkbench.statusCookableTooltip')}>
            {compact ? t('cookingWorkbench.statusCookableShort') : t('cookingWorkbench.statusCookable')}
          </span>
        )}
      </span>
    );
  }

  const pill = (
    <span
      className={clsx(
        'mp-pill mp-cook-status shrink-0',
        compact && 'mp-pill-sm',
        // 未解锁中性色，已解锁强调色；入门到熟练绿色，完美金色。待掌握和未记录熟练度的已解锁菜谱使用同一底色
        info.status === 'locked'
          ? 'mp-pill-neutral'
          : info.status === 'unknown'
            ? 'is-unknown'
            : info.proficiency === 4
              ? 'mp-pill-gold'
              : info.proficiency
                ? 'mp-pill-ok'
                : 'mp-pill-accent',
        isInferred(info) && 'is-inferred',
      )}
      data-mp-tooltip={tooltip}
    >
      {info.status === 'locked' && <Lock size={compact ? 10 : 11} strokeWidth={2.5} />}
      {label}
      <ChevronDown size={compact ? 10 : 12} strokeWidth={2.5} className="opacity-70" />
    </span>
  );

  return (
    <span className={clsx('relative z-10 inline-flex items-center', compact ? 'shrink-0 gap-0.5' : 'gap-1')}>
      {ready ? (
        <SelectDropdown
          value={statusValue(info)}
          options={options}
          onChange={(value) => void change({ recipes: { [recipeId]: changeFor(value as StatusValue) } })}
          ariaLabel={t('cookingWorkbench.statusMenuAria')}
          compactTrigger={{ content: pill }}
          minMenuWidth={260}
          align="start"
        />
      ) : (
        pill
      )}
      {isCookableNow(info, cookable) && (
        <span className={clsx('mp-pill mp-pill-warn shrink-0', compact && 'mp-pill-sm')} data-mp-tooltip={t('cookingWorkbench.statusCookableTooltip')}>
          {compact ? t('cookingWorkbench.statusCookableShort') : t('cookingWorkbench.statusCookable')}
        </span>
      )}
    </span>
  );
}

/** 账号选择和烹饪等级 */
export function CookingAccountBar() {
  const { t } = useTranslation();
  const change = useCookingRecordStore((state) => state.change);
  const record = useCookingRecordStore(lastRead);
  const accountChoice = useAccountChoice(record?.accounts);
  const level = record?.cooking_level ?? null;
  const [draft, setDraft] = useState(level === null ? '' : String(level));
  useEffect(() => setDraft(level === null ? '' : String(level)), [level]);

  const commitLevel = () => {
    const trimmed = draft.trim();
    const next = trimmed === '' ? null : Number(trimmed);
    if (next !== null && (!Number.isInteger(next) || next < 1 || next > 99)) {
      setDraft(level === null ? '' : String(level));
      return;
    }
    if (next !== level) void change({ cooking_level: next });
  };

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-text-secondary">
      {accountChoice && <AccountPicker {...accountChoice} />}
      <label className="inline-flex items-center gap-1.5">
        <span className="font-semibold">{t('cookingWorkbench.cookingLevel')}</span>
        <input
          type="number"
          inputMode="numeric"
          min={1}
          max={99}
          value={draft}
          disabled={!record}
          placeholder={record ? t('cookingWorkbench.cookingLevelPlaceholder') : undefined}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={commitLevel}
          onKeyDown={(event) => {
            if (event.key === 'Enter') commitLevel();
          }}
          className="mp-input mp-control-xs w-16 tabular-nums"
        />
      </label>
    </div>
  );
}

/** 状态筛选行：解锁和熟练度两组，各自多选 */
export function StatusFilterRow({
  unlock,
  proficiency,
  unlockOptions,
  proficiencyOptions,
  onUnlockChange,
  onProficiencyChange,
}: {
  unlock: UnlockStatus[];
  proficiency: ProficiencyFilter[];
  unlockOptions: ChipOption<UnlockStatus>[];
  proficiencyOptions: ChipOption<ProficiencyFilter>[];
  onUnlockChange: (next: UnlockStatus[]) => void;
  onProficiencyChange: (next: ProficiencyFilter[]) => void;
}) {
  const { t } = useTranslation();
  const tierLabel = useProficiencyLabel();
  const unlockLabels: Record<UnlockStatus, string> = {
    locked: t('cookingWorkbench.statusLocked'),
    unlocked: t('cookingWorkbench.statusUnlocked'),
    unknown: t('cookingWorkbench.statusUnknown'),
    na: t('cookingWorkbench.statusNotApplicable'),
  };
  return (
    <HandbookFilterRow className="gap-x-4 border-t border-border pt-2 text-xs">
      <MultiChipGroup
        title={t('cookingWorkbench.unlockFilter')}
        allLabel={t('cookingWorkbench.all')}
        options={unlockOptions}
        selected={unlock}
        label={(id) => unlockLabels[id]}
        onChange={onUnlockChange}
      />
      <MultiChipGroup
        title={t('cookingWorkbench.proficiencyFilter')}
        allLabel={t('cookingWorkbench.all')}
        options={proficiencyOptions}
        selected={proficiency}
        label={(id) => (id === 'none' ? t('cookingWorkbench.proficiencyNone') : tierLabel(id))}
        onChange={onProficiencyChange}
      />
    </HandbookFilterRow>
  );
}

export interface ProgressStat {
  id: string;
  label: string;
  owned: number;
  total: number;
}

/** 图鉴收集明细（原「图鉴收集」页签）：从顶栏的「食谱收集」打开，按厨具和分类看进度、批量标记 */
export function CookingCollectionPanel({
  owned,
  total,
  appliances,
  categories,
  onMarkZeroRare,
  onClearOwned,
  onToggleCategory,
  onClose,
}: {
  owned: number;
  total: number;
  appliances: ProgressStat[];
  categories: ProgressStat[];
  onMarkZeroRare: () => void;
  onClearOwned: () => void;
  onToggleCategory: (id: string, selectAll: boolean) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const percent = Math.round((owned / Math.max(1, total)) * 100);
  const bar = (value: number, max: number) => (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-bg-tertiary">
      <div
        className={clsx('h-full rounded-full transition-all duration-200', value === max ? 'bg-success' : 'bg-accent')}
        style={{ width: `${Math.round((value / Math.max(1, max)) * 100)}%` }}
      />
    </div>
  );
  return (
    <section className="mp-card p-3 space-y-3" data-cooking-collection>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-bold text-text-primary">
            {t('cookingWorkbench.collectionTitle')}{' '}
            <span className="tabular-nums text-text-secondary font-semibold">
              {owned} / {total} ({percent}%)
            </span>
          </h3>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={onMarkZeroRare} className="mp-btn mp-btn-sm mp-btn-ghost">
            {t('cookingWorkbench.selectZeroRare')}
          </button>
          <button type="button" onClick={onClearOwned} disabled={owned === 0} className="mp-btn mp-btn-sm mp-btn-ghost">
            {t('cookingWorkbench.clearProgress')}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="mp-btn mp-btn-sm mp-btn-ghost"
            aria-label={t('cookingWorkbench.progressCollapse')}
          >
            <DisclosureChevron expanded />
            {t('cookingWorkbench.progressCollapse')}
          </button>
        </div>
      </div>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {appliances.map((stat) => (
          <div key={stat.id} className="p-2.5 space-y-1.5">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-text-primary">{stat.label}</span>
              <span className="tabular-nums text-text-secondary">{stat.owned} / {stat.total}</span>
            </div>
            {bar(stat.owned, stat.total)}
          </div>
        ))}
      </div>
      <div className="grid grid-cols-1 gap-x-6 gap-y-2 md:grid-cols-2">
        {categories.map((stat) => {
          const all = stat.owned === stat.total;
          return (
            <div key={stat.id} className="flex items-center gap-3 text-xs">
              <span className="w-20 shrink-0 font-semibold text-text-primary">{stat.label}</span>
              <span className="w-14 shrink-0 tabular-nums text-text-secondary">{stat.owned} / {stat.total}</span>
              <span className="flex-1">{bar(stat.owned, stat.total)}</span>
              <button
                type="button"
                onClick={() => onToggleCategory(stat.id, !all)}
                className="mp-btn mp-btn-xs mp-btn-ghost shrink-0"
              >
                {all ? t('cookingWorkbench.unselectAll') : t('cookingWorkbench.selectAllCategory')}
              </button>
            </div>
          );
        })}
      </div>
    </section>
  );
}

/** 同步烹饪台：交给智能体读取游戏里烹饪台的菜谱列表，更新解锁状态和熟练度；同步中可以停止 */
export function SyncCookingStationButton() {
  const { t } = useTranslation();
  const kind = useCookingRun((state) => state.kind);
  const stopping = useCookingRun((state) => state.stopping);
  const message = useCookingRun((state) => (state.messageKind === 'recipes' ? state.message : ''));
  const available = cookingRunAvailable();
  const note = !available ? t('cookingWorkbench.syncStationDesktopOnly') : message;
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      {note && <span className="text-caption text-text-muted" role="status">{note}</span>}
      {kind === 'recipes' ? (
        <button
          type="button"
          onClick={stopCookingRun}
          disabled={stopping}
          className={clsx('mp-btn mp-btn-sm shrink-0', stopping ? 'mp-btn-warn' : 'mp-btn-danger')}
          data-cooking-sync-station="running"
        >
          {stopping ? <Loader2 className="w-3.5 h-3.5 shrink-0 animate-spin" /> : <Square className="w-3.5 h-3.5 shrink-0" />}
          {stopping ? t('taskList.stoppingTasks') : t('cookingWorkbench.syncStationStop')}
        </button>
      ) : (
        <button
          type="button"
          onClick={() => void startRecipeScan()}
          disabled={!available || kind !== null}
          data-mp-tooltip={t('cookingWorkbench.syncStationTooltip')}
          className="mp-btn mp-btn-sm shrink-0"
          data-cooking-sync-station
        >
          <ChefHat className="w-3.5 h-3.5 shrink-0 text-accent" />
          <span className="hidden sm:inline">{t('cookingWorkbench.syncStation')}</span>
        </button>
      )}
    </span>
  );
}
