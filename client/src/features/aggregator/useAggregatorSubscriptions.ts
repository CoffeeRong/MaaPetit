/** 页面上的两张清单：购物清单和菜价提醒，怎么改购物清单里的件数，和提醒发不发得出去 */
import { useEffect, useMemo, useState } from 'react';
import type { TFunction } from 'i18next';
import { toast } from 'sonner';
import { usePriceAlerts } from '@/records/priceAlerts/store';
import { awaitsReminder, MAX_SHOPPING_ITEMS, normalizeShoppingName, type ShoppingItem } from '@/records/shoppingList';
import { readShoppingReminders, removeShoppingItem, setShoppingQuantity, useShoppingList } from '@/records/shoppingList/store';
import { canNotify } from '@/services/subscriptionNotification';
import { flushSaveConfigAsync, useAppStore } from '@/stores/appStore';
import { useWeixinSession } from '@/utils/weixinSession';
import type { AggregatorOverlay, AggregatorPanel } from './channelState';

export function useAggregatorSubscriptions({ activePanel, isDesktopRuntime, setOverlay, t }: {
  activePanel: AggregatorPanel;
  isDesktopRuntime: boolean;
  setOverlay: (overlay: AggregatorOverlay) => void;
  t: TFunction;
}) {
  const externalNotification = useAppStore((state) => state.externalNotification);
  const { canReceiveAutomatically } = useWeixinSession();
  /** null while it is being looked up */
  const [notificationConfigured, setNotificationConfigured] = useState<boolean | null>(null);
  const shoppingList = useShoppingList();
  const [reminderProduct, setReminderProduct] = useState<string | null>(null);
  const priceAlertCount = usePriceAlerts().length;

  useEffect(() => {
    if (!isDesktopRuntime || (activePanel !== 'shoppingList' && activePanel !== 'priceSubscriptions')) return;
    let active = true;
    setNotificationConfigured(null);
    void flushSaveConfigAsync()
      .then(async () => {
        if (active) return canNotify();
      })
      .then(
        (available) => {
          if (active && available !== undefined) setNotificationConfigured(available);
        },
        () => {
          if (active) setNotificationConfigured(false);
        },
      );
    return () => {
      active = false;
    };
  }, [activePanel, isDesktopRuntime, externalNotification, canReceiveAutomatically]);

  const quantities = useMemo(
    () => new Map(shoppingList.filter(item => item.quantity > 0).map((item) => [normalizeShoppingName(item.itemName), item.quantity])),
    [shoppingList],
  );
  const totalQuantity = shoppingList.reduce((sum, item) => sum + item.quantity, 0);

  const changeQuantity = (product: Omit<ShoppingItem, 'quantity'>, quantity: number, confirmed = false) => {
    const key = normalizeShoppingName(product.itemName);
    if (!quantities.has(key) && quantities.size >= MAX_SHOPPING_ITEMS) {
      toast.info(t('aggregator.shoppingLimit', { count: MAX_SHOPPING_ITEMS }));
      return;
    }
    if (quantity > 0) {
      setShoppingQuantity(product, quantity);
      return;
    }
    if (!confirmed && awaitsReminder(readShoppingReminders(), product.itemName)) {
      setOverlay({ type: 'removeShoppingItem', product });
      return;
    }
    if (!removeShoppingItem(product.itemName)) toast.error(t('aggregator.subscriptions.saveFailed'));
    else if (key === reminderProduct) setReminderProduct(null);
  };

  return { notificationConfigured, quantities, totalQuantity, changeQuantity, reminderProduct, setReminderProduct, priceAlertCount };
}
