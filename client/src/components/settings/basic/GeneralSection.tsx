import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertCircle } from 'lucide-react';
import clsx from 'clsx';
import { useAppStore } from '@/stores/appStore';
import { useShallow } from 'zustand/react/shallow';
import { isTauri } from '@/utils/paths';
import { SwitchButton } from '@/components/FormControls';
import { HelpTip } from '@/components/ui/HelpTip';
import { SelectDropdown } from '@/components/ui/SelectDropdown';
import { AggregatorSection } from './AggregatorSection';

export function GeneralSection() {
  const { t } = useTranslation();
  const {
    multiAccountStats,
    setMultiAccountStats,
    minimizeToTray,
    setMinimizeToTray,
    instances,
    autoStartInstanceId,
    setAutoStartInstanceId,
    autoRunOnLaunch,
    setAutoRunOnLaunch,
    autoStartRemovedInstanceName,
    projectInterface,
  } = useAppStore(
    useShallow((state) => ({
      multiAccountStats: state.multiAccountStats,
      setMultiAccountStats: state.setMultiAccountStats,
      minimizeToTray: state.minimizeToTray,
      setMinimizeToTray: state.setMinimizeToTray,
      instances: state.instances,
      autoStartInstanceId: state.autoStartInstanceId,
      setAutoStartInstanceId: state.setAutoStartInstanceId,
      autoRunOnLaunch: state.autoRunOnLaunch,
      setAutoRunOnLaunch: state.setAutoRunOnLaunch,
      autoStartRemovedInstanceName: state.autoStartRemovedInstanceName,
      projectInterface: state.projectInterface,
    })),
  );
  // 开机自启动状态（直接从 Tauri 插件查询，不走 store）
  const [autoStartEnabled, setAutoStartEnabled] = useState(false);
  const [autoStartLoading, setAutoStartLoading] = useState(false);
  const isWindowsRef = useRef(false);

  useEffect(() => {
    if (!isTauri()) return;
    import('@tauri-apps/api/core').then(({ invoke: tauriInvoke }) => {
      tauriInvoke<string>('get_os')
        .then((os) => {
          isWindowsRef.current = os === 'windows';
          if (isWindowsRef.current) {
            tauriInvoke<boolean>('autostart_is_enabled', { suffix: projectInterface?.name })
              .then(setAutoStartEnabled)
              .catch(() => {});
          } else {
            import('@tauri-apps/plugin-autostart').then(({ isEnabled }) => {
              isEnabled()
                .then(setAutoStartEnabled)
                .catch(() => {});
            });
          }
        })
        .catch(() => {});
    });
  }, [projectInterface?.name]);

  const handleAutoStartToggle = useCallback(
    async (enabled: boolean) => {
      if (!isTauri()) return;
      setAutoStartLoading(true);
      try {
        if (isWindowsRef.current) {
          const { invoke } = await import('@tauri-apps/api/core');
          await invoke(enabled ? 'autostart_enable' : 'autostart_disable', {
            suffix: projectInterface?.name,
          });
        } else {
          const { enable, disable } = await import('@tauri-apps/plugin-autostart');
          if (enabled) {
            await enable();
          } else {
            await disable();
          }
        }
        setAutoStartEnabled(enabled);
      } catch {
        // 恢复原状
      } finally {
        setAutoStartLoading(false);
      }
    },
    [projectInterface?.name],
  );

  // 构建下拉选项列表
  const dropdownOptions = [
    { value: '', label: t('settings.autoStartInstanceNone') },
    ...instances.map((inst) => ({ value: inst.id, label: inst.name })),
  ];

  return (
    <section id="section-startup" className="space-y-4">
      <h2 className="text-base font-bold text-text-primary">{t('settings.nav.startup')}</h2>
      <div id="card-startup" className="mp-card">
        <div className="mp-card-head">
          <h3 className="mp-card-title">{t('settings.cards.startupTray')}</h3>
        </div>

        <div>
          {isTauri() && (
            <div className="mp-set-row">
              <div className="mp-set-row-left">
                <div className="mp-set-row-label">
                  <span>{t('settings.autoStart')}</span>
                  <HelpTip alwaysVisible content={t('settings.autoStartHint')} />
                </div>
              </div>
              <div className="mp-set-row-right">
                <SwitchButton
                  value={autoStartEnabled}
                  onChange={handleAutoStartToggle}
                  disabled={autoStartLoading}
                />
              </div>
            </div>
          )}

          <div className="mp-set-row">
            <div className="mp-set-row-left">
              <div className="mp-set-row-label">
                <span>{t('settings.autoStartInstance')}</span>
                <HelpTip alwaysVisible content={t('settings.autoStartInstanceHint')} />
              </div>
              {autoStartRemovedInstanceName && (
                <div className="flex items-center gap-1.5 mt-1 text-xs text-error">
                  <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                  <span>
                    {t('settings.autoStartInstanceRemoved', {
                      name: autoStartRemovedInstanceName,
                    })}
                  </span>
                </div>
              )}
            </div>
            <div className="mp-set-row-right">
              <SelectDropdown
                ariaLabel={t('settings.autoStartInstance')}
                value={autoStartInstanceId ?? ''}
                onChange={(val) => setAutoStartInstanceId(val || undefined)}
                className="w-[180px]"
                triggerClassName="mp-control-sm"
                minMenuWidth={180}
                options={dropdownOptions}
              />
            </div>
          </div>

          <div className="mp-set-row !pl-8">
            <div className="mp-set-row-left">
              <div className={clsx('mp-set-row-label', !autoStartInstanceId && '!text-text-muted')}>
                <span>{t('settings.autoRunOnLaunch')}</span>
                <HelpTip alwaysVisible content={t('settings.autoRunOnLaunchHint')} />
              </div>
            </div>
            <div className="mp-set-row-right">
              <SwitchButton
                value={autoRunOnLaunch}
                onChange={(v) => setAutoRunOnLaunch(v)}
                disabled={!autoStartInstanceId}
              />
            </div>
          </div>

          {isTauri() && (
            <div className="mp-set-row">
              <div className="mp-set-row-left">
                <div className="mp-set-row-label">
                  <span>{t('settings.minimizeToTray')}</span>
                  <HelpTip alwaysVisible content={t('settings.minimizeToTrayHint')} />
                </div>
              </div>
              <div className="mp-set-row-right">
                <SwitchButton value={minimizeToTray} onChange={(v) => setMinimizeToTray(v)} />
              </div>
            </div>
          )}
        </div>
      </div>
      <div id="card-community" className="mp-card">
        <div className="mp-card-head">
          <h3 className="mp-card-title">{t('settings.cards.accountAndCommunity')}</h3>
        </div>
        <div className="mp-set-row">
          <div className="mp-set-row-left">
            <div className="mp-set-row-label">
              <span>{t('settings.multiAccountStats')}</span>
              <HelpTip alwaysVisible content={t('settings.multiAccountStatsHint')} />
            </div>
          </div>
          <div className="mp-set-row-right">
            <SwitchButton
              value={multiAccountStats}
              onChange={(v) => setMultiAccountStats(v)}
              ariaLabel={t('settings.multiAccountStats')}
            />
          </div>
        </div>
      </div>
      <AggregatorSection embedded />
    </section>
  );
}
