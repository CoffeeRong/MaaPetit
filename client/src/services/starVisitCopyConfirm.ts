import { create } from 'zustand';
import { toast } from 'sonner';
import i18n from '@/i18n';
import { copyTextToClipboard } from '@/components/aggregator/aggregatorUtils';
import { startOneClickStarVisit } from '@/services/starVisitService';

/**
 * 「一键前往」先把星空码复制到剪贴板，再启动拜访任务。
 * 拜访任务看到剪贴板已是目标星空码时直接粘贴，剪贴板里有图片或文件也不会再报错。
 * 复制会覆盖剪贴板，所以先弹窗确认；勾选「今日内不再提示」后，当天（本机日期）后续点击直接复制。
 */

export const STAR_VISIT_COPY_SKIP_KEY = 'maapetit.starVisit.copyConfirmSkippedOn';

export interface StarVisitCopyRequest {
  code: string;
  targetLabel?: string;
}

export const useStarVisitCopyConfirm = create<{ request: StarVisitCopyRequest | null }>(() => ({
  request: null,
}));

/** 本机日期，如 2026-12-18，用来判断「今日内」 */
export function localDateKey(now: Date = new Date()): string {
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function copyConfirmSkippedToday(now: Date = new Date()): boolean {
  try {
    return localStorage.getItem(STAR_VISIT_COPY_SKIP_KEY) === localDateKey(now);
  } catch {
    return false;
  }
}

export function skipCopyConfirmToday(now: Date = new Date()): void {
  try {
    localStorage.setItem(STAR_VISIT_COPY_SKIP_KEY, localDateKey(now));
  } catch {
    // 存不下时下次照常弹窗，不影响本次拜访
  }
}

/** 复制失败也继续拜访：剪贴板是纯文本时任务仍会临时借用剪贴板粘贴 */
export async function copyCodeAndVisit(code: string, targetLabel?: string): Promise<boolean> {
  const copied = await copyTextToClipboard(code);
  if (!copied) toast.warning(i18n.t('aggregator.starVisit.copyFailed'));
  return startOneClickStarVisit(code, targetLabel);
}

/** 点击「一键前往」：今日已勾选不再提示则直接复制并拜访，否则打开确认弹窗 */
export function requestOneClickStarVisit(code: string, targetLabel?: string): void {
  if (copyConfirmSkippedToday()) {
    void copyCodeAndVisit(code, targetLabel);
    return;
  }
  useStarVisitCopyConfirm.setState({ request: { code, targetLabel } });
}

export function confirmStarVisitCopy(skipToday: boolean): void {
  const { request } = useStarVisitCopyConfirm.getState();
  useStarVisitCopyConfirm.setState({ request: null });
  if (!request) return;
  if (skipToday) skipCopyConfirmToday();
  void copyCodeAndVisit(request.code, request.targetLabel);
}

export function cancelStarVisitCopy(): void {
  useStarVisitCopyConfirm.setState({ request: null });
}
