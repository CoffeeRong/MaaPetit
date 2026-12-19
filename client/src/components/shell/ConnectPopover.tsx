import { useEffect, useLayoutEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useAppStore } from '@/stores/appStore';
import { useIsMobile } from '@/hooks/useIsMobile';
import { isTargetInsideOwnedSelectMenu } from '@/components/ui/SelectDropdown';
import { useShell } from './ShellContext';
import { positionSidebarPopover, sidebarSurface } from './SidebarPopover';
import { MobileSheet } from './MobileSheet';

export function ConnectPopover() {
  const { t } = useTranslation();
  const isMobile = useIsMobile();
  const currentPage = useAppStore((s) => s.currentPage);
  const {
    connectPopoverOpen,
    setConnectPopoverOpen,
    connectAnchorRef,
    activeConnectAnchorEl,
    setConnectionSlotEl,
    sidebarCollapsed,
  } = useShell();
  const panelRef = useRef<HTMLDivElement>(null);
  const prevPageRef = useRef(currentPage);

  useEffect(() => {
    if (prevPageRef.current !== currentPage) {
      prevPageRef.current = currentPage;
      if (connectPopoverOpen) {
        setConnectPopoverOpen(false);
      }
    }
  }, [currentPage, connectPopoverOpen, setConnectPopoverOpen]);

  useLayoutEffect(() => {
    if (!connectPopoverOpen) {
      setConnectionSlotEl(null);
      return;
    }
    if (isMobile) return;

    const anchor = activeConnectAnchorEl?.isConnected ? activeConnectAnchorEl : connectAnchorRef.current;
    if (anchor && panelRef.current) {
      return positionSidebarPopover(anchor, panelRef.current, sidebarCollapsed && anchor === connectAnchorRef.current);
    }
  }, [
    connectPopoverOpen,
    isMobile,
    activeConnectAnchorEl,
    connectAnchorRef,
    setConnectionSlotEl,
    sidebarCollapsed,
  ]);

  useEffect(() => {
    if (!connectPopoverOpen || isMobile) return;

    const handleMouseDown = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && panelRef.current?.contains(target)) return;
      if (target && connectAnchorRef.current?.contains(target)) return;
      if (isTargetInsideOwnedSelectMenu('connect-popover', target)) return;
      if (target?.closest?.('[data-connect-trigger="true"], [data-connection-dropdown="true"]')) {
        return;
      }
      setConnectPopoverOpen(false);
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      if (event.key === 'Escape') setConnectPopoverOpen(false);
    };

    document.addEventListener('mousedown', handleMouseDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleMouseDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [connectPopoverOpen, isMobile, connectAnchorRef, setConnectPopoverOpen]);

  if (!connectPopoverOpen) return null;

  if (isMobile) {
    return (
      <MobileSheet
        open={connectPopoverOpen}
        onClose={() => setConnectPopoverOpen(false)}
        title={t('connection.title')}
        maxHeight="78dvh"
      >
        <div ref={setConnectionSlotEl} />
      </MobileSheet>
    );
  }

  return (
    <div
      ref={panelRef}
      role="dialog"
      aria-label={t('connection.title')}
      className={`${sidebarSurface} z-40 w-[min(360px,calc(100vw-24px))] overflow-hidden`}
    >
      <div ref={setConnectionSlotEl} className="max-h-[min(480px,calc(100vh-110px))] overflow-y-auto" />
    </div>
  );
}
