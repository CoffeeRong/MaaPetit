export type AnnouncementType = 'info' | 'update' | 'important' | 'risk';

export type AnnouncementDisplayPolicy =
  | 'once'
  | 'per-content-version'
  | 'per-app-version'
  | 'always';

export interface AnnouncementAckRecord {
  version: string | number;
  appVersion?: string;
  acknowledgedAt: string;
}

export interface AnnouncementTabItem {
  id: string;
  label: string;
  /** Markdown source (rendered via markdownToHtml when html is not provided). */
  content?: string;
  /** Pre-rendered sanitized HTML. */
  html?: string;
}

export interface AutoMinReadOptions {
  /** Minimum floor in seconds (defaults to 5). */
  floorSeconds?: number;
  /** Maximum cap in seconds (defaults to 60). */
  maxSeconds?: number;
  /** Reading pace in effective characters per second (defaults to 18). */
  charsPerSecond?: number;
}

export interface AnnouncementResult {
  shown: boolean;
  confirmed: boolean;
  skipped: boolean;
  typedPledge?: string;
}

export interface AnnouncementOptions {
  id: string;
  /** Content version used by 'per-content-version' policy (default: 1). */
  version?: string | number;
  type?: AnnouncementType;
  title: string;
  subtitle?: string;
  /** Markdown content. */
  content?: string;
  /** Pre-rendered sanitized HTML content. */
  html?: string;
  /** Optional multi-tab document content. */
  tabs?: AnnouncementTabItem[];
  initialTabId?: string;
  /** Explicit minimum reading time in seconds (overrides auto calculation). */
  minReadSeconds?: number;
  /** Calculate minimum reading time from content length with configurable bounds. */
  autoMinReadSeconds?: boolean | AutoMinReadOptions;
  /** When true, user must scroll the content (or all tabs) to the bottom before confirming. */
  requireScrollToBottom?: boolean;
  /** Display policy controlling repeat triggers (default: 'always'). */
  displayPolicy?: AnnouncementDisplayPolicy;
  /** Convenience shorthand: when true and displayPolicy is omitted, maps to 'per-content-version'. */
  showOnce?: boolean;
  /** When true, blocks Esc, backdrop click, and header close button until confirmed. */
  requireConfirmation?: boolean;
  /** Explicit override for whether Esc/backdrop/close button can dismiss early. */
  allowSkip?: boolean;
  /** Optional phrase the user must manually type (paste disabled) before confirming. */
  confirmationPhrase?: string;
  confirmLabel?: string;
  footerHint?: string;
  width?: number;
  appVersion?: string;
  /** Optional handler for non-http(s) links inside markdown (returns true if handled). */
  onInternalLinkClick?: (href: string, setActiveTab: (tabId: string) => void) => boolean;
  onConfirm?: (result: AnnouncementResult) => void;
  onDismiss?: () => void;
}

/**
 * Strip markdown/HTML syntax and compute an effective reading character count
 * (CJK characters count as 1 unit; Latin/digit words count as ~1.5 units).
 */
export function countReadableUnits(source: string): number {
  if (!source) return 0;
  const plain = source
    .replace(/<[^>]+>/g, ' ')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/[#>*_`~|-]+/g, ' ')
    .trim();
  if (!plain) return 0;
  const cjkCount = (plain.match(/[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/g) ?? []).length;
  const nonCjk = plain.replace(/[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/g, ' ').trim();
  const wordCount = nonCjk ? nonCjk.split(/\s+/).filter(Boolean).length : 0;
  return Math.round(cjkCount + wordCount * 1.5);
}

/**
 * Compute a content-calibrated mandatory reading duration in seconds.
 */
export function calculateMinReadSeconds(
  content: string,
  options?: AutoMinReadOptions,
): number {
  const floorSeconds = Math.max(0, Math.round(options?.floorSeconds ?? 5));
  const maxSeconds = Math.max(floorSeconds, Math.round(options?.maxSeconds ?? 60));
  const charsPerSecond = Math.max(1, options?.charsPerSecond ?? 18);
  const units = countReadableUnits(content);
  const estimated = Math.ceil(units / charsPerSecond);
  return Math.max(floorSeconds, Math.min(maxSeconds, estimated));
}

export function resolveAnnouncementMinReadSeconds(
  options: Pick<
    AnnouncementOptions,
    'minReadSeconds' | 'autoMinReadSeconds' | 'content' | 'html' | 'tabs'
  >,
): number {
  if (typeof options.minReadSeconds === 'number' && Number.isFinite(options.minReadSeconds)) {
    return Math.max(0, Math.round(options.minReadSeconds));
  }
  if (!options.autoMinReadSeconds) return 0;
  const combinedText = [
    options.content ?? '',
    options.html ?? '',
    ...(options.tabs ?? []).map((tab) => `${tab.label} ${tab.content ?? ''} ${tab.html ?? ''}`),
  ].join('\n');
  const autoOpts =
    typeof options.autoMinReadSeconds === 'object' ? options.autoMinReadSeconds : undefined;
  return calculateMinReadSeconds(combinedText, autoOpts);
}

export function resolveDisplayPolicy(
  options: Pick<AnnouncementOptions, 'displayPolicy' | 'showOnce'>,
): AnnouncementDisplayPolicy {
  if (options.displayPolicy) return options.displayPolicy;
  return options.showOnce ? 'per-content-version' : 'always';
}

/**
 * Determine whether an announcement should be displayed given persisted local ack records.
 *
 * - 'always': always displays.
 * - 'once': displays only if never acknowledged before.
 * - 'per-content-version': displays for new users and once after any update that changes
 *   the announcement content version; subsequent app updates with the same content version
 *   do not re-display it.
 * - 'per-app-version': displays once per app version.
 */
export function shouldShowAnnouncement(
  options: Pick<AnnouncementOptions, 'id' | 'version' | 'displayPolicy' | 'showOnce' | 'appVersion'>,
  acknowledged: Record<string, AnnouncementAckRecord> | undefined,
): boolean {
  const policy = resolveDisplayPolicy(options);
  if (policy === 'always') return true;
  const record = acknowledged?.[options.id];
  if (!record) return true;
  if (policy === 'once') return false;
  if (policy === 'per-content-version') {
    const targetVersion = String(options.version ?? 1);
    return String(record.version) !== targetVersion;
  }
  if (policy === 'per-app-version') {
    const targetAppVersion = (options.appVersion ?? '').trim();
    if (!targetAppVersion) return false;
    return (record.appVersion ?? '').trim() !== targetAppVersion;
  }
  return true;
}

/**
 * Normalize a typed confirmation phrase so benign whitespace differences do not block users
 * while preserving exact wording intent.
 */
export function normalizeConfirmationPhrase(value: string): string {
  return value
    .replace(/\u3000/g, ' ')
    .replace(/[，,]/g, '，')
    .replace(/[。.]/g, '。')
    .replace(/\s+/g, ' ')
    .trim();
}

export function isConfirmationPhraseMatched(input: string, expected: string): boolean {
  const normalizedExpected = normalizeConfirmationPhrase(expected);
  if (!normalizedExpected) return true;
  return normalizeConfirmationPhrase(input) === normalizedExpected;
}
