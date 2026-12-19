import { useTranslation } from 'react-i18next';
import { useAppStore } from '@/stores/appStore';
import { isTauri, getDebugDir, getConfigDir, openDirectory } from '@/utils/paths';
import { loggers } from '@/utils/logger';

export function DirectoryButton({ kind }: { kind: 'config' | 'logs' }) {
  const { t } = useTranslation();
  const dataPath = useAppStore((state) => state.dataPath);
  if (!isTauri()) return null;
  async function open() {
    try {
      await openDirectory(await (kind === 'config' ? getConfigDir() : getDebugDir()));
    } catch (error) {
      loggers.ui.error('打开目录失败:', error);
    }
  }
  return (
    <button type="button" disabled={!dataPath} onClick={open} className="mp-btn mp-btn-sm">
      {t(kind === 'config' ? 'debug.openConfigDir' : 'debug.openLogDir')}
    </button>
  );
}
