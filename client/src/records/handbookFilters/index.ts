import { matchesTags, type TagChoice, type Tags } from '@/catalog/handbookFilters';
import { alsoDisliked } from '@/catalog/giftReactions';
import { matchesGifts, type GiftChoices, type ReactionTable } from '@/catalog/neighborGifts';

export interface Selection {
  tags: Readonly<Record<string, TagChoice>>;
  gifts: GiftChoices;
  together: Readonly<Record<string, boolean>>;
}

export const emptySelection = (): Selection => ({ tags: {}, gifts: {}, together: { gifts: true, ingredient: true } });
const emptyRow: TagChoice = { include: [], exclude: [] };
export const giftField = (id: string) => 'gift:' + id;
export const hasMultiplePositiveGifts = (s: Selection) =>
  Object.values(s.gifts).reduce((count, choice) => count + Number(choice.include.length > 0), 0) > 1;
export const hasGifts = (s: Selection) => Object.keys(s.gifts).length > 0;
export const rowOf = (s: Selection, key: string) => (key.startsWith('gift:') ? s.gifts[key.slice(5)] : s.tags[key]) ?? emptyRow;
export const oneOf = (s: Selection, key: string) => {
  const values = rowOf(s, key).include;
  return values.length === 1 ? values[0] : undefined;
};

export function replaceRow(s: Selection, key: string, include: readonly string[] = [], exclude: readonly string[] = []): Selection {
  if (key === 'gifts') return { ...s, gifts: {} };
  const gift = key.startsWith('gift:');
  const id = gift ? key.slice(5) : key;
  const rows = { ...(gift ? s.gifts : s.tags) };
  if (include.length || exclude.length) rows[id] = { include, exclude };
  else delete rows[id];
  return gift ? { ...s, gifts: rows } : { ...s, tags: rows };
}

interface FilterPreset {
  id: string;
  include: readonly string[];
}

function activePreset({ include, exclude }: TagChoice, presets: readonly FilterPreset[]) {
  if (!exclude.length && include.length) {
    return presets.find(p => p.include.length === include.length && include.every(id => p.include.includes(id)));
  }
}

/** 快捷项是一组标签的简称。反选和任意组合原样保留，不能误显示为「不限」。 */
export function menuChoices(s: Selection, key: string, ids: readonly string[],
  presets: readonly FilterPreset[] = []) {
  const { include, exclude } = rowOf(s, key);
  const options = ids.filter(id => !presets.some(p => p.include.length === 1 && p.include[0] === id))
    .map(id => ({ id, value: presets.some(p => p.id === id) ? 'exact:' + id : id }));
  const preset = activePreset({ include, exclude }, presets);
  const exact = include.length === 1 ? options.find(o => o.id === include[0]) : undefined;
  const selected = exclude.length ? '*' : preset?.id ?? exact?.value ?? (include.length ? '*' : '');
  const pick = (value: string) => {
    if (!value) return replaceRow(s, key);
    const choice = presets.find(p => p.id === value);
    const option = options.find(o => o.value === value);
    if (choice) return replaceRow(s, key, choice.include);
    return option ? replaceRow(s, key, [option.id]) : s;
  };
  return { options, selected, pick };
}

export interface PickedTag {
  key: string;
  id: string;
  negative: boolean;
  preset?: boolean;
}

/** 摘要由当前选择推导。一个完整预设占一个标签，普通组合可以逐项移除。 */
export function pickedTags(s: Selection, key: string,
  presets: readonly FilterPreset[] = []): PickedTag[] {
  const { include, exclude } = rowOf(s, key);
  const preset = activePreset({ include, exclude }, presets);
  if (preset) return [{ key, id: preset.id, negative: false, preset: true }];
  return [
    ...include.map(id => ({ key, id, negative: false })),
    ...exclude.map(id => ({ key, id, negative: true })),
  ];
}

export function removeTag(s: Selection, tag: PickedTag): Selection {
  if (tag.preset) return replaceRow(s, tag.key);
  const { include, exclude } = rowOf(s, tag.key);
  return replaceRow(s, tag.key, include.filter(v => v !== tag.id), exclude.filter(v => v !== tag.id));
}

export function toggleTag(s: Selection, key: string, value: string, invert = false, single = false) {
  const { include, exclude } = rowOf(s, key);
  const without = (a: readonly string[]) => a.filter(x => x !== value);
  const toggle = (a: readonly string[]) => a.includes(value) ? without(a) : [...(single && !invert ? [] : a), value];
  return replaceRow(s, key, invert ? without(include) : toggle(include), invert ? toggle(exclude) : without(exclude));
}

export function avoidDislikes(s: Selection) {
  let result = s;
  for (const [id, { include, exclude }] of Object.entries(s.gifts)) {
    if (include.length && !include.includes('dislike') && !exclude.includes('dislike')) {
      result = toggleTag(result, giftField(id), 'dislike', true);
    }
  }
  return result;
}

export interface HandbookRow<T> {
  item: T;
  tags: Tags;
  gifts: ReactionTable;
}

export interface Breakdown {
  /** 选项及按其他条件算出的候选数，空值和零项分开。 */
  counts: Record<string, Map<string, number>>;
  /** 下拉单选替换整行，组合内加选才受当前行的「同时」和反选约束。 */
  singleCounts: Record<string, Map<string, number>>;
  totals: Record<string, number>;
  conflicts: number;
  /** 只有当前生效的条件缺少记录时才暂停列表，未命中用空数组表示。 */
  waiting?: readonly string[];
}
export const progressOf = (owned: boolean | null) => owned === null ? undefined : [owned ? 'owned' : 'missing'];

/** 切换上级时重新校验下级，统计上级可选数时同样忽略下级。 */
export type Children = Readonly<Record<string, readonly string[]>>;
export function limitChildren(s: Selection, parent: string, children: Children, rows: readonly Tags[]) {
  let next = s;
  const parents = s.tags[parent]?.include ?? [];
  for (const child of children[parent] ?? []) {
    if (!s.tags[child]) continue;
    const allowed = new Set(rows.filter(r => r[parent]?.some(v => parents.includes(v))).flatMap(r => r[child] ?? []));
    const { include, exclude } = s.tags[child];
    next = replaceRow(next, child, include.filter(v => allowed.has(v)), exclude.filter(v => allowed.has(v)));
  }
  return next;
}

/** 一次遍历统计各行。每个条目只计一次。同一组友邻的各格显示独立候选数。 */
export function browse<T>(rows: readonly HandbookRow<T>[], s: Selection, accepts: (item: T) => boolean, children: Children = {}) {
  const counts: Breakdown['counts'] = {};
  const replacements: Breakdown['singleCounts'] = {};
  const totals: Breakdown['totals'] = {};
  const found: T[] = [];
  let conflicts = 0;
  const selected = Object.entries(s.tags);
  const waiting = selected.map(([key]) => key).filter(key => rows.some(row => row.tags[key] == null));
  const gifts = hasGifts(s);
  const dependencies = Object.entries(children);
  for (const row of rows) {
    const { item, tags } = row;
    const available = !waiting.length && accepts(item);
    const failed = available ? selected.filter(([k, choice]) => !matchesTags(tags[k], choice, s.together[k])) : [];
    const passGifts = !gifts || matchesGifts(row.gifts, s.gifts, s.together.gifts);
    if (available && !failed.length && passGifts) {
      found.push(item);
      if (gifts && alsoDisliked(row.gifts, s.gifts)) conflicts++;
    }
    for (const [key, values] of Object.entries(tags)) {
      if (!values) continue;
      const options = counts[key] ??= new Map();
      const offered = dependencies.every(([parent, keys]) => !keys.includes(key) ||
        !s.tags[parent]?.include.length || s.tags[parent].include.some(value => tags[parent]?.includes(value)));
      if (!offered) continue;
      const inPool = available && passGifts && failed.every(([k]) => k === key || children[key]?.includes(k));
      if (inPool) totals[key] = (totals[key] ?? 0) + 1;
      const choice = s.tags[key];
      const single = choice && (s.together[key] || choice.exclude.length)
        ? (replacements[key] ??= new Map<string, number>()) : undefined;
      for (const value of values) {
        if (single) single.set(value, (single.get(value) ?? 0) + Number(inPool));
        const ok = inPool && (!choice || (!choice.exclude.some(v => v !== value && values.includes(v))
          && (!s.together[key] || choice.include.every(v => v === value || values.includes(v)))));
        options.set(value, (options.get(value) ?? 0) + Number(ok));
      }
    }
    if (available && !failed.length) totals.gifts = (totals.gifts ?? 0) + 1;
    for (const [id, reactions] of Object.entries(row.gifts)) {
      const options = counts[giftField(id)] ??= new Map();
      for (const reaction of reactions) options.set(reaction, (options.get(reaction) ?? 0) + Number(available && !failed.length));
    }
  }
  return { found, counts, singleCounts: { ...counts, ...replacements }, totals, conflicts, waiting };
}
