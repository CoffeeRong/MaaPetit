import { useSettingMatch } from '@/components/settings/settingFilter';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { useAppStore } from '@/stores/appStore';
import { useShallow } from 'zustand/react/shallow';
import { isTelemetryBlockedByBuild } from '@/services/telemetryService';
import { isTauri, isWindowsOS } from '@/utils/paths';
import { SwitchButton } from '@/components/FormControls';
import { HelpTip } from '@/components/ui/HelpTip';
import { TaskSettingsSection } from '@/components/settings/game/TaskSettingsSection';

export function PrivacySection() {
  const show = useSettingMatch();
  const { t } = useTranslation();
  const {
    backendOS,
    fishingOverlay,
    setFishingOverlay,
    debugOverlay,
    setDebugOverlay,
    minimapSettings,
    updateMinimapSettings,
    helpImproveSoftware,
    helpImproveUsageTelemetry,
    helpImproveCoastalSamples,
    setHelpImproveSoftware,
    setHelpImproveUsageTelemetry,
    setHelpImproveCoastalSamples,
    setAllHelpImprove,
    projectInterface,
  } = useAppStore(
    useShallow((state) => ({
      backendOS: state.backendOS,
      fishingOverlay: state.fishingOverlay,
      setFishingOverlay: state.setFishingOverlay,
      debugOverlay: state.debugOverlay,
      setDebugOverlay: state.setDebugOverlay,
      minimapSettings: state.minimapSettings,
      updateMinimapSettings: state.updateMinimapSettings,
      helpImproveSoftware: state.helpImproveSoftware,
      helpImproveUsageTelemetry: state.helpImproveUsageTelemetry,
      helpImproveCoastalSamples: state.helpImproveCoastalSamples,
      setHelpImproveSoftware: state.setHelpImproveSoftware,
      setHelpImproveUsageTelemetry: state.setHelpImproveUsageTelemetry,
      setHelpImproveCoastalSamples: state.setHelpImproveCoastalSamples,
      setAllHelpImprove: state.setAllHelpImprove,
      projectInterface: state.projectInterface,
    })),
  );

  const tauriRuntime = isTauri();
  const windowsHost = isWindowsOS(backendOS);
  const telemetryBlocked = isTelemetryBlockedByBuild(projectInterface);
  const anyTelemetryEnabled =
    !telemetryBlocked &&
    (helpImproveSoftware || helpImproveUsageTelemetry || helpImproveCoastalSamples);

  const showScreenPrivacy =
    windowsHost &&
    show(
      'settings.cards.screenPrivacy',
      'TaskUidMask',
      'settings.overlayAntiCapture',
      'settings.debugOverlayAntiCapture',
      'minimap.captureProtection',
    );

  return (
    <section id="section-privacy" className="space-y-4">
      <h2 className="text-base font-bold text-text-primary">{t('settings.nav.privacy')}</h2>

      {/* 直播与录屏画面保护（UID 遮挡 + 悬浮窗防截屏） */}
      {windowsHost && (
        <div hidden={!showScreenPrivacy} id="card-screen-privacy" className="mp-card">
          <div className="mp-card-head">
            <h3 className="mp-card-title">{t('settings.cards.screenPrivacy')}</h3>
          </div>
          {/* UID 遮挡是后端配置，局域网 WebUI 也可控制，因此不放进仅桌面端遮罩 */}
          <div className="empty:hidden">
            <TaskSettingsSection
              sectionNames={['uid_cover']}
              embedded
              cardKey="settings.cards.screenPrivacy"
            />
          </div>
          {tauriRuntime && (
            <>
              <div
                hidden={!show('settings.cards.screenPrivacy', 'settings.overlayAntiCapture')}
                className="mp-set-row"
              >
                <div className="mp-set-row-left">
                  <div className="mp-set-row-label">
                    <span>{t('settings.overlayAntiCapture')}</span>
                    <HelpTip alwaysVisible content={t('settings.overlayAntiCaptureHint')} />
                  </div>
                </div>
                <div className="mp-set-row-right">
                  <SwitchButton
                    ariaLabel={t('settings.overlayAntiCapture')}
                    value={Boolean(fishingOverlay?.antiCapture)}
                    onChange={(v) => setFishingOverlay({ antiCapture: v })}
                  />
                </div>
              </div>

              <div
                hidden={!show('settings.cards.screenPrivacy', 'settings.debugOverlayAntiCapture')}
                className="mp-set-row"
              >
                <div className="mp-set-row-left">
                  <div className="mp-set-row-label">
                    <span>{t('settings.debugOverlayAntiCapture')}</span>
                    <HelpTip alwaysVisible content={t('settings.debugOverlayAntiCaptureHint')} />
                  </div>
                </div>
                <div className="mp-set-row-right">
                  <SwitchButton
                    ariaLabel={t('settings.debugOverlayAntiCapture')}
                    value={Boolean(debugOverlay?.antiCapture)}
                    onChange={(v) => setDebugOverlay({ antiCapture: v })}
                  />
                </div>
              </div>
              <div hidden={!show('settings.cards.screenPrivacy', 'minimap.captureProtection')} className="mp-set-row">
                <div className="mp-set-row-left">
                  <div className="mp-set-row-label">
                    <span>{t('minimap.captureProtection')}</span>
                    <HelpTip alwaysVisible content={t('minimap.captureProtectionHint')} />
                  </div>
                  {minimapSettings.windowMode === 'windowed' && (
                    <p className="text-xs text-text-secondary">{t('minimap.captureAlwaysAllowedWindowed')}</p>
                  )}
                </div>
                <div className="mp-set-row-right">
                  <SwitchButton
                    ariaLabel={t('minimap.captureProtection')}
                    value={!minimapSettings.allowCapture}
                    onChange={(protect) => updateMinimapSettings({ allowCapture: !protect })}
                  />
                </div>
              </div>
            </>
          )}
        </div>
      )}

      {/* 帮助改进软件（支持一键关闭全部，也可分项独立开关） */}
      <div
        id="card-telemetry"
        hidden={
          !show(
            'settings.helpImproveSoftware',
            'settings.helpImproveDiagnostics',
            'settings.helpImproveUsageTelemetry',
            'settings.helpImproveCoastalSamples',
          )
        }
        className="mp-card"
      >
        <div className="mp-card-head flex items-center justify-between gap-3">
          <div className="inline-flex items-center gap-1 min-w-0">
            <h3 className="mp-card-title">{t('settings.helpImproveSoftware')}</h3>
            <HelpTip
              alwaysVisible
              content={
                telemetryBlocked
                  ? t('settings.helpImproveSoftwareDisabledHint')
                  : t('settings.helpImproveCardHint')
              }
            />
          </div>
          {!telemetryBlocked && (
            <button
              type="button"
              onClick={() => setAllHelpImprove(!anyTelemetryEnabled)}
              className={clsx(
                'mp-btn mp-btn-sm shrink-0',
                anyTelemetryEnabled
                  ? 'mp-btn-ghost text-text-secondary hover:text-error'
                  : 'mp-btn-ghost text-accent',
              )}
            >
              {anyTelemetryEnabled
                ? t('settings.helpImproveDisableAll')
                : t('settings.helpImproveEnableAll')}
            </button>
          )}
        </div>

        <div
          hidden={!show('settings.helpImproveSoftware', 'settings.helpImproveDiagnostics')}
          className="mp-set-row"
        >
          <div className="mp-set-row-left">
            <div className="mp-set-row-label">
              <span>{t('settings.helpImproveDiagnostics')}</span>
            </div>
            <p className="text-xs text-text-muted mt-0.5 leading-relaxed">
              {t('settings.helpImproveDiagnosticsHint')}
            </p>
          </div>
          <div className="mp-set-row-right">
            <SwitchButton
              ariaLabel={t('settings.helpImproveDiagnostics')}
              value={telemetryBlocked ? false : helpImproveSoftware}
              disabled={telemetryBlocked}
              onChange={(v) => setHelpImproveSoftware(v)}
            />
          </div>
        </div>

        <div
          hidden={!show('settings.helpImproveSoftware', 'settings.helpImproveUsageTelemetry')}
          className="mp-set-row"
        >
          <div className="mp-set-row-left">
            <div className="mp-set-row-label">
              <span>{t('settings.helpImproveUsageTelemetry')}</span>
            </div>
            <p className="text-xs text-text-muted mt-0.5 leading-relaxed">
              {t('settings.helpImproveUsageTelemetryHint')}
            </p>
          </div>
          <div className="mp-set-row-right">
            <SwitchButton
              ariaLabel={t('settings.helpImproveUsageTelemetry')}
              value={telemetryBlocked ? false : helpImproveUsageTelemetry}
              disabled={telemetryBlocked}
              onChange={(v) => setHelpImproveUsageTelemetry(v)}
            />
          </div>
        </div>

        <div
          hidden={!show('settings.helpImproveSoftware', 'settings.helpImproveCoastalSamples')}
          className="mp-set-row"
        >
          <div className="mp-set-row-left">
            <div className="mp-set-row-label">
              <span>{t('settings.helpImproveCoastalSamples')}</span>
            </div>
            <p className="text-xs text-text-muted mt-0.5 leading-relaxed">
              {t('settings.helpImproveCoastalSamplesHint')}
            </p>
          </div>
          <div className="mp-set-row-right">
            <SwitchButton
              ariaLabel={t('settings.helpImproveCoastalSamples')}
              value={telemetryBlocked ? false : helpImproveCoastalSamples}
              disabled={telemetryBlocked}
              onChange={(v) => setHelpImproveCoastalSamples(v)}
            />
          </div>
        </div>
      </div>
    </section>
  );
}
