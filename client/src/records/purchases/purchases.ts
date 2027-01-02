/** 每天在别人的格连商店购买家具和服饰的合计上限，购物清单、愿望单和送礼共用 */
export const DAILY_PURCHASES = 5;

/** 不算买来送友邻的，还能买几件，和它是哪个账号、哪一天的：给一个账号填的数，说不了另一个账号还能买几件 */
export interface Quota {
  account: string | null;
  day: string;
  left: number;
}

const pieces = (count: number) => Math.min(DAILY_PURCHASES, Math.max(0, Math.round(count)));

/** 谁在哪一天买，和这一天已经买来送过友邻几件。还没读到他的友邻记录时 `account` 是 null */
export interface Buyer {
  account: string | null;
  day: string;
  gifts: number;
}

/** 他今天还能买几件；换了一天就重新是全部 */
export const leftOf = (quota: Quota, { account, day, gifts }: Buyer): number =>
  pieces((quota.account === account && quota.day === day ? quota.left : DAILY_PURCHASES) - gifts);

/** 他今天还能买 `left` 件时，记下的是什么 */
export const quotaOf = (left: number, { account, day, gifts }: Buyer): Quota => ({ account, day, left: pieces(left) + gifts });
