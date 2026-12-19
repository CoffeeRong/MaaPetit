import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { useAppStore } from '@/stores/appStore';
import { useShallow } from 'zustand/react/shallow';
import { isWindowsOS } from '@/utils/paths';
import { SwitchButton } from '@/components/FormControls';
import { HelpTip } from '@/components/ui/HelpTip';
import { TaskSettingsSection } from './TaskSettingsSection';

export function GameEngineSection() {
  const { t } = useTranslation();
  const {
    releaseWindowWhenIdle,
    setReleaseWindowWhenIdle,
    hdrCaptureMode,
    hdrBrightness,
    setHdrCaptureMode,
    setHdrBrightness,
    backendOS,
    tcpCompatMode,
    setTcpCompatMode,
  } = useAppStore(
    useShallow((state) => ({
      releaseWindowWhenIdle: state.releaseWindowWhenIdle,
      setReleaseWindowWhenIdle: state.setReleaseWindowWhenIdle,
      hdrCaptureMode: state.hdrCaptureMode,
      hdrBrightness: state.hdrBrightness,
      setHdrCaptureMode: state.setHdrCaptureMode,
      setHdrBrightness: state.setHdrBrightness,
      backendOS: state.backendOS,
      tcpCompatMode: state.tcpCompatMode,
      setTcpCompatMode: state.setTcpCompatMode,
    })),
  );
  return (
    <section id="section-game-engine" className="space-y-4">
      <h2 className="text-base font-bold text-text-primary">{t('settings.nav.gameEngine')}</h2>
      <div className="mp-card">
        <div className="mp-card-head">
          <h3 className="mp-card-title">{t('settings.cards.displayAndCapture')}</h3>
        </div>
        <TaskSettingsSection
          sectionNames={['game_engine']}
          includeOption={(key) => key === 'GameDisplayProfile'}
          embedded
        />
        {/* HDR 截取与色调映射只在 Windows WGC 采集链路上存在，
              非 Windows 平台显示这两个开关只会让人以为打开了什么。 */}
        {isWindowsOS(backendOS) && (
          <>
            <div className="mp-set-row">
              <div className="mp-set-row-left">
                <div className="mp-set-row-label">
                  <span>{t('settings.hdrCapture')}</span>
                  <HelpTip
                    alwaysVisible
                    content={`${t('settings.hdrCaptureHint')} ${t('settings.hdrModeReconnectHint')}`}
                  />
                </div>
              </div>
              <div className="mp-set-row-right">
                <div className="mp-segmented" role="group" aria-label={t('settings.hdrCapture')}>
                  {(
                    [
                      { value: 'auto', label: t('settings.hdrModeAuto') },
                      { value: 'force', label: t('settings.hdrModeForce') },
                      { value: 'off', label: t('settings.hdrModeOff') },
                    ] as const
                  ).map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      aria-pressed={hdrCaptureMode === opt.value}
                      onClick={() => setHdrCaptureMode(opt.value)}
                      className={clsx(
                        'mp-segmented-item',
                        hdrCaptureMode === opt.value && 'is-active',
                      )}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className={clsx('mp-set-row', hdrCaptureMode === 'off' && 'opacity-50')}>
              <div className="mp-set-row-left">
                <label htmlFor="hdr-brightness-slider" className="mp-set-row-label">
                  <span>{t('settings.hdrBrightness')}</span>
                  <HelpTip alwaysVisible content={t('settings.hdrBrightnessHint')} />
                </label>
              </div>
              <div className="mp-set-row-right">
                <input
                  id="hdr-brightness-slider"
                  type="range"
                  min={50}
                  max={150}
                  step={5}
                  value={hdrBrightness}
                  disabled={hdrCaptureMode === 'off'}
                  onChange={(e) => setHdrBrightness(Number(e.target.value))}
                  className="w-[150px] accent-accent cursor-pointer disabled:cursor-not-allowed"
                />
                <span className="w-10 text-right text-xs font-mono font-semibold text-text-secondary tabular-nums">
                  {hdrBrightness}%
                </span>
                <button
                  type="button"
                  disabled={hdrCaptureMode === 'off' || hdrBrightness === 100}
                  onClick={() => setHdrBrightness(100)}
                  className="mp-btn mp-btn-sm mp-btn-ghost disabled:opacity-40"
                >
                  {t('common.reset')}
                </button>
              </div>
            </div>
          </>
        )}
        {/* 截图捕获导致掉帧的问题只在 Windows 上出现 */}
        {isWindowsOS(backendOS) && (
          <div className="mp-set-row">
            <div className="mp-set-row-left">
              <div className="mp-set-row-label">
                <span>{t('settings.releaseWindowWhenIdle')}</span>
                <HelpTip alwaysVisible content={t('settings.releaseWindowWhenIdleHint')} />
              </div>
            </div>
            <div className="mp-set-row-right">
              <SwitchButton
                value={releaseWindowWhenIdle}
                onChange={(v) => setReleaseWindowWhenIdle(v)}
              />
            </div>
          </div>
        )}
      </div>
      <TaskSettingsSection sectionNames={['macos_host']} />
      <div className="mp-card">
        <div className="mp-card-head">
          <h3 className="mp-card-title">{t('settings.cards.engineAndCompat')}</h3>
        </div>
        <TaskSettingsSection
          sectionNames={['game_engine']}
          includeOption={(key) => key !== 'GameDisplayProfile'}
          embedded
        />
        <div className="mp-set-row">
          <div className="mp-set-row-left">
            <div className="mp-set-row-label">
              <span>{t('debug.tcpCompatMode')}</span>
              <HelpTip alwaysVisible content={t('debug.tcpCompatModeHint')} />
            </div>
          </div>
          <div className="mp-set-row-right">
            <SwitchButton value={tcpCompatMode} onChange={(v) => setTcpCompatMode(v)} />
          </div>
        </div>
      </div>
    </section>
  );
}
