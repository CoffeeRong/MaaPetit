// 匿名遥测开着没有：这个版本能不能开、隐私同意记录是否有效、以及玩家切换时告诉主机端。报告什么，在 services/telemetryService.ts。

import type { AppSettings, TelemetryConsentRecord } from '@/types/config';
import type { ProjectInterface } from '@/types/interface';
import { loggers } from '@/utils/logger';
import { isTauri } from '@/utils/paths';
import { isDebugVersion } from '@/utils/version';

const log = loggers.telemetry;
const TELEMETRY_TOGGLE_DEBOUNCE_MS = 250;
let toggleTimer: ReturnType<typeof setTimeout> | undefined;

/** 当前生效的隐私政策版本，与 Rust 端 `maapetit_config::TELEMETRY_POLICY_VERSION` 保持一致。 */
export const TELEMETRY_POLICY_VERSION = '1.0';

/**
 * 规范化隐私同意记录：仅保留当前政策版本且时间戳为正有限数的记录，其余返回 undefined。
 */
export function normalizeTelemetryConsent(raw: unknown): TelemetryConsentRecord | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const candidate = raw as Record<string, unknown>;
  if (candidate.policyVersion !== TELEMETRY_POLICY_VERSION) return undefined;
  const confirmedAt = candidate.confirmedAt;
  if (typeof confirmedAt !== 'number' || !Number.isFinite(confirmedAt) || confirmedAt <= 0) {
    return undefined;
  }
  return { policyVersion: TELEMETRY_POLICY_VERSION, confirmedAt };
}

/** 当前记录是否为有效的隐私政策遥测同意。 */
export function hasValidTelemetryConsent(consent: unknown): boolean {
  return normalizeTelemetryConsent(consent) !== undefined;
}

/** 生成新的隐私同意记录（每次返回新对象以触发浅比较持久化）。 */
export function createTelemetryConsent(now = Date.now()): TelemetryConsentRecord {
  const confirmedAt = Number.isFinite(now) && now > 0 ? now : Date.now();
  return { policyVersion: TELEMETRY_POLICY_VERSION, confirmedAt };
}

/**
 * 构建 / 调试版本是否禁用遥测（用户开关也不可开启）。
 * - MXU 开发模式（vite dev）
 * - 资源项目为非正式版本（DEBUG_VERSION / 非 beta|rc 预发布）
 */
export function isTelemetryBlockedByBuild(pi?: ProjectInterface | null): boolean {
  return import.meta.env.DEV || isDebugVersion(pi?.version);
}

export interface StoredTelemetryState {
  telemetryConsent: TelemetryConsentRecord | undefined;
  helpImproveSoftware: boolean;
  helpImproveUsageTelemetry: boolean;
  helpImproveCoastalSamples: boolean;
}

/**
 * 从配置文件原始 settings 解析并门控遥测开关状态：
 * 仅在非调试构建且存在当前隐私政策有效同意记录时保留显式 true。
 */
export function resolveStoredTelemetryState(
  settings: Pick<
    AppSettings,
    | 'telemetryConsent'
    | 'helpImproveSoftware'
    | 'helpImproveUsageTelemetry'
    | 'helpImproveCoastalSamples'
  >,
  projectInterface?: ProjectInterface | null,
): StoredTelemetryState {
  const telemetryConsent = normalizeTelemetryConsent(settings.telemetryConsent);
  const canReportTelemetry =
    !isTelemetryBlockedByBuild(projectInterface) && telemetryConsent !== undefined;
  return {
    telemetryConsent,
    helpImproveSoftware: canReportTelemetry && settings.helpImproveSoftware === true,
    helpImproveUsageTelemetry: canReportTelemetry && settings.helpImproveUsageTelemetry === true,
    helpImproveCoastalSamples: canReportTelemetry && settings.helpImproveCoastalSamples === true,
  };
}

/**
 * 运行时切换遥测开关（用户在设置或首次引导里打开 / 关闭时调用）。
 * 界面立即更新；默认 250ms 防抖合并连续切换，传入 `immediate: true` 时立即下发。
 */
export function setTelemetryEnabled(
  enabled: boolean,
  routeTelemetryEnabled?: boolean,
  options?: { immediate?: boolean },
): void {
  if (!isTauri()) return;
  clearTimeout(toggleTimer);
  toggleTimer = undefined;
  if (options?.immediate) {
    void invokeTelemetryToggle(enabled, routeTelemetryEnabled);
    return;
  }
  toggleTimer = setTimeout(() => {
    toggleTimer = undefined;
    void invokeTelemetryToggle(enabled, routeTelemetryEnabled);
  }, TELEMETRY_TOGGLE_DEBOUNCE_MS);
}

async function invokeTelemetryToggle(
  enabled: boolean,
  routeTelemetryEnabled?: boolean,
): Promise<void> {
  try {
    const { invoke } = await import('@tauri-apps/api/core');
    await invoke('telemetry_set_enabled', { enabled, routeTelemetryEnabled });
  } catch (err) {
    log.warn('telemetry_set_enabled 调用失败:', err);
  }
}
