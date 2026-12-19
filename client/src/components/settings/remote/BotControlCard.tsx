import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { useAppStore } from '@/stores/appStore';
import { SwitchButton } from '@/components/FormControls';
import { HelpTip } from '@/components/ui/HelpTip';
import { isTauri } from '@/utils/paths';

export function BotControlCard() {
  const { t } = useTranslation();
  const delivery = useAppStore((state) => state.externalNotification.delivery);
  const setExternalNotificationDelivery = useAppStore(
    (state) => state.setExternalNotificationDelivery,
  );
  return (
    <div className="mp-card" id="card-bot-control">
      <div className="mp-card-head flex-wrap">
        <h3 className="mp-card-title">{t('notification.botRemoteCardTitle')}</h3>
        <button
          type="button"
          className="mp-btn mp-btn-sm"
          onClick={() => useAppStore.getState().setSettingsTargetSection('notification')}
        >
          {isTauri() ? t('notification.botRemoteBindLink') : t('settings.nav.notification')} →
        </button>
      </div>
      <div className="mp-set-row">
        <div className="mp-set-row-left">
          <div className="mp-set-row-label">
            <span>{t('notification.botCommands')}</span>
            <HelpTip alwaysVisible content={t('notification.botCommandsHint')} />
          </div>
        </div>
        <div className="mp-set-row-right">
          <SwitchButton
            ariaLabel={t('notification.botCommands')}
            value={delivery.botCommands === true}
            onChange={(v) => setExternalNotificationDelivery({ botCommands: v })}
          />
        </div>
      </div>
      <div className="mp-set-row !pl-8">
        <div className="mp-set-row-left">
          <div
            className={clsx(
              'mp-set-row-label',
              delivery.botCommands !== true && '!text-text-muted',
            )}
          >
            <span>{t('notification.botControl')}</span>
            <HelpTip alwaysVisible content={t('notification.botControlHint')} />
          </div>
        </div>
        <div className="mp-set-row-right">
          <SwitchButton
            ariaLabel={t('notification.botControl')}
            value={delivery.botControl === true}
            onChange={(v) => setExternalNotificationDelivery({ botControl: v })}
            disabled={delivery.botCommands !== true}
          />
        </div>
      </div>
    </div>
  );
}
