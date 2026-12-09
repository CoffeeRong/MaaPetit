import { useCallback, useEffect, useRef } from 'react';
import { CheckCircle, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useAppStore } from '@/stores/appStore';
import { clearUpdateCompleteInfo, setLastSeenAppVersion } from '@/services/updateService';
import { simpleMarkdownToHtml } from '@/services/contentResolver';
import { ModalPortal, useModalFocusTrap } from './ui/Modal';

/** Compatibility export: only displays notes after an upgrade, never installs. */
export function InstallConfirmModal() {
  const { t } = useTranslation();
  const info = useAppStore(state => state.justUpdatedInfo);
  const open = useAppStore(state => state.showInstallConfirmModal);
  const ref = useRef<HTMLDivElement>(null);

  const close = useCallback(() => {
    if (info) setLastSeenAppVersion(info.newVersion);
    useAppStore.getState().setShowInstallConfirmModal(false);
    useAppStore.getState().setJustUpdatedInfo(null);
  }, [info]);

  useModalFocusTrap({ containerRef: ref, active: Boolean(info) && open, onEscape: close });

  useEffect(() => {
    if (info && open) {
      clearUpdateCompleteInfo();
      setLastSeenAppVersion(info.newVersion);
    }
  }, [info, open]);

  if (!info || !open) return null;

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm"
        onMouseDown={event => {
          if (event.target === event.currentTarget) close();
        }}
      >
        <div
          ref={ref}
          role="dialog"
          aria-modal="true"
          aria-labelledby="update-changelog-title"
          data-testid="update-changelog"
          className="mxu-overlay-surface w-full max-w-xl max-h-[78vh] flex flex-col overflow-hidden rounded-xl border border-border bg-bg-secondary text-text-primary shadow-2xl"
        >
          <header className="px-5 py-4 border-b border-border flex items-start gap-3 shrink-0">
            <CheckCircle className="w-6 h-6 mt-0.5 text-success shrink-0" aria-hidden="true" />
            <div className="flex-1 min-w-0">
              <h2 id="update-changelog-title" className="font-semibold">
                {t('silentUpdate.updated', { version: info.newVersion })}
              </h2>
              <p className="text-xs text-text-secondary font-mono mt-1">
                {info.previousVersion} → {info.newVersion}
              </p>
            </div>
            <button
              type="button"
              onClick={close}
              aria-label={t('common.close')}
              className="p-1.5 rounded-lg hover:bg-bg-hover"
            >
              <X className="w-4 h-4" />
            </button>
          </header>
          <div className="p-5 overflow-y-auto min-h-0 text-sm leading-relaxed">
            {info.releaseNote ? (
              <div
                className="prose prose-sm max-w-none text-text-secondary"
                dangerouslySetInnerHTML={{ __html: simpleMarkdownToHtml(info.releaseNote) }}
              />
            ) : (
              <p className="text-text-muted">{t('mirrorChyan.noReleaseNotes')}</p>
            )}
          </div>
          <footer className="px-5 py-3 border-t border-border shrink-0 flex justify-end">
            <button
              type="button"
              onClick={close}
              className="px-4 py-2 rounded-lg bg-accent text-on-accent text-sm font-medium"
            >
              {t('silentUpdate.gotIt')}
            </button>
          </footer>
        </div>
      </div>
    </ModalPortal>
  );
}
