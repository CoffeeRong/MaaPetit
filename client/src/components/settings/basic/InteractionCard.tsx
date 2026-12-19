import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { useAppStore } from '@/stores/appStore';
import { useShallow } from 'zustand/react/shallow';
import { defaultAddTaskPanelHeight, defaultWindowSize } from '@/types/config';
import { isTauri } from '@/utils/paths';
import { SwitchButton } from '@/components/FormControls';
import { HelpTip } from '@/components/ui/HelpTip';

export function InteractionCard() {
  const { t } = useTranslation();
  const {
    showOptionPreview,
    setShowOptionPreview,
    confirmBeforeDelete,
    setConfirmBeforeDelete,
    interfaceMotionEnabled,
    setInterfaceMotionEnabled,
    setRightPanelWidth,
    setRightPanelCollapsed,
    setAddTaskPanelHeight,
  } = useAppStore(
    useShallow((state) => ({
      showOptionPreview: state.showOptionPreview,
      setShowOptionPreview: state.setShowOptionPreview,
      confirmBeforeDelete: state.confirmBeforeDelete,
      setConfirmBeforeDelete: state.setConfirmBeforeDelete,
      interfaceMotionEnabled: state.interfaceMotionEnabled,
      setInterfaceMotionEnabled: state.setInterfaceMotionEnabled,
      setRightPanelWidth: state.setRightPanelWidth,
      setRightPanelCollapsed: state.setRightPanelCollapsed,
      setAddTaskPanelHeight: state.setAddTaskPanelHeight,
    })),
  );
  const handleResetWindowLayout = useCallback(async () => {
    if (!isTauri()) return;

    try {
      const { getCurrentWindow } = await import('@tauri-apps/api/window');
      const { LogicalSize } = await import('@tauri-apps/api/dpi');
      const currentWindow = getCurrentWindow();

      await currentWindow.setSize(
        new LogicalSize(defaultWindowSize.width, defaultWindowSize.height),
      );

      await currentWindow.center();
      useAppStore.getState().setWindowPosition(undefined);

      setRightPanelWidth(320);
      setRightPanelCollapsed(false);
      setAddTaskPanelHeight(defaultAddTaskPanelHeight);
    } catch {
      // ignore
    }
  }, [setRightPanelWidth, setRightPanelCollapsed, setAddTaskPanelHeight]);

  return (
    <div id="card-interaction" className="mp-card">
      <div className="mp-card-head">
        <h3 className="mp-card-title">{t('settings.cards.uiInteraction')}</h3>
      </div>
      <div className="mp-set-row">
        <div className="mp-set-row-left">
          <div className="mp-set-row-label">
            <span>{t('settings.interfaceMotionEnabled')}</span>
            <HelpTip alwaysVisible content={t('settings.interfaceMotionEnabledHint')} />
          </div>
        </div>
        <div className="mp-set-row-right">
          <SwitchButton
            value={interfaceMotionEnabled}
            onChange={setInterfaceMotionEnabled}
            ariaLabel={t('settings.interfaceMotionEnabled')}
          />
        </div>
      </div>

      <div className="mp-set-row border-t border-border">
        <div className="mp-set-row-left">
          <div className="mp-set-row-label">
            <span>{t('settings.showOptionPreview')}</span>
            <HelpTip alwaysVisible content={t('settings.showOptionPreviewHint')} />
          </div>
        </div>
        <div className="mp-set-row-right">
          <SwitchButton value={showOptionPreview} onChange={(v) => setShowOptionPreview(v)} />
        </div>
      </div>

      <div className="mp-set-row">
        <div className="mp-set-row-left">
          <div className="mp-set-row-label">
            <span>{t('settings.confirmBeforeDelete')}</span>
            <HelpTip alwaysVisible content={t('settings.confirmBeforeDeleteHint')} />
          </div>
        </div>
        <div className="mp-set-row-right">
          <SwitchButton value={confirmBeforeDelete} onChange={(v) => setConfirmBeforeDelete(v)} />
        </div>
      </div>

      {/* 重置窗口布局 */}
      {isTauri() && (
        <div className="mp-set-row">
          <div className="mp-set-row-left">
            <div className="mp-set-row-label">
              <span>{t('settings.resetWindowLayout')}</span>
              <HelpTip alwaysVisible content={t('settings.resetWindowLayoutHint')} />
            </div>
          </div>
          <div className="mp-set-row-right">
            <button type="button" onClick={handleResetWindowLayout} className="mp-btn mp-btn-sm">
              {t('settings.resetWindowLayout')}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
