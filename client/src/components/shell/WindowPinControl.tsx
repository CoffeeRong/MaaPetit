import { useRef, useState } from 'react';
import { Trans, useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { Pin, PinOff } from 'lucide-react';
import { useShallow } from 'zustand/react/shallow';

import { SidebarPopover } from './SidebarPopover';
import { pinnedOpacity } from '@/types/config';
import { useAppStore } from '@/stores/appStore';
import { Tooltip } from '../ui/Tooltip';
import { SwitchTrack } from '@/components/ui/SwitchTrack';

/**
 * 侧栏「窗口置顶（Pin）」入口。
 *
 * 穿透与透明度是 Windows 专属能力（Rust 侧 `CLICK_THROUGH_SUPPORTED` 在其它平台为 false），
 * 非 Windows 后端只保留置顶开关，不渲染用不了的控件。
 */
export function WindowPinControl({ collapsed }: { collapsed: boolean }) {
  const { t } = useTranslation();
  const { windowPin, setWindowPin, backendOS } = useAppStore(
    useShallow((state) => ({
      windowPin: state.windowPin,
      setWindowPin: state.setWindowPin,
      backendOS: state.backendOS,
    })),
  );

  // 后端 OS 未知（纯前端 dev 预览）时回退到浏览器判断，与 ActionItem 保持同一套约定。
  const isWindowsBackend = backendOS
    ? backendOS === 'windows'
    : navigator.userAgent.toLowerCase().includes('win');

  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const pinned = windowPin.enabled;
  const opacity = pinnedOpacity(windowPin);
  const clickThroughActive = pinned && windowPin.clickThrough && isWindowsBackend;

  return (
    <>
      {clickThroughActive && !open && (
        <div
          role="status"
          className="pointer-events-none absolute bottom-0 left-[calc(100%+20px)] h-8 flex items-center gap-1 rounded-lg bg-bg-elevated px-3 text-xs font-medium text-text-secondary shadow-md whitespace-nowrap"
        >
          <Trans
            i18nKey="windowPin.interact"
            components={{ keycap: <kbd className="mp-kbd mp-status-key" /> }}
          />
        </div>
      )}
      <Tooltip content={pinned ? t('windowPin.pinned') : t('windowPin.title')} className={open ? 'hidden' : undefined}>
        <button
          ref={buttonRef}
          type="button"
          data-testid="sidebar-window-pin"
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => setOpen((prev) => !prev)}
          aria-label={pinned ? t('windowPin.pinned') : t('windowPin.title')}
          className={clsx(
            'col-end-[-1] size-8 max-w-full rounded-[8px] inline-flex items-center justify-center transition-colors',
            pinned
              ? 'text-accent bg-[var(--mp-accent-soft)]'
              : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary',
          )}
        >
          {pinned ? <Pin className="size-4" /> : <PinOff className="size-4" />}
        </button>
      </Tooltip>

      {open && (
        <SidebarPopover anchorRef={buttonRef} collapsed={collapsed} label={t('windowPin.title')}
          onClose={() => setOpen(false)} className="w-[19rem] px-3 py-2 space-y-2 text-xs text-text-secondary">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold text-text-primary">{t('windowPin.title')}</span>
            <button
              type="button"
              role="switch"
              aria-checked={pinned}
              onClick={() => setWindowPin({ enabled: !pinned })}
              className="inline-flex items-center"
              aria-label={t('windowPin.enable')}
            >
              <SwitchTrack checked={pinned} compact />
            </button>
          </div>

          {isWindowsBackend && (
            <div className="space-y-1">
              <div className="flex items-center justify-between gap-2">
                <span>{t('windowPin.clickThrough')}</span>
                {/* 穿透是持久化偏好，未置顶时也允许提前设置——否则不想开穿透的用户
                    必须先置顶（窗口立刻点不动）再按住 Alt 一手去关，纯属自找麻烦。 */}
                <button
                  type="button"
                  role="switch"
                  aria-checked={windowPin.clickThrough}
                  onClick={() => setWindowPin({ clickThrough: !windowPin.clickThrough })}
                  className="inline-flex items-center"
                  aria-label={t('windowPin.clickThrough')}
                >
                  <SwitchTrack checked={windowPin.clickThrough} compact />
                </button>
              </div>
            </div>
          )}

          {isWindowsBackend && (
            <div className={clsx('space-y-1', !pinned && 'opacity-50')}>
              <div className="flex items-center justify-between">
                <span>{t('windowPin.opacity')}</span>
                <span className="font-mono tabular-nums text-text-primary">
                  {opacity}%
                </span>
              </div>
              <input
                type="range"
                min={40}
                max={100}
                step={1}
                value={opacity}
                disabled={!pinned}
                onChange={(event) => setWindowPin({ opacity: Number(event.target.value) })}
                className="w-full accent-[var(--color-accent)] cursor-pointer disabled:cursor-not-allowed"
              />
            </div>
          )}
        </SidebarPopover>
      )}
    </>
  );
}
