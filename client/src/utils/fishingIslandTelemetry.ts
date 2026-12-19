import i18n from '@/i18n';
import {
  buildTimeoutProgress,
  classifyReelLineBadge,
  formatFishingModeLabel,
  formatFishShadowState,
  formatOutcomeLabel,
  type DebugTelemetryState,
} from '@/utils/debugOverlayModel';
import type { FishingOverlayViewModel } from '@/utils/fishingOverlayStats';

function live(key: string, options?: Record<string, unknown>): string {
  return options ? i18n.t(`fishingIsland.${key}`, options) : i18n.t(`fishingIsland.${key}`);
}

function hud(key: string, options?: Record<string, unknown>): string {
  return options ? i18n.t(`chrome.debugHud.${key}`, options) : i18n.t(`chrome.debugHud.${key}`);
}

export type IslandPhaseKind =
  | 'reel_danger'
  | 'reel_safe'
  | 'bite'
  | 'aiming'
  | 'recovery'
  | 'patrol'
  | 'idle';

export interface IslandLiveActivityView {
  kind: IslandPhaseKind;
  badge: string;
  detail: string;
  meta: string;
  accentHex: string;
  progressPct: number;
  danger: boolean;
  active: boolean;
}

export function isSameIslandLiveActivity(
  a: IslandLiveActivityView,
  b: IslandLiveActivityView,
): boolean {
  return (
    a.kind === b.kind &&
    a.badge === b.badge &&
    a.detail === b.detail &&
    a.meta === b.meta &&
    a.accentHex === b.accentHex &&
    a.progressPct === b.progressPct &&
    a.danger === b.danger &&
    a.active === b.active
  );
}

function buildFallbackWithoutTelemetry(
  vm: FishingOverlayViewModel,
  fishingActive: boolean,
  preview: boolean,
): IslandLiveActivityView {
  if (preview) {
    return {
      kind: 'reel_safe',
      badge: hud('reelSafe'),
      detail: live('livePreviewDetail'),
      meta: vm.totalCasts > 0 ? i18n.t('fishingIsland.castOrdinal', { n: vm.totalCasts }) : live('livePreviewing'),
      accentHex: '#34d399',
      progressPct: 68,
      danger: false,
      active: true,
    };
  }
  if (fishingActive) {
    return {
      kind: 'patrol',
      badge: live('liveFishing'),
      detail: live('liveWaitingFrame', { mode: vm.primaryModeLabel }),
      meta: vm.totalCasts > 0 ? i18n.t('fishingIsland.castOrdinal', { n: vm.totalCasts }) : live('liveConnecting'),
      accentHex: '#38bdf8',
      progressPct: 35,
      danger: false,
      active: true,
    };
  }
  return {
    kind: 'idle',
    badge: live('liveIdle'),
    detail: vm.lastCatch
      ? live('liveLastCatch', { time: vm.lastCatch.timeLabel, name: vm.lastCatch.name })
      : live('liveIdleHint'),
    meta: live('liveCatchCount', { count: vm.totalCatches }),
    accentHex: '#94a3b8',
    progressPct: 0,
    danger: false,
    active: false,
  };
}

/**
 * 将调试浮窗同源的 `DebugTelemetryState` 映射为灵动岛下层实时过程条。
 * Python 侧 `update_fishing()` 为增量合并，旧阶段的 `bite` / `fish_shadow` / `patrol` / `reel`
 * 子对象会保留在载荷中，因此必须严格以 `telemetry.phase` 为主路由，避免被残留字段劫持。
 */
export function buildIslandLiveActivity(
  telemetry: DebugTelemetryState | null,
  vm: FishingOverlayViewModel,
  fishingActive: boolean,
  preview: boolean,
): IslandLiveActivityView {
  // 忽略非钓鱼任务（日常/砍树/做菜等）的调试遥测，防止常驻模式串台
  if (!telemetry || (telemetry.category && telemetry.category !== 'fishing')) {
    return buildFallbackWithoutTelemetry(vm, fishingActive, preview);
  }

  const phase = telemetry.phase ?? '';
  const fishing = telemetry.fishing ?? null;
  const reel = fishing?.reel ?? null;
  const shadow = fishing?.fish_shadow ?? null;
  const patrol = fishing?.patrol ?? null;
  const bite = fishing?.bite ?? null;
  const timer = buildTimeoutProgress(telemetry.timer);
  const castMeta = fishing?.cast_no
    ? i18n.t('fishingIsland.castOrdinal', { n: fishing.cast_no })
    : formatFishingModeLabel(telemetry.mode);
  const isRunning = Boolean(telemetry.running);

  // 1. 收线阶段（区分进行中 vs 结束结算帧，避免收线超时/失焦误报闪烁红线预警）
  if (phase === 'reeling') {
    if (reel?.line_state === 'done') {
      const outcome = reel.outcome || telemetry.outcome;
      const caught = outcome === 'caught';
      const outcomeText = outcome ? formatOutcomeLabel(outcome) : hud('reelDone');
      const red = hud('redPauses', { count: reel.red_pauses ?? 0 });
      return {
        kind: caught ? 'reel_safe' : 'recovery',
        badge: caught ? hud('outcomeCaught') : hud('reelDone'),
        detail: telemetry.detail || live('liveOutcomeRed', { outcome: outcomeText, red }),
        meta: castMeta,
        accentHex: caught ? '#34d399' : '#fbbf24',
        progressPct: caught ? 100 : 0,
        danger: false,
        active: isRunning,
      };
    }

    const reelBadge = classifyReelLineBadge(reel);
    const isDanger = reelBadge.tone === 'danger';
    const isWarn = reelBadge.tone === 'warn';
    const lmbText = reel ? (reel.lmb_down ? hud('reelHold') : hud('reelRelease')) : '';
    const extraParts = [
      reelBadge.label,
      lmbText,
      hud('redPauses', { count: reel?.red_pauses ?? 0 }),
      reel?.line_locked ? hud('lineLocked') : null,
      reel?.hdr_guard ? 'HDR' : null,
    ].filter(Boolean);

    const pct =
      reel?.elapsed_s !== undefined && reel?.timeout_s && reel.timeout_s > 0
        ? Math.min(100, Math.round((reel.elapsed_s / reel.timeout_s) * 100))
        : timer?.pct ?? 64;

    return {
      kind: isDanger ? 'reel_danger' : 'reel_safe',
      badge: isDanger ? hud('reelAlert') : isWarn ? hud('reelBuffer') : hud('reelSafe'),
      detail: extraParts.join(' · '),
      meta: timer ? `${timer.elapsedText}/${timer.timeoutText}` : castMeta,
      accentHex: isDanger ? '#fb7185' : isWarn ? '#fbbf24' : '#34d399',
      progressPct: pct,
      danger: isDanger,
      active: isRunning,
    };
  }

  // 2. 已咬钩提竿
  if (phase === 'bite_detected') {
    const hooked =
      typeof bite?.cc_score === 'number'
        ? live('liveHookLiftScore', { score: bite.cc_score.toFixed(2) })
        : live('liveHookLift');
    return {
      kind: 'bite',
      badge: live('liveHooked'),
      detail: telemetry.detail || hooked,
      meta: castMeta,
      accentHex: '#34d399',
      progressPct: 100,
      danger: false,
      active: isRunning,
    };
  }

  // 3. 抛竿 / 等待咬钩阶段
  if (phase === 'waiting_bite' || phase === 'casting') {
    const hit = Boolean(bite?.hit);
    const elapsed = bite?.elapsed_s ?? telemetry.timer?.elapsed_s ?? 0;
    const timeout = bite?.timeout_s ?? telemetry.timer?.timeout_s ?? 25;
    const pct = timeout > 0 ? Math.min(100, Math.round((elapsed / timeout) * 100)) : 45;
    const streakText =
      typeof bite?.tab_streak === 'number' && bite.tab_streak > 0
        ? hud('tabStreak', { count: bite.tab_streak })
        : typeof bite?.miss_streak === 'number' && bite.miss_streak > 0
          ? hud('missStreak', { count: bite.miss_streak })
          : null;
    const detail = hit
      ? live('liveHookLiftScore', { score: (bite?.cc_score ?? 0).toFixed(2) })
      : bite
        ? [
            bite.fish_present === false ? hud('biteAway') : hud('biteWatch'),
            `${elapsed.toFixed(1)}s / ${timeout}s`,
            streakText,
          ]
            .filter(Boolean)
            .join(' · ')
        : telemetry.detail || live('liveSplash');

    return {
      kind: 'bite',
      badge: hit ? live('liveHooked') : phase === 'casting' ? live('liveCasting') : live('liveWaitingBite'),
      detail,
      meta: castMeta,
      accentHex: hit ? '#34d399' : '#22d3ee',
      progressPct: hit ? 100 : pct,
      danger: false,
      active: isRunning,
    };
  }

  // 4. 咬钩超时 / 鱼影回退 / 卡路脱困 / 失海重寻 / 绕栈桥
  if (
    phase === 'bite_timeout' ||
    phase === 'retreating' ||
    phase === 'stall_recovery' ||
    phase === 'lost_coast' ||
    phase === 'pier_bypass'
  ) {
    const badge =
      phase === 'bite_timeout'
        ? live('liveBiteTimeout')
        : phase === 'stall_recovery'
          ? live('liveUnstuck')
          : phase === 'lost_coast'
            ? live('liveFindCoast')
            : phase === 'pier_bypass'
              ? live('liveBypassPier')
              : live('liveRecover');
    const detail =
      phase === 'stall_recovery' && patrol?.recovery
        ? live('liveUnstuckDetail', { detail: patrol.recovery })
        : (phase === 'retreating' || phase === 'bite_timeout') && shadow?.retreat_reason
          ? `${live('liveRetreatDetail', { reason: shadow.retreat_reason })}${shadow.cooldown_s ? ` (${shadow.cooldown_s}s)` : ''}`
          : telemetry.detail || formatFishShadowState(shadow?.state);
    return {
      kind: 'recovery',
      badge,
      detail,
      meta: patrol?.stall_streak ? hud('stallStep', { count: patrol.stall_streak }) : castMeta,
      accentHex: '#fbbf24',
      progressPct: timer?.pct ?? 50,
      danger: false,
      active: isRunning,
    };
  }

  // 5. 发现鱼影 / 确认 / 闭环瞄准
  if (phase === 'aiming' || phase === 'fish_spotted' || phase === 'verifying_fish') {
    const posText =
      shadow?.x !== undefined && shadow?.y !== undefined
        ? `(${shadow.x},${shadow.y})${shadow.dist_px ? ` · ${Math.round(shadow.dist_px)}px` : ''}`
        : '';
    const detail = [
      formatFishShadowState(shadow?.state),
      shadow?.is_gold ? hud('goldShadow') : null,
      posText || null,
      shadow?.reticle_state ? hud('reticle', { state: shadow.reticle_state }) : null,
    ]
      .filter(Boolean)
      .join(' · ');

    const badge =
      shadow?.state === 'locked'
        ? live('liveLocked')
        : phase === 'fish_spotted'
          ? hud('shadowSpotted')
          : phase === 'verifying_fish'
            ? live('liveVerify')
            : live('liveAimLoop');

    return {
      kind: 'aiming',
      badge,
      detail: detail || telemetry.detail || live('liveAimingFallback'),
      meta: shadow?.is_gold ? hud('goldShadow') : castMeta,
      accentHex: '#a78bfa',
      progressPct: shadow?.state === 'locked' ? 90 : timer?.pct ?? 58,
      danger: false,
      active: isRunning,
    };
  }

  // 6. 巡逻阶段（Python 实际发送 'patrolling'，同时兼容 'patrol'）
  if (phase === 'patrolling' || phase === 'patrol') {
    let detail = telemetry.detail || hud('shadowSearching');
    if (patrol) {
      const sideText =
        patrol.ocean_side === 'left'
          ? hud('oceanLeft')
          : patrol.ocean_side === 'right'
            ? hud('oceanRight')
            : live('liveAlongShore');
      const speedText = patrol.sprinting ? hud('sprint') : hud('walk');
      const oceanPct =
        typeof patrol.ocean_ratio === 'number'
          ? hud('ocean', { pct: Math.round(patrol.ocean_ratio * 100) })
          : null;
      detail = [
        live('livePatrolMove', { side: sideText, speed: speedText }),
        oceanPct,
        hud('stallTicks', { count: patrol.stall_ticks ?? 0 }),
      ]
        .filter(Boolean)
        .join(' · ');
    }

    return {
      kind: 'patrol',
      badge: patrol ? live('livePatrolShore') : live('livePatrolSeek'),
      detail,
      meta: formatFishingModeLabel(telemetry.mode),
      accentHex: '#38bdf8',
      progressPct: timer?.pct ?? 35,
      danger: false,
      active: isRunning,
    };
  }

  // 7. 兜底：其它阶段或结束冻结帧
  const phaseLabel = telemetry.phase_label || phase || (isRunning ? live('liveRunning') : live('liveEnded'));
  const modeLabel = formatFishingModeLabel(telemetry.mode);
  const detail =
    telemetry.detail ||
    (!isRunning && telemetry.outcome
      ? live('liveModeOutcome', { mode: modeLabel, outcome: formatOutcomeLabel(telemetry.outcome) })
      : modeLabel);
  return {
    kind: isRunning ? 'patrol' : 'idle',
    badge: phaseLabel,
    detail,
    meta: castMeta,
    accentHex: isRunning ? '#38bdf8' : '#94a3b8',
    progressPct: timer?.pct ?? (isRunning ? 45 : 0),
    danger: false,
    active: isRunning,
  };
}
