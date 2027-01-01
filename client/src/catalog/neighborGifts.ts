import type { TagChoice } from './handbookFilters';

/**
 * 图鉴按友邻喜好筛选的公用部分（料理、花、生物、家具和服饰）。这里只管「哪位友邻、哪种反应」，
 * 每件物品有什么反应见 giftReactions。
 */
export type GiftReaction = 'love' | 'like' | 'dislike';

export const GIFT_REACTIONS: readonly GiftReaction[] = ['love', 'like', 'dislike'];

/** ``neighbor`` 为 null 时不筛；``reactions`` 为空表示这位友邻有任何反应的物品 */
export interface NeighborGiftFilter {
  neighbor: string | null;
  reactions: GiftReaction[];
}

export const EMPTY_NEIGHBOR_GIFT_FILTER: NeighborGiftFilter = { neighbor: null, reactions: [] };

/** 某位友邻的反应符不符合筛选；``reactionsOf`` 给出这件物品在这位友邻那里的反应 */
export function matchesGiftFilter(
  filter: NeighborGiftFilter,
  reactionsOf: (neighborId: string) => readonly GiftReaction[],
): boolean {
  if (!filter.neighbor) return true;
  const reactions = reactionsOf(filter.neighbor);
  return filter.reactions.length === 0
    ? reactions.length > 0
    : reactions.some((reaction) => filter.reactions.includes(reaction));
}

export interface GiftCount {
  /** 有任何反应的件数 */
  any: number;
  byReaction: Readonly<Record<GiftReaction, number>>;
}

/** 每位友邻、每种反应各有几件 */
export function countGifts<T>(
  items: readonly T[],
  neighborIds: readonly string[],
  reactionsOf: (item: T, neighborId: string) => readonly GiftReaction[],
): Map<string, GiftCount> {
  return new Map(
    neighborIds.map((id) => {
      const byReaction: Record<GiftReaction, number> = { love: 0, like: 0, dislike: 0 };
      let any = 0;
      for (const item of items) {
        const reactions = reactionsOf(item, id);
        if (reactions.length) any += 1;
        for (const reaction of reactions) byReaction[reaction] += 1;
      }
      return [id, { any, byReaction }];
    }),
  );
}

/** 每个友邻的反应单独匹配。同一人的正选取并集，反选始终生效。 */
export type GiftChoices = Readonly<Record<string, TagChoice>>;
export type ReactionTable = Readonly<Record<string, readonly GiftReaction[]>>;

export function matchesGifts(gifts: ReactionTable, choices: GiftChoices, together: boolean) {
  let hits = 0;
  let required = 0;
  for (const [id, choice] of Object.entries(choices)) {
    const reactions = gifts[id] ?? [];
    if (reactions.some(value => choice.exclude.includes(value))) return false;
    if (choice.include.length) {
      required++;
      if (reactions.some(value => choice.include.includes(value))) hits++;
    }
  }
  return together ? hits === required : !required || hits > 0;
}
