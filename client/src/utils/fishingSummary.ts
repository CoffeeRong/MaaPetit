import { invoke } from '@tauri-apps/api/core';
import i18n from '@/i18n';
import type { FishingSessionEntry, FishingStatsResponse } from '@/components/FishingReportPanel';
import { loggers } from '@/utils/logger';

const log = loggers.app;

/**
 * 挂机钓鱼场景：运行结束通知附带本轮钓鱼小结。
 *
 * 数据来自渔获统计（get_fishing_stats，与统计页同一数据源）：按时间窗挑出与本轮运行
 * 重叠的钓鱼场次并聚合。统计是账号级全局数据而非按实例隔离，多实例同时钓鱼时
 * 小结可能混入其他实例的场次——当前产品形态以单实例挂机为主，接受这一近似。
 * 统计读取失败或本轮没有钓鱼场次时返回 null，通知正文不附小结，不影响主通知。
 */

export interface FishingAggregate {
  sessions: number;
  casts: number;
  catches: number;
  goldEdge: number;
  goldRarity: number;
  purple: number;
  newFish: number;
  escaped: number;
  timeouts: number;
  durationSecs: number;
  rareFish: { name: string; rarity: 'gold' | 'purple'; count: number }[];
  stopReason?: string;
}

function parseTime(value?: string | null): number | null {
  if (!value) return null;
  const ms = Date.parse(value);
  return Number.isNaN(ms) ? null : ms;
}

/** 挑出与 [runStartMs, runEndMs] 重叠的已结束场次（前后各放宽一点，吸收时钟与落盘延迟）。 */
export function collectFishingSessions(
  stats: FishingStatsResponse,
  runStartMs: number,
  runEndMs: number,
): FishingSessionEntry[] {
  const sessions: FishingSessionEntry[] = [];
  for (const day of Object.values(stats.stats.days ?? {})) {
    for (const session of day.sessions ?? []) {
      if (session.status === 'running') continue;
      const started = parseTime(session.started_at);
      if (started === null) continue;
      const ended =
        parseTime(session.ended_at) ?? parseTime(session.updated_at) ?? started;
      if (started <= runEndMs + 120_000 && ended >= runStartMs - 60_000) {
        sessions.push(session);
      }
    }
  }
  sessions.sort((a, b) => (parseTime(a.started_at) ?? 0) - (parseTime(b.started_at) ?? 0));
  return sessions;
}

export function aggregateFishingSessions(sessions: FishingSessionEntry[]): FishingAggregate {
  const aggregate: FishingAggregate = {
    sessions: sessions.length,
    casts: 0,
    catches: 0,
    goldEdge: 0,
    goldRarity: 0,
    purple: 0,
    newFish: 0,
    escaped: 0,
    timeouts: 0,
    durationSecs: 0,
    rareFish: [],
  };
  const rare = new Map<string, { name: string; rarity: 'gold' | 'purple'; count: number }>();
  for (const session of sessions) {
    aggregate.casts += session.casts ?? 0;
    aggregate.catches += session.catches ?? 0;
    aggregate.goldEdge += session.gold_catches ?? 0;
    aggregate.goldRarity += session.gold_rarity_catches ?? 0;
    aggregate.purple += session.purple_catches ?? 0;
    aggregate.newFish += session.new_catches ?? 0;
    aggregate.escaped += session.escaped ?? 0;
    aggregate.timeouts += session.timeouts ?? 0;
    aggregate.durationSecs += session.duration_secs ?? 0;
    for (const [name, count] of Object.entries(session.fish ?? {})) {
      const rarity = session.fish_rarity?.[name];
      if ((rarity === 'gold' || rarity === 'purple') && count > 0) {
        const existing = rare.get(name);
        if (existing) existing.count += count;
        else rare.set(name, { name, rarity, count });
      }
    }
    if (session.stop_reason) aggregate.stopReason = session.stop_reason;
  }
  aggregate.rareFish = [...rare.values()].sort((a, b) =>
    a.rarity === b.rarity ? b.count - a.count : a.rarity === 'gold' ? -1 : 1,
  );
  return aggregate;
}

function formatDuration(totalSecs: number): string {
  const totalMinutes = Math.round(totalSecs / 60);
  if (totalMinutes >= 60) {
    return i18n.t('taskRuntime.notifyDurationHoursMinutes', {
      hours: Math.floor(totalMinutes / 60),
      minutes: totalMinutes % 60,
    });
  }
  if (totalMinutes >= 1) {
    return i18n.t('taskRuntime.notifyDurationMinutes', { minutes: totalMinutes });
  }
  return i18n.t('taskRuntime.notifyDurationUnderMinute');
}

export function formatFishingSummary(aggregate: FishingAggregate): string {
  const lines = [
    i18n.t('taskRuntime.notifyFishingHeader'),
    i18n.t('taskRuntime.notifyFishingStats', {
      sessions: aggregate.sessions,
      casts: aggregate.casts,
      catches: aggregate.catches,
      duration: formatDuration(aggregate.durationSecs),
    }),
    i18n.t('taskRuntime.notifyFishingRare', {
      gold: aggregate.goldRarity,
      purple: aggregate.purple,
      goldEdge: aggregate.goldEdge,
      newFish: aggregate.newFish,
      escaped: aggregate.escaped,
      timeouts: aggregate.timeouts,
    }),
  ];
  if (aggregate.rareFish.length > 0) {
    const shown = aggregate.rareFish.slice(0, 10).map((fish) =>
      i18n.t(
        fish.rarity === 'gold'
          ? 'taskRuntime.notifyFishingGoldFish'
          : 'taskRuntime.notifyFishingPurpleFish',
        { name: fish.name, count: fish.count },
      ),
    );
    lines.push(
      i18n.t('taskRuntime.notifyFishingRareList', {
        fish: shown.join(i18n.t('residentAssist.itemSeparator')),
      }),
    );
  }
  if (aggregate.stopReason) {
    lines.push(
      i18n.t('taskRuntime.notifyFishingStopReason', { reason: aggregate.stopReason }),
    );
  }
  return lines.join('\n');
}

/** 读取渔获统计并生成本轮钓鱼小结；无钓鱼活动或读取失败时返回 null。 */
export async function buildFishingSummary(
  runStartMs: number,
  runEndMs: number,
): Promise<string | null> {
  try {
    const stats = await invoke<FishingStatsResponse>('get_fishing_stats', {
      accountKey: null,
    });
    const sessions = collectFishingSessions(stats, runStartMs, runEndMs);
    if (sessions.length === 0) return null;
    const aggregate = aggregateFishingSessions(sessions);
    if (aggregate.casts === 0 && aggregate.catches === 0) return null;
    return formatFishingSummary(aggregate);
  } catch (error) {
    log.warn('读取渔获统计生成通知小结失败:', error);
    return null;
  }
}
