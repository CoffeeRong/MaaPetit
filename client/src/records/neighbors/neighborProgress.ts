/** 友邻记录里的送礼偏好：解锁了几条、这一条解锁了没有 */
import type { RecordAccount } from '@/records/account';
import type { Marked } from '@/records/marks';
import type { FoundGifts, GiftKey, NeighborRecord, NeighborsFound } from './neighborRecordStore';
import { neighborHandbook, type Gift, type neighbors } from '@/catalog/handbookNeighbors';
import { GIFT_REACTIONS, type GiftReaction } from '@/catalog/neighborGifts';

type Neighbor = (typeof neighbors)[number];

/** 这一条在记录里怎么认 */
export const giftKey = ({ name, itemId }: Pick<Gift, 'name' | 'itemId'>): GiftKey => (itemId === undefined ? `#${name}` : `${itemId}`);

/** 按记录里的类别和键找回原条目。即使只列出一种物品，标签也和点名的礼物分开。 */
export function preferenceByKey(neighbor: Neighbor, reaction: GiftReaction, key: GiftKey) {
  const gift = neighbor.gifts[reaction].find(entry => giftKey(entry) === key);
  return gift && { ...gift, reaction };
}

/** 这一条已经解锁、还没解锁，或者没记过 */
export type FoundState = 'found' | 'locked' | 'unknown';

export function foundState(found: FoundGifts | undefined, reaction: GiftReaction, gift: Pick<Gift, 'name' | 'itemId'>): FoundState {
  const known: boolean | undefined = found?.[reaction]?.[giftKey(gift)];
  return known === undefined ? 'unknown' : known ? 'found' : 'locked';
}

/** 点一下改成什么：没记过 → 已解锁 → 未解锁 → 没记过，点错了再点就能回去 */
export const NEXT_FOUND: Readonly<Record<FoundState, boolean | null>> = { unknown: true, found: false, locked: null };

/** 解锁过喜好的、已经入住的，和扫描时看到还没入住的（也读了喜好），肯定已经结识。只点过「还没入住」的说不准 */
export const metByRecord = (found: NeighborsFound, settled: Readonly<Record<string, boolean>>): string[] => [
  ...Object.keys(found).filter((id) => id in settled || Object.values(found[id]).some((gifts) => Object.values(gifts).includes(true))),
  ...Object.keys(settled).filter((id) => settled[id] && !(id in found)),
];

/**
 * 标了已结识的里面，哪些是这个账号的友邻。标记以前不分账号，有几个账号时每个都抄了一份，里面可能有别的账号结识的。扫描过喜好的就只看它自己的
 * 记录：扫描会看到它的每一位友邻，没看到的不是它的
 */
export function ownNeighbors<T extends { id: string }>(
  marked: readonly T[],
  { accounts, found, settled, sent }: NeighborRecord & { accounts: readonly RecordAccount[] },
): readonly T[] {
  const several = accounts.filter(({ uid }) => uid).length > 1;
  // 既有喜好又知道已经入住的，是扫描读到的
  if (!several || !Object.keys(found).some((id) => settled[id])) return marked;
  return marked.filter(({ id }) => id in found || id in settled || id in sent);
}

/** 已经结识了哪些友邻 */
export interface MetNeighbors {
  /** 标了的和肯定结识的；还不知道标了哪些时是 null */
  readonly met: Marked;
  /** 由喜好和入住记录推断、未被手动取消的友邻 */
  readonly certain: ReadonlySet<string>;
  /** 一共几位；两份有一份没读到就说不准，是 null */
  readonly count: number | null;
}

/** 手动取消优先于喜好和入住记录。重新标记时由收集标记模块同时撤掉取消记录。 */
export function metNeighbors(marked: Marked, record: Pick<NeighborRecord, 'found' | 'settled'> | null, unmarked: Marked = null): MetNeighbors {
  const certain = new Set((record ? metByRecord(record.found, record.settled) : []).filter((id) => neighborHandbook.ids.has(id) && !unmarked?.has(id)));
  const met = marked && new Set([...marked, ...certain]);
  return { met, certain, count: met && record ? met.size : null };
}

/** 今天给谁送礼 */
export interface GiftDay<T> {
  /** 已经入住的，没记过的也当作是；下面两栏合起来就是它 */
  housed: readonly T[];
  waiting: readonly T[];
  given: readonly T[];
  /** 还没入住，不能送 */
  away: readonly T[];
}

/** `met` 是已结识的，`day` 是游戏里的今天 */
export function giftDay<T extends { id: string }>(met: readonly T[], record: NeighborRecord & { accounts: readonly RecordAccount[] }, day: string): GiftDay<T> {
  const own = ownNeighbors(met, record);
  const housed = own.filter(({ id }) => record.settled[id] !== false);
  const isGiven = ({ id }: T) => record.sent[id]?.day === day;
  return { housed, waiting: housed.filter((neighbor) => !isGiven(neighbor)), given: housed.filter(isGiven), away: own.filter(({ id }) => record.settled[id] === false) };
}

/** 这一天有几件礼物是在别人店里买的 */
export const giftsBought = (sent: NeighborRecord['sent'], day: string): number =>
  Object.values(sent).filter((gift) => gift.bought && gift.day === day).length;

/** 解锁了几条、一共几条；这位友邻没有记录时是 null，不能说成一条都没解锁 */
export function foundCount(neighbor: Neighbor, found: FoundGifts | undefined): { count: number; total: number } | null {
  if (!found) return null;
  const states = GIFT_REACTIONS.flatMap((reaction) => neighbor.gifts[reaction].map((gift) => foundState(found, reaction, gift)));
  return { count: states.filter((state) => state === 'found').length, total: states.length };
}
