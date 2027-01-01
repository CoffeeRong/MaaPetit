import { useState, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { Minus, Square, X, Copy, GripVertical } from 'lucide-react';
import { flushFileLogs, loggers } from '@/utils/logger';
import { hasCustomTitleBar } from './TopBarUpdateIndicator';

export function TitleBar({ canClose = true }: { canClose?: boolean }) {
  return hasCustomTitleBar() ? <WindowControls canClose={canClose} /> : null;
}

function WindowControls({ canClose }: { canClose: boolean }) {
  const { t } = useTranslation();
  const [isMaximized, setIsMaximized] = useState(false);

  // 监听窗口最大化状态变化（仅 Windows，用于切换最大化/还原按钮图标）
  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | null = null;

    const setup = async () => {
      try {
        const { getCurrentWindow } = await import('@tauri-apps/api/window');
        const appWindow = getCurrentWindow();

        if (disposed) return;
        setIsMaximized(await appWindow.isMaximized());

        // 监听窗口状态变化
        unlisten = await appWindow.onResized(async () => {
          setIsMaximized(await appWindow.isMaximized());
        });
        if (disposed) unlisten();
      } catch (err) {
        loggers.ui.warn('Failed to setup window state listener:', err);
      }
    };

    setup();

    return () => {
      disposed = true;
      unlisten?.();
    };
  }, []);

  const handleMinimize = async () => {
    try {
      const { getCurrentWindow } = await import('@tauri-apps/api/window');
      await getCurrentWindow().minimize();
    } catch (err) {
      loggers.ui.warn('Failed to minimize window:', err);
    }
  };

  const handleToggleMaximize = async () => {
    try {
      const { getCurrentWindow } = await import('@tauri-apps/api/window');
      await getCurrentWindow().toggleMaximize();
    } catch (err) {
      loggers.ui.warn('Failed to toggle maximize:', err);
    }
  };

  const handleClose = async () => {
    try {
      await flushFileLogs(1500);
      const { getCurrentWindow } = await import('@tauri-apps/api/window');
      await getCurrentWindow().close();
    } catch (err) {
      loggers.ui.warn('Failed to close window:', err);
    }
  };

  // Above the workspace and banners (10/20), below modal backdrops (50+).
  return (
    <div className="mp-window-controls absolute z-30 flex" data-tauri-drag-region>
      <span className="mp-window-grip" data-tauri-drag-region title={t('windowControls.drag')}>
        <GripVertical aria-hidden="true" className="pointer-events-none" size={16} />
      </span>
      <button
        onClick={handleMinimize}
        className="flex items-center justify-center text-text-secondary hover:bg-bg-hover transition-colors"
        aria-label={t('windowControls.minimize')}
      >
        <Minus className="w-4 h-4" />
      </button>
      <button
        onClick={handleToggleMaximize}
        className="flex items-center justify-center text-text-secondary hover:bg-bg-hover transition-colors"
        aria-label={isMaximized ? t('windowControls.restore') : t('windowControls.maximize')}
      >
        {isMaximized ? (
          <Copy className="w-3.5 h-3.5 rotate-180" />
        ) : (
          <Square className="w-3 h-3" />
        )}
      </button>
      <button
        data-maximized={isMaximized}
        onClick={handleClose}
        disabled={!canClose}
        className="flex items-center justify-center text-text-secondary enabled:hover:bg-red-500 enabled:hover:text-white disabled:opacity-40 transition-colors"
        aria-label={t('windowControls.close')}
      >
        <X className="w-4 h-4" />
      </button>
    </div>
  );
}
