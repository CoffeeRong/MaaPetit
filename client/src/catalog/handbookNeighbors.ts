import data from '@/data/handbook/neighbors.json';
import { matchesHandbookQuery, type HandbookNames } from './gameNames';

/** 一位友邻喜好里的一条：一样东西，或者一个标签 */
export interface Gift {
  kind: string;
  name: string;
  /** 东西在游戏里的编号，服饰是友邻版的；标签没有 */
  itemId?: number;
  itemCount?: number;
  preview?: string[];
}

interface Neighbor {
  id: string;
  gameId: number;
  /** 体型：`large`、`medium` 或 `small`，决定能穿哪个尺码的友邻服饰 */
  size: string;
  names: HandbookNames;
  gender: string;
  birthday: { month: number; day: number };
  schedule: { out: string; home: string } | null;
  friendId: string | null;
  recipe: { names: HandbookNames };
  nickname: string;
  playerNicknames: string[];
  hobbies: string[];
  abilities: { level: number; name: string; desc: string; common?: boolean }[];
  bestieOutfit: { names: HandbookNames } | null;
  bond: { level: number; unlock: string }[];
  rewards: { level: number; name: string }[];
  gifts: Record<'love' | 'like' | 'dislike', Gift[]>;
  encounterIsletIds: string[];
}

export const neighbors: readonly Neighbor[] = data;
export const neighborById = new Map(neighbors.map((neighbor) => [neighbor.id, neighbor]));
/** A manual choice of not met applies to the same neighbors as a choice of met. */
const ids = new Set(neighborById.keys());
export const neighborHandbook = { id: 'neighbor', ids, unmarked: { id: 'neighbor-unmet', ids } };

/** By name, nickname and hobby */
export function filterNeighbors(query: string) {
  return neighbors.filter(({ names, nickname, hobbies }) => matchesHandbookQuery(query, ...Object.values(names), nickname, ...hobbies));
}

const activityHobbies: Readonly<Record<string, string>> = {
  ore: '敲矿', insect: '捕虫', shore: '赶海', fish: '钓鱼', riverFish: '钓鱼',
  seaFish: '钓鱼', specialty: '收获', crop: '收获',
};

export function getCompanions(activity: string) {
  const prefix = activityHobbies[activity];
  if (!prefix) return [];
  return neighbors.flatMap((neighbor) => {
    const hobby = neighbor.hobbies.find((label) => label.startsWith(prefix));
    if (!hobby) return [];
    const rank = hobby.endsWith('高手') ? 2 : hobby.endsWith('爱好者') ? 1 : 0;
    return [{ neighbor, hobby, rank }];
  }).sort((a, b) => b.rank - a.rank);
}
