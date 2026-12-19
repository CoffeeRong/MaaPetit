type SettingsNavGroup = 'basic' | 'game' | 'connect' | 'system' | 'support';
interface TocItem {
  id: string;
  labelKey: string;
  group: SettingsNavGroup;
}
const pages: TocItem[] = [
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
];
export function settingsPages(desktop: boolean, updates: boolean) {
  return pages.filter(({ id }) => (desktop || id !== 'overlays') && (updates || id !== 'update'));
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
