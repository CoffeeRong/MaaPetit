/**
 * 购物清单: what the player wants to buy from others, and how many of it. A thing goes by its name, so everybody who sells it is one entry,
 * and nothing of the sellers is kept. When to be reminded of it is in `shoppingReminders.ts`.
 */
import { keptName, normalizeShoppingName, truncated } from './shoppingNames';
import { MAX_REMINDERS, type ShoppingReminder } from './shoppingReminders';

export interface ShoppingItem {
  itemName: string;
  quantity: number;
  catalogCategory?: string;
  catalogQuality?: string;
}

export const MAX_SHOPPING_ITEMS = 500;

export function readShoppingItem(stored: unknown): ShoppingItem | null {
  if (!stored || typeof stored !== 'object' || Array.isArray(stored)) return null;
  const raw = stored as Record<string, unknown>;
  if (typeof raw.itemName !== 'string') return null;
  const itemName = keptName(raw.itemName);
  if (!itemName) return null;
  // The things from before this was a shopping list have no number: one of each
  const quantity = typeof raw.quantity === 'number' && Number.isSafeInteger(raw.quantity) && raw.quantity > 0 ? raw.quantity : 1;
  const item: ShoppingItem = { itemName, quantity };
  if (typeof raw.catalogCategory === 'string' && raw.catalogCategory.trim()) item.catalogCategory = truncated(raw.catalogCategory.trim(), 32);
  if (typeof raw.catalogQuality === 'string' && raw.catalogQuality.trim()) item.catalogQuality = truncated(raw.catalogQuality.trim(), 32);
  return item;
}

/** One entry for each thing, the first one of it. There may be more than can be put there: with a full list the reminders still have to be seen */
export function eachItemOnce(items: readonly ShoppingItem[]): ShoppingItem[] {
  const unique = new Map<string, ShoppingItem>();
  for (const item of items) {
    const key = normalizeShoppingName(item.itemName);
    if (!unique.has(key)) unique.set(key, item);
    if (unique.size >= MAX_SHOPPING_ITEMS + MAX_REMINDERS) break;
  }
  return [...unique.values()];
}

/** A reminder alone keeps a row visible. Zero is for display only and is never saved as a purchase. */
export function listedItems(saved: readonly ShoppingItem[], reminders: readonly ShoppingReminder[]): readonly ShoppingItem[] {
  if (!reminders.length) return saved;
  return eachItemOnce([...saved, ...reminders.map(({ itemName }) => ({ itemName: keptName(itemName), quantity: 0 }))]);
}

/** So many of this thing; none takes it off. A new one comes first, and the list as it was comes back when it is full or the number is none */
export function withQuantity(list: readonly ShoppingItem[], product: Omit<ShoppingItem, 'quantity'>, quantity: number): readonly ShoppingItem[] {
  const key = normalizeShoppingName(product.itemName);
  const index = list.findIndex((item) => normalizeShoppingName(item.itemName) === key);
  if (quantity === 0) return index < 0 ? list : list.filter((_, i) => i !== index);
  if (!Number.isSafeInteger(quantity) || quantity < 1) return list;
  if (index >= 0) return list.map((item, i) => (i === index ? { ...item, quantity } : item));
  const item = readShoppingItem({ ...product, quantity });
  return item && list.length < MAX_SHOPPING_ITEMS ? [item, ...list] : list;
}
