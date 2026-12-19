import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown } from 'lucide-react';
import { useAppStore } from '@/stores/appStore';
import { GAME_SERVERS, parseGameServer } from '@/types/config';
import { GAME_ICONS } from '@/assets/gameIcons';
import { cropMarketWindowInfo, dailyResetDuration, PETIT_DAILY_RESET_HOUR, SERVER_UTC_HOURS } from '@/stores/accountStateStore';
import { SelectDropdown } from './ui/SelectDropdown';

function ServerLandscape({ night }: { night: boolean }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 200 120" className="absolute bottom-0 right-0 w-[56%] pointer-events-none">
      {night ? (
        <g fill="#fff3c9">
          <path d="M141 18a18 18 0 1 0 20 23 16 16 0 0 1-20-23" />
          <circle cx="92" cy="39" r="1.4" /><circle cx="117" cy="12" r="1" />
          <circle cx="178" cy="23" r="1.5" /><circle cx="65" cy="25" r="1" />
          <path d="m102 52 1.5 4 4 1.5-4 1.5-1.5 4-1.5-4-4-1.5 4-1.5Z" />
        </g>
      ) : <circle cx="140" cy="39" r="18" fill="#ffedab" />}
      <path fill="#656698" d="M0 120Q50 65 87 79T200 55V120Z" />
      <path fill="#404973" d="M0 120Q52 81 104 89T200 70V120Z" />
      <path fill="#202e50" d="M22 120Q104 84 200 96V120Z" />
      <path fill="#202e50" d="m84 66 12 22h-6l11 19H66l12-19h-5Zm21 13 8 15h-4l7 11H94l7-11h-4Zm72-24 13 23h-6l16 26h-45l16-26h-6Z" />
      <path fill="#363957" d="M130 120l14-20h6l22 20Z" />
      <path fill="#b87a88" d="M123 101V85l12-11 28 9v18Z" />
      <path fill="#292644" d="m119 86 15-15h20l14 15h-19l-15-11-11 11Z" />
      <path fill="#ffe096" d="M130 86h7v7h-7zm19 4h4v5h-4zm8 0h4v5h-4z" />
    </svg>
  );
}

export function ScheduleReset() {
  const { t } = useTranslation();
  const gameServer = useAppStore(state => state.gameServer);
  const setGameServer = useAppStore(state => state.setGameServer);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = window.setTimeout(() => setNow(Date.now()), 60_000 - now % 60_000);
    return () => window.clearTimeout(timer);
  }, [now]);

  const local = new Date(now);
  const server = gameServer && new Date(now + SERVER_UTC_HOURS[gameServer] * 3_600_000);
  const hour = server?.getUTCHours() ?? local.getHours();
  const night = hour < PETIT_DAILY_RESET_HOUR || hour >= 18;
  const market = cropMarketWindowInfo(now, gameServer);
  const localTime = t('redesign.status.localClock', { time: local.toTimeString().slice(0, 5) });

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

  const picker = (
    <SelectDropdown
      value={gameServer ?? ''}
      options={serverOptions}
      ariaLabel={t('redesign.status.gameServer')}
      ownerId="schedule"
      minMenuWidth={208}
      triggerClassName="-ml-1.5 px-1.5 text-reading font-medium tabular-nums !text-white hover:!bg-white/15 aria-expanded:!bg-white/15"
      compactTrigger={{
        content: (
          <>
            {selectedServer?.label ?? t('redesign.status.gameServer')}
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

  return (
    <div className="px-3 pt-3">
      <div
        className="relative isolate overflow-hidden rounded-xl px-4 py-2.5 text-white"
        style={{ background: night
          ? 'linear-gradient(145deg, #172443, #354775 62%, #826995)'
          : 'linear-gradient(145deg, #1f4368, #33769d 60%, #90d5d6)' }}
      >
        <ServerLandscape night={night} />
        <div className="relative">
          {picker}
          <div className="flex items-baseline gap-2 tabular-nums">
            <time className="text-clock font-semibold tracking-tight leading-10">
              {server ? server.toISOString().slice(11, 16) : localTime}
            </time>
            {server && <span className="text-xs text-white/85">{localTime}</span>}
          </div>
          {server && (
            <div className="text-reading leading-6 tabular-nums">
              {t('redesign.status.dailyReset', { time: resetCountdown })}
            </div>
          )}
        </div>
      </div>
      {server && (
        <div className="flex items-center justify-between gap-2 px-1.5 pt-2.5 pb-1 text-reading">
          <span className="inline-flex items-center gap-1.5 text-text-secondary">
            <img src={GAME_ICONS.wheat} alt="" className="size-4" />
            {t('redesign.status.nextMarket')}
          </span>
          <span className="text-right tabular-nums text-text-primary">
            {t('quickAssist.marketNextCountdownShort', { next: market.nextShortLabel, countdown: market.countdown })}
          </span>
        </div>
      )}
    </div>
  );
}
