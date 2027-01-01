import { PageHeader } from '@/components/ui/PageFrame';
import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { albumHeaderLayout } from './albumHeaderLayout';
import './PhotoAlbumHeader.css';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import {
  Download,
  Eye,
  EyeOff,
  FolderSearch,
  Loader2,
  RefreshCw,
  ShieldCheck,
  UserRound,
} from 'lucide-react';
import { directoryDisplayName, maskUid, maskUidInPath } from '@/utils/photoAlbum';
import { Segmented } from '@/components/ui/Segmented';
import type { ScreenshotFolder } from '@/services/screenshotAlbum';
import type { PhotoAlbumAccount, PhotoAlbumSource } from '@/services/photoAlbumService';
import { SelectDropdown } from '@/components/ui/SelectDropdown';
import { ActionMenu } from '@/components/ui/ActionMenu';
import { Button } from '@/components/ui/Button';
import { StatusBadge } from '@/components/ui/StatusBadge';

export interface PhotoAlbumHeaderProps {
  source: PhotoAlbumSource;
  onSourceChange: (source: PhotoAlbumSource) => void;
  folders: readonly ScreenshotFolder[];
  folderKey?: string;
  onSelectFolder: (key: string) => void;
  totalCount: number;
  accounts: readonly PhotoAlbumAccount[];
  activeAccount: PhotoAlbumAccount | null;
  revealUid: boolean;
  onToggleRevealUid: () => void;
  onSelectAccount: (uid: string) => void;
  scanning: boolean;
  displayDir: string;
  onRescan: () => void;
  onPickSourceDir: () => void;
  exporting: boolean;
  selectedCount: number;
  visibleCount: number;
  onExport: () => void;
}

export function PhotoAlbumHeader({
  source,
  onSourceChange,
  folders,
  folderKey,
  onSelectFolder,
  totalCount,
  accounts,
  activeAccount,
  revealUid,
  onToggleRevealUid,
  onSelectAccount,
  scanning,
  displayDir,
  onRescan,
  onPickSourceDir,
  exporting,
  selectedCount,
  visibleCount,
  onExport,
}: PhotoAlbumHeaderProps) {
  const { t } = useTranslation();

  const activeUid = activeAccount?.uid.trim() ?? '';
  const displayedUid = revealUid ? activeUid : maskUid(activeUid);
  const accountOptions = useMemo(
    () =>
      accounts.map((acc) => {
        const uid = revealUid ? acc.uid : maskUid(acc.uid);
        return {
          value: acc.uid,
          label: `${uid} (${acc.photoCount})`,
          renderLabel: <>{uid}<span className="album-account-count"> ({acc.photoCount})</span></>,
        };
      }),
    [accounts, revealUid],
  );

  const sources: { value: PhotoAlbumSource; label: string; disabled: boolean }[] = [
    { value: 'game', label: t('photoAlbum.game'), disabled: exporting },
    { value: 'fishing', label: t('photoAlbum.fishing'), disabled: exporting },
    { value: 'feast', label: t('photoAlbum.feast'), disabled: exporting },
    { value: 'panorama', label: t('photoAlbum.panorama'), disabled: exporting },
  ];
  const exportCount = selectedCount > 0 ? selectedCount : visibleCount;
  const isScreenshot = source !== 'game';
  const pickLabel = isScreenshot ? t('photoAlbum.pickFolder') : t('photoAlbum.selectGameDir');
  const menuLabel = displayDir ? directoryDisplayName(displayDir) : pickLabel;
  const slot = useRef<HTMLDivElement>(null);
  const sourceTabs = useRef<HTMLDivElement>(null);
  const directory = useRef<HTMLButtonElement>(null);
  const icon = useRef<HTMLButtonElement>(null);
  const [layout, setLayout] = useState<ReturnType<typeof albumHeaderLayout>>('dropdown');
  const dropdown = layout === 'dropdown';
  const directoryIcon = <FolderSearch className="h-3.5 w-3.5" />;
  useLayoutEffect(() => {
    const area = slot.current, labels = sourceTabs.current, folder = directory.current;
    const header = area?.closest('.album-page-header');
    if (!area || !labels || !header || typeof ResizeObserver === 'undefined') return;
    const menu = header.querySelector<HTMLElement>('.album-directory');
    const actions = header.querySelector<HTMLElement>('.mp-page-header-right');
    const width = (node: Element | null) => node?.getBoundingClientRect().width ?? 0;
    const update = () => {
      if (!area.clientWidth) return;
      const sourceWidth = width(labels);
      if (!sourceWidth) {
        setLayout('dropdown');
        return;
      }
      // On a large resize the previous layout can temporarily put all actions on line two.
      // Charge their width to line one before deciding which labels still fit.
      const slotRect = area.getBoundingClientRect();
      const wrapped = actions && actions.getBoundingClientRect().top >= slotRect.bottom;
      const gap = parseFloat(getComputedStyle(header).columnGap) * (header.currentCSSZoom || 1);
      const room = slotRect.width + width(menu) - (wrapped ? width(actions) + gap : 0);
      setLayout(albumHeaderLayout(room, sourceWidth, width(folder), width(icon.current)));
    };
    const observer = new ResizeObserver(update);
    for (const element of [area, labels, folder, icon.current, menu, actions]) if (element) observer.observe(element);
    update();
    return () => observer.disconnect();
  }, [isScreenshot]);

  const exportLabel =
    selectedCount > 0
      ? t('photoAlbum.exportSelected', { count: selectedCount })
      : t('photoAlbum.exportAll', { count: visibleCount });
  const sourceMenuItems = [
    {
      label: t('photoAlbum.rescan'),
      icon: <RefreshCw className={clsx('size-4', scanning && 'animate-spin')} />,
      onSelect: onRescan,
      disabled: scanning || exporting || !displayDir,
    },
    {
      label: pickLabel,
      disabled: exporting,
      icon: <FolderSearch className="size-4" />,
      onSelect: onPickSourceDir,
    },
  ];

  return (
    <PageHeader
      className="album-page-header"
      title={t('photoAlbum.title')}
      navigation={
        <div className="album-source" ref={slot}>
          {/* Measure the same Segmented at its natural width, even while the dropdown is in use. */}
          <div ref={sourceTabs} className="album-source-tabs" inert={dropdown} aria-hidden={dropdown}>
            <Segmented
              size="sm"
              ariaLabel={t('photoAlbum.source')}
              value={source}
              onChange={onSourceChange}
              options={sources}
            />
          </div>
          {!isScreenshot && (
            <div className="album-measures" inert aria-hidden="true">
              <Button className="max-w-[220px]" variant="quiet" ref={directory} icon={directoryIcon}>
                <span className="truncate">{menuLabel}</span>
              </Button>
              <Button variant="quiet" ref={icon} icon={directoryIcon} iconOnly ariaLabel={menuLabel} />
            </div>
          )}
          {dropdown && (
            <SelectDropdown
              value={source}
              disabled={exporting}
              options={sources}
              onChange={(value) => onSourceChange(value as PhotoAlbumSource)}
              ariaLabel={t('photoAlbum.source')}
              className="w-fit max-w-full"
              triggerClassName="mp-control-sm max-w-[160px]"
              align="start"
            />
          )}
        </div>
      }
      context={
        <>
          <StatusBadge
            tone="accent"
            icon={<ShieldCheck className="h-3 w-3 shrink-0" />}
            tooltip={t('photoAlbum.readOnlyTooltip')}
            className="album-readonly"
          >
            {t('photoAlbum.readOnlyBadge')}
          </StatusBadge>
          {accounts.length > 0 && displayedUid !== activeUid && (
            <StatusBadge
              tone="accent"
              icon={<ShieldCheck className="h-3 w-3 shrink-0" />}
              tooltip={t('photoAlbum.uidPrivacyStatus')}
            >
              {t('photoAlbum.uidMaskedStatus')}
            </StatusBadge>
          )}
          {totalCount > 0 && (
            <span className="album-count text-xs text-text-muted tabular-nums shrink-0">
              {t('photoAlbum.photoCountPill', { count: totalCount })}
            </span>
          )}
        </>
      }
      actions={
        <>
          {isScreenshot && source !== 'panorama' && folders.length > 0 && (
            <SelectDropdown
              className="album-folder"
              value={folderKey ?? ''}
              options={folders.map((folder) => ({
                value: folder.key,
                label: folder.labels.join(' / '),
                description: maskUidInPath(folder.path),
              }))}
              onChange={onSelectFolder}
              disabled={exporting}
              ariaLabel={t('photoAlbum.folder')}
              triggerClassName="mp-control-sm max-w-[clamp(100px,16vw,230px)]"
              minMenuWidth={320}
            />
          )}
          {accounts.length > 0 && (
            <div className="flex items-center gap-1">
              {accounts.length > 1 ? (
                <SelectDropdown
                  className="album-account"
                  value={activeAccount?.uid ?? ''}
                  options={accountOptions}
                  disabled={exporting}
                  onChange={onSelectAccount}
                  ariaLabel={t('photoAlbum.accountSelectLabel')}
                  triggerLeading={<UserRound className="h-3.5 w-3.5 text-text-muted shrink-0" />}
                  triggerClassName="mp-control-sm"
                  minMenuWidth={180}
                />
              ) : (
                <span className="inline-flex items-center gap-1.5 h-[var(--mp-control-height)] px-2.5 rounded-md border border-border bg-bg-elevated text-body font-mono text-text-secondary tabular-nums">
                  <UserRound className="h-3.5 w-3.5 text-text-muted shrink-0" />
                  <span>{displayedUid}</span>
                </span>
              )}
              <Button
                variant="quiet"
                iconOnly
                icon={revealUid ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                ariaLabel={revealUid ? t('photoAlbum.hideUid') : t('photoAlbum.showUid')}
                tooltip={revealUid ? t('photoAlbum.hideUid') : t('photoAlbum.showUid')}
                onClick={onToggleRevealUid}
              />
            </div>
          )}

          {isScreenshot ? (
            <>
              <Button
                variant="quiet"
                iconOnly
                icon={<RefreshCw className={clsx('size-4', scanning && 'animate-spin')} />}
                tooltip={t('photoAlbum.rescan')}
                ariaLabel={t('photoAlbum.rescan')}
                disabled={scanning || exporting}
                onClick={onRescan}
              />
              {source !== 'panorama' && (
                <Button
                  variant="quiet"
                  iconOnly
                  icon={<FolderSearch className="size-4" />}
                  tooltip={pickLabel}
                  ariaLabel={pickLabel}
                  disabled={exporting}
                  onClick={onPickSourceDir}
                />
              )}
            </>
          ) : (
            <ActionMenu
              className="album-directory"
              label={menuLabel}
              tooltip={displayDir || pickLabel}
              icon={directoryIcon}
              items={sourceMenuItems}
              showLabel={layout === 'full'}
            />
          )}

          <Button
            className="album-export"
            variant="primary"
            icon={exporting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
            collapseLabel
            tooltip={exportLabel}
            ariaLabel={exportLabel}
            disabled={exporting || scanning || exportCount === 0}
            onClick={onExport}
          >
            {exportLabel}
          </Button>
        </>
      }
    />
  );
}
