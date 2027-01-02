/**
 * 今天在别人店里还能买几件。游戏里没有地方读得到，所以照玩家点过、填过的算，只在页面开着的时候记着。买来送友邻的记在友邻记录里，
 * 撤销送礼、换账号都跟着变。`day` 是游戏里的哪一天，由调用的人说。
 */
import { useEffect } from 'react';
import { create } from 'zustand';
import { isReading } from '@/records/account';
import { useRecordNotice, type RecordNotice } from '@/records/account/store';
import { giftsBought } from '@/records/neighbors';
import { useNeighborRecord } from '@/records/neighbors/store';
import { DAILY_PURCHASES, leftOf, quotaOf, type Buyer, type Quota } from './purchases';

export const usePurchases = create<{ quota: Quota }>(() => ({ quota: { account: null, day: '', left: DAILY_PURCHASES } }));

/** 页面上看着的那个账号。友邻记录没读到时当作没有买：记下玩家填的、点的时只能这样，页面上不能就这么说（`usePurchasesLeft`） */
function buyer(day: string): Buyer {
  const { record } = useNeighborRecord.getState();
  return { account: record?.accountKey ?? null, day, gifts: record ? giftsBought(record.sent, day) : 0 };
}

/** 最多还能买几件：买来送友邻的，知道多少减多少 */
export const purchasesLeft = (day: string): number => leftOf(usePurchases.getState().quota, buyer(day));

// A purchase or undo is valid only for the same buyer, day and unchanged quota, including gifts.
export function purchaseSnapshot(day: string) {
  const who = buyer(day);
  const { quota } = usePurchases.getState();
  return { ...who, quota, left: leftOf(quota, who) };
}

export function matchesPurchase(snapshot: ReturnType<typeof purchaseSnapshot>, day: string): boolean {
  const now = purchaseSnapshot(day);
  return now.account !== null && now.account === snapshot.account && day === snapshot.day &&
    now.quota === snapshot.quota && now.gifts === snapshot.gifts;
}

/** 玩家说还能买 `left` 件：从这会儿起照它算 */
export const setPurchasesLeft = (day: string, left: number): void => usePurchases.setState({ quota: quotaOf(left, buyer(day)) });

/** 又买了这么多件；再叫一次，再减一次 */
export const countPurchases = (day: string, pieces: number): void => setPurchasesLeft(day, purchasesLeft(day) - pieces);

export interface PurchasesLeft {
  /** 还能买几件；不知道今天给友邻买过几件时是 null */
  left: number | null;
  /** 那时最多这么多件：没有减去买来送友邻的，要和 `notice` 一起说 */
  most: number;
  /** 友邻记录还在读，等一会儿就知道 */
  reading: boolean;
  /** 页面上关于友邻记录要说的话 */
  notice: RecordNotice | null;
}

/** 页面上的「今天还能买几件」。要减去买来送友邻的，没打开过友邻的页面时还没有读过，这里去读 */
export function usePurchasesLeft(day: string): PurchasesLeft {
  usePurchases((state) => state.quota); // 填过、买过就变
  const state = useNeighborRecord();
  const { record } = state;
  const notice = useRecordNotice(useNeighborRecord);
  useEffect(() => {
    if (!record) void useNeighborRecord.getState().load();
  }, []);
  const most = purchasesLeft(day);
  return { left: record && most, most, reading: isReading(state), notice };
}
