import { useState } from 'react';
import { useAppStore } from '@/stores/appStore';
import { useTranslation } from 'react-i18next';
import { useShallow } from 'zustand/react/shallow';

/** Keep in step with SETUP_VERSION in FirstRunSetup, which stays lazily loaded. */
export const SETUP_VERSION = 2;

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
      consentRecord: state.consentRecord,
      backgroundImage: state.backgroundImage,
    })),
  );
  return { ...selection, loadingState, setLoadingState, t };
}

export type AppBindings = ReturnType<typeof useAppBindings>;
