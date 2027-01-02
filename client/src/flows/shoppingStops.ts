/** 购物清单选店。页面切走、账号或区服变化时，旧查询和购买回执都不能带到下一次。 */
import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { sourceForServer, type AggregatorSource } from '@/catalog/aggregatorSource';
import { useNeighborRecord } from '@/records/neighbors/store';
import { countPurchases, matchesPurchase, purchaseSnapshot, setPurchasesLeft, usePurchasesLeft } from '@/records/purchases/store';
import type { ShoppingItem } from '@/records/shoppingList';
import { replaceShoppingBatch } from '@/records/shoppingList/store';
import { afterShoppingStop, shoppingPlan, shoppingQuery, shoppingWants, type ShopStop } from '@/records/purchases';
import { offersToday, shopDay, type OffersToday } from '@/services/shopOffersService';
import { useAppStore } from '@/stores/appStore';

type Purchase = ReturnType<typeof purchaseSnapshot>;
type Receipt = {
  source: AggregatorSource;
  purchase: Purchase;
  before: readonly ShoppingItem[];
  after: readonly ShoppingItem[];
  pieces: number;
  charged: number;
};

const current = (source: AggregatorSource, purchase: Purchase) =>
  sourceForServer(useAppStore.getState().gameServer) === source && matchesPurchase(purchase, shopDay(source));

/** 先保存清单，成功后才扣共享件数。撤销只接受与最后一次操作完全相符的清单和额度。 */
export function buyShoppingStop(source: AggregatorSource, purchase: Purchase, before: readonly ShoppingItem[], stop: ShopStop, language = 'zh-CN'): Receipt | null {
  const change = afterShoppingStop(before, stop, language);
  if (!change || change.charged > purchase.left || !current(source, purchase)) return null;
  if (!replaceShoppingBatch(before, change.after)) return null;
  if (change.charged) countPurchases(purchase.day, change.charged);
  return { ...change, source, before, purchase: purchaseSnapshot(purchase.day) };
}

export function undoShoppingStop(source: AggregatorSource, receipt: Receipt): boolean {
  const { purchase, after, before, charged } = receipt;
  if (receipt.source !== source || !current(source, purchase) || !replaceShoppingBatch(after, before)) return false;
  if (charged) setPurchasesLeft(purchase.day, purchase.left + charged);
  return true;
}

export function useShoppingStops(items: readonly ShoppingItem[], source: AggregatorSource, language: string) {
  const day = shopDay(source);
  const { left, notice } = usePurchasesLeft(day);
  const account = useNeighborRecord(s => s.record?.accountKey);
  const wants = useMemo(() => shoppingWants(items), [items]);
  const [expanded, setExpanded] = useState(false);
  const [search, setSearch] = useState<OffersToday | null>(null);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [skipped, setSkipped] = useState<ReadonlySet<string>>(new Set());
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [conflict, setConflict] = useState(false);
  const request = useRef(0);

  useLayoutEffect(() => {
    setSearch(null);
    setProgress(null);
    setSkipped(new Set());
    setExpanded(false);
    setReceipt(null);
    setConflict(false);
    return () => { request.current++; };
  }, [account, source, day, language]);

  const plan = useMemo(() => search && search.day === day && left !== null
    ? shoppingPlan(wants, search, skipped, left, language) : null, [wants, search, day, skipped, left, language]);

  async function find() {
    if (progress || !wants.size || !account || day !== shopDay(source)) return;
    const token = ++request.current;
    const names = shoppingQuery(wants);
    const cancelled = () => token !== request.current || shopDay(source) !== day;
    setConflict(false);
    setExpanded(true);
    setSkipped(new Set());
    setSearch(null);
    setProgress({ done: 0, total: names.size });
    try {
      const found = await offersToday(names, done => setProgress({ done, total: names.size }), { source, language, cancelled });
      if (!cancelled()) setSearch(found);
    } finally {
      if (token === request.current) setProgress(null);
    }
  }

  const purchase = purchaseSnapshot(day);
  function buy(stop: ShopStop) {
    const saved = buyShoppingStop(source, purchase, [...wants.values()], stop, language);
    setReceipt(saved);
    setConflict(!saved);
  }
  function undo() {
    if (!receipt) return;
    const undone = undoShoppingStop(source, receipt);
    setConflict(!undone);
    if (undone) setReceipt(null);
  }
  function quota(count: number) {
    if (current(source, purchase)) {
      setPurchasesLeft(day, count);
      setReceipt(null);
    }
  }
  return {
    left, notice, quota, wants, expanded, progress, search, plan, receipt, conflict, buy, undo, find,
    toggle: () => search ? setExpanded(!expanded) : void find(),
    skip: (star: string) => setSkipped(old => new Set([...old, star])),
    skipped, restore: () => setSkipped(new Set()),
  };
}
