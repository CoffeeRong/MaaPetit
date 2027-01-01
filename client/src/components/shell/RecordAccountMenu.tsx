import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown, UserRound } from 'lucide-react';
import clsx from 'clsx';
import { accountName } from '@/records/account';
import { useRecordDirectory } from '@/records/account/store';
import { AccountPicker } from '../ui/AccountPicker';
import { SidebarPopover } from './SidebarPopover';

export function RecordAccountMenu({ collapsed }: { collapsed: boolean }) {
  const { t } = useTranslation();
  const anchor = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const { directory, failed, refresh, picked, shown, select } = useRecordDirectory();
  const caption = shown ? accountName(shown) : t(failed ? 'records.retry' : 'records.fetching');
  const title = t('records.account');
  const name = title + ' · ' + caption + ' · ' + t(picked ? 'records.manual' : 'records.follow');
  return <>
    <button ref={anchor} type="button" onClick={() => { if (!open) void refresh(); setOpen(!open); }}
      aria-haspopup="dialog" aria-expanded={open} aria-label={name} data-mp-tooltip={open ? undefined : name}
      className={clsx('flex min-w-0 items-center justify-center rounded-md focus-visible:outline-2 focus-visible:outline-accent',
        collapsed ? 'size-8' : 'h-8 flex-1 gap-[3px]',
        picked || open ? 'text-accent bg-[var(--mp-accent-soft)]' : 'text-text-secondary hover:bg-bg-hover')}>
      <UserRound size={collapsed ? 17 : 15} className="shrink-0" aria-hidden="true" />
      {!collapsed && <>
        <span className="min-w-0 truncate text-caption font-medium tabular-nums">
          {shown ? accountName(shown, 'compact') : caption}
        </span>
        <ChevronDown size={13} className="shrink-0" aria-hidden="true" />
      </>}
    </button>
    {open && <SidebarPopover anchorRef={anchor} collapsed={collapsed} label={title}
      className="z-[155] w-[min(280px,calc(100vw-16px))] max-h-[70vh] overflow-y-auto p-2" onClose={() => setOpen(false)}>
      <h3 className="px-2 py-1.5 font-semibold text-sm text-text-primary">{title}</h3>
      {failed ? <button type="button" className="mp-btn mp-btn-sm" onClick={() => void refresh()}>{t('records.retry')}</button>
        : directory ? <AccountPicker accounts={directory.accounts.map(({ key, uid, is_active }) => ({
          key, label: uid ? accountName(key) : t('records.defaultRecord'), active: is_active,
        }))} selected={picked ?? ''} onSelect={key => {
          select(key || null);
          setOpen(false);
          anchor.current?.focus();
        }} /> : <p className="p-2 text-caption">{caption}</p>}
      <p className="text-caption text-text-muted p-2">{t('records.accountTip')}</p>
    </SidebarPopover>}
  </>;
}
