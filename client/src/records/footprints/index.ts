import { footprintGroups, footprints, isGated, isSecret, type Footprint } from '@/catalog/footprints';

export const orders = ['ratio', 'gap', 'luca'] as const;
export type Order = typeof orders[number];
export interface Card {
  state: 'progress' | 'ready' | 'stamped';
  cleared: number;
  stage: number | null;
  current: number | null;
  stamp: string | null;
  at: string;
}
export interface Journal {
  cards: Record<string, Card>;
  scan: null | {
    at: string;
    last_full: string | null;
    whole: boolean;
    groups: Record<string, [number, number]>;
    seen: string[];
    unclear: string[];
  };
  sort: Order | null;
}

export const statuses = ['progress', 'ready', 'stamped', 'hidden', 'gated', 'review', 'old', 'unknown'] as const;
export type Status = typeof statuses[number];
export interface Row {
  item: Footprint;
  card?: Card;
  status: Status;
  reward?: Footprint['tiers'][number];
  gap: number | null;
  ratio: number | null;
}

export function journalOf(book: Journal | null) {
  const scan = book?.scan;
  const seen = new Set(scan?.seen);
  const unclear = new Set(scan?.unclear);
  const rows: Row[] = footprints.map(item => {
    const card = book?.cards[item.key];
    const status: Status = !scan ? 'unknown'
      : seen.has(item.key) && card?.state === 'ready' ? 'ready'
      : unclear.has(item.key) ? 'review'
      : seen.has(item.key) && card ? card.state
      : card ? 'old'
      : !scan.whole ? 'unknown'
      : isSecret(item) ? 'hidden' : isGated(item) ? 'gated' : 'review';
    const reward = card?.stage ? item.tiers[card.stage - 1] : undefined;
    const current = status === 'progress' ? card?.current : null;
    return {
      item, status, card, reward,
      gap: reward && current != null ? Math.max(0, reward.target - current) : null,
      ratio: reward && current != null ? current / reward.target : null,
    };
  });
  const groups = footprintGroups.map(item => ({
    name: item.group, road: item.road, number: item.group_no, counts: scan?.groups[item.group_no],
    rows: rows.filter(row => row.item.group_no === item.group_no),
  }));
  const totals = scan?.whole ? Object.values(scan.groups).reduce(([n,d],[a,b]) => [n + a,d + b], [0,0]) : null;
  const count = (s: Status) => rows.filter(row => row.status === s).length;
  const stamped = new Set(rows.filter(r => r.status === 'stamped').map(r => r.item.key));
  return { rows, groups, totals, count, stamped };
}

/** A missing reading is never a zero. Only current, identified stages are ranked. */
export function suggestions(rows: Row[], sort: Order) {
  const next = rows.filter(r => r.status === 'progress' && r.reward && r.gap !== null && r.ratio !== null);
  const weight = (r: Row) => sort === 'gap' ? r.gap! : sort === 'luca' ? -r.reward!.luca : -r.ratio!;
  next.sort((a, b) => weight(a) - weight(b));
  const rewards = next.reduce((s,r) => ({ points: s.points + r.reward!.footprints, luca: s.luca + r.reward!.luca }), { points: 0, luca: 0 });
  return { items: next, rewards };
}
