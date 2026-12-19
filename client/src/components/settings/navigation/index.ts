import { matchesPinyinText } from '@/utils/pinyinSearch';

type SettingsNavGroup = 'basic' | 'game' | 'connect' | 'system' | 'support';
interface TocItem {
  id: PageId;
  labelKey: string;
  group: SettingsNavGroup;
}
const pages = [
  { id: 'appearance', group: 'basic', labelKey: 'settings.nav.appearance' },
  { id: 'startup', group: 'basic', labelKey: 'settings.nav.startup' },
  { id: 'overlays', group: 'basic', labelKey: 'settings.nav.overlays' },
  { id: 'game-engine', group: 'game', labelKey: 'settings.nav.gameEngine' },
  { id: 'runtime-hotkeys', group: 'game', labelKey: 'settings.nav.runtimeHotkeys' },
  { id: 'notification', group: 'connect', labelKey: 'settings.nav.notification' },
  { id: 'remote', group: 'connect', labelKey: 'settings.nav.remote' },
  { id: 'data-privacy', group: 'system', labelKey: 'settings.nav.dataPrivacy' },
  { id: 'update', group: 'system', labelKey: 'settings.nav.updateAndNetwork' },
  { id: 'debug', group: 'system', labelKey: 'settings.nav.debug' },
  { id: 'feedback', group: 'support', labelKey: 'feedback.title' },
  { id: 'about', group: 'support', labelKey: 'about.title' },
] as const;
type PageId = (typeof pages)[number]['id'];
export function settingsPages(desktop: boolean, updates: boolean): TocItem[] {
  return pages
    .filter(({ id }) => (desktop || id !== 'overlays') && (updates || id !== 'update'));
}
type Target = { section: string; anchor?: string };
const legacy = new Map<string, Target>([
  ['general', { section: 'startup' }],
  ['aggregator', { section: 'startup', anchor: 'card-aggregator-source' }],
  ['task-settings', { section: 'runtime-hotkeys' }],
  ['hotkeys', { section: 'runtime-hotkeys', anchor: 'card-hotkeys' }],
  ['webserver', { section: 'remote' }],
  ['ai-assistant', { section: 'remote', anchor: 'card-ai-assistant' }],
]);
export function resolveSettingsTarget(raw: string): Target {
  const [id, anchor] = raw.split('#');
  const target = legacy.get(id) ?? { section: id };
  if (!anchor) return target;
  const card = anchor === 'aggregator' ? 'aggregator-source' : anchor;
  return { section: target.section, anchor: card.startsWith('card-') ? card : 'card-' + card };
}

type Entry = [labelKey: string, card?: string, desktopOnly?: boolean];

const entries: Partial<Record<PageId, Entry[]>> = {
  appearance: [
    ['settings.language', 'language'],
    ['settings.theme', 'theme'],
    ['settings.accentColor', 'accent'],
    ['settings.cards.uiInteraction', 'interaction'],
  ],
  startup: [
    ['settings.cards.startupTray', 'startup'],
    ['settings.autoStart', 'startup', true],
    ['settings.minimizeToTray', 'startup', true],
    ['settings.cards.accountAndCommunity', 'community'],
    ['settings.aggregatorSource.title', 'aggregator-source'],
  ],
  'game-engine': [
    ['settings.cards.displayAndCapture', 'capture'],
    ['settings.cards.engineAndCompat', 'engine'],
  ],
  'runtime-hotkeys': [
    ['settings.hotkeys', 'hotkeys'],
    ['settings.hotkeysStartTasks', 'hotkeys'],
    ['settings.hotkeysStopTasks', 'hotkeys'],
  ],
  notification: [['notification.channelCustomWebhook'], ['notification.channelQqBot']],
  remote: [
    ['webserver.title', undefined, true],
    ['notification.botRemoteCardTitle', 'bot-control'],
    ['aiAssistantSection.title', 'ai-assistant', true],
  ],
  'data-privacy': [
    ['settings.cards.storageAndLogs', 'storage'],
    ['settings.helpImproveSoftware', 'privacy'],
  ],
  update: [
    ['settings.cards.networkProxy', 'proxy'],
    ['settings.cards.downloadAcceleration', 'download'],
  ],
  debug: [
    ['debug.devMode', 'developer'],
    ['settings.cards.devSwitches', 'developer'],
    ['settings.cards.envDiagnostics', 'diagnostics'],
  ],
};

export function searchSettings(
  desktop: boolean, updates: boolean, query: string, translate: (key: string) => string,
) {
  if (!query.trim()) return [];
  return settingsPages(desktop, updates).flatMap(({ id, labelKey }) => {
    const section = translate(labelKey);
    const candidates: Entry[] = [[labelKey], ...(entries[id] ?? [])];
    return candidates.flatMap(([key, card, desktopOnly]) => {
      if (desktopOnly && !desktop) return [];
      const label = translate(key);
      if (!matchesPinyinText(label, query)) return [];
      return [{ key, label, section, target: card ? id + '#' + card : id }];
    });
  });
}
