import { useTranslation } from 'react-i18next';
import { Monitor } from 'lucide-react';
import type { ReactNode } from 'react';
import { isTauri } from '@/utils/paths';

interface DesktopOnlyWrapperProps {
  children: ReactNode;
  /** 当组件本身放在 .mp-card 内部时，使用全宽顶栏样式避免遮挡右侧控件 */
  embedded?: boolean;
}

/**
 * 在 WebUI 模式下为包裹的内容添加禁用遮罩和提示条（非绝对定位，避免遮挡右侧控件）。
 * Tauri 桌面端下透传子元素，无额外 DOM。
 */
export function DesktopOnlyWrapper({ children, embedded = false }: DesktopOnlyWrapperProps) {
  const { t } = useTranslation();

  if (isTauri()) {
    return <>{children}</>;
  }

  return (
    <div>
      <div
        className={
          embedded
            ? 'flex items-center gap-1.5 px-4 py-2 border-b border-border bg-warning/10 text-xs font-medium text-warning'
            : 'flex items-center gap-1.5 px-3 py-2 mb-2 rounded-md bg-warning/10 border border-warning/30 text-xs font-medium text-warning'
        }
      >
        <Monitor className="w-3.5 h-3.5 shrink-0" />
        <span>{t('common.desktopOnly')}</span>
      </div>
      <div className="opacity-45 pointer-events-none select-none" inert>
        {children}
      </div>
    </div>
  );
}
