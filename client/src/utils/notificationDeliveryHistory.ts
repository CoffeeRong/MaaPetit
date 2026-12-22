import { channelKey, type DeliveryTarget } from '@/notifications/delivery';
import type { AppState, ChannelDeliveryResult, DeliveryHistory, DeliverySource } from '@/stores/types';
import type { ExternalNotificationConfig } from '@/types/config';
import { isChannelLocked } from './lockedSecrets';

export function beginDelivery(
  history: DeliveryHistory, targets: readonly DeliveryTarget[], source: DeliverySource, started = performance.now(),
): DeliveryHistory {
  const generation = history.generation + 1;
  if (source !== 'test') return { ...history, generation };
  const manual = new Map(history.manual);
  for (const target of targets) {
    manual.set(channelKey(target), { generation, started, result: null });
  }
  return { ...history, generation, manual };
}

export function finishDelivery(
  history: DeliveryHistory, generation: number, results: ChannelDeliveryResult[], source: DeliverySource, at: number,
): DeliveryHistory {
  const latest = history.generation === generation ? { at, source, results } : history.latest;
  if (source !== 'test') return { ...history, latest };
  const manual = new Map(history.manual);
  for (const [key, attempt] of manual) {
    if (attempt.generation !== generation || attempt.result) continue;
    const matches = results.filter(result => channelKey(result) === key);
    if (matches.length === 1) manual.set(key, { ...attempt, result: matches[0] });
    else manual.delete(key);
  }
  return { ...history, manual, latest };
}

// Compare live values only. No credential, hash or draft snapshot belongs in history.
function sameDraft(a: ExternalNotificationConfig, b: ExternalNotificationConfig) {
  if (a.type === 'customWebhook' && b.type === 'customWebhook') {
    return a.url === b.url && a.headers === b.headers && a.body === b.body;
  }
  if (a.type === 'telegram' && b.type === 'telegram') {
    return a.botToken === b.botToken && a.chatId === b.chatId && a.messageThreadId === b.messageThreadId;
  }
  if (a.type === 'serverChanMax' && b.type === 'serverChanMax') {
    return a.sendKey === b.sendKey;
  }
  return a.type === 'qqBot' && b.type === 'qqBot'
    && a.appId === b.appId && a.appSecret === b.appSecret && a.userOpenid === b.userOpenid
    && (a.format ?? 'plain') === (b.format ?? 'plain');
}

type Settings = Pick<AppState, 'externalNotification' | 'lockedSecrets'>;

// A draft edit revokes the current slot immediately, even on A → B → A.
// Only a new test can recreate it, always with a fresh monotonic generation.
export function reconcileTests(history: DeliveryHistory, before: Settings, after: Settings): DeliveryHistory {
  if (!history.manual.size) return history;
  const previous = before.externalNotification.configs;
  const current = after.externalNotification.configs;
  const manual = new Map(history.manual);
  for (const config of previous) {
    const key = channelKey(config);
    if (!manual.has(key)) continue;
    const matches = current.filter(c => c.id === config.id);
    if (matches.length !== 1 || !sameDraft(config, matches[0])
      || isChannelLocked(after.lockedSecrets, config.id, current.indexOf(matches[0]))) {
      manual.delete(key);
    }
  }
  return manual.size === history.manual.size ? history : { ...history, manual };
}
