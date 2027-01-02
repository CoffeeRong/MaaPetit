import { savedText, saveText } from '@/records/device';
import type { Policy } from './dishShopPlan';
import type { DishScan } from './dishShopReport';

export interface DishDraft {
  mode: Policy['mode'];
  values: Record<Policy['mode'], string>;
  buff: boolean;
  miracle: boolean;
  edits: ReadonlyMap<string, number>;
}

const DISH_SETTINGS = 'maapetit.dishShop';

export function restoreDraft(initial: DishDraft, food: DishScan | null) {
  const draft = { ...initial };
  let scan: unknown;
  let foodElapsedMs: number | null = null;
  try {
    const saved = JSON.parse(savedText(DISH_SETTINGS) ?? 'null');
    scan = saved?.scan;
    if (saved?.mode === 'ratio' || saved?.mode === 'reserve') draft.mode = saved.mode;
    if (typeof saved?.buff === 'boolean') draft.buff = saved.buff;
    if (typeof saved?.miracle === 'boolean') draft.miracle = saved.miracle;
    for (const mode of ['ratio', 'reserve'] as const) {
      const value = saved?.values?.[mode];
      if (typeof value === 'string' && value.trim() && Number.isFinite(+value) && +value >= 0) {
        draft.values = { ...draft.values, [mode]: value };
      }
    }
    if (food && saved?.scan === food.scan) {
      if (Number.isFinite(saved.elapsedMs) && saved.elapsedMs >= 0) foodElapsedMs = saved.elapsedMs;
      const edits = new Map<string, number>();
      for (const dish of food.dishes) {
        for (const price of new Set(dish.prices)) {
          const key = dish.slot + '/' + price;
          const count = saved.edits?.[key];
          if (Number.isSafeInteger(count) && count >= 0) edits.set(key, count);
        }
      }
      draft.edits = edits;
    }
  } catch { /* Storage may be unavailable. The scan is still usable. */ }
  return { draft, foodElapsedMs, scan };
}

export function saveDraft(draft: DishDraft, food: DishScan, foodElapsedMs: number | null,
  previous?: { draft: DishDraft; foodElapsedMs: number | null }) {
  try {
    if (previous) {
      const saved = restoreDraft(previous.draft, food);
      if (saved.scan && saved.scan !== food.scan) return;
      const before = previous.draft;
      const merged = saved.draft;
      if (before.mode !== draft.mode) merged.mode = draft.mode;
      if (before.buff !== draft.buff) merged.buff = draft.buff;
      if (before.miracle !== draft.miracle) merged.miracle = draft.miracle;
      for (const mode of ['ratio', 'reserve'] as const) {
        if (before.values[mode] !== draft.values[mode]) merged.values = { ...merged.values, [mode]: draft.values[mode] };
      }
      const edits = new Map(merged.edits);
      for (const key of before.edits.keys()) if (!draft.edits.has(key)) edits.delete(key);
      for (const [key, count] of draft.edits) if (before.edits.get(key) !== count) edits.set(key, count);
      draft = { ...merged, edits };
      if (previous.foodElapsedMs === foodElapsedMs) foodElapsedMs = saved.foodElapsedMs;
    }
    saveText(DISH_SETTINGS, JSON.stringify({
      ...draft, edits: Object.fromEntries(draft.edits), scan: food.scan,
      elapsedMs: foodElapsedMs ?? undefined,
    }));
  } catch { /* A storage failure must not interrupt the shop task. */ }
}
