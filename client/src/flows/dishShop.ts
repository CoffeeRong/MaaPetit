import { create } from 'zustand';
import i18n from '@/i18n';
import { parseDishScan, type DishScan } from '@/records/dishShop';
import { restoreDraft, saveDraft, type DishDraft } from '@/records/dishShop/store';
import { getConfigDir, isWindowsOS, joinPath } from '@/utils/paths';
import { COOKING_INSTANCE, cookingRunAvailable, say, sayDone, startCookingRun, useCookingRun, type CookingTask } from './cookingRun';

/** What the player last set for the plan of the dish shop (`records/dishShop/dishShopPlan.ts`): it outlives the page. */
interface DishShop {
  draft: DishDraft;
  /** Nothing changes while a task of the cooking workbench goes */
  editPlan: (patch: Partial<DishDraft>) => void;
  food: DishScan | null;
  foodElapsedMs: number | null;
}

export const useDishShop = create<DishShop>((set) => ({
  draft: { mode: 'ratio', values: { ratio: '2', reserve: '5000' }, buff: false, miracle: false, edits: new Map() },
  editPlan: (patch) => {
    const { active, messageKind } = useCookingRun.getState();
    if (active) return;
    set(({ draft }) => ({ draft: { ...draft, ...patch } }));
    // A previous preselection only describes the submitted plan.
    if (messageKind === 'foodSelect') useCookingRun.setState({ messageKind: null, message: '' });
  },
  food: null,
  foodElapsedMs: null,
}));

// Keep the agent's file as the single copy of the inventory. Only the matching
// scan can inherit quantities, since slot numbers can change on every scan.
export async function restoreDishPlan() {
  const previous = useDishShop.getState();
  if (!dishScanAvailable() || previous.food || useCookingRun.getState().active) return;
  const food = await readConfigFile('glenn-food.json').then(raw => parseDishScan(raw)).catch(() => null);
  const current = useDishShop.getState();
  if (current.food || useCookingRun.getState().active || current.draft !== previous.draft) return;
  const { draft, foodElapsedMs } = restoreDraft(current.draft, food);
  useDishShop.setState({ food, draft, foodElapsedMs });
}

useDishShop.subscribe(({ draft, food, foodElapsedMs }, previous) => {
  if (food && (previous.draft !== draft || previous.foodElapsedMs !== foodElapsedMs)) saveDraft(draft, food, foodElapsedMs, previous.food === food ? previous : undefined);
});

// The serving picker uses the Win32 foreground wheel under the pointer.
export function dishScanAvailable(): boolean {
  return cookingRunAvailable() && isWindowsOS();
}

const TASK = { taskName: 'glenn_food', entry: 'MaaPetit_GlennFood' };
const SCAN: CookingTask = { ...TASK, name: 'foodScan', label: 'dishShop.scan', running: 'dishShop.scanning', done: 'dishShop.scanned' };
const SELECT: CookingTask = { ...TASK, name: 'foodSelect', label: 'dishShop.select', running: 'dishShop.selecting', done: 'dishShop.selected' };

/** How the game may write each dish, besides its Chinese name. */
async function dishNames() {
  const { RECIPES, getRecipeName } = await import('@/catalog/recipes');
  const { EN_RECIPE_NAMES } = await import('@/catalog/recipesEn');
  const { localizedPackName } = await import('@/catalog/gameNames');
  const { MATERIAL_PRICES } = await import('@/catalog/materialPrices');
  const materials = new Set<string>();
  for (const { name } of MATERIAL_PRICES) {
    materials.add(name);
    for (const locale of ['en', 'zh-TW', i18n.language]) {
      const translated = localizedPackName(name, locale);
      if (translated) materials.add(translated);
    }
  }
  const names = Object.fromEntries(RECIPES.map(recipe => [
    recipe.id, [EN_RECIPE_NAMES[recipe.name], localizedPackName(recipe.name, 'zh-TW'), getRecipeName(recipe)],
  ]));
  return { names, materials: [...materials] };
}

async function readConfigFile(name: string): Promise<string> {
  const { readTextFile } = await import('@tauri-apps/plugin-fs');
  return readTextFile(joinPath(await getConfigDir(), name));
}

/** The agent writes why it failed to a file that names the request. */
async function startShopRun(task: CookingTask, params: Record<string, unknown>, succeeded?: () => Promise<void>): Promise<void> {
  if (!dishScanAvailable()) return;
  await startCookingRun(task, async (perform) => {
    const catalog = await dishNames();
    const request = crypto.randomUUID();
    let completed = false;
    const { maaService } = await import('@/services/maaService');
    const active = useCookingRun.getState().active;
    const unsubscribe = await maaService.onCallback((message, data, instanceId) => {
      if (message !== 'MaaPetit.Task.Progress' || instanceId !== COOKING_INSTANCE ||
          data.request !== request || !data.current || data.completed === undefined ||
          completed || active?.signal.aborted || useCookingRun.getState().active !== active) return;
      say(i18n.t(task.running) + ' ' + i18n.t('dishShop.progress', { slot: data.current, checked: data.completed }));
    }).catch(() => undefined);
    try {
      await perform({
        params: { ...params, request, ...catalog },
        inference: 'cpu',
        failureDetail: async () => {
          try {
            const state = JSON.parse(await readConfigFile('glenn-food-error.json'));
            return state?.request === request ? state.error : '';
          } catch {
            return '';
          }
        },
        onSuccess: async () => {
          completed = true;
          await succeeded?.();
          sayDone(task);
        },
        onError: (message, aborted) => {
          completed = true;
          say(aborted ? i18n.t('dishShop.stopped') : message);
        },
      });
    } finally {
      unsubscribe?.();
    }
  });
}

export function scanDishes(scan: string = crypto.randomUUID()): Promise<void> {
  return startShopRun(SCAN, { scan }, async () => {
    const food = parseDishScan(await readConfigFile('glenn-food.json'), scan);
    useDishShop.setState(({ draft }) => ({ food, foodElapsedMs: null, draft: { ...draft, edits: new Map() } }));
  });
}

export function selectDishes(scan: string, sell: Record<number, number[]>, reserve: number): Promise<void> {
  return startShopRun(SELECT, { scan, sell, reserve });
}
