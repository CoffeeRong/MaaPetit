import { useState } from 'react';
import { useAppStore } from '@/stores/appStore';
import { hasValidTelemetryConsent, isTelemetryBlockedByBuild } from '@/stores/telemetrySwitch';
import type { TelemetryConsentRecord } from '@/types/config';
import type { ProjectInterface } from '@/types/interface';
import { isTauri } from '@/utils/paths';
import { useTranslation } from 'react-i18next';
import { useShallow } from 'zustand/react/shallow';

/** First-run wizard milestones: 1 = notice & presets, 2 = privacy opt-in step. */
export const SETUP_VERSION_NOTICE = 1;
export const SETUP_VERSION = 2;

export function needsFirstRunSetup(
  setupVersion: number,
  projectInterface: ProjectInterface | null,
  telemetryConsent: TelemetryConsentRecord | undefined,
): boolean {
  if (setupVersion < SETUP_VERSION_NOTICE) return true;
  if (setupVersion < SETUP_VERSION) {
    if (!projectInterface) return false;
    if (hasValidTelemetryConsent(telemetryConsent)) return false;
    return isTauri() && !isTelemetryBlockedByBuild(projectInterface);
  }
  return false;
}

type LoadingState = 'loading' | 'success' | 'error';

export function useAppBindings() {
  const [loadingState, setLoadingState] = useState<LoadingState>('loading');
  const { t } = useTranslation();
  const selection = useAppStore(
    useShallow((state) => ({
      setProjectInterface: state.setProjectInterface,
      setInterfaceTranslations: state.setInterfaceTranslations,
      setBasePath: state.setBasePath,
      setDataPath: state.setDataPath,
      setBackendOS: state.setBackendOS,
      setConfigPersistenceReady: state.setConfigPersistenceReady,
      basePath: state.basePath,
      importConfig: state.importConfig,
      setLockedSecretStatus: state.setLockedSecretStatus,
      createInstance: state.createInstance,
      theme: state.theme,
      interfaceMotionEnabled: state.interfaceMotionEnabled,
      currentPage: state.currentPage,
      setCurrentPage: state.setCurrentPage,
      projectInterface: state.projectInterface,
      interfaceTranslations: state.interfaceTranslations,
      language: state.language,
      sidePanelExpanded: state.sidePanelExpanded,
      setWindowSizeStore: state.setWindowSize,
      setWindowPositionStore: state.setWindowPosition,
      setUpdateInfo: state.setUpdateInfo,
      restoreBackendStates: state.restoreBackendStates,
      setDownloadStatus: state.setDownloadStatus,
      setDownloadSavePath: state.setDownloadSavePath,
      setJustUpdatedInfo: state.setJustUpdatedInfo,
      setShowInstallConfirmModal: state.setShowInstallConfirmModal,
      showInstallConfirmModal: state.showInstallConfirmModal,
      installStatus: state.installStatus,
      showAddTaskPanel: state.showAddTaskPanel,
      setShowAddTaskPanel: state.setShowAddTaskPanel,
      rightPanelWidth: state.rightPanelWidth,
      rightPanelCollapsed: state.rightPanelCollapsed,
      setRightPanelWidth: state.setRightPanelWidth,
      setRightPanelCollapsed: state.setRightPanelCollapsed,
      onboardingCompleted: state.onboardingCompleted,
      setupVersion: state.setupVersion,
      telemetryConsent: state.telemetryConsent,
      backgroundImage: state.backgroundImage,
    })),
  );
  return { ...selection, loadingState, setLoadingState, t };
}

export type AppBindings = ReturnType<typeof useAppBindings>;
