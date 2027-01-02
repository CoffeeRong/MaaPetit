/**
 * 「同步万象收藏」照着读到的改收集标记，都是扫描时登录的那个账号的。几本图鉴的在它的标记记录里，一次写完；菜品的在它的料理记录里，做菜的任务
 * 也往那里加。存给谁、该补哪些、能问哪些都在 `records/album` 里算。
 */
import {
  albumRights, correctAlbum, reviewRows, CREATURE_KINDS, CREATURE_TABS, creatureCounts, formatAlbumSyncMessage, handbookOf, inHandbook, planOfSync, removedMarks, removableMarks,
  type AlbumGroup, type AlbumOwner, type AlbumResults, type AlbumRights, type AlbumStale, type AlbumSyncPlan,
} from '@/records/album';
import { askableMarks, recallChoices } from '@/records/album/store';
import { readDishMarks, saveDishMarks } from '@/records/cooking/store';
import type { MarkId, Marks, MarksToSave } from '@/records/marks';
import { allMarked, marked, readMarks, saveMarks, type AccountMarks } from '@/records/marks/store';
import { creatureHandbook, creatureRadiantHandbook } from '@/catalog/handbookCreatures';
import i18n from '@/i18n';

/**
 * 照这个账号现在的标记算，一样也不改：要存给的那个，说不准时是要拿去问玩家的那个（`albumRights`）。`answer`：问过的，玩家说存给谁。读不出来就
 * reject。先调用 `loadLivingNames(results)`。只有成功的扫描和重放才传入 recall，按本次账号复核历史更正。
 */
export async function planAlbumSync(results: AlbumResults, owner: AlbumOwner, answer: string | null = null, recall = false) {
  const named = owner.account ?? null;
  let marks = await readMarks(named);
  const rights = albumRights(owner, answer);
  const whose = rights.savesTo ?? rights.asksFor(marks.known);
  if (whose !== named) marks = await readMarks(whose);
  const { account, of } = marks;
  const dishes = results.dishes && await readDishMarks(account);
  const radiant = of(creatureRadiantHandbook).marked;
  const build = (input: AlbumResults) => planOfSync(input, (group) => {
    const marks: Marks = inHandbook(group) ? of(handbookOf(group)) : dishes!;
    return { ...marks, askable: askableMarks(rights, group, marks) };
  }, radiant);

  // 更正前后用同一份账号快照，不能用这次刚补的标记替历史纠错作证。
  const initial = build(results);
  const hits = recall && initial.totalUnmatched ? recallChoices(results, reviewRows(initial)) : [];
  const prior = hits.length && rights.savesTo === account ? { collected: of(creatureHandbook).marked, radiant } : undefined;
  const { updated, applied, pending } = correctAlbum(results, hits, 'memory', prior);
  const plan = applied ? build(updated) : initial;
  return { account, plan: rights.whole ? plan : { ...plan, whole: {} }, updated, applied, pending };
}

/** 生物图鉴各页现在收集了几种，给扫描跳过没变的页。说不准标全了没有的页不在里面，那样的要再读一遍；还没读到时是 null */
export function readCreatureCounts() {
  const caught = marked(creatureHandbook);
  const counts = caught && creatureCounts(caught);
  return counts && Object.fromEntries(CREATURE_TABS.filter((tab) => allMarked(creatureHandbook, [CREATURE_KINDS[tab]])).map((tab) => [tab, counts[tab]]));
}

/** 标上或者取消。菜品先写：它没写进去，别的也不写；几本图鉴的没写进去，再来一次只补没写的那些 */
async function save(account: string, groups: readonly { group: AlbumGroup; ids: readonly MarkId[] }[], on: boolean,
  whole: MarksToSave['whole'] = {}, radiant: readonly string[] = [], unmarkBefore?: string): Promise<AccountMarks> {
  const dishes = groups.flatMap(({ group, ids }) => (inHandbook(group) ? [] : ids.map(String)));
  if (dishes.length) await saveDishMarks(account, { add: on ? dishes : [], remove: on ? [] : dishes }, unmarkBefore);
  const books = groups.flatMap(({ group, ids }) => (inHandbook(group) ? [{ handbook: handbookOf(group), ids }] : []));
  if (on && radiant.length) books.push({ handbook: creatureRadiantHandbook, ids: radiant });
  try {
    return await saveMarks(account, on ? { seen: books, whole } : { unmarkBefore, ticked: books.map(({ handbook, ids }) => ({ handbook, add: [], remove: ids })) });
  } catch (error) {
    if (!dishes.length) throw error;
    throw new Error(i18n.t('album.onlyDishesSaved', { error: error instanceof Error ? error.message : String(error) }));
  }
}

/** 补上计划里的，返回补好以后的标记和给玩家看的话。已经标着的不变；没存下就 reject，原因在里面 */
export async function commitAlbumSync(account: string, plan: AlbumSyncPlan): Promise<{ marks: AccountMarks; message: string }> {
  const marks = await save(account, plan.changes.map(({ group, add }) => ({ group, ids: add })), true, plan.whole, plan.radiant);
  return { marks, message: formatAlbumSyncMessage(plan) };
}

/** 取消这些标记，没存下就 reject。确认之前手动改过的其他标记不受影响 */
export async function unmarkStale(account: string, stale: readonly AlbumStale[], rights: AlbumRights): Promise<readonly AlbumStale[]> {
  if (rights.savesTo !== account || !rights.unmarksBefore) return [];
  const hasDishes = stale.some(entry => entry.group === 'cuisine');
  const marks = await readMarks(account);
  const dishes = hasDishes ? await readDishMarks(account) : null;
  const removable = removableMarks(stale, marks.of(creatureRadiantHandbook).marked, group =>
    askableMarks(rights, group, inHandbook(group) ? marks.of(handbookOf(group)) : dishes!));
  if (!removable.length) return [];
  const after = await save(account, removable, false, {}, [], rights.unmarksBefore);
  // The host checks again under the write lock. Only report items no longer marked.
  const remaining = hasDishes ? await readDishMarks(account) : null;
  return removedMarks(removable, group => inHandbook(group) ? after.of(handbookOf(group)).marked : remaining!.marked);
}
