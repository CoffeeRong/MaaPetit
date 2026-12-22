import { TitleBar } from './TitleBar';
import { buildInitialPresetSelection, getStarterPresets } from '@/utils/starterPresets';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
} from 'react';
import { useTranslation } from 'react-i18next';
import { Check, ChevronRight } from 'lucide-react';
import clsx from 'clsx';
import { toast } from 'sonner';
import { flushSaveConfig, useAppStore } from '@/stores/appStore';
import { ModalPortal, useModalFocusTrap } from '@/components/ui/Modal';
import { useMultiTabScrollToBottom } from '@/hooks/useMultiTabScrollToBottom';
import {
  CURRENT_CONSENT_POLICY_VERSION,
  getOfflineLegalDocuments,
  renderLegalMarkdownToHtml,
  resolveExternalDocLink,
  resolveLegalDocLink,
  type LegalDocId,
} from '@/assets/legalDocs';
import { openAnnouncementExternalLink } from '@/components/announcement';
import {
  ConsentNoticeFooter,
  ConsentNoticeStep,
  ConsentTelemetryFooter,
  ConsentTelemetryStep,
  LEGAL_DOC_ORDER,
} from './firstRun/ConsentSteps';
import {
  ConnectWindowFooter,
  ConnectWindowStep,
  StarterPresetsFooter,
  StarterPresetsStep,
} from './firstRun/OnboardingSteps';
import { getInterfaceLangKey } from '@/i18n';
import { maaService } from '@/services/maaService';
import { syncDisplayProfile } from '@/services/displayProfileService';
import { buildDesktopWindowControllerConfig } from '@/utils/controller';
import { isLinuxOS, isTauri } from '@/utils/paths';
import type { ConsentTelemetryChoices } from '@/types/config';
import {
  autoReconnectAttempted,
  startGlobalCallbackListener,
  waitForCtrlResult,
} from './connection';
import type { Win32Window } from '@/types/maa';
import type { PresetItem } from '@/types/interface';

/** Raise this and SETUP_VERSION in useAppBindings.ts when the notice/policy changes materially. */
export const SETUP_VERSION = 2;
const REPO_URL = 'https://github.com/architect9331/MaaPetit';
const CONTACT_URL = 'https://github.com/architect9331/MaaPetit#%E4%BA%A4%E6%B5%81%E4%B8%8E%E5%8F%8D%E9%A6%88';
const WIZARD_TEMP_IDS_STORAGE_KEY = 'maapetit-first-run-wizard-ids';

function readPersistedWizardIds(): string[] {
  try {
    const raw = window.localStorage.getItem(WIZARD_TEMP_IDS_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

function writePersistedWizardIds(ids: string[]): void {
  try {
    if (ids.length === 0) {
      window.localStorage.removeItem(WIZARD_TEMP_IDS_STORAGE_KEY);
    } else {
      window.localStorage.setItem(WIZARD_TEMP_IDS_STORAGE_KEY, JSON.stringify(ids));
    }
  } catch {
    // ignore storage errors
  }
}
const EMPTY_WINDOWS: Win32Window[] = [];
const EMPTY_PRESETS: PresetItem[] = [];

type WizardStep = 'notice' | 'telemetry' | 'presets' | 'connect';

export function FirstRunSetup() {
  const { t } = useTranslation();
  const isExistingUser = useAppStore(
    (state) => state.onboardingCompleted || state.setupVersion >= 1 || state.instances.length > 0,
  );
  const newUser = !isExistingUser;
  const setSetupVersion = useAppStore((state) => state.setSetupVersion);
  const setConsentRecord = useAppStore((state) => state.setConsentRecord);
  const setHelpImproveSoftware = useAppStore((state) => state.setHelpImproveSoftware);
  const setHelpImproveUsageTelemetry = useAppStore((state) => state.setHelpImproveUsageTelemetry);
  const setHelpImproveCoastalSamples = useAppStore((state) => state.setHelpImproveCoastalSamples);
  const projectInterface = useAppStore((state) => state.projectInterface);
  const language = useAppStore((state) => state.language);
  const resolveI18nText = useAppStore((state) => state.resolveI18nText);
  const cachedWin32Windows = useAppStore((state) => state.cachedWin32Windows) ?? EMPTY_WINDOWS;
  const setCachedWin32Windows = useAppStore((state) => state.setCachedWin32Windows);
  const hdrCaptureMode = useAppStore((state) => state.hdrCaptureMode);
  const hdrBrightness = useAppStore((state) => state.hdrBrightness);
  const backendOS = useAppStore((state) => state.backendOS);

  const presets = useMemo(
    () => getStarterPresets(projectInterface?.preset ?? EMPTY_PRESETS),
    [projectInterface],
  );
  const langKey = getInterfaceLangKey(language);

  const legalDocs = useMemo(() => getOfflineLegalDocuments(language), [language]);

  const steps: WizardStep[] = useMemo(() => {
    if (!newUser) return ['notice', 'telemetry'];
    return presets.length > 0
      ? ['notice', 'telemetry', 'presets', 'connect']
      : ['notice', 'telemetry', 'connect'];
  }, [newUser, presets.length]);

  const panelRef = useRef<HTMLDivElement>(null);
  const legalScrollRef = useRef<HTMLDivElement>(null);
  const [step, setStep] = useState<WizardStep>('notice');
  const [activeDocTab, setActiveDocTab] = useState<LegalDocId>('user-agreement');
  const [acceptedAgreement, setAcceptedAgreement] = useState(false);
  const [acceptedRisk, setAcceptedRisk] = useState(false);
  const [readPrivacy, setReadPrivacy] = useState(false);
  // Page 2 optional telemetry choices: strictly OFF by default (never inherit legacy true).
  const [optDiagnostics, setOptDiagnostics] = useState(false);
  const [optUsageTelemetry, setOptUsageTelemetry] = useState(false);
  const [optCoastalSamples, setOptCoastalSamples] = useState(false);
  const [chosenTelemetry, setChosenTelemetry] = useState<ConsentTelemetryChoices>({
    diagnostics: false,
    usageTelemetry: false,
    coastalSamples: false,
  });
  const [selectedPresets, setSelectedPresets] = useState<Record<string, boolean>>(() =>
    buildInitialPresetSelection(presets),
  );
  const [skipPresetSelection, setSkipPresetSelection] = useState(false);
  const [detectedWindows, setDetectedWindows] = useState<Win32Window[]>(() => cachedWin32Windows);
  const [selectedHandle, setSelectedHandle] = useState<number | null>(
    () => cachedWin32Windows[0]?.handle ?? null,
  );
  const [scanning, setScanning] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [connectError, setConnectError] = useState<string | null>(null);
  const [logoError, setLogoError] = useState(false);

  // Track instances created by this wizard (persisted across failed-connect restarts until setup finishes)
  const wizardCreatedIdsRef = useRef<string[]>(readPersistedWizardIds());
  const appliedSelectionSigRef = useRef<string | null>(null);

  useModalFocusTrap({ containerRef: panelRef, initialFocusRef: panelRef, onEscape: () => {} });

  const {
    scrolledMap: scrolledDocs,
    scrolledCount: scrolledDocsCount,
    allScrolled: allDocsScrolledToBottom,
    handleScroll: handleLegalScroll,
  } = useMultiTabScrollToBottom<LegalDocId>({
    enabled: step === 'notice',
    keys: LEGAL_DOC_ORDER,
    activeKey: activeDocTab,
    containerRef: legalScrollRef,
    contentKey: language,
  });

  const activeLegalDoc = useMemo(
    () => legalDocs.find((doc) => doc.id === activeDocTab) ?? legalDocs[0],
    [legalDocs, activeDocTab],
  );
  const activeLegalHtml = useMemo(
    () => renderLegalMarkdownToHtml(activeLegalDoc?.markdown ?? '', language),
    [activeLegalDoc, language],
  );
  const canConfirmNotice =
    allDocsScrolledToBottom &&
    acceptedAgreement &&
    acceptedRisk &&
    readPrivacy;

  // Sync selection map if presets load after mount
  useEffect(() => {
    if (presets.length === 0) return;
    setSelectedPresets((prev) => {
      if (Object.keys(prev).length > 0) return prev;
      return buildInitialPresetSelection(presets);
    });
  }, [presets]);

  const win32Controller = useMemo(
    () => projectInterface?.controller?.find((c) => c.type === 'Win32'),
    [projectInterface],
  );

  /**
   * Linux 走另一套控制器（Gamescope / Portal），没有可枚举的 Win32 窗口。
   *
   * 原来的引导第三步只认 `type === 'Win32'`，Linux 上 `win32Controller` 恒为 undefined，
   * 于是下拉框永远显示「未检测到运行中的游戏窗口」，点「开始」又只会静默 `finish(true)` ——
   * 用户拿不到任何指引。这里按平台换掉这一步的内容。
   */
  const linuxControllers = useMemo(
    () => (projectInterface?.controller ?? []).filter((c) => c.type === 'Linux'),
    [projectInterface],
  );
  const isLinuxPlatform = isLinuxOS(backendOS);
  const linuxConnectStep = isLinuxPlatform && linuxControllers.length > 0;

  const selectedWindow = useMemo(
    () => detectedWindows.find((w) => w.handle === selectedHandle) ?? null,
    [detectedWindows, selectedHandle],
  );

  const selectedPresetList = useMemo(
    () => (skipPresetSelection ? [] : presets.filter((preset) => Boolean(selectedPresets[preset.name]))),
    [presets, selectedPresets, skipPresetSelection],
  );

  const scanWindows = useCallback(async () => {
    setScanning(true);
    setConnectError(null);
    try {
      const windows = await maaService.findWin32Windows(
        win32Controller?.win32?.class_regex,
        win32Controller?.win32?.window_regex,
        true,
      );
      setDetectedWindows(windows);
      setCachedWin32Windows(windows);
      if (windows.length > 0) {
        setSelectedHandle((prev) =>
          prev && windows.some((w) => w.handle === prev) ? prev : windows[0].handle,
        );
      } else {
        setSelectedHandle(null);
      }
    } catch {
      // Keep cached or empty list when backend is unavailable (e.g. Web preview)
    } finally {
      setScanning(false);
    }
  }, [setCachedWin32Windows, win32Controller]);

  useEffect(() => {
    // Linux 上没有 Win32 窗口可扫，触发扫描只会拿到空列表并刷一条无意义请求。
    if (linuxConnectStep) return;
    if (step === 'connect' && detectedWindows.length === 0) {
      void scanWindows();
    }
  }, [step, detectedWindows.length, scanWindows, linuxConnectStep]);

  /** Materialize the user's chosen starter preset instances (or 1 blank 0-task instance if none selected / skipped). */
  const ensureStarterInstances = useCallback(() => {
    const state = useAppStore.getState();
    const wizardIds = wizardCreatedIdsRef.current;
    const hasPreExistingInstances = state.instances.some((item) => !wizardIds.includes(item.id));

    if (!newUser || hasPreExistingInstances) {
      return state.instances.find((item) => item.id === state.activeInstanceId) ?? state.instances[0] ?? null;
    }

    const chosenPresets = skipPresetSelection
      ? []
      : presets.filter((preset) => Boolean(selectedPresets[preset.name]));
    const selectionSig = chosenPresets.map((p) => p.name).join(',');

    if (appliedSelectionSigRef.current === selectionSig && state.instances.length > 0) {
      return state.instances.find((item) => item.id === state.activeInstanceId) ?? state.instances[0] ?? null;
    }

    // Replace any wizard-created temporary instances from an earlier failed connect attempt
    if (wizardIds.length > 0) {
      const staleSet = new Set(wizardIds);
      for (const oldId of wizardIds) {
        void maaService.destroyInstance(oldId).catch(() => {});
      }
      useAppStore.setState((s) => ({
        instances: s.instances.filter((item) => !staleSet.has(item.id)),
        activeInstanceId: null,
        nextInstanceNumber: 1,
      }));
      wizardCreatedIdsRef.current = [];
      writePersistedWizardIds([]);
    }

    const freshState = useAppStore.getState();
    const createdIds: string[] = [];

    if (chosenPresets.length > 0) {
      for (const preset of chosenPresets) {
        const label = freshState.resolveI18nText(preset.label, langKey) || preset.name;
        const instanceId = freshState.createInstance(label, true, { blank: true });
        freshState.applyPreset(instanceId, preset.name);
        createdIds.push(instanceId);
      }
    } else {
      // Unchecked all presets or clicked "Choose Later" -> create exactly 1 blank 0-task instance
      const blankId = freshState.createInstance(t('instance.defaultName'), false, { blank: true });
      createdIds.push(blankId);
    }

    if (createdIds[0]) {
      freshState.setActiveInstance(createdIds[0]);
    }
    freshState.setPresetInitialized(true);
    wizardCreatedIdsRef.current = createdIds;
    writePersistedWizardIds(createdIds);
    appliedSelectionSigRef.current = selectionSig;

    const afterState = useAppStore.getState();
    return afterState.instances.find((item) => item.id === createdIds[0]) ?? afterState.instances[0] ?? null;
  }, [langKey, newUser, presets, selectedPresets, skipPresetSelection, t]);

  const finish = useCallback(
    (applyPresets = true, telemetryOverride?: ConsentTelemetryChoices) => {
      const finalTelemetry = telemetryOverride ?? chosenTelemetry;
      if (applyPresets) {
        ensureStarterInstances();
      }
      writePersistedWizardIds([]);
      setConsentRecord({
        policyVersion: CURRENT_CONSENT_POLICY_VERSION,
        confirmedAt: new Date().toISOString(),
        telemetry: finalTelemetry,
      });
      setHelpImproveSoftware(finalTelemetry.diagnostics);
      setHelpImproveUsageTelemetry(finalTelemetry.usageTelemetry);
      setHelpImproveCoastalSamples(finalTelemetry.coastalSamples);
      setSetupVersion(SETUP_VERSION);
      if (isTauri()) {
        flushSaveConfig();
      }
    },
    [
      chosenTelemetry,
      ensureStarterInstances,
      setConsentRecord,
      setHelpImproveCoastalSamples,
      setHelpImproveSoftware,
      setHelpImproveUsageTelemetry,
      setSetupVersion,
    ],
  );

  const handleCompleteTelemetryStep = useCallback(
    (telemetry: ConsentTelemetryChoices) => {
      setChosenTelemetry(telemetry);
      if (!newUser) {
        finish(false, telemetry);
      } else {
        setStep(presets.length > 0 ? 'presets' : 'connect');
      }
    },
    [finish, newUser, presets.length],
  );

  const handleDeclineAndExit = useCallback(() => {
    if (isTauri()) {
      // Use process exit(0) so "minimize to tray on close" never traps the user in the background.
      void import('@tauri-apps/plugin-process')
        .then(({ exit }) => exit(0))
        .catch(() => {
          void import('@tauri-apps/api/window')
            .then(({ getCurrentWindow }) => getCurrentWindow().close())
            .catch(() => window.close());
        });
    } else {
      toast.info(t('firstRun.consentDeclineWebHint'));
      window.close();
    }
  }, [t]);

  const handleLegalProseClick = useCallback((event: MouseEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement | null;
    const anchor = target?.closest('a');
    const href = anchor?.getAttribute('href');
    if (!href) return;
    const docId = resolveLegalDocLink(href);
    if (docId) {
      event.preventDefault();
      setActiveDocTab(docId);
      legalScrollRef.current?.scrollTo({ top: 0, behavior: 'smooth' });
      return;
    }
    const externalDoc = resolveExternalDocLink(href, language);
    if (externalDoc) {
      event.preventDefault();
      openAnnouncementExternalLink(externalDoc);
      return;
    }
    if (/^https?:\/\//i.test(href)) {
      event.preventDefault();
      openAnnouncementExternalLink(href);
    }
  }, [language]);

  const handleConnectAndStart = useCallback(async () => {
    const instance = ensureStarterInstances();
    const state = useAppStore.getState();

    if (!selectedWindow || !instance || !win32Controller) {
      finish(true);
      return;
    }

    setConnecting(true);
    setConnectError(null);
    const deviceName = selectedWindow.window_name || selectedWindow.class_name;
    // Prevent persistent ConnectionPanel from racing a duplicate auto-reconnect
    autoReconnectAttempted.add(instance.id);
    state.setSelectedController(instance.id, win32Controller.name);
    state.setInstanceConnectionStatus(instance.id, 'Connecting');

    try {
      try {
        await maaService.getVersion();
      } catch {
        await maaService.init();
      }
      await maaService.createInstance(instance.id).catch(() => {});

      const desktopConfig = buildDesktopWindowControllerConfig(
        win32Controller,
        selectedWindow.handle,
        { mode: hdrCaptureMode, brightness: hdrBrightness },
      );
      if (!desktopConfig) {
        throw new Error(t('controller.selectWindow'));
      }
      await startGlobalCallbackListener();
      const ctrlId = await maaService.connectController(instance.id, desktopConfig);
      state.registerCtrlIdName(instance.id, ctrlId, deviceName, 'window');
      const result = await waitForCtrlResult(ctrlId);
      if (result === 'succeeded') {
        await syncDisplayProfile(instance.id);
        state.setInstanceSavedDevice(instance.id, {
          ...instance.savedDevice,
          windowName: selectedWindow.window_name,
        });
        state.setInstanceConnectionStatus(instance.id, 'Connected');
        finish(true);
      } else {
        state.setInstanceConnectionStatus(instance.id, 'Disconnected');
        setConnectError(t('controller.connectionFailed'));
      }
    } catch (err) {
      state.setInstanceConnectionStatus(instance.id, 'Disconnected');
      setConnectError(err instanceof Error ? err.message : t('controller.connectionFailed'));
    } finally {
      setConnecting(false);
    }
  }, [ensureStarterInstances, finish, hdrBrightness, hdrCaptureMode, selectedWindow, t, win32Controller]);

  const openRepo = () => openAnnouncementExternalLink(REPO_URL);
  const openContact = () => openAnnouncementExternalLink(CONTACT_URL);

  const stepLabels = steps.map((s) => {
    if (s === 'notice') return t('firstRun.stepConsent');
    if (s === 'telemetry') return t('firstRun.stepTelemetry');
    if (s === 'presets') return t('firstRun.stepSelectPresets', '选择初始自动流');
    return t('firstRun.stepConnectWindow', '检测并连接窗口');
  });
  const currentStepIdx = Math.max(0, steps.indexOf(step));

  return (
    <ModalPortal>
      <div
        ref={panelRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby="first-run-title"
        data-mp-blocking-modal="true"
        className="mp-startup-screen fixed inset-0 z-[150] flex items-center justify-center p-3 sm:p-4 lg:p-6"
        style={{ backgroundColor: 'var(--color-bg-panel)' }}
      >
        <TitleBar />
        <div
          className="mxu-overlay-surface flex flex-col w-full max-w-[760px] max-h-full rounded-xl border border-border bg-bg-primary shadow-2xl overflow-hidden outline-none focus:outline-none"
        >
          <div
            data-testid="first-run-scroll-body"
            className="flex-1 min-h-0 overflow-y-auto px-5 pt-4 pb-3 sm:px-7 sm:pt-5 sm:pb-4 flex flex-col gap-3.5"
          >
            {/* Top Stepper */}
            <div className="flex items-center flex-wrap gap-x-3 gap-y-1 text-xs text-text-muted tabular-nums">
              {stepLabels.map((label, idx) => {
                const isDone = idx < currentStepIdx;
                const isActive = idx === currentStepIdx;
                return (
                  <div key={label} className="inline-flex items-center gap-3">
                    {idx > 0 && <ChevronRight className="w-3.5 h-3.5 text-text-muted/70" />}
                    <span
                      className={clsx(
                        'inline-flex items-center gap-1.5',
                        isActive && 'text-text-primary font-semibold',
                        isDone && 'text-text-secondary',
                      )}
                    >
                      <span
                        className={clsx(
                          'w-5 h-5 rounded-full text-xs inline-flex items-center justify-center border shrink-0',
                          isActive
                            ? 'bg-accent border-accent text-on-accent'
                            : isDone
                              ? 'bg-accent/12 border-accent text-accent'
                              : 'border-border-strong text-text-muted',
                        )}
                      >
                        {isDone ? <Check className="w-3 h-3" /> : idx + 1}
                      </span>
                      <span>{label}</span>
                    </span>
                  </div>
                );
              })}
            </div>

            {/* Step 1: Anti-Resale Notice + Offline Legal Docs + Scroll-to-Bottom Gate */}
            {step === 'notice' && (
              <ConsentNoticeStep
                logoError={logoError}
                onLogoError={() => setLogoError(true)}
                activeDocTab={activeDocTab}
                onSelectDocTab={(tabId) => {
                  setActiveDocTab(tabId);
                  legalScrollRef.current?.scrollTo({ top: 0 });
                }}
                scrolledDocs={scrolledDocs}
                scrolledDocsCount={scrolledDocsCount}
                allDocsScrolledToBottom={allDocsScrolledToBottom}
                activeLegalHtml={activeLegalHtml}
                legalScrollRef={legalScrollRef}
                onLegalScroll={handleLegalScroll}
                onLegalProseClick={handleLegalProseClick}
                acceptedAgreement={acceptedAgreement}
                onAcceptedAgreementChange={setAcceptedAgreement}
                acceptedRisk={acceptedRisk}
                onAcceptedRiskChange={setAcceptedRisk}
                readPrivacy={readPrivacy}
                onReadPrivacyChange={setReadPrivacy}
                onOpenRepo={openRepo}
              />
            )}

            {/* Step 2: Independent Optional Telemetry Consent (all OFF by default) */}
            {step === 'telemetry' && (
              <ConsentTelemetryStep
                optDiagnostics={optDiagnostics}
                onDiagnosticsChange={setOptDiagnostics}
                optUsageTelemetry={optUsageTelemetry}
                onUsageTelemetryChange={setOptUsageTelemetry}
                optCoastalSamples={optCoastalSamples}
                onCoastalSamplesChange={setOptCoastalSamples}
              />
            )}

            {/* Step 3: Select Starter Preset Instances (new users only) */}
            {step === 'presets' && (
              <StarterPresetsStep
                presets={presets}
                selectedPresets={selectedPresets}
                selectedCount={selectedPresetList.length}
                langKey={langKey}
                resolveI18nText={resolveI18nText}
                onTogglePreset={(presetName, checked) => {
                  setSkipPresetSelection(false);
                  setSelectedPresets((current) => ({ ...current, [presetName]: checked }));
                }}
              />
            )}

            {/* Step 4: Detect & Connect Window (new users only) */}
            {step === 'connect' && (
              <ConnectWindowStep
                linuxConnectStep={linuxConnectStep}
                linuxControllers={linuxControllers}
                detectedWindows={detectedWindows}
                selectedHandle={selectedHandle}
                scanning={scanning}
                connecting={connecting}
                connectError={connectError}
                hdrCaptureMode={hdrCaptureMode}
                onSelectHandle={(handle) => {
                  setSelectedHandle(handle);
                  setConnectError(null);
                }}
                onScanWindows={() => void scanWindows()}
              />
            )}
          </div>

          {/* Pinned Footer (always visible without scrolling) */}
          <div className="shrink-0 px-5 py-3 sm:px-7 sm:py-3.5 border-t border-border bg-bg-primary">
            {step === 'notice' && (
              <ConsentNoticeFooter
                canConfirm={canConfirmNotice}
                onDecline={handleDeclineAndExit}
                onContact={openContact}
                onConfirm={() => setStep('telemetry')}
              />
            )}

            {step === 'telemetry' && (
              <ConsentTelemetryFooter
                onBack={() => setStep('notice')}
                onComplete={handleCompleteTelemetryStep}
                selected={{
                  diagnostics: optDiagnostics,
                  usageTelemetry: optUsageTelemetry,
                  coastalSamples: optCoastalSamples,
                }}
              />
            )}

            {step === 'presets' && (
              <StarterPresetsFooter
                onBack={() => setStep('telemetry')}
                onChooseLater={() => {
                  setSkipPresetSelection(true);
                  setStep('connect');
                }}
                onNext={() => {
                  setSkipPresetSelection(false);
                  setStep('connect');
                }}
              />
            )}

            {step === 'connect' && (
              <ConnectWindowFooter
                linuxConnectStep={linuxConnectStep}
                connecting={connecting}
                connectError={connectError}
                onBack={() => setStep(presets.length > 0 ? 'presets' : 'telemetry')}
                onConnectLater={() => finish(true)}
                onConnectAndStart={() => void handleConnectAndStart()}
              />
            )}
          </div>
        </div>
      </div>
    </ModalPortal>
  );
}
