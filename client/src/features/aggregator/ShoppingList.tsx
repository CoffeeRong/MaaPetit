import { gameItemName } from '@/catalog/itemNames';
import { catalogTagLabel } from '@/i18n/catalogLabels';
import { useRef, useState } from 'react';
import { Bell, BellRing, BellOff, Minus, Plus, Trash2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { normalizeShoppingName, type ShoppingItem, type ShoppingReminder } from '@/records/shoppingList';
import { removeShoppingReminder, useShoppingList, useShoppingReminders } from '@/records/shoppingList/store';
import type { AggregatorSource } from '@/catalog/aggregatorSource';
import { useShoppingStops } from '@/flows/shoppingStops';
import { ShoppingRoute, ShoppingStatus } from './ShoppingRoute';
import { SellerButton, type CodeRenderer } from './SellerCodes';
import { toast } from 'sonner';
import { uiLanguage } from '@/i18n';
import { FloatingScroll } from '@/components/ui/FloatingScroll';
import { ShoppingReminderPicker } from './ShoppingReminderPicker';
import { Button } from '@/components/ui/Button';
import { AggregatorItemVisual } from './AggregatorItemVisual';
import { listingIcons } from './listingIcons';

export function QuantityControl({ item, onChange, allowRemoval = false }: {
  allowRemoval?: boolean;
  item: ShoppingItem;
  onChange: (quantity: number) => void;
}) {
  const { t, i18n } = useTranslation();
  const [draft, setDraft] = useState<string>();
  const label = t('aggregator.quantity') + ' · ' + gameItemName(item.itemName, i18n.language);
  const removing = allowRemoval && item.quantity === 1;
  const minusLabel = removing ? t('aggregator.removeShoppingItem') : '− ' + label;
  return <div className="mp-segmented shrink-0 [&_.mp-action]:[--mp-action-size:var(--mp-control-xs)]">
    <Button size="sm" iconOnly icon={<Minus size={14} />} ariaLabel={minusLabel} tooltip={removing ? t('common.delete') : undefined}
      disabled={!allowRemoval && item.quantity <= 1} onClick={() => onChange(item.quantity - 1)} />
    <input aria-label={label} inputMode="numeric" value={draft ?? item.quantity}
      className="w-7 min-w-0 bg-transparent text-center tabular-nums text-body font-semibold text-accent"
      onFocus={e => e.currentTarget.select()}
      onChange={e => {
        const value = e.target.value;
        if (!/^\d*$/.test(value) || !Number.isSafeInteger(Number(value))) return;
        setDraft(value);
        if (Number(value) > 0) onChange(Number(value));
      }}
      onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur(); }}
      onBlur={() => {
        if (allowRemoval && draft && Number(draft) === 0) onChange(0);
        setDraft(undefined);
      }} />
    <Button size="sm" iconOnly icon={<Plus size={14} />} ariaLabel={'+ ' + label}
      onClick={() => onChange(item.quantity + 1)} />
  </div>;
}

export function ShoppingList({
  nameOf, onQuantity, source, shopWindow, renderCode, onReminder, selected, closePanel, notificationConfigured, onOpenNotificationSettings,
}: {
  nameOf: (name: string) => string;
  onQuantity: (item: ShoppingItem, quantity: number) => void;
  source: AggregatorSource;
  shopWindow: number;
  renderCode: CodeRenderer;
  /** Where nothing can remind, there is nothing about it */
  onReminder?: (key: string) => void;
  notificationConfigured: boolean | null;
  onOpenNotificationSettings: () => void;
  selected: string | null;
  closePanel: () => void;
}) {
  const { t, i18n } = useTranslation();
  const reminderList = useRef<HTMLDivElement>(null);
  const items = useShoppingList();
  const reminders = useShoppingReminders();
  const route = useShoppingStops(items, source, i18n.language);
  const product = items.find(item => normalizeShoppingName(item.itemName) === selected);
  const panelOpen = !!product;
  const groups = new Map<string, ShoppingReminder[]>();
  for (const reminder of onReminder ? reminders : []) {
    const key = normalizeShoppingName(reminder.itemName);
    const group = groups.get(key);
    if (group) group.push(reminder);
    else groups.set(key, [reminder]);
  }
  const current = selected ? groups.get(selected) : undefined;
  const show = (name: string) => {
    if (reminderList.current) reminderList.current.scrollTop = 0;
    onReminder?.(normalizeShoppingName(name));
  };
  const picker = (name: string, additional = false) => <ShoppingReminderPicker itemName={name}
    displayName={name ? nameOf(name) : ''} reminders={reminders} onAdded={() => show(name)} additional={additional} />;
  const time = new Intl.DateTimeFormat(uiLanguage(i18n.language), { dateStyle: 'medium', timeStyle: 'short' });
  const removeAlert = (id: string) => {
    if (removeShoppingReminder(id)) {
      toast.success(t('aggregator.subscriptions.removed'));
    } else {
      toast.error(t('aggregator.subscriptions.saveFailed'));
    }
  };
  return <div className="mp-page-panes flex min-h-0 flex-1">
    <FloatingScroll frameClassName={panelOpen ? 'flex-1 @max-[860px]:hidden!' : 'flex-1'}
      className="mp-pane-scroll px-[var(--mp-page-gutter)] py-4 @container">
      <ShoppingRoute route={route} nameOf={nameOf} renderCode={renderCode} />
      {!items.length ? <p className="min-h-56 grid place-items-center text-center text-text-secondary">
        {t('aggregator.shoppingEmpty')}
      </p> : <section aria-label={t('aggregator.shoppingList')} className="mp-card divide-y divide-border">
        <div className="mp-pane-heading flex flex-wrap items-center justify-between gap-2 px-3 py-2">
          <h2 className="font-semibold">{t('aggregator.shoppingList')}</h2>
          <span className="text-caption text-text-secondary">{t('aggregator.route.kinds', {
            wanted: route.wants.size, reminders: items.length - route.wants.size,
          })}</span>
        </div>
        {items.map(item => {
          const name = item.itemName;
          const key = normalizeShoppingName(name);
          const alerts = groups.get(key);
          const count = alerts?.filter(alert => !alert.sentAt).length ?? 0;
          return <article key={key} className={`flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5 ${selected === key ? 'bg-[var(--mp-accent-soft)]' : ''}`}>
            <div className="flex min-w-0 flex-[1_1_226px] items-center gap-3">
              <AggregatorItemVisual language={i18n.language} variant="compact" icons={listingIcons('shop', { item_name: name })} />
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                  <h3 className="min-w-0 font-semibold [overflow-wrap:anywhere]">{nameOf(name)}</h3>
                  {[item.catalogCategory, item.catalogQuality].map((tag, i) =>
                    tag && <span key={i} className="mp-badge mp-badge-neutral">{catalogTagLabel(tag, i18n.language)}</span>)}
                </div>
                <ShoppingStatus reminderOnly={!item.quantity} allocation={route.expanded ? route.plan?.rows.get(key) : undefined} />
              </div>
            </div>
            <div className="ms-auto flex max-w-full flex-wrap items-center justify-end gap-1">
              <SellerButton key={`${source}:${shopWindow}`} itemName={name} source={source}
                renderCode={renderCode} />
              <div className="flex min-w-[94px] justify-center">
                {item.quantity ? <QuantityControl item={item} onChange={value => onQuantity(item, value)} />
                  : <Button size="sm" onClick={() => onQuantity(item, 1)}>{t('aggregator.route.include')}</Button>}
              </div>
              {onReminder && (alerts ? <Button iconOnly icon={<Bell size={16} className={count ? 'text-accent -translate-x-0.5 translate-y-0.5' : 'text-accent'} />}
                trailing={<ReminderBadge count={count} />} aria-expanded={panelOpen && selected === key}
                aria-controls={panelOpen ? 'shopping-reminders' : undefined}
                ariaLabel={t('aggregator.subscriptions.title') + ' ' + nameOf(name) + (count ? ' (' + count + ')' : '')}
                tooltip={t('aggregator.subscriptions.title')} onClick={() => show(name)} /> : picker(name))}
              <Button iconOnly icon={<Trash2 size={16} />} ariaLabel={t('aggregator.removeShoppingItem')}
                tooltip={t('common.delete')} onClick={() => onQuantity(item, 0)} />
            </div>
          </article>;
        })}
      </section>}
    </FloatingScroll>
    {panelOpen && <aside id="shopping-reminders" aria-label={t('aggregator.subscriptions.title')}
      className="flex flex-col min-h-0 w-[316px] bg-bg-secondary @max-[860px]:w-full">
      <FloatingScroll ref={reminderList} className="mp-pane-scroll">
        <header className="mp-pane-heading flex items-center gap-2 px-4 py-2">
          <BellRing size={16} className="text-accent" />
          <h2 className="font-semibold flex-1" data-mp-tooltip={t('aggregator.subscriptions.hint')}>{t('aggregator.subscriptions.title')}</h2>
          {picker(product.itemName, true)}
          {notificationConfigured === false && <Button iconOnly icon={<BellOff size={16} className="text-warning" />}
            ariaLabel={t('aggregator.subscriptions.openNotificationSettings')}
            tooltip={t('aggregator.subscriptions.notificationSetupNotice')} onClick={onOpenNotificationSettings} />}
          <Button iconOnly icon={<X size={16} />} tooltip={t('common.close')} onClick={closePanel} />
        </header>
        <div className="px-4">
          {!current && <p className="py-6 text-center text-text-muted">{t('aggregator.subscriptions.empty')}</p>}
          {current?.map(alert => <div key={alert.id} className="flex items-center gap-2 py-1">
            <div className="min-w-0 flex-1 text-xs">
              <time className="block tabular-nums text-text-secondary" dateTime={new Date(alert.remindAt).toISOString()}>
                {time.format(alert.remindAt)}
              </time>
              <span className={alert.sentAt ? 'text-text-muted' : 'text-accent'}>
                {alert.unconfirmed ? t('notification.deliveryStatus.unknown')
                  : alert.sentAt ? t('aggregator.subscriptions.sent') : t('aggregator.subscriptions.pending')}
              </span>
            </div>
            <Button size="sm" iconOnly icon={<Trash2 size={15} />} ariaLabel={t('aggregator.subscriptions.remove')}
              tooltip={t('aggregator.subscriptions.remove')} onClick={() => removeAlert(alert.id)} />
          </div>)}
        </div>
      </FloatingScroll>
    </aside>}
  </div>;
}

function ReminderBadge({ count }: { count: number }) {
  return count > 0 ? <span aria-hidden="true"
    className="pointer-events-none absolute top-0 start-5 inline-flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-accent px-0.5 text-micro font-semibold leading-none tabular-nums text-on-accent">
    {count}
  </span> : null;
}
