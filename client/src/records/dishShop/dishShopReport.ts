/** An observation of one physical shop stack. Index order is the game's picker order. */
export interface DishStack {
  slot: number;
  name: string;
  stamina: number;
  buff: boolean;
  perfect: boolean;
  prices: number[];
}

export interface DishScan {
  scan: string;
  time: string;
  skipped: number;
  dishes: DishStack[];
}

export function parseDishScan(raw: string, token?: string): DishScan {
  const data = JSON.parse(raw);
  const positive = (n: unknown) => typeof n === 'number' && Number.isSafeInteger(n) && n > 0;
  const slots = new Set<number>();
  if (typeof data?.scan !== 'string' || !data.scan || (token !== undefined && data.scan !== token) ||
      !Array.isArray(data.dishes) || typeof data.time !== 'string' || !Number.isFinite(Date.parse(data.time)) ||
      !Number.isSafeInteger(data.skipped) || data.skipped < 0) throw new Error('Invalid shop scan');
  for (const row of data.dishes) {
    if (!Number.isSafeInteger(row?.slot) || row.slot < 0 || slots.has(row.slot) || !positive(row.stamina) ||
        typeof row.name !== 'string' || !row.name || typeof row.buff !== 'boolean' || typeof row.perfect !== 'boolean' ||
        !Array.isArray(row.prices) || !row.prices.length || row.prices.length > 99 || !row.prices.every(positive)) {
      throw new Error('Invalid shop stack');
    }
    slots.add(row.slot);
  }
  const { scan, time, skipped, dishes } = data;
  return { scan, time, skipped, dishes };
}
