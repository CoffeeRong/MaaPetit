/** 预设保存可重复使用的配方清单，与会扣减件数的本次队列分开，留在同一台设备上。 */
import { createDeviceRecord, mapOf } from '@/records/device';
import { sameCrafts, sanitizeCraftQueue, type CraftBatch } from './craftQueue';

export const craftPresets = createDeviceRecord('maapetit-craft-presets-v1', mapOf<CraftBatch>((stored, name) => {
  if (!name.trim() || !Array.isArray(stored)) return null;
  const entries = sanitizeCraftQueue(stored);
  return entries.length && entries.length === stored.length ? entries : null;
}));

/** 同名的预设在确认期间变了，不能悄悄覆盖。null 分别表示新建、删除。 */
export function editCraftPreset(name: string, before: CraftBatch | null, next: CraftBatch | null) {
  const key = name.trim();
  const entries = next === null ? null : sanitizeCraftQueue(next).filter(entry => entry.id.trim());
  if (!key || entries?.length === 0) return 'invalid';
  let changed = false;
  const saved = craftPresets.change(now => {
    const previous = Object.prototype.hasOwnProperty.call(now, key) ? now[key] : null;
    const matches = previous && before ? sameCrafts(previous, before) : previous === before;
    if (!matches) return now;
    changed = true;
    if (entries) return { ...now, [key]: entries };
    const updated = { ...now };
    delete updated[key];
    return updated;
  });
  return !saved ? 'failed' : changed ? 'saved' : 'changed';
}
