import type { DishStack } from './dishShopReport';

export type Policy = { mode: 'ratio' | 'reserve'; value: number };

export function planDishes(dishes: DishStack[], policy: Policy, protectedSlots: Pick<ReadonlySet<number>, 'has'>,
                           overrides: ReadonlyMap<string, number>) {
  const groups = dishes.flatMap(dish => {
    const prices = new Map<number, number[]>();
    dish.prices.forEach((price, i) => {
      const indices = prices.get(price) ?? [];
      indices.push(i);
      prices.set(price, indices);
    });
    return Array.from(prices, ([price, indices]) => ({
      dish, price, indices, key: dish.slot + '/' + price, ratio: dish.stamina / price, sell: 0,
    }));
  }).sort((a, b) => b.ratio - a.ratio || a.dish.slot - b.dish.slot);

  const sell: Record<number, number[]> = {};
  let stamina = 0;
  let coins = 0;
  let count = 0;
  // Count protected and manually retained servings before allocating the reserve.
  for (const group of groups) {
    const { dish, key, indices } = group;
    const manual = protectedSlots.has(dish.slot) ? 0 : overrides.get(key);
    if (manual === undefined || !Number.isFinite(manual)) continue;
    group.sell = Math.max(0, Math.min(indices.length, Math.floor(manual)));
    stamina += (indices.length - group.sell) * dish.stamina;
  }
  for (const group of groups) {
    const { dish, indices, key, ratio, price } = group;
    if (!protectedSlots.has(dish.slot) && !Number.isFinite(overrides.get(key))) {
      const keep = policy.mode === 'ratio'
        ? (ratio >= policy.value ? indices.length : 0)
        : Math.min(indices.length, Math.max(0, Math.ceil((policy.value - stamina) / dish.stamina)));
      group.sell = indices.length - keep;
      stamina += keep * dish.stamina;
    }
    if (group.sell) (sell[dish.slot] ??= []).push(...indices.slice(0, group.sell));
    count += group.sell;
    coins += group.sell * price;
  }
  return { groups, sell, stamina, coins, count };
}

type StackGroup = ReturnType<typeof planDishes>['groups'][number];

export interface DishLevel {
  price: number;
  ratio: number;
  owned: number;
  sell: number;
  parts: StackGroup[];
}

// Keep the planner's slot order for reserve ties and for the game's picker.
export function dishRows(groups: StackGroup[]) {
  const rows = new Map<string, {
    dish: DishStack;
    levels: Map<number, DishLevel>;
    owned: number;
    sell: number;
    coins: number;
  }>();
  for (const group of groups) {
    const { dish, price, ratio, sell, indices } = group;
    const key = JSON.stringify([dish.name, dish.stamina, dish.buff, dish.perfect]);
    let row = rows.get(key);
    if (!row) {
      row = { dish, levels: new Map(), owned: 0, sell: 0, coins: 0 };
      rows.set(key, row);
    }
    let level = row.levels.get(price);
    if (!level) {
      level = { price, ratio, owned: 0, sell: 0, parts: [] };
      row.levels.set(price, level);
    }
    level.parts.push(group);
    level.owned += indices.length;
    level.sell += sell;
    row.owned += indices.length;
    row.sell += sell;
    row.coins += sell * price;
  }
  // Descending ratio means ascending price within a row.
  return Array.from(rows, ([key, row]) => ({ ...row, key, levels: Array.from(row.levels.values()) }));
}

export function editDishLevels(edits: ReadonlyMap<string, number>, levels: DishLevel[], quantity?: number) {
  const next = new Map(edits);
  let remaining = quantity;
  for (const { parts } of levels) {
    for (const { key, indices } of parts) {
      if (remaining === undefined) next.delete(key);
      else {
        // Explicit zero also overrides automatic sales in later stacks.
        const sell = Math.min(indices.length, remaining);
        next.set(key, sell);
        remaining -= sell;
      }
    }
  }
  return next;
}
