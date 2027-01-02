import { useSettingMatch } from '@/features/settings/settingFilter';
import { useTranslation } from 'react-i18next';
import { useAppStore } from '@/stores/appStore';
import { useShallow } from 'zustand/react/shallow';
import { isTelemetryBlockedByBuild } from '@/stores/telemetrySwitch';
import { isTauri, isWindowsOS } from '@/utils/paths';
import { SwitchButton } from '@/components/ui/FormControls';
import { HelpTip } from '@/components/ui/HelpTip';
import { TaskSettingsSection } from '@/features/settings/game/TaskSettingsSection';

export function PrivacySection() {
  const show = useSettingMatch();
  const { t } = useTranslation();
  const {
    backendOS,
    fishingOverlay,
    setFishingOverlay,
    debugOverlay,
    setDebugOverlay,
    helpImproveSoftware,
    helpImproveUsageTelemetry,
    helpImproveCoastalSamples,
    setHelpImproveSoftware,
    setHelpImproveUsageTelemetry,
    setHelpImproveCoastalSamples,
    disableAllHelpImprove,
    projectInterface,
  } = useAppStore(
    useShallow((state) => ({
      backendOS: state.backendOS,
      fishingOverlay: state.fishingOverlay,
      setFishingOverlay: state.setFishingOverlay,
      debugOverlay: state.debugOverlay,
      setDebugOverlay: state.setDebugOverlay,
      helpImproveSoftware: state.helpImproveSoftware,
      helpImproveUsageTelemetry: state.helpImproveUsageTelemetry,
      helpImproveCoastalSamples: state.helpImproveCoastalSamples,
      setHelpImproveSoftware: state.setHelpImproveSoftware,
      setHelpImproveUsageTelemetry: state.setHelpImproveUsageTelemetry,
      setHelpImproveCoastalSamples: state.setHelpImproveCoastalSamples,
      disableAllHelpImprove: state.disableAllHelpImprove,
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
            </>
          )}
        </div>
      )}

      {/* 帮助改进软件（仅桌面端可用，支持一键关闭全部，也可分项独立开关） */}
      {tauriRuntime && (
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
          {!telemetryBlocked && anyTelemetryEnabled && (
            <button
              type="button"
              onClick={disableAllHelpImprove}
              className="mp-btn mp-btn-sm mp-btn-ghost shrink-0 text-text-secondary hover:text-error"
            >
              {t('settings.helpImproveDisableAll')}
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
      )}
    </section>
  );
}
