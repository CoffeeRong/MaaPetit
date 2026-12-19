import { Slider } from '@/components/ui/Slider';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useAppStore } from '@/stores/appStore';
import { useShallow } from 'zustand/react/shallow';
import { isTauri } from '@/utils/paths';
import { SwitchButton } from '@/components/FormControls';
import { HelpTip } from '@/components/ui/HelpTip';
import { RotateCcw } from 'lucide-react';
import { invoke } from '@tauri-apps/api/core';
import { maaService } from '@/services/maaService';
import { TaskVideoSettings } from '../TaskVideoSettings';
import type { DebugOverlayPosition } from '@/types/config';
import { DirectoryButton } from './DirectoryButton';
const DEBUG_OVERLAY_POSITIONS: readonly DebugOverlayPosition[] = [
  'top-left',
  'top-center',
  'top-right',
  'bottom-left',
  'bottom-center',
  'bottom-right',
];

export function DebugSection() {
  const { t } = useTranslation();
  const {
    projectInterface,
    backendOS,
    devMode,
    setDevMode,
    debugOverlay,
    setDebugOverlay,
    saveDraw,
    setSaveDraw,
    backendArch,
  } = useAppStore(
    useShallow((state) => ({
      projectInterface: state.projectInterface,
      backendOS: state.backendOS,
      devMode: state.devMode,
      setDevMode: state.setDevMode,
      debugOverlay: state.debugOverlay,
      setDebugOverlay: state.setDebugOverlay,
      saveDraw: state.saveDraw,
      setSaveDraw: state.setSaveDraw,
      backendArch: state.backendArch,
    })),
  );
  const [mxuVersion, setMxuVersion] = useState<string | null>(null);
  const [maafwVersion, setMaafwVersion] = useState<string | null>(null);
  const [exeDir, setExeDir] = useState<string | null>(null);
  const [cwd, setCwd] = useState<string | null>(null);
  const [webview2Dir, setWebview2Dir] = useState<{ path: string; system: boolean } | null>(null);
  const [systemInfo, setSystemInfo] = useState<{
    os: string;
    osVersion: string;
    arch: string;
    tauriVersion: string;
  } | null>(null);

  const version = projectInterface?.version || '0.1.0';

  useEffect(() => {
    const loadVersions = async () => {
      if (isTauri()) {
        try {
          const { getVersion } = await import('@tauri-apps/api/app');
          setMxuVersion(await getVersion());
        } catch {
          setMxuVersion(__MXU_VERSION__ || null);
        }
      } else {
        setMxuVersion(__MXU_VERSION__ || null);
      }

      try {
        setMaafwVersion(await maaService.getVersion());
      } catch {
        setMaafwVersion(null);
      }

      if (isTauri()) {
        try {
          const [exeDirResult, cwdResult, sysInfo, webview2DirResult] = await Promise.all([
            invoke<string>('get_exe_dir'),
            invoke<string>('get_cwd'),
            invoke<{ os: string; os_version: string; arch: string; tauri_version: string }>(
              'get_system_info',
            ),
            invoke<{ path: string; system: boolean }>('get_webview2_dir'),
          ]);
          setExeDir(exeDirResult);
          setCwd(cwdResult);
          setWebview2Dir(webview2DirResult);
          setSystemInfo({
            os: sysInfo.os,
            osVersion: sysInfo.os_version,
            arch: sysInfo.arch,
            tauriVersion: sysInfo.tauri_version,
          });
        } catch {
          setExeDir(null);
          setCwd(null);
          setSystemInfo(null);
        }
      } else if (backendOS) {
        setSystemInfo({
          os: backendOS,
          osVersion: '',
          arch: backendArch || '',
          tauriVersion: '',
        });
      }
    };

    void loadVersions();
  }, [backendArch, backendOS]);

  const tauriRuntime = isTauri();

  return (
    <section id="section-debug" className="space-y-4">
      <h2 className="text-base font-bold text-text-primary">{t('settings.nav.debug')}</h2>
      <div className="mp-card">
        <div className="mp-card-head">
          <h3 className="mp-card-title">{t('settings.cards.devSwitches')}</h3>
        </div>
        <div className="mp-set-row">
          <div className="mp-set-row-left">
            <div className="mp-set-row-label">
              <span>{t('debug.devMode')}</span>
              <HelpTip alwaysVisible content={t('debug.devModeHint')} />
            </div>
          </div>
          <div className="mp-set-row-right">
            <SwitchButton value={devMode} onChange={(v) => setDevMode(v)} />
          </div>
        </div>
        <div className="mp-set-row">
          <div className="mp-set-row-left">
            <div className="mp-set-row-label">
              <span>{t('debug.saveDraw')}</span>
              <HelpTip alwaysVisible content={t('debug.saveDrawHint')} />
            </div>
          </div>
          <div className="mp-set-row-right">
            <SwitchButton value={saveDraw} onChange={(v) => setSaveDraw(v)} />
          </div>
        </div>
        <TaskVideoSettings devMode={devMode} />
      </div>
      {/* 独立调试信息悬浮窗（桌面端专属；仅 Windows 支持） */}
      {isTauri() && backendOS === 'windows' && (
        <div className="mp-card">
          <div className="mp-set-row">
            <div className="mp-set-row-left">
              <div className="mp-set-row-label">
                <span>{t('debug.debugOverlayTitle')}</span>
                <HelpTip alwaysVisible content={t('debug.debugOverlayHint')} />
              </div>
            </div>
            <div className="mp-set-row-right">
              <SwitchButton
                value={debugOverlay.enabled}
                onChange={(v) => setDebugOverlay({ enabled: v })}
              />
            </div>
          </div>
          {debugOverlay.enabled && (
            <div className="px-4 py-4 border-t border-border bg-bg-canvas space-y-4 text-xs">
              <div className="flex items-center justify-between gap-3 text-xs">
                <div className="flex items-center gap-1.5">
                  <span className="font-semibold text-text-primary">
                    {t('settings.overlayAntiCapture')}
                  </span>
                  <HelpTip alwaysVisible content={t('settings.overlayAntiCaptureHint')} />
                </div>
                <SwitchButton
                  ariaLabel={t('settings.overlayAntiCapture')}
                  value={debugOverlay.antiCapture}
                  onChange={(v) => setDebugOverlay({ antiCapture: v })}
                />
              </div>

              {/* 显示时机 */}
              <div className="flex flex-wrap items-center justify-between gap-3">
                <span className="font-semibold text-text-primary">
                  {t('debug.debugOverlayShowMode')}
                </span>
                <div className="mp-segmented">
                  {(['always', 'whenRunning'] as const).map((mode) => (
                    <button
                      key={mode}
                      type="button"
                      onClick={() => setDebugOverlay({ showMode: mode })}
                      className={`mp-segmented-item ${
                        debugOverlay.showMode === mode ? 'is-active' : ''
                      }`}
                    >
                      {mode === 'always'
                        ? t('debug.debugOverlayShowAlways')
                        : t('debug.debugOverlayShowWhenRunning')}
                    </button>
                  ))}
                </div>
              </div>

              {/* 停靠位置 */}
              <div className="pt-3 border-t border-border space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-text-primary">
                    {t('debug.debugOverlayPosition')}
                  </span>
                  {debugOverlay.position === 'custom' && (
                    <button
                      type="button"
                      onClick={() =>
                        setDebugOverlay({
                          position: 'top-left',
                          customX: undefined,
                          customY: undefined,
                        })
                      }
                      className="mp-btn mp-btn-sm mp-btn-ghost inline-flex items-center gap-1"
                    >
                      <RotateCcw className="w-3 h-3" />
                      {t('debug.debugOverlayResetPos')}
                    </button>
                  )}
                </div>
                <div className="grid grid-cols-3 gap-2">
                  {DEBUG_OVERLAY_POSITIONS.map((pos) => (
                    <button
                      key={pos}
                      type="button"
                      onClick={() =>
                        setDebugOverlay({
                          position: pos,
                          customX: undefined,
                          customY: undefined,
                        })
                      }
                      className={`px-2.5 py-1.5 text-xs font-medium rounded-md border text-center transition-colors ${
                        debugOverlay.position === pos
                          ? 'bg-[var(--mp-selected-bg)] border-accent text-accent font-semibold'
                          : 'bg-bg-elevated border-border text-text-secondary hover:bg-bg-hover hover:text-text-primary'
                      }`}
                    >
                      {t(`debug.debugOverlayPos.${pos}`)}
                    </button>
                  ))}
                </div>
                {debugOverlay.position === 'custom' && (
                  <p className="text-caption text-text-muted">
                    {t('debug.debugOverlayCustomPos', {
                      x: debugOverlay.customX ?? 0,
                      y: debugOverlay.customY ?? 0,
                    })}
                  </p>
                )}
              </div>

              {/* 背景不透明度 */}
              <div className="pt-3 border-t border-border flex items-center justify-between gap-3">
                <span className="font-semibold text-text-primary">
                  {t('debug.debugOverlayOpacity')}
                </span>
                <div className="flex items-center gap-2 w-44">
                  <Slider
                    label={t('debug.debugOverlayOpacity')}
                    min={35}
                    max={100}
                    step={1}
                    percent
                    value={debugOverlay.opacity}
                    onChange={next => setDebugOverlay({ opacity: next })}
                    className="flex-1"
                  />
                  <span className="font-mono text-text-primary w-9 text-right">
                    {debugOverlay.opacity}%
                  </span>
                </div>
              </div>

              {/* 显示 detail 详细调试日志 */}
              <div className="pt-3 border-t border-border flex items-center justify-between gap-3">
                <div className="flex items-center gap-1.5">
                  <span className="font-semibold text-text-primary">
                    {t('debug.debugOverlayShowDetail')}
                  </span>
                  <HelpTip alwaysVisible content={t('debug.debugOverlayShowDetailHint')} />
                </div>
                <SwitchButton
                  value={debugOverlay.showDetailLogs}
                  onChange={(v) => setDebugOverlay({ showDetailLogs: v })}
                />
              </div>

              {/* 锁定鼠标穿透 */}
              <div className="pt-3 border-t border-border flex items-center justify-between gap-3">
                <div className="flex items-center gap-1.5">
                  <span className="font-semibold text-text-primary">
                    {t('debug.debugOverlayLock')}
                  </span>
                  <HelpTip alwaysVisible content={t('debug.debugOverlayLockHint')} />
                </div>
                <SwitchButton
                  value={debugOverlay.clickThroughLocked}
                  onChange={(v) => setDebugOverlay({ clickThroughLocked: v })}
                />
              </div>
            </div>
          )}
        </div>
      )}

      {/* 版本、系统与路径信息 */}
      <div className="mp-card">
        <div className="mp-card-head">
          <h3 className="mp-card-title">{t('settings.cards.envDiagnostics')}</h3>
          {tauriRuntime && (
            <div className="flex items-center gap-2">
              <DirectoryButton kind="config" />
              <DirectoryButton kind="logs" />
            </div>
          )}
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 text-xs">
          <div className="px-4 py-2 border-b sm:border-r border-border flex items-center justify-between gap-3 min-w-0">
            <span className="text-text-muted shrink-0">
              {t('debug.appVersion', { name: projectInterface?.name || 'MaaPetit' })}
            </span>
            <span className="font-mono text-text-primary truncate">{version}</span>
          </div>
          <div className="px-4 py-2 border-b border-border flex items-center justify-between gap-3 min-w-0">
            <span className="text-text-muted shrink-0">{t('debug.maafwVersion')}</span>
            <span className="font-mono text-text-primary truncate">{maafwVersion || '—'}</span>
          </div>
          <div className="px-4 py-2 border-b sm:border-r border-border flex items-center justify-between gap-3 min-w-0">
            <span className="text-text-muted shrink-0">{t('debug.mxuVersion')}</span>
            <span className="font-mono text-text-primary truncate">{mxuVersion || '—'}</span>
          </div>
          <div className="px-4 py-2 border-b border-border flex items-center justify-between gap-3 min-w-0">
            <span className="text-text-muted shrink-0">{t('debug.tauriVersion')}</span>
            <span className="font-mono text-text-primary truncate">
              {systemInfo?.tauriVersion || '—'}
            </span>
          </div>
          <div className="px-4 py-2 border-b sm:border-r border-border flex items-center justify-between gap-3 min-w-0">
            <span className="text-text-muted shrink-0">{t('debug.runtimeEnv')}</span>
            <span className="text-text-primary truncate">
              {tauriRuntime ? t('debug.envTauri') : t('debug.envBrowser')}
            </span>
          </div>
          <div className="px-4 py-2 border-b border-border flex items-center justify-between gap-3 min-w-0">
            <span className="text-text-muted shrink-0">{t('debug.systemInfo')}</span>
            <span className="font-mono text-text-primary truncate">
              {systemInfo
                ? `${systemInfo.osVersion || systemInfo.os} ${systemInfo.arch}`.trim()
                : '—'}
            </span>
          </div>
          {tauriRuntime && (
            <>
              <div className="px-4 py-2 border-b sm:border-r border-border flex items-center justify-between gap-3 min-w-0">
                <span className="text-text-muted shrink-0">{t('debug.cwdLabel')}</span>
                <span className="font-mono text-text-primary truncate" data-mp-tooltip={cwd || ''}>
                  {cwd || '—'}
                </span>
              </div>
              <div className="px-4 py-2 border-b border-border flex items-center justify-between gap-3 min-w-0">
                <span className="text-text-muted shrink-0">{t('debug.exeDirLabel')}</span>
                <span className="font-mono text-text-primary truncate" data-mp-tooltip={exeDir || ''}>
                  {exeDir || '—'}
                </span>
              </div>
              <div className="px-4 py-2 sm:col-span-2 flex items-center justify-between gap-3 min-w-0">
                <span className="text-text-muted shrink-0">{t('debug.webview2DirLabel')}</span>
                <span className="font-mono text-text-primary truncate">
                  {webview2Dir
                    ? webview2Dir.system
                      ? t('debug.webview2System')
                      : webview2Dir.path
                    : '—'}
                </span>
              </div>
            </>
          )}
        </div>
      </div>
    </section>
  );
}
