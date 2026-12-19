import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown } from 'lucide-react';
import { useAppStore } from '@/stores/appStore';
import { GAME_SERVERS, parseGameServer } from '@/types/config';
import { dailyResetDuration, PETIT_DAILY_RESET_HOUR, SERVER_UTC_HOURS } from '@/stores/accountStateStore';
import { SelectDropdown } from './ui/SelectDropdown';

export function ScheduleReset() {
  const { t } = useTranslation();
  const gameServer = useAppStore(state => state.gameServer);
  const setGameServer = useAppStore(state => state.setGameServer);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  const duration = dailyResetDuration(now, gameServer);
  const resetCountdown = duration.hours === 0
    ? t('redesign.status.resetMinutes', duration)
    : duration.minutes === 0
      ? t('redesign.status.resetHours', duration)
      : t('redesign.status.resetHoursMinutes', duration);
  const serverOptions = GAME_SERVERS.map((server) => {
    const key = server === 'cn' ? 'cn' : `gameta_${server}`;
    const name = t(`settings.aggregatorSource.short.${key}`);
    const hours = SERVER_UTC_HOURS[server];
    const offset = `UTC${hours > 0 ? '+' : ''}${hours}`;
    return {
      value: server,
      label: `${name} (${offset})`,
      renderLabel: (
        <span className="flex items-baseline justify-between gap-3">
          <span>{name}</span>
          <span className="text-xs font-normal tabular-nums text-text-secondary">{offset}</span>
        </span>
      ),
    };
  });
  const selectedServer = serverOptions.find((option) => option.value === gameServer);

  return (
    <SelectDropdown
      value={gameServer ?? ''}
      options={serverOptions}
      ariaLabel={t('redesign.status.gameServer')}
      ownerId="schedule"
      minMenuWidth={208}
      triggerClassName="px-1.5 text-xs tabular-nums whitespace-nowrap"
      compactTrigger={{
        content: (
          <>
            {gameServer
              ? t('redesign.status.dailyReset', { time: resetCountdown })
              : t('redesign.status.gameServer')}
            <ChevronDown aria-hidden="true" className="size-3 opacity-75" />
          </>
        ),
        tooltip: (
          <span className="flex flex-col gap-0.5">
            {selectedServer && <span className="font-medium">{selectedServer.label}</span>}
            <span>{t('redesign.status.resetSchedule', {
              time: `${String(PETIT_DAILY_RESET_HOUR).padStart(2, '0')}:00`,
            })}</span>
          </span>
        ),
      }}
      onChange={(value) => {
        const server = parseGameServer(value);
        if (server) setGameServer(server);
      }}
    />
  );
}
