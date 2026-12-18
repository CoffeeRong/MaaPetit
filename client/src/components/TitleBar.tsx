import { useState, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { Minus, Square, X, Copy } from 'lucide-react';
import { flushFileLogs, loggers } from '@/utils/logger';
import { hasCustomTitleBar } from './TopBarUpdateIndicator';

export function TitleBar() {
  return hasCustomTitleBar() ? <WindowControls /> : null;
}

function WindowControls() {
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

  return (
    <div className="mp-window-controls absolute right-0 top-0 z-[200] flex h-8" data-tauri-drag-region>
      <button
        onClick={handleMinimize}
        className="h-full flex items-center justify-center text-text-secondary hover:bg-bg-hover transition-colors"
        aria-label={t('windowControls.minimize')}
      >
        <Minus className="w-4 h-4" />
      </button>
      <button
        onClick={handleToggleMaximize}
        className="h-full flex items-center justify-center text-text-secondary hover:bg-bg-hover transition-colors"
        aria-label={isMaximized ? t('windowControls.restore') : t('windowControls.maximize')}
      >
        {isMaximized ? (
          <Copy className="w-3.5 h-3.5 rotate-180" />
        ) : (
          <Square className="w-3 h-3" />
        )}
      </button>
      <button
        onClick={handleClose}
        className="h-full flex items-center justify-center text-text-secondary hover:bg-red-500 hover:text-white transition-colors"
        aria-label={t('windowControls.close')}
      >
        <X className="w-4 h-4" />
      </button>
    </div>
  );
}
