import type { HistoryChannel } from '@/notifications/delivery';
import type { ExternalNotificationConfig } from '@/types/config';

// History also includes targets that cannot be added on this host.
const storedLabels = {
  customWebhook: 'notification.channelCustomWebhook',
  qqBot: 'notification.channelQqBot',
  telegram: 'notification.channelTelegram',
  serverChanMax: 'notification.channelServerChanMax',
} as const satisfies Record<ExternalNotificationConfig['type'], string>;

export const channelLabels = {
  ...storedLabels,
  systemNotification: 'notification.desktop.name',
  clawbotLive: 'notification.channelWeixin',
  other: 'notification.historyOtherChannel',
} as const satisfies Record<HistoryChannel['type'], string>;

// Search can resolve labels and aliases without mounting the cards or opening a session.
export function availableChannels(t: (key: string) => string, desktop: boolean, systemSupported: boolean) {
  const stored = Object.keys(storedLabels) as (keyof typeof storedLabels)[];
  return [
    ...(desktop && systemSupported ? [{
      kind: 'systemNotification' as const,
      label: t(channelLabels.systemNotification),
      aliases: ['操作系统通知', 'Windows'],
    }] : []),
    ...(desktop ? [{
      kind: 'clawbotLive' as const,
      label: t(channelLabels.clawbotLive),
      aliases: [t('notification.wxName'), 'Weixin', '微信', 'ClawBot'],
    }] : []),
    ...stored.map(kind => ({
      kind,
      label: t(storedLabels[kind]),
      aliases: kind === 'qqBot'
        ? ['BotKey', 'AppID', 'AppSecret']
        : kind === 'telegram'
          ? ['Tele', 'TG', 'Bot Token']
          : [],
    })),
  ];
}
