import { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useSaveWorkbenchProgress } from '@/hooks/useSaveWorkbenchProgress';
import clsx from 'clsx';
import {
  AlertTriangle,
  ArrowUpRight,
  Award,
  Check,
  Clock,
  Coins,
  FlaskConical,
  Flower2,
  Grid3X3,
  Info,
  Minus,
  Plus,
  Sparkles,
  Sprout,
  Store,
  Trash2,
  Wand2,
  X,
} from 'lucide-react';
import { cropMarketWindowInfo } from '@/stores/accountStateStore';
import {
  CROP_CATALOG,
  CROP_MARKET_CONSTANTS,
  FERTILIZER_MATERIALS,
  FERTILIZER_TYPES,
  MUTANT_COLOR_TAGS,
  PLANTING_LEVELS,
  RADIANT_PITY_TABLE,
  evaluateCropMarketPlan,
  evaluateFertilizerBlend,
  evaluateRadiantProbabilities,
  getColorTagDisplay,
  getColorTagInfo,
  getFertilizerTiersForLevel,
  recommendFertilizerCombos,
  type FertilizerId,
  type FertilizerInputItem,
  type MaterialRank,
  type MutantColorTag,
} from '@/utils/cropPlanting';
import {
  getFlowerDisplayName,
  type FlowerColorId,
  type FlowerFamilyId,
} from '@/utils/flowerHybrid';

const CROP_OWNED_KEY = 'maapetit-crop-owned-v1';
const CROP_META_KEY = 'maapetit-crop-meta-v1';

export type CropWorkbenchTab = 'radiant' | 'fertilizer' | 'market' | 'progress';
type FormationId = 'giant' | 'alien' | 'king' | 'radiant';

export interface CropWorkbenchModalProps {
  open: boolean;
  onClose: () => void;
  initialTab?: CropWorkbenchTab;
  onJumpToFlower?: (family: FlowerFamilyId, color: FlowerColorId) => void;
}

interface StoredCropMeta {
  plantingLevel: number;
  pityCount: number;
}

function loadOwnedFruits(): Set<number> {
  try {
    const raw = localStorage.getItem(CROP_OWNED_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        return new Set(parsed.filter((v): v is number => typeof v === 'number'));
      }
    }
  } catch {
    // 忽略损坏缓存
  }
  return new Set();
}

function loadCropMeta(): StoredCropMeta {
  try {
    const raw = localStorage.getItem(CROP_META_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<StoredCropMeta>;
      return {
        plantingLevel: Math.max(1, Math.min(12, Number(parsed.plantingLevel) || 6)),
        pityCount: Math.max(0, Math.min(4, Number(parsed.pityCount) || 0)),
      };
    }
  } catch {
    // 忽略损坏缓存
  }
  return { plantingLevel: 6, pityCount: 0 };
}

function formatDuration(minutes: number, isZh: boolean): string {
  if (minutes <= 0) return isZh ? '0 分钟' : '0m';
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (isZh) {
    if (h > 0 && m > 0) return `${h} 小时 ${m} 分钟`;
    if (h > 0) return `${h} 小时`;
    return `${m} 分钟`;
  }
  if (h > 0 && m > 0) return `${h}h ${m}m`;
  if (h > 0) return `${h}h`;
  return `${m}m`;
}

export function CropWorkbenchModal({
  open,
  onClose,
  initialTab = 'radiant',
  onJumpToFlower,
}: CropWorkbenchModalProps) {
  const { t, i18n } = useTranslation();
  const isZh = (i18n.language || 'zh-CN').toLowerCase().startsWith('zh');

  const [tab, setTab] = useState<CropWorkbenchTab>(initialTab);
  const [now, setNow] = useState(() => Date.now());

  // 持久化状态：种植等级、梦幻果王保底计数、153 种果实图鉴
  const [ownedFruits, setOwnedFruits] = useState<Set<number>>(() => loadOwnedFruits());
  const [meta, setMeta] = useState<StoredCropMeta>(() => loadCropMeta());
  const plantingLevel = meta.plantingLevel;
  const pityCount = meta.pityCount;

  // Tab 1：作物阵型与焕彩果王诱变
  const [selectedSeedId, setSelectedSeedId] = useState<number>(CROP_CATALOG[1]?.seedId ?? 30213);
  const [formationId, setFormationId] = useState<FormationId>('radiant');
  const [selectedMutantIdx, setSelectedMutantIdx] = useState<number>(0);
  const [surroundingTags, setSurroundingTags] = useState<Record<MutantColorTag, number>>({
    变异红: 0,
    变异黄: 0,
    变异绿: 0,
    变异青: 0,
    变异蓝: 0,
    变异紫: 0,
  });

  // Tab 2：肥料桶 N-P-K 配肥计算器
  const [targetFertilizer, setTargetFertilizer] = useState<FertilizerId>('SUPERIOR');
  const [targetBags, setTargetBags] = useState<number>(20);
  const [blendInputs, setBlendInputs] = useState<FertilizerInputItem[]>([
    { materialId: 'withered', rank: 0, count: 2 },
    { materialId: 'crop_fruit', rank: 0, count: 14 },
  ]);

  // Tab 3：格连菜市行情与出货收益
  const marketCrops = useMemo(() => CROP_CATALOG.filter((c) => c.inCropMarket), []);
  const [marketSeedId, setMarketSeedId] = useState<number>(marketCrops[1]?.seedId ?? 30213);
  const [marketQty, setMarketQty] = useState<number>(60);
  const [isCurrentPeriod, setIsCurrentPeriod] = useState<boolean>(true);
  const [ownPricePct, setOwnPricePct] = useState<number>(135);
  const [friendPricePct, setFriendPricePct] = useState<number>(240);
  const [dailyUsed, setDailyUsed] = useState<number>(0);
  const [useKingUnit, setUseKingUnit] = useState<boolean>(false);

  useEffect(() => {
    if (open) {
      setTab(initialTab);
      setNow(Date.now());
    }
  }, [open, initialTab]);

  useEffect(() => {
    if (!open) return;
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open, onClose]);

  const saveFailed = useSaveWorkbenchProgress(CROP_OWNED_KEY, ownedFruits, open);

  useEffect(() => {
    try {
      localStorage.setItem(CROP_META_KEY, JSON.stringify(meta));
    } catch {
      // 忽略存储限制
    }
  }, [meta]);

  const selectedCrop = useMemo(
    () => CROP_CATALOG.find((c) => c.seedId === selectedSeedId) ?? CROP_CATALOG[0],
    [selectedSeedId],
  );
  const selectedMutant = selectedCrop.mutants[selectedMutantIdx] ?? selectedCrop.mutants[0];

  const radiantEval = useMemo(
    () => evaluateRadiantProbabilities(selectedCrop, pityCount, surroundingTags),
    [selectedCrop, pityCount, surroundingTags],
  );

  const fertilizerTiers = useMemo(
    () => getFertilizerTiersForLevel(plantingLevel),
    [plantingLevel],
  );
  const effectiveTargetBags = useMemo(() => {
    const maxBags = fertilizerTiers[fertilizerTiers.length - 1]?.bags ?? 15;
    return Math.min(targetBags, maxBags);
  }, [fertilizerTiers, targetBags]);

  const blendEval = useMemo(
    () => evaluateFertilizerBlend(plantingLevel, blendInputs),
    [plantingLevel, blendInputs],
  );
  const recommendedCombos = useMemo(
    () => recommendFertilizerCombos(plantingLevel, targetFertilizer, effectiveTargetBags),
    [plantingLevel, targetFertilizer, effectiveTargetBags],
  );

  const marketCrop = useMemo(
    () => marketCrops.find((c) => c.seedId === marketSeedId) ?? marketCrops[0],
    [marketCrops, marketSeedId],
  );
  const marketWindow = useMemo(() => cropMarketWindowInfo(now), [now]);
  const marketPlan = useMemo(
    () =>
      evaluateCropMarketPlan({
        crop: marketCrop,
        quantity: marketQty,
        isCurrentPeriod,
        ownPricePct,
        friendPricePct,
        dailyUsedSoFar: dailyUsed,
        useKingUnit,
      }),
    [marketCrop, marketQty, isCurrentPeriod, ownPricePct, friendPricePct, dailyUsed, useKingUnit],
  );

  // 图鉴进度统计
  const totalFruitsCount = useMemo(
    () => CROP_CATALOG.reduce((s, c) => s + c.fruits.length, 0),
    [],
  );
  const totalRadiantCount = useMemo(
    () => CROP_CATALOG.reduce((s, c) => s + c.mutants.length, 0),
    [],
  );
  const ownedRadiantCount = useMemo(
    () =>
      CROP_CATALOG.reduce(
        (s, c) => s + c.mutants.filter((m) => ownedFruits.has(m.fruitId)).length,
        0,
      ),
    [ownedFruits],
  );
  const ownedPct = Math.round((ownedFruits.size / Math.max(1, totalFruitsCount)) * 100);

  const applyOptimalSurroundingForMutant = (idx: number) => {
    const m = selectedCrop.mutants[idx];
    if (!m) return;
    setSelectedMutantIdx(idx);
    const next: Record<MutantColorTag, number> = {
      变异红: 0,
      变异黄: 0,
      变异绿: 0,
      变异青: 0,
      变异蓝: 0,
      变异紫: 0,
    };
    const primaryTag = m.colorTags[0];
    if (primaryTag) {
      next[primaryTag] = m.tagThreshold;
    }
    setSurroundingTags(next);
  };

  const updateBlendMaterial = (materialId: string, rank: MaterialRank, delta: number) => {
    setBlendInputs((prev) => {
      const idx = prev.findIndex((it) => it.materialId === materialId && it.rank === rank);
      if (idx === -1) {
        if (delta <= 0) return prev;
        return [...prev, { materialId, rank, count: delta }];
      }
      const nextCount = Math.max(0, prev[idx].count + delta);
      if (nextCount === 0) {
        return prev.filter((_, i) => i !== idx);
      }
      const copy = [...prev];
      copy[idx] = { ...copy[idx], count: nextCount };
      return copy;
    });
  };

  const toggleOwnedFruit = (fruitId: number) => {
    setOwnedFruits((prev) => {
      const next = new Set(prev);
      if (next.has(fruitId)) next.delete(fruitId);
      else next.add(fruitId);
      return next;
    });
  };

  const toggleWholeCropOwned = (seedId: number, markAll: boolean) => {
    const crop = CROP_CATALOG.find((c) => c.seedId === seedId);
    if (!crop) return;
    setOwnedFruits((prev) => {
      const next = new Set(prev);
      for (const f of crop.fruits) {
        if (markAll) next.add(f.id);
        else next.delete(f.id);
      }
      return next;
    });
  };

  if (!open) return null;

  const rankLabels = isZh ? ['普通', '良', '特优(紫)', '特等(金)'] : ['Normal', 'Good', 'Purple', 'Gold'];

  return createPortal(
    <div
      className="fixed inset-0 z-[130] flex items-center justify-center bg-black/60 backdrop-blur-[3px] p-4 sm:p-6"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex max-h-[90vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl border border-border bg-bg-secondary shadow-2xl">
        {saveFailed && (
          <p role="alert" className="border-b border-warning/30 bg-warning/10 px-6 py-2 text-sm text-warning">
            {t('common.workbenchSaveFailed')}
          </p>
        )}
        {/* 顶部标题栏 + 页签切换 */}
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-border bg-bg-secondary px-6 py-4">
          <div className="flex items-center gap-3.5 min-w-0">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-accent/15 text-accent shrink-0 border border-accent/25">
              <Sprout className="h-6 w-6" />
            </div>
            <div className="min-w-0">
              <h2 className="text-lg font-bold tracking-tight text-text-primary">
                {t('cropWorkbench.title')}
              </h2>
              <p className="mt-0.5 text-xs text-text-secondary truncate">
                {t('cropWorkbench.subtitle')}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div className="flex flex-wrap items-center gap-1 rounded-xl border border-border/80 bg-bg-tertiary/70 p-1">
              {(
                [
                  { id: 'radiant', label: t('cropWorkbench.tabRadiant'), icon: Sparkles },
                  { id: 'fertilizer', label: t('cropWorkbench.tabFertilizer'), icon: FlaskConical },
                  { id: 'market', label: t('cropWorkbench.tabMarket'), icon: Store },
                  {
                    id: 'progress',
                    label: t('cropWorkbench.tabProgress'),
                    badge: `${ownedFruits.size}/${totalFruitsCount}`,
                    icon: Award,
                  },
                ] as const
              ).map((item) => {
                const Icon = item.icon;
                const active = tab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setTab(item.id)}
                    className={clsx(
                      'inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs sm:text-sm font-semibold transition-all',
                      active
                        ? 'bg-accent text-on-accent shadow-xs'
                        : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                    )}
                  >
                    <Icon className="h-4 w-4" />
                    <span>{item.label}</span>
                    {'badge' in item && (
                      <span
                        className={clsx(
                          'rounded-full px-2 py-0.5 text-xs font-semibold tabular-nums',
                          active
                            ? 'bg-current/15 text-on-accent'
                            : 'bg-bg-primary text-text-secondary',
                        )}
                      >
                        {item.badge}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-transparent p-2 text-text-muted hover:border-border hover:bg-bg-hover hover:text-text-primary transition-colors"
              aria-label={t('cropWorkbench.closeAria')}
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* 主体内容区 */}
        <div className="flex-1 overflow-y-auto p-6 space-y-5">
          {/* ── Tab 1: 农作物阵型 & 68 种焕彩果王诱变 ── */}
          {tab === 'radiant' && (
            <div className="space-y-5">
              {/* 17 种作物选择器 */}
              <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-sm font-semibold text-text-primary">
                    {t('cropWorkbench.selectCropTitle')}
                  </span>
                  <span className="text-xs text-text-secondary">
                    {t('cropWorkbench.cropSummaryMeta', {
                      name: selectedCrop.name,
                      cycle: selectedCrop.singleDay
                        ? t('cropWorkbench.singleDayCrop')
                        : t('cropWorkbench.multiDayCrop', { rounds: selectedCrop.rounds }),
                      base: selectedCrop.basePrice,
                      king: selectedCrop.kingPrice,
                      material: selectedCrop.materialPrice,
                    })}
                  </span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {CROP_CATALOG.map((crop) => {
                    const active = crop.seedId === selectedCrop.seedId;
                    const rOwned = crop.mutants.filter((m) => ownedFruits.has(m.fruitId)).length;
                    return (
                      <button
                        key={crop.seedId}
                        type="button"
                        onClick={() => {
                          setSelectedSeedId(crop.seedId);
                          setSelectedMutantIdx(0);
                        }}
                        className={clsx(
                          'inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-semibold transition-all',
                          active
                            ? 'border-accent bg-accent text-on-accent shadow-xs'
                            : 'border-border bg-bg-secondary text-text-primary hover:border-accent/45 hover:bg-bg-hover',
                        )}
                      >
                        <span>{crop.name}</span>
                        <span
                          className={clsx(
                            'rounded px-1 py-0.5 text-[10px] font-medium',
                            active
                              ? 'bg-current/15 text-on-accent'
                              : crop.singleDay
                                ? 'bg-success/15 text-success'
                                : 'bg-bg-tertiary text-text-secondary',
                          )}
                        >
                          {crop.singleDay ? t('cropWorkbench.tag1Day') : t('cropWorkbench.tagMulti')}
                        </span>
                        {rOwned > 0 && (
                          <span
                            className={clsx(
                              'text-[10px] font-mono',
                              active ? 'text-on-accent/90' : 'text-accent',
                            )}
                          >
                            {rOwned}/4
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
                {/* 左侧：4 种焕彩果王诱变计算 + 保底计数 + 经典阵型图解 */}
                <div className="lg:col-span-7 space-y-4">
                  {/* 保底计数器 */}
                  <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-sm font-semibold text-text-primary">
                          {t('cropWorkbench.pityTitle')}
                        </h3>
                        <p className="mt-0.5 text-xs text-text-secondary">
                          {t('cropWorkbench.pityDesc')}
                        </p>
                      </div>
                      <span className="rounded-xl bg-accent/15 px-3 py-1 text-sm font-bold text-accent tabular-nums">
                        {t('cropWorkbench.nextRadiantChance', {
                          pct: Math.round(radiantEval.radiantTriggerProb * 100),
                        })}
                      </span>
                    </div>
                    <div className="grid grid-cols-5 gap-1.5">
                      {RADIANT_PITY_TABLE.map((row) => {
                        const active = pityCount === row.commonCount;
                        return (
                          <button
                            key={row.commonCount}
                            type="button"
                            onClick={() =>
                              setMeta((prev) => ({ ...prev, pityCount: row.commonCount }))
                            }
                            className={clsx(
                              'rounded-xl border px-2 py-2 text-center transition-all',
                              active
                                ? 'border-accent bg-accent text-on-accent shadow-xs'
                                : 'border-border bg-bg-secondary text-text-secondary hover:border-accent/45 hover:text-text-primary',
                            )}
                          >
                            <div className="text-[11px] font-medium">
                              {t('cropWorkbench.pityStreak', { count: row.commonCount })}
                            </div>
                            <div className="mt-0.5 text-sm font-bold tabular-nums">
                              {row.radiantPct}%
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  {/* 4 种焕彩果王诱变卡片 */}
                  <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-sm font-semibold text-text-primary">
                        {t('cropWorkbench.radiantVariantsTitle', { name: selectedCrop.name })}
                      </h3>
                      <span className="text-xs text-text-secondary">
                        {t('cropWorkbench.clickVariantHint')}
                      </span>
                    </div>

                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      {radiantEval.entries.map((entry, idx) => {
                        const isSelected = idx === selectedMutantIdx;
                        const isOwned = ownedFruits.has(entry.mutant.fruitId);
                        return (
                          <div
                            key={entry.mutant.fruitId}
                            onClick={() => setSelectedMutantIdx(idx)}
                            className={clsx(
                              'cursor-pointer rounded-xl border p-3.5 space-y-2.5 transition-all',
                              isSelected
                                ? 'border-accent bg-accent/10 ring-1 ring-accent/35'
                                : 'border-border bg-bg-secondary/75 hover:border-accent/45',
                            )}
                          >
                            <div className="flex items-start justify-between gap-2">
                              <div className="min-w-0">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="text-sm font-bold text-text-primary">
                                    {entry.mutant.name}
                                  </span>
                                  {entry.mutant.isMaterial && (
                                    <span className="rounded bg-warning/20 px-1.5 py-0.5 text-[10px] font-bold text-warning">
                                      {t('cropWorkbench.rareMaterialTag')}
                                    </span>
                                  )}
                                  {isOwned && <Check className="h-3.5 w-3.5 text-success" />}
                                </div>
                                <p className="mt-0.5 text-xs text-text-secondary tabular-nums">
                                  {t('cropWorkbench.sellPriceLabel', { price: entry.mutant.price })}
                                </p>
                              </div>
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  applyOptimalSurroundingForMutant(idx);
                                }}
                                className="shrink-0 rounded-lg border border-accent/40 bg-accent/12 px-2 py-1 text-[11px] font-semibold text-accent hover:bg-accent/20"
                              >
                                {t('cropWorkbench.simulateInduce')}
                              </button>
                            </div>

                            <div className="flex flex-wrap items-center gap-1.5 text-xs">
                              <span className="text-text-secondary">
                                {t('cropWorkbench.needAround', {
                                  count: entry.mutant.tagThreshold,
                                })}
                              </span>
                              {entry.mutant.colorTags.map((tag) => {
                                const info = getColorTagInfo(tag);
                                return (
                                  <span
                                    key={tag}
                                    className="rounded-full px-2 py-0.5 text-[11px] font-semibold"
                                    style={{ backgroundColor: info.bg, color: info.fg }}
                                  >
                                    {getColorTagDisplay(tag)}
                                  </span>
                                );
                              })}
                              <span
                                className={clsx(
                                  'ml-auto rounded px-1.5 py-0.5 text-[11px] font-semibold tabular-nums',
                                  entry.boosted
                                    ? 'bg-success/15 text-success'
                                    : 'bg-bg-tertiary text-text-muted',
                                )}
                              >
                                {entry.matchedCount}/{entry.mutant.tagThreshold}{' '}
                                {entry.boosted
                                  ? t('cropWorkbench.boostActive')
                                  : t('cropWorkbench.boostInactive')}
                              </span>
                            </div>

                            <div className="space-y-1">
                              <div className="flex items-center justify-between text-[11px] tabular-nums">
                                <span className="text-text-secondary">
                                  {t('cropWorkbench.radiantShareLabel')}
                                </span>
                                <span className="font-mono font-bold text-accent">
                                  {(entry.shareWhenRadiant * 100).toFixed(1)}%
                                  <span className="ml-1.5 font-normal text-text-muted">
                                    ({t('cropWorkbench.overallShort')}{' '}
                                    {(entry.overallProb * 100).toFixed(1)}%)
                                  </span>
                                </span>
                              </div>
                              <div className="h-2 w-full overflow-hidden rounded-full bg-bg-tertiary">
                                <div
                                  className={clsx(
                                    'h-full rounded-full transition-all',
                                    entry.boosted ? 'bg-success' : 'bg-accent',
                                  )}
                                  style={{ width: `${Math.min(100, entry.shareWhenRadiant * 100)}%` }}
                                />
                              </div>
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    {/* 九宫格周围 1 格颜色植株手动模拟器 */}
                    <div className="rounded-xl border border-border/75 bg-bg-secondary/65 p-3 space-y-2">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-semibold text-text-primary">
                          {t('cropWorkbench.surroundingSimTitle')}
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            setSurroundingTags({
                              变异红: 0,
                              变异黄: 0,
                              变异绿: 0,
                              变异青: 0,
                              变异蓝: 0,
                              变异紫: 0,
                            })
                          }
                          className="text-text-secondary hover:text-accent"
                        >
                          {t('cropWorkbench.resetZero')}
                        </button>
                      </div>
                      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                        {MUTANT_COLOR_TAGS.map((tagInfo) => {
                          const cnt = surroundingTags[tagInfo.tag] ?? 0;
                          return (
                            <div
                              key={tagInfo.tag}
                              className="flex items-center justify-between gap-1.5 rounded-lg border border-border bg-bg-primary px-2 py-1.5"
                            >
                              <span
                                className="rounded-full px-2 py-0.5 text-[11px] font-semibold"
                                style={{ backgroundColor: tagInfo.bg, color: tagInfo.fg }}
                              >
                                {getColorTagDisplay(tagInfo.tag)}
                              </span>
                              <div className="flex items-center gap-1">
                                <button
                                  type="button"
                                  onClick={() =>
                                    setSurroundingTags((prev) => ({
                                      ...prev,
                                      [tagInfo.tag]: Math.max(0, (prev[tagInfo.tag] ?? 0) - 1),
                                    }))
                                  }
                                  className="rounded border border-border bg-bg-secondary p-0.5 text-text-secondary hover:text-text-primary"
                                >
                                  <Minus className="h-3 w-3" />
                                </button>
                                <span className="w-5 text-center font-mono text-xs font-bold tabular-nums">
                                  {cnt}
                                </span>
                                <button
                                  type="button"
                                  onClick={() =>
                                    setSurroundingTags((prev) => ({
                                      ...prev,
                                      [tagInfo.tag]: Math.min(8, (prev[tagInfo.tag] ?? 0) + 1),
                                    }))
                                  }
                                  className="rounded border border-border bg-bg-secondary p-0.5 text-text-secondary hover:text-text-primary"
                                >
                                  <Plus className="h-3 w-3" />
                                </button>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  </div>
                </div>

                {/* 右侧：诱变植株速查（可跳转花朵杂交） + 4 种标准种植阵型图解 */}
                <div className="lg:col-span-5 space-y-4">
                  {/* 目标焕彩所需颜色标签的真实植株列表 + 一键跳转花朵杂交工作台 */}
                  {selectedMutant && (
                    <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3.5">
                      <div className="flex items-center gap-2">
                        <Flower2 className="h-4.5 w-4.5 text-accent" />
                        <h3 className="text-sm font-semibold text-text-primary">
                          {t('cropWorkbench.inducePlantsTitle', { name: selectedMutant.name })}
                        </h3>
                      </div>

                      {selectedMutant.colorTags.map((tag) => {
                        const info = getColorTagInfo(tag);
                        return (
                          <div
                            key={tag}
                            className="rounded-xl border border-border/80 bg-bg-secondary/75 p-3 space-y-2.5"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span
                                className="rounded-full px-2.5 py-0.5 text-xs font-semibold"
                                style={{ backgroundColor: info.bg, color: info.fg }}
                              >
                                {getColorTagDisplay(tag)}
                              </span>
                              <span className="text-[11px] text-text-secondary">
                                {t('cropWorkbench.needCountAroundKing', {
                                  count: selectedMutant.tagThreshold,
                                })}
                              </span>
                            </div>

                            {info.flowerLinks.length > 0 && (
                              <div className="space-y-1.5">
                                <p className="text-[11px] font-semibold text-text-secondary">
                                  {t('cropWorkbench.tagFlowersJumpHint')}
                                </p>
                                <div className="flex flex-wrap gap-1.5">
                                  {info.flowerLinks.map((link) => (
                                    <button
                                      key={`${link.family}-${link.color}`}
                                      type="button"
                                      onClick={() => onJumpToFlower?.(link.family, link.color)}
                                      className="inline-flex items-center gap-1 rounded-lg border border-accent/35 bg-accent/10 px-2 py-1 text-xs font-medium text-accent hover:bg-accent/20 transition-colors"
                                    >
                                      <span>{getFlowerDisplayName(link.family, link.color)}</span>
                                      <ArrowUpRight className="h-3 w-3" />
                                    </button>
                                  ))}
                                </div>
                              </div>
                            )}

                            {info.treesAndBushes.length > 0 && (
                              <p className="text-xs text-text-secondary leading-relaxed">
                                <span className="font-semibold text-text-primary">
                                  {t('cropWorkbench.tagTreesLabel')}：
                                </span>
                                {info.treesAndBushes.slice(0, 6).join('、')}
                              </p>
                            )}

                            {info.crops.length > 0 && (
                              <p className="text-xs text-text-secondary leading-relaxed">
                                <span className="font-semibold text-text-primary">
                                  {t('cropWorkbench.tagCropsLabel')}：
                                </span>
                                {info.crops.slice(0, 6).join('、')}
                              </p>
                            )}

                            {info.treesAndBushes.length === 0 && info.crops.length === 0 && (
                              <p className="text-xs text-warning">
                                {t('cropWorkbench.flowersOnlyTagWarning')}
                              </p>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {/* 4 种农作物标准摆法示意图 */}
                  <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3">
                    <div className="flex items-center gap-2">
                      <Grid3X3 className="h-4 w-4 text-accent" />
                      <h3 className="text-sm font-semibold text-text-primary">
                        {t('cropWorkbench.formationsTitle')}
                      </h3>
                    </div>

                    <div className="grid grid-cols-2 gap-1.5">
                      {(
                        [
                          { id: 'giant', label: t('cropWorkbench.formGiant') },
                          { id: 'alien', label: t('cropWorkbench.formAlien') },
                          { id: 'king', label: t('cropWorkbench.formKing') },
                          { id: 'radiant', label: t('cropWorkbench.formRadiant') },
                        ] as const
                      ).map((f) => (
                        <button
                          key={f.id}
                          type="button"
                          onClick={() => setFormationId(f.id)}
                          className={clsx(
                            'rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors',
                            formationId === f.id
                              ? 'border-accent bg-accent text-on-accent'
                              : 'border-border bg-bg-secondary text-text-secondary hover:text-text-primary',
                          )}
                        >
                          {f.label}
                        </button>
                      ))}
                    </div>

                    {/* 示意图网格 */}
                    {(() => {
                      const primaryTag = selectedMutant?.colorTags[0] ?? '变异红';
                      const tagMeta = getColorTagInfo(primaryTag);
                      const cells =
                        formationId === 'giant'
                          ? [
                              'A', 'A', 'A',
                              'A', 'A*', 'A',
                              'A', 'A', 'A',
                            ]
                          : formationId === 'alien'
                            ? [
                                'B', 'A', 'B',
                                'A', 'B', 'A',
                                'B', 'A', 'B',
                              ]
                            : formationId === 'king'
                              ? [
                                  '丰硕', '奇异', '留空',
                                  '待冲', '待冲', '留空',
                                  '丰硕', '奇异', '留空',
                                ]
                              : [
                                  'C', 'C', 'C',
                                  'C', '王', '丰',
                                  'C', '奇', 'C',
                                ];

                      return (
                        <div className="space-y-2.5">
                          <div className="mx-auto grid max-w-[230px] grid-cols-3 gap-1.5">
                            {cells.map((label, i) => {
                              const isColor = label === 'C';
                              const isKing = label === '王' || label === '待冲' || label === 'A*';
                              const isAlt = label === 'B' || label === '奇异' || label === '奇';
                              const isEmpty = label === '留空';
                              return (
                                <div
                                  key={i}
                                  className={clsx(
                                    'aspect-square rounded-lg border flex items-center justify-center text-xs font-bold text-center px-1',
                                    isEmpty
                                      ? 'border-dashed border-border bg-bg-secondary/50 text-text-muted'
                                      : isKing
                                        ? 'border-accent bg-accent/20 text-accent'
                                        : isAlt
                                          ? 'border-warning/45 bg-warning/15 text-warning'
                                          : !isColor
                                            ? 'border-success/40 bg-success/15 text-success'
                                            : 'border-black/15',
                                  )}
                                  style={
                                    isColor
                                      ? { backgroundColor: tagMeta.bg, color: tagMeta.fg }
                                      : undefined
                                  }
                                >
                                  {isColor
                                    ? getColorTagDisplay(primaryTag).replace('变异', '')
                                    : label === 'A' || label === 'A*'
                                      ? selectedCrop.name.slice(0, 2)
                                      : label === 'B'
                                        ? t('cropWorkbench.otherCropShort')
                                        : label}
                                </div>
                              );
                            })}
                          </div>
                          <p className="text-xs text-text-secondary leading-relaxed">
                            {formationId === 'giant' && t('cropWorkbench.formGiantDesc')}
                            {formationId === 'alien' && t('cropWorkbench.formAlienDesc')}
                            {formationId === 'king' && t('cropWorkbench.formKingDesc')}
                            {formationId === 'radiant' &&
                              t('cropWorkbench.formRadiantDesc', {
                                count: selectedMutant?.tagThreshold ?? 2,
                                tag: getColorTagDisplay(primaryTag),
                              })}
                          </p>
                        </div>
                      );
                    })()}
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* ── Tab 2: 肥料桶 N-P-K 配肥计算器 ── */}
          {tab === 'fertilizer' && (
            <div className="space-y-5">
              {/* 顶部控制条：种植等级 + 目标肥料 + 目标档位 */}
              <div className="rounded-2xl border border-border bg-bg-primary p-4 flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-3 text-xs">
                  <div className="flex items-center gap-2">
                    <span className="font-semibold text-text-primary">
                      {t('cropWorkbench.plantingLevelLabel')}
                    </span>
                    <select
                      value={plantingLevel}
                      onChange={(e) =>
                        setMeta((prev) => ({ ...prev, plantingLevel: Number(e.target.value) }))
                      }
                      className="rounded-lg border border-border bg-bg-secondary px-2.5 py-1.5 text-xs font-semibold text-text-primary"
                    >
                      {PLANTING_LEVELS.map((lv) => (
                        <option key={lv.level} value={lv.level}>
                          Lv.{lv.level} ({t('cropWorkbench.maxBagsCap', { bags: lv.maxFertilizerBags })})
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="flex items-center gap-1.5">
                    <span className="font-semibold text-text-primary">
                      {t('cropWorkbench.targetFertLabel')}
                    </span>
                    {FERTILIZER_TYPES.map((ft) => (
                      <button
                        key={ft.id}
                        type="button"
                        onClick={() => setTargetFertilizer(ft.id)}
                        className={clsx(
                          'rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors',
                          targetFertilizer === ft.id
                            ? 'border-accent bg-accent text-on-accent'
                            : 'border-border bg-bg-secondary text-text-secondary hover:text-text-primary',
                        )}
                      >
                        {isZh ? ft.zhName : ft.enName}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex items-center gap-2 text-xs">
                  <span className="font-semibold text-text-secondary">
                    {t('cropWorkbench.targetTierLabel')}
                  </span>
                  <select
                    value={effectiveTargetBags}
                    onChange={(e) => setTargetBags(Number(e.target.value))}
                    className="rounded-lg border border-border bg-bg-secondary px-2.5 py-1.5 text-xs font-semibold text-text-primary tabular-nums"
                  >
                    {fertilizerTiers
                      .filter((tr) => tr.bags >= 10)
                      .map((tr) => (
                        <option key={tr.bags} value={tr.bags}>
                          {t('cropWorkbench.tierOption', {
                            bags: tr.bags,
                            score: tr.scoreBar,
                            time: formatDuration(tr.minutes, isZh),
                          })}
                        </option>
                      ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
                {/* 左侧：N-P-K 实时仪表盘 + 自选背包原料 */}
                <div className="lg:col-span-7 space-y-4">
                  {/* 仪表盘 */}
                  <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-4">
                    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                      <div className="rounded-xl border border-border/70 bg-bg-secondary/75 px-3 py-2.5">
                        <p className="text-[11px] text-text-secondary">
                          {t('cropWorkbench.outputBagsLabel')}
                        </p>
                        <p className="mt-0.5 text-xl font-bold text-accent tabular-nums">
                          {t('cropWorkbench.bagsCount', { count: blendEval.outputBags })}
                        </p>
                      </div>
                      <div className="rounded-xl border border-border/70 bg-bg-secondary/75 px-3 py-2.5">
                        <p className="text-[11px] text-text-secondary">
                          {t('cropWorkbench.fermentTimeLabel')}
                        </p>
                        <p className="mt-0.5 text-base font-bold text-text-primary tabular-nums">
                          {formatDuration(blendEval.fermentMinutes, isZh)}
                        </p>
                      </div>
                      <div className="rounded-xl border border-border/70 bg-bg-secondary/75 px-3 py-2.5">
                        <p className="text-[11px] text-text-secondary">
                          {t('cropWorkbench.totalScoreLabel')}
                        </p>
                        <p className="mt-0.5 text-xl font-bold text-text-primary tabular-nums">
                          {blendEval.totalScore}
                        </p>
                      </div>
                      <div className="rounded-xl border border-border/70 bg-bg-secondary/75 px-3 py-2.5">
                        <p className="text-[11px] text-text-secondary">
                          {t('cropWorkbench.overflowLabel')}
                        </p>
                        <p
                          className={clsx(
                            'mt-0.5 text-xl font-bold tabular-nums',
                            blendEval.overflowScore > 0 ? 'text-warning' : 'text-success',
                          )}
                        >
                          {blendEval.overflowScore}
                        </p>
                      </div>
                    </div>

                    {/* N / P / K 进度条 */}
                    <div className="grid grid-cols-3 gap-2.5">
                      {[
                        {
                          key: 'N',
                          label: t('cropWorkbench.npkN'),
                          value: blendEval.totalN,
                          threshold: 8,
                          hit: blendEval.totalN >= 8,
                        },
                        {
                          key: 'P',
                          label: t('cropWorkbench.npkP'),
                          value: blendEval.totalP,
                          threshold: 6,
                          hit: blendEval.totalP >= 6,
                        },
                        {
                          key: 'K',
                          label: t('cropWorkbench.npkK'),
                          value: blendEval.totalK,
                          threshold: 2,
                          hit: blendEval.totalK >= 2,
                        },
                      ].map((bar) => (
                        <div
                          key={bar.key}
                          className={clsx(
                            'rounded-xl border px-3 py-2 space-y-1',
                            bar.hit
                              ? 'border-success/45 bg-success/10'
                              : 'border-border bg-bg-secondary/70',
                          )}
                        >
                          <div className="flex items-center justify-between text-xs tabular-nums">
                            <span className="font-semibold text-text-primary">{bar.label}</span>
                            <span
                              className={clsx(
                                'font-mono font-bold',
                                bar.hit ? 'text-success' : 'text-text-secondary',
                              )}
                            >
                              {bar.value} / {bar.threshold}
                            </span>
                          </div>
                          <div className="h-2 w-full overflow-hidden rounded-full bg-bg-tertiary">
                            <div
                              className={clsx(
                                'h-full rounded-full transition-all',
                                bar.hit ? 'bg-success' : 'bg-accent/70',
                              )}
                              style={{
                                width: `${Math.min(100, (bar.value / bar.threshold) * 100)}%`,
                              }}
                            />
                          </div>
                        </div>
                      ))}
                    </div>

                    {/* 3 种肥料概率分布 */}
                    <div className="space-y-2">
                      {FERTILIZER_TYPES.map((ft) => {
                        const pct = blendEval.probabilities[ft.id] * 100;
                        const boosted = blendEval.triggeredBonus === ft.id;
                        return (
                          <div key={ft.id} className="flex items-center gap-2.5 text-xs">
                            <span className="w-24 shrink-0 font-semibold text-text-primary truncate">
                              {isZh ? ft.zhName : ft.enName}
                            </span>
                            <div className="h-3.5 flex-1 overflow-hidden rounded-md bg-bg-tertiary">
                              <div
                                className={clsx(
                                  'h-full rounded-md transition-all',
                                  boosted ? 'bg-success' : 'bg-accent',
                                )}
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                            <span className="w-16 shrink-0 text-right font-mono font-bold tabular-nums text-text-primary">
                              {pct.toFixed(1)}%
                            </span>
                            {boosted && (
                              <span className="shrink-0 rounded bg-success/15 px-1.5 py-0.5 text-[10px] font-bold text-success">
                                +20%
                              </span>
                            )}
                          </div>
                        );
                      })}
                    </div>

                    {blendEval.nextTier && blendEval.overflowScore > 0 && (
                      <div className="flex items-start gap-2 rounded-xl border border-warning/35 bg-warning/10 px-3 py-2 text-xs text-warning">
                        <Info className="h-4 w-4 mt-0.5 shrink-0" />
                        <span>
                          {t('cropWorkbench.overflowTip', {
                            overflow: blendEval.overflowScore,
                            need: blendEval.pointsToNextTier,
                            nextBags: blendEval.nextTier.bags,
                          })}
                        </span>
                      </div>
                    )}
                  </div>

                  {/* 自选投料列表 */}
                  <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-text-primary">
                        {t('cropWorkbench.customInputTitle')}
                      </h3>
                      <button
                        type="button"
                        onClick={() => setBlendInputs([])}
                        className="inline-flex items-center gap-1 rounded-lg border border-border bg-bg-secondary px-2.5 py-1 text-xs text-text-secondary hover:text-error"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        {t('cropWorkbench.clearAll')}
                      </button>
                    </div>

                    <div className="space-y-2">
                      {FERTILIZER_MATERIALS.map((mat) => {
                        const rank0 =
                          blendInputs.find((i) => i.materialId === mat.id && i.rank === 0)?.count ??
                          0;
                        const rank1 =
                          blendInputs.find((i) => i.materialId === mat.id && i.rank === 1)?.count ??
                          0;
                        const hasAny = rank0 + rank1 > 0;
                        return (
                          <div
                            key={mat.id}
                            className={clsx(
                              'rounded-xl border px-3 py-2.5 flex flex-wrap items-center justify-between gap-2',
                              hasAny
                                ? 'border-accent/45 bg-accent/8'
                                : 'border-border/75 bg-bg-secondary/60',
                            )}
                          >
                            <div className="min-w-0 flex-1">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-xs font-semibold text-text-primary">
                                  {isZh ? mat.zhName : mat.enName}
                                </span>
                                <span className="text-[11px] font-mono text-text-muted">
                                  N:{mat.nByRank[0]} P:{mat.pByRank[0]} K:{mat.kByRank[0]} ·{' '}
                                  {t('cropWorkbench.scoreShort', { val: mat.scoreByRank[0] })}
                                </span>
                              </div>
                              <p className="text-[11px] text-text-secondary truncate">
                                {isZh ? mat.examplesZh : mat.examplesEn}
                              </p>
                            </div>
                            <div className="flex items-center gap-2 shrink-0">
                              {([0, 1] as const).map((rk) => {
                                const cnt = rk === 0 ? rank0 : rank1;
                                return (
                                  <div
                                    key={rk}
                                    className="inline-flex items-center gap-1 rounded-lg border border-border bg-bg-primary px-1.5 py-1 text-xs"
                                  >
                                    <span className="text-[10px] text-text-muted">
                                      {rankLabels[rk]}
                                    </span>
                                    <button
                                      type="button"
                                      onClick={() => updateBlendMaterial(mat.id, rk, -1)}
                                      className="rounded p-0.5 text-text-secondary hover:bg-bg-hover"
                                    >
                                      <Minus className="h-3 w-3" />
                                    </button>
                                    <span className="w-5 text-center font-mono font-bold tabular-nums">
                                      {cnt}
                                    </span>
                                    <button
                                      type="button"
                                      onClick={() => updateBlendMaterial(mat.id, rk, 1)}
                                      className="rounded p-0.5 text-text-secondary hover:bg-bg-hover"
                                    >
                                      <Plus className="h-3 w-3" />
                                    </button>
                                  </div>
                                );
                              })}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </div>

                {/* 右侧：一键低成本凑档推荐 + 肥料避坑速查 */}
                <div className="lg:col-span-5 space-y-4">
                  <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3">
                    <div className="flex items-center gap-2">
                      <Wand2 className="h-4 w-4 text-accent" />
                      <h3 className="text-sm font-semibold text-text-primary">
                        {t('cropWorkbench.recommendedCombosTitle', { bags: effectiveTargetBags })}
                      </h3>
                    </div>

                    <div className="space-y-2.5">
                      {recommendedCombos.map((combo) => (
                        <div
                          key={combo.id}
                          className="rounded-xl border border-border bg-bg-secondary/75 p-3.5 space-y-2"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div>
                              <h4 className="text-sm font-bold text-text-primary">
                                {isZh ? combo.titleZh : combo.titleEn}
                              </h4>
                              <p className="mt-0.5 text-xs text-text-secondary leading-relaxed">
                                {isZh ? combo.noteZh : combo.noteEn}
                              </p>
                            </div>
                            <button
                              type="button"
                              onClick={() => setBlendInputs(combo.items)}
                              className="shrink-0 rounded-lg border border-accent/45 bg-accent/12 px-2.5 py-1 text-xs font-semibold text-accent hover:bg-accent/20"
                            >
                              {t('cropWorkbench.applyCombo')}
                            </button>
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            {combo.items.map((it, i) => {
                              const mat = FERTILIZER_MATERIALS.find((m) => m.id === it.materialId);
                              return (
                                <span
                                  key={i}
                                  className="rounded-lg border border-border bg-bg-primary px-2 py-0.5 text-xs font-medium text-text-primary"
                                >
                                  {mat ? (isZh ? mat.zhName : mat.enName) : it.materialId} (
                                  {rankLabels[it.rank]}) ×{it.count}
                                </span>
                              );
                            })}
                          </div>
                          <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono text-text-secondary tabular-nums">
                            <span>
                              N:{combo.evalResult.totalN} P:{combo.evalResult.totalP} K:
                              {combo.evalResult.totalK}
                            </span>
                            <span>·</span>
                            <span className="text-accent font-semibold">
                              {t('cropWorkbench.bagsCount', { count: combo.evalResult.outputBags })}
                            </span>
                            <span>·</span>
                            <span
                              className={
                                combo.evalResult.outputBags === effectiveTargetBags && combo.evalResult.overflowScore === 0
                                  ? 'text-success font-semibold'
                                  : 'text-warning'
                              }
                            >
                              {combo.evalResult.outputBags === effectiveTargetBags && combo.evalResult.overflowScore === 0
                                ? t('cropWorkbench.exactFertilizerTier')
                                : t('cropWorkbench.overflowShort', { val: combo.evalResult.overflowScore })}
                            </span>
                            {combo.evalResult.outputBags !== effectiveTargetBags && (
                              <span className="text-warning">
                                {t('cropWorkbench.fertilizerTierDiffers', { count: effectiveTargetBags })}
                              </span>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* 3 种肥料规则与避坑 */}
                  <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-2.5">
                    <h3 className="text-sm font-semibold text-text-primary">
                      {t('cropWorkbench.fertPitfallsTitle')}
                    </h3>
                    {FERTILIZER_TYPES.map((ft) => (
                      <div
                        key={ft.id}
                        className="rounded-xl border border-border/75 bg-bg-secondary/65 p-3 space-y-1 text-xs"
                      >
                        <div className="font-bold text-text-primary">
                          {isZh ? ft.zhName : ft.enName}
                        </div>
                        <p className="text-text-secondary">
                          {isZh ? ft.condSummaryZh : ft.condSummaryEn}
                        </p>
                        <p className="text-success">{isZh ? ft.effectZh : ft.effectEn}</p>
                        <p className="text-warning flex items-start gap-1">
                          <AlertTriangle className="h-3.5 w-3.5 mt-0.5 shrink-0" />
                          <span>{isZh ? ft.pitfallZh : ft.pitfallEn}</span>
                        </p>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* ── Tab 3: 格连菜市行情与出货收益助手 ── */}
          {tab === 'market' && (
            <div className="space-y-5">
              {/* 顶部实时窗口倒计时与官方限额说明 */}
              <div className="rounded-2xl border border-border bg-bg-primary p-4 flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2.5">
                  <Clock className="h-5 w-5 text-accent" />
                  <span className="text-sm font-bold text-text-primary">
                    {t('cropWorkbench.marketWindowLabel')}：{marketWindow.label}
                  </span>
                  <span className="rounded-lg bg-accent/12 px-2.5 py-1 text-xs font-semibold text-accent tabular-nums">
                    {t('cropWorkbench.marketNextReset', {
                      next: marketWindow.nextLabel,
                      countdown: marketWindow.countdown,
                    })}
                  </span>
                </div>
                <span className="text-xs text-text-secondary">
                  {t('cropWorkbench.marketLimitsRule', {
                    daily: CROP_MARKET_CONSTANTS.dailyTotalLimit,
                    own: CROP_MARKET_CONSTANTS.ownPerCropLimit,
                    friend: CROP_MARKET_CONSTANTS.friendPerCropLimit,
                  })}
                </span>
              </div>

              <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
                {/* 左侧：输入报价与库存 */}
                <div className="lg:col-span-6 rounded-2xl border border-border bg-bg-primary p-5 space-y-4">
                  <div className="space-y-2">
                    <span className="text-xs font-semibold text-text-secondary">
                      {t('cropWorkbench.marketSelectCrop')}
                    </span>
                    <div className="flex flex-wrap gap-1.5">
                      {marketCrops.map((crop) => (
                        <button
                          key={crop.seedId}
                          type="button"
                          onClick={() => setMarketSeedId(crop.seedId)}
                          className={clsx(
                            'rounded-xl border px-3 py-1.5 text-xs font-semibold transition-colors',
                            crop.seedId === marketCrop.seedId
                              ? 'border-accent bg-accent text-on-accent'
                              : 'border-border bg-bg-secondary text-text-primary hover:border-accent/45',
                          )}
                        >
                          {crop.name}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1">
                      <label className="text-xs font-semibold text-text-secondary">
                        {t('cropWorkbench.marketInventoryQty')}
                      </label>
                      <input
                        type="number"
                        min={1}
                        max={500}
                        value={marketQty}
                        onChange={(e) => setMarketQty(Math.max(0, Number(e.target.value) || 0))}
                        className="w-full rounded-xl border border-border bg-bg-secondary px-3 py-2 text-sm font-mono font-bold text-text-primary"
                      />
                    </div>
                    <div className="space-y-1">
                      <label className="text-xs font-semibold text-text-secondary">
                        {t('cropWorkbench.marketDailyUsed')}
                      </label>
                      <input
                        type="number"
                        min={0}
                        max={200}
                        value={dailyUsed}
                        onChange={(e) =>
                          setDailyUsed(Math.max(0, Math.min(200, Number(e.target.value) || 0)))
                        }
                        className="w-full rounded-xl border border-border bg-bg-secondary px-3 py-2 text-sm font-mono font-bold text-text-primary"
                      />
                    </div>
                  </div>

                  {/* 本星 & 好友/街市报价滑块 */}
                  <div className="space-y-3">
                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-semibold text-text-primary">
                          {t('cropWorkbench.ownPriceLabel')}
                        </span>
                        <span className="font-mono font-bold text-accent tabular-nums">
                          {ownPricePct}% ({marketPlan.ownUnitPrice} {t('cropWorkbench.coinUnit')})
                        </span>
                      </div>
                      <input
                        type="range"
                        min={100}
                        max={300}
                        step={5}
                        value={ownPricePct}
                        onChange={(e) => setOwnPricePct(Number(e.target.value))}
                        className="w-full accent-[var(--color-accent)] cursor-pointer"
                      />
                    </div>

                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-semibold text-text-primary">
                          {t('cropWorkbench.friendPriceLabel')}
                        </span>
                        <span className="font-mono font-bold text-success tabular-nums">
                          {friendPricePct}% ({marketPlan.friendUnitPrice}{' '}
                          {t('cropWorkbench.coinUnit')})
                        </span>
                      </div>
                      <input
                        type="range"
                        min={100}
                        max={300}
                        step={5}
                        value={friendPricePct}
                        onChange={(e) => setFriendPricePct(Number(e.target.value))}
                        className="w-full accent-[var(--color-accent)] cursor-pointer"
                      />
                    </div>
                  </div>

                  {/* 当期收获 & 果实形态开关 */}
                  <div className="flex flex-wrap items-center gap-4 pt-2 border-t border-border/60 text-xs">
                    <label className="inline-flex items-center gap-2 font-medium text-text-primary cursor-pointer">
                      <input
                        type="checkbox"
                        checked={isCurrentPeriod}
                        onChange={(e) => setIsCurrentPeriod(e.target.checked)}
                        className="h-3.5 w-3.5 rounded accent-[var(--color-accent)]"
                      />
                      <span>{t('cropWorkbench.isCurrentPeriodLabel')}</span>
                    </label>
                    <label className="inline-flex items-center gap-2 font-medium text-text-primary cursor-pointer">
                      <input
                        type="checkbox"
                        checked={useKingUnit}
                        onChange={(e) => setUseKingUnit(e.target.checked)}
                        className="h-3.5 w-3.5 rounded accent-[var(--color-accent)]"
                      />
                      <span>{t('cropWorkbench.useKingPriceLabel')}</span>
                    </label>
                  </div>
                </div>

                {/* 右侧：收益方案与建议 */}
                <div className="lg:col-span-6 space-y-4">
                  <div
                    className={clsx(
                      'rounded-2xl border p-4 flex items-start gap-2.5 text-sm leading-relaxed',
                      marketPlan.adviceTone === 'success'
                        ? 'border-success/40 bg-success/10 text-success'
                        : marketPlan.adviceTone === 'warning'
                          ? 'border-warning/40 bg-warning/10 text-warning'
                          : 'border-accent/40 bg-accent/10 text-accent',
                    )}
                  >
                    <Coins className="h-5 w-5 mt-0.5 shrink-0" />
                    <span className="font-medium">
                      {isZh ? marketPlan.adviceZh : marketPlan.adviceEn}
                    </span>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="rounded-2xl border border-border bg-bg-primary p-4">
                      <p className="text-xs text-text-secondary">
                        {t('cropWorkbench.totalRevenueLabel')}
                      </p>
                      <p className="mt-1 text-2xl font-bold text-accent tabular-nums">
                        {marketPlan.totalRevenue.toLocaleString()}{' '}
                        <span className="text-xs font-medium text-text-secondary">
                          {t('cropWorkbench.coinUnit')}
                        </span>
                      </p>
                    </div>
                    <div className="rounded-2xl border border-border bg-bg-primary p-4">
                      <p className="text-xs text-text-secondary">
                        {t('cropWorkbench.friendGainLabel')}
                      </p>
                      <p className="mt-1 text-2xl font-bold text-success tabular-nums">
                        +{marketPlan.friendExtraGain.toLocaleString()}
                      </p>
                    </div>
                    <div className="rounded-2xl border border-border bg-bg-primary p-4">
                      <p className="text-xs text-text-secondary">
                        {t('cropWorkbench.dispatchSplitLabel')}
                      </p>
                      <p className="mt-1 text-base font-bold text-text-primary tabular-nums">
                        {t('cropWorkbench.dispatchSplitVal', {
                          own: marketPlan.sellOwnCount,
                          friend: marketPlan.sellFriendCount,
                        })}
                      </p>
                    </div>
                    <div className="rounded-2xl border border-border bg-bg-primary p-4">
                      <p className="text-xs text-text-secondary">
                        {t('cropWorkbench.remainingStockLabel')}
                      </p>
                      <p className="mt-1 text-base font-bold text-text-primary tabular-nums">
                        {marketPlan.remainingCount}
                      </p>
                    </div>
                  </div>

                  {!isCurrentPeriod && marketPlan.nonCurrentLoss > 0 && (
                    <div className="rounded-xl border border-error/35 bg-error/10 p-3 text-xs text-error flex items-start gap-2">
                      <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" />
                      <span>
                        {t('cropWorkbench.nonCurrentLossWarn', {
                          loss: marketPlan.nonCurrentLoss.toLocaleString(),
                        })}
                      </span>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* ── Tab 4: 153 种作物图鉴 & 种植 1~12 级成长路线 ── */}
          {tab === 'progress' && (
            <div className="space-y-5">
              {/* 总图鉴横幅 */}
              <div className="rounded-2xl border border-border bg-bg-primary p-5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-base font-bold text-text-primary">
                      {t('cropWorkbench.codexTitle')}
                    </h3>
                    <p className="mt-0.5 text-xs text-text-secondary">
                      {t('cropWorkbench.codexSub', {
                        radiantOwned: ownedRadiantCount,
                        radiantTotal: totalRadiantCount,
                      })}
                    </p>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="text-lg font-bold text-accent tabular-nums">
                      {ownedFruits.size} / {totalFruitsCount} ({ownedPct}%)
                    </span>
                    <button
                      type="button"
                      onClick={() => setOwnedFruits(new Set())}
                      className="rounded-lg border border-border bg-bg-secondary px-2.5 py-1 text-xs font-medium text-text-secondary hover:text-error"
                    >
                      {t('cropWorkbench.clearAll')}
                    </button>
                  </div>
                </div>
                <div className="h-2.5 w-full overflow-hidden rounded-full bg-bg-tertiary">
                  <div
                    className="h-full rounded-full bg-accent transition-all duration-300"
                    style={{ width: `${ownedPct}%` }}
                  />
                </div>
              </div>

              {/* 种植 1~12 级路线 */}
              <div className="rounded-2xl border border-border bg-bg-primary p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-bold text-text-primary">
                    {t('cropWorkbench.levelRoadmapTitle')}
                  </h3>
                  <span className="text-xs text-text-secondary">
                    {t('cropWorkbench.currentLevelHint', { lv: plantingLevel })}
                  </span>
                </div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                  {PLANTING_LEVELS.map((lv) => {
                    const reached = plantingLevel >= lv.level;
                    const isCurrent = plantingLevel === lv.level;
                    return (
                      <button
                        key={lv.level}
                        type="button"
                        onClick={() => setMeta((prev) => ({ ...prev, plantingLevel: lv.level }))}
                        className={clsx(
                          'rounded-xl border p-3 text-left transition-all space-y-1.5',
                          isCurrent
                            ? 'border-accent bg-accent/12 ring-1 ring-accent/35'
                            : reached
                              ? 'border-success/35 bg-success/8'
                              : 'border-border bg-bg-secondary/65 hover:border-accent/40',
                        )}
                      >
                        <div className="flex items-center justify-between">
                          <span className="text-xs font-bold text-text-primary">
                            Lv.{lv.level}
                          </span>
                          <span className="text-[11px] font-mono text-text-secondary">
                            {t('cropWorkbench.maxBagsCap', { bags: lv.maxFertilizerBags })}
                          </span>
                        </div>
                        <p className="text-[11px] text-warning font-medium">
                          {t('cropWorkbench.reqPrefix')}：
                          {(isZh ? lv.requirements : lv.enRequirements).join(' + ')}
                        </p>
                        <p className="text-[11px] text-text-secondary leading-relaxed">
                          {(isZh ? lv.unlocks : lv.enUnlocks).join(' · ')}
                        </p>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* 17 种作物 × 9 形态勾选 */}
              <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2">
                {CROP_CATALOG.map((crop) => {
                  const cnt = crop.fruits.filter((f) => ownedFruits.has(f.id)).length;
                  const allOwned = cnt === crop.fruits.length;
                  return (
                    <div
                      key={crop.seedId}
                      className="rounded-2xl border border-border bg-bg-primary p-4 space-y-2.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-bold text-text-primary">{crop.name}</span>
                          <span className="rounded-full bg-bg-tertiary px-2 py-0.5 text-xs font-mono text-text-secondary">
                            {cnt}/{crop.fruits.length}
                          </span>
                        </div>
                        <button
                          type="button"
                          onClick={() => toggleWholeCropOwned(crop.seedId, !allOwned)}
                          className="text-xs font-semibold text-accent hover:underline"
                        >
                          {allOwned
                            ? t('cropWorkbench.unselectCrop')
                            : t('cropWorkbench.selectAllCrop')}
                        </button>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {crop.fruits.map((f, idx) => {
                          const checked = ownedFruits.has(f.id);
                          const isRadiant = idx >= 5;
                          return (
                            <button
                              key={f.id}
                              type="button"
                              onClick={() => toggleOwnedFruit(f.id)}
                              className={clsx(
                                'inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-all',
                                checked
                                  ? 'border-success/55 bg-success/12 text-success font-semibold'
                                  : isRadiant
                                    ? 'border-accent/35 bg-accent/5 text-text-primary hover:border-accent/60'
                                    : 'border-border bg-bg-secondary text-text-secondary hover:text-text-primary',
                              )}
                            >
                              {checked && <Check className="h-3 w-3" />}
                              <span>{f.name}</span>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
