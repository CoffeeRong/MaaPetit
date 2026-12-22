import { type MouseEvent, type RefObject, type UIEvent } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ArrowDown,
  ArrowUpRight,
  CheckCircle2,
  ShieldAlert,
  Sparkles,
} from 'lucide-react';
import clsx from 'clsx';
import { GAME_ICONS } from '@/assets/gameIcons';
import { CURRENT_CONSENT_POLICY_VERSION, type LegalDocId } from '@/assets/legalDocs';
import type { ConsentTelemetryChoices } from '@/types/config';

export const LEGAL_DOC_ORDER: readonly LegalDocId[] = [
  'user-agreement',
  'risk-disclaimer',
  'privacy-policy',
];

export interface ConsentNoticeStepProps {
  logoError: boolean;
  onLogoError: () => void;
  activeDocTab: LegalDocId;
  onSelectDocTab: (tabId: LegalDocId) => void;
  scrolledDocs: Record<LegalDocId, boolean>;
  scrolledDocsCount: number;
  allDocsScrolledToBottom: boolean;
  activeLegalHtml: string;
  legalScrollRef: RefObject<HTMLDivElement | null>;
  onLegalScroll: (event: UIEvent<HTMLDivElement>) => void;
  onLegalProseClick: (event: MouseEvent<HTMLDivElement>) => void;
  acceptedAgreement: boolean;
  onAcceptedAgreementChange: (checked: boolean) => void;
  acceptedRisk: boolean;
  onAcceptedRiskChange: (checked: boolean) => void;
  readPrivacy: boolean;
  onReadPrivacyChange: (checked: boolean) => void;
  onOpenRepo: () => void;
}

export function ConsentNoticeStep({
  logoError,
  onLogoError,
  activeDocTab,
  onSelectDocTab,
  scrolledDocs,
  scrolledDocsCount,
  allDocsScrolledToBottom,
  activeLegalHtml,
  legalScrollRef,
  onLegalScroll,
  onLegalProseClick,
  acceptedAgreement,
  onAcceptedAgreementChange,
  acceptedRisk,
  onAcceptedRiskChange,
  readPrivacy,
  onReadPrivacyChange,
  onOpenRepo,
}: ConsentNoticeStepProps) {
  const { t } = useTranslation();

  return (
    <>
      <div
        className="shrink-0 flex items-center justify-between gap-4 rounded-xl px-4 py-3 sm:px-5 sm:py-3.5 border"
        style={{
          background: 'var(--mp-hero-bg)',
          borderColor: 'var(--mp-hero-border)',
        }}
      >
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-10 h-10 rounded-lg border border-bg-secondary bg-bg-secondary overflow-hidden shrink-0 flex items-center justify-center">
            {!logoError ? (
              <img
                src="/favicon.png"
                alt="MaaPetit"
                className="w-full h-full object-cover"
                onError={onLogoError}
              />
            ) : (
              <Sparkles className="w-5 h-5 text-accent" />
            )}
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h1
                id="first-run-title"
                className="text-title leading-tight font-semibold text-text-primary"
              >
                {t('firstRun.consentHeroTitle')}
              </h1>
              <span className="px-2 py-0.5 rounded-md bg-accent/15 text-accent font-mono text-caption font-medium">
                {t('firstRun.consentVersionBadge', {
                  version: CURRENT_CONSENT_POLICY_VERSION,
                })}
              </span>
            </div>
            <p className="text-xs text-text-secondary mt-0.5 leading-relaxed">
              {t('firstRun.consentHeroSubtitle')}
            </p>
          </div>
        </div>
        <img
          src={GAME_ICONS.homeWorld}
          alt=""
          aria-hidden="true"
          className="hidden sm:block w-[62px] h-[52px] object-contain shrink-0 select-none"
        />
      </div>

      {/* Merged Free & Open-Source Anti-Resale Statement */}
      <div className="shrink-0 rounded-lg border border-error/30 bg-error/6 px-4 py-2.5 flex flex-col gap-1 text-xs leading-relaxed text-text-primary">
        <div className="text-reading font-semibold text-error flex items-center gap-1.5">
          <ShieldAlert className="w-4 h-4 shrink-0" aria-hidden="true" />
          <span>{t('firstRun.freeNoticeTitle')}</span>
        </div>
        <p>{t('firstRun.freeNoticeBody')}</p>
        <p className="text-text-secondary">{t('firstRun.freeNoticeMirrorNote')}</p>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-0.5">
          <button
            type="button"
            onClick={onOpenRepo}
            className="inline-flex items-center gap-1 text-accent font-semibold hover:underline"
          >
            <span>{t('firstRun.githubRepo', 'GitHub 官方仓库')}</span>
            <ArrowUpRight className="w-3.5 h-3.5" />
          </button>
          <span className="text-text-secondary font-medium tabular-nums">
            {t(
              'firstRun.qqGroup',
              '官方 QQ 群：1131051992 / 1139251633 / 1129074063 / 1140330401 / 633120135',
            )}
          </span>
        </div>
      </div>

      {/* Offline Tabbed Legal Document Viewer (must scroll all 3 documents to bottom) */}
      <div className="shrink-0 rounded-lg border border-border bg-bg-secondary overflow-hidden flex flex-col">
        <div className="shrink-0 flex items-center justify-between gap-2 px-2.5 py-2 border-b border-border bg-bg-tertiary/50 flex-wrap">
          <div
            role="tablist"
            aria-label={t('firstRun.stepConsent')}
            className="flex items-center gap-1 flex-wrap"
          >
            {(
              [
                ['user-agreement', t('firstRun.consentTabAgreement')],
                ['risk-disclaimer', t('firstRun.consentTabRisk')],
                ['privacy-policy', t('firstRun.consentTabPrivacy')],
              ] as const
            ).map(([tabId, label]) => {
              const active = activeDocTab === tabId;
              const isRead = scrolledDocs[tabId];
              return (
                <button
                  key={tabId}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  data-testid={`consent-tab-${tabId}`}
                  onClick={() => onSelectDocTab(tabId)}
                  className={clsx(
                    'inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition-colors',
                    active
                      ? 'bg-accent/15 text-accent border border-accent/30'
                      : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary border border-transparent',
                  )}
                >
                  <span>{label}</span>
                  {isRead && (
                    <CheckCircle2
                      className="w-3.5 h-3.5 text-success shrink-0"
                      aria-label={t('firstRun.consentTabRead')}
                    />
                  )}
                </button>
              );
            })}
          </div>
          <span
            data-testid="consent-scroll-progress"
            className={clsx(
              'inline-flex items-center gap-1 text-caption font-medium tabular-nums',
              allDocsScrolledToBottom ? 'text-success' : 'text-warning',
            )}
          >
            {allDocsScrolledToBottom ? (
              <CheckCircle2 className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            ) : (
              <ArrowDown className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            )}
            <span>
              {allDocsScrolledToBottom
                ? t('firstRun.consentScrollReady')
                : t('firstRun.consentScrollProgress', {
                    done: scrolledDocsCount,
                    total: LEGAL_DOC_ORDER.length,
                  })}
            </span>
          </span>
        </div>
        <div
          ref={legalScrollRef}
          data-testid="first-run-legal-reader"
          onScroll={onLegalScroll}
          className="h-[250px] sm:h-[280px] overflow-y-auto px-4 py-3 text-xs mp-welcome-prose"
          onClick={onLegalProseClick}
          dangerouslySetInnerHTML={{ __html: activeLegalHtml }}
        />
        <div
          className={clsx(
            'shrink-0 px-3.5 py-1.5 border-t border-border text-caption flex items-center justify-between gap-2',
            scrolledDocs[activeDocTab]
              ? 'bg-success/8 text-success'
              : 'bg-bg-tertiary/40 text-text-muted',
          )}
        >
          <span className="inline-flex items-center gap-1.5">
            {scrolledDocs[activeDocTab] ? (
              <>
                <CheckCircle2 className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                <span>{t('firstRun.consentTabRead')}</span>
              </>
            ) : (
              <>
                <ArrowDown className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                <span>{t('firstRun.consentScrollTabHint')}</span>
              </>
            )}
          </span>
        </div>
      </div>

      {/* Three explicit unchecked consent checkboxes */}
      <div className="shrink-0 rounded-lg border border-border bg-bg-secondary px-3.5 py-2.5 space-y-2 text-xs text-text-primary">
        <label className="flex items-start gap-2 cursor-pointer select-none leading-relaxed">
          <input
            type="checkbox"
            checked={acceptedAgreement}
            onChange={(e) => onAcceptedAgreementChange(e.target.checked)}
            data-testid="consent-check-agreement"
            className="mt-0.5 h-4 w-4 rounded cursor-pointer shrink-0"
          />
          <span>{t('firstRun.consentCheckAgreement')}</span>
        </label>
        <label className="flex items-start gap-2 cursor-pointer select-none leading-relaxed">
          <input
            type="checkbox"
            checked={acceptedRisk}
            onChange={(e) => onAcceptedRiskChange(e.target.checked)}
            data-testid="consent-check-risk"
            className="mt-0.5 h-4 w-4 rounded cursor-pointer shrink-0"
          />
          <span>{t('firstRun.consentCheckRisk')}</span>
        </label>
        <label className="flex items-start gap-2 cursor-pointer select-none leading-relaxed">
          <input
            type="checkbox"
            checked={readPrivacy}
            onChange={(e) => onReadPrivacyChange(e.target.checked)}
            data-testid="consent-check-privacy"
            className="mt-0.5 h-4 w-4 rounded cursor-pointer shrink-0"
          />
          <span>{t('firstRun.consentCheckPrivacy')}</span>
        </label>
      </div>
    </>
  );
}

export interface ConsentNoticeFooterProps {
  canConfirm: boolean;
  onDecline: () => void;
  onContact: () => void;
  onConfirm: () => void;
}

export function ConsentNoticeFooter({
  canConfirm,
  onDecline,
  onContact,
  onConfirm,
}: ConsentNoticeFooterProps) {
  const { t } = useTranslation();

  return (
    <div className="flex flex-wrap items-center justify-between gap-2.5">
      <div className="flex items-center gap-2 flex-wrap">
        <button
          type="button"
          onClick={onDecline}
          data-testid="consent-decline-btn"
          className="mp-btn mp-btn-ghost text-text-secondary hover:text-error"
        >
          {t('firstRun.consentDeclineExit')}
        </button>
        <button
          type="button"
          onClick={onContact}
          className="mp-btn mp-btn-ghost text-text-secondary"
        >
          <span>{t('firstRun.consentContactTeam')}</span>
          <ArrowUpRight className="w-3.5 h-3.5" />
        </button>
      </div>
      <div className="flex items-center gap-3 flex-wrap justify-end">
        {!canConfirm && (
          <span className="text-caption text-text-muted hidden md:inline">
            {t('firstRun.consentCompleteHint')}
          </span>
        )}
        <button
          type="button"
          disabled={!canConfirm}
          onClick={onConfirm}
          data-testid="consent-confirm-btn"
          className="mp-btn mp-btn-primary px-[20px] shrink-0 disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {t('firstRun.consentConfirmContinue')}
        </button>
      </div>
    </div>
  );
}

export interface ConsentTelemetryStepProps {
  optDiagnostics: boolean;
  onDiagnosticsChange: (checked: boolean) => void;
  optUsageTelemetry: boolean;
  onUsageTelemetryChange: (checked: boolean) => void;
  optCoastalSamples: boolean;
  onCoastalSamplesChange: (checked: boolean) => void;
}

export function ConsentTelemetryStep({
  optDiagnostics,
  onDiagnosticsChange,
  optUsageTelemetry,
  onUsageTelemetryChange,
  optCoastalSamples,
  onCoastalSamplesChange,
}: ConsentTelemetryStepProps) {
  const { t } = useTranslation();

  return (
    <>
      <div>
        <h1
          id="first-run-title"
          className="text-title leading-tight font-semibold text-text-primary"
        >
          {t('firstRun.telemetryTitle')}
        </h1>
        <p className="text-body text-text-secondary mt-1 leading-relaxed">
          {t('firstRun.telemetrySubtitle')}
        </p>
      </div>

      <div className="rounded-lg border border-border bg-bg-secondary px-4 py-2.5 text-xs leading-relaxed text-text-secondary">
        {t('firstRun.telemetryRetentionNote')}
      </div>

      <div className="space-y-2.5">
        <label
          className={clsx(
            'flex items-start gap-3 rounded-lg border px-4 py-3 cursor-pointer transition-colors',
            optDiagnostics
              ? 'border-accent bg-accent/[0.06]'
              : 'border-border bg-bg-secondary hover:bg-bg-hover/60',
          )}
        >
          <input
            type="checkbox"
            checked={optDiagnostics}
            onChange={(e) => onDiagnosticsChange(e.target.checked)}
            data-testid="telemetry-opt-diagnostics"
            className="mt-0.5 h-4 w-4 rounded cursor-pointer shrink-0"
          />
          <span className="min-w-0 space-y-0.5">
            <span className="block text-sm font-semibold text-text-primary">
              {t('firstRun.telemetryDiagTitle')}
            </span>
            <span className="block text-xs leading-relaxed text-text-secondary">
              {t('firstRun.telemetryDiagDesc')}
            </span>
          </span>
        </label>

        <label
          className={clsx(
            'flex items-start gap-3 rounded-lg border px-4 py-3 cursor-pointer transition-colors',
            optUsageTelemetry
              ? 'border-accent bg-accent/[0.06]'
              : 'border-border bg-bg-secondary hover:bg-bg-hover/60',
          )}
        >
          <input
            type="checkbox"
            checked={optUsageTelemetry}
            onChange={(e) => onUsageTelemetryChange(e.target.checked)}
            data-testid="telemetry-opt-usage"
            className="mt-0.5 h-4 w-4 rounded cursor-pointer shrink-0"
          />
          <span className="min-w-0 space-y-0.5">
            <span className="block text-sm font-semibold text-text-primary">
              {t('firstRun.telemetryUsageTitle')}
            </span>
            <span className="block text-xs leading-relaxed text-text-secondary">
              {t('firstRun.telemetryUsageDesc')}
            </span>
          </span>
        </label>

        <label
          className={clsx(
            'flex items-start gap-3 rounded-lg border px-4 py-3 cursor-pointer transition-colors',
            optCoastalSamples
              ? 'border-accent bg-accent/[0.06]'
              : 'border-border bg-bg-secondary hover:bg-bg-hover/60',
          )}
        >
          <input
            type="checkbox"
            checked={optCoastalSamples}
            onChange={(e) => onCoastalSamplesChange(e.target.checked)}
            data-testid="telemetry-opt-samples"
            className="mt-0.5 h-4 w-4 rounded cursor-pointer shrink-0"
          />
          <span className="min-w-0 space-y-0.5">
            <span className="block text-sm font-semibold text-text-primary">
              {t('firstRun.telemetrySamplesTitle')}
            </span>
            <span className="block text-xs leading-relaxed text-text-secondary">
              {t('firstRun.telemetrySamplesDesc')}
            </span>
          </span>
        </label>
      </div>

      <div className="rounded-lg border border-warning/25 bg-warning/8 px-3.5 py-2.5 text-xs leading-relaxed text-text-secondary">
        {t('firstRun.telemetrySpecialHint')}
      </div>
    </>
  );
}

export interface ConsentTelemetryFooterProps {
  onBack: () => void;
  onComplete: (choices: ConsentTelemetryChoices) => void;
  selected: ConsentTelemetryChoices;
}

export function ConsentTelemetryFooter({
  onBack,
  onComplete,
  selected,
}: ConsentTelemetryFooterProps) {
  const { t } = useTranslation();

  return (
    <div className="flex flex-wrap items-center justify-between gap-2.5">
      <button type="button" onClick={onBack} className="mp-btn mp-btn-ghost">
        {t('firstRun.telemetryBackToNotice')}
      </button>
      <div className="flex items-center gap-2.5 flex-wrap">
        <button
          type="button"
          onClick={() =>
            onComplete({
              diagnostics: false,
              usageTelemetry: false,
              coastalSamples: false,
            })
          }
          data-testid="telemetry-decline-all-btn"
          className="mp-btn px-4 border border-border-strong bg-bg-secondary hover:bg-bg-hover text-text-primary font-medium"
        >
          {t('firstRun.telemetryDeclineAll')}
        </button>
        <button
          type="button"
          onClick={() => onComplete(selected)}
          data-testid="telemetry-save-btn"
          className="mp-btn mp-btn-primary px-4 font-medium"
        >
          {t('firstRun.telemetrySaveSelected')}
        </button>
      </div>
    </div>
  );
}
