import { showAccount, type RecordAccount } from '@/records/account/shownAccount';
import type { CookingRecord, ProficiencyLevel } from '@/records/cooking/cookingRecord';
import { markDishes, useCookingRecordStore } from '@/records/cooking/cookingRecordStore';
import { PROFICIENCY_LEVELS } from '@/records/recipeStatus/recipeStatus';
import { ME, type PartOf, type RecordPages } from '../pages';

type Told = CookingRecord & { account_key: string; accounts: RecordAccount[]; left_out?: number };
/** A dish of each level: a new one asks for its place in the case */
const COOKED: Record<ProficiencyLevel, string> = { 0: '和煦花果茶', 1: '时鱼汤', 2: '天然沙拉', 3: '菌菇汤', 4: '海鲜大铺面' };

const store = useCookingRecordStore.getState;

export default {
  open: () => store().load(),
  changes: [
    [async () => undefined, {
      account_key: ME, accounts: [{ key: ME, uid: '500000001', is_active: true }],
      cooking_level: 12, collected_recipes: null,
      recipes: {
        ...Object.fromEntries(PROFICIENCY_LEVELS.map((level) => [COOKED[level], { state: 'unlocked', proficiency: level, source: 'scan' }] as const)),
        绵绵麦奶: { state: 'unlocked', proficiency: null }, 烤米布丁: { state: 'locked', proficiency: null },
      },
    } satisfies PartOf<Told>],
    [() => store().change({ cooking_level: 13 }), { cooking_level: 13 } satisfies PartOf<Told>],
    [() => store().change({ recipes: { 绵绵麦奶: { state: 'unlocked', proficiency: 3 } } }), {
      recipes: { 绵绵麦奶: { state: 'unlocked', proficiency: 3, source: 'manual' } },
    } satisfies PartOf<Told>],
    [() => store().change({ recipes: { 天然沙拉: null } }), {}],
    [() => markDishes(['时鱼汤', '菌菇汤'], true), { collected_recipes: { items: ['时鱼汤', '菌菇汤'] } } satisfies PartOf<Told>],
    [() => { showAccount(ME); return store().load(); }, { recipes: { 烤米布丁: { proficiency: 1 } }, collected_recipes: { items: ['时鱼汤', '烤米布丁', '菌菇汤'] } } satisfies PartOf<Told>],
    [() => store().change({ collected_recipes: { 烤米布丁: true } }), { left_out: 4, collected_recipes: { items: ['时鱼汤', '烤米布丁'] } } satisfies PartOf<Told>],
    [() => store().save(ME, {
      collected_recipes: { 时鱼汤: false, 菌菇汤: false }, unmark_before: '2026-12-25T00:00:00Z',
    }), { collected_recipes: { items: ['菌菇汤'] } } satisfies PartOf<Told>],
  ],
  shown: () => {
    const { accountKey, accounts, leftOut, ...record } = store().record!;
    return { account_key: accountKey, accounts, left_out: leftOut, ...record };
  },
} satisfies RecordPages;
