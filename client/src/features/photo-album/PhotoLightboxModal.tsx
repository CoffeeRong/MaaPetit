import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import {
  AlertCircle,
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  Loader2,
  X,
} from 'lucide-react';
import { formatByteSize, formatPhotoDateTime, type PhotoAlbumEntry } from '@/utils/photoAlbum';
import type { DecodedPreviewBlob } from '@/services/photoAlbumService';
import { Segmented } from '@/components/ui/Segmented';
import { ModalPortal, useModalFocusTrap } from '@/components/ui/Modal';

export interface PhotoLightboxModalProps {
  open: boolean;
  panorama: boolean;
  entry: PhotoAlbumEntry | null;
  index: number;
  total: number;
  selected: boolean;
  previewQuality: 'preview' | 'original';
  onPreviewQualityChange: (quality: 'preview' | 'original') => void;
  previewBlob: DecodedPreviewBlob | null;
  previewLoading: boolean;
  exporting: boolean;
  onToggleSelect: (entry: PhotoAlbumEntry) => void;
  onExportSingle: (entry: PhotoAlbumEntry) => void;
  onStep: (delta: number) => void;
  onClose: () => void;
}

export function PhotoLightboxModal({
  open,
  panorama,
  entry,
  index,
  total,
  selected,
  previewQuality,
  onPreviewQualityChange,
  previewBlob,
  previewLoading,
  exporting,
  onToggleSelect,
  onExportSingle,
  onStep,
  onClose,
}: PhotoLightboxModalProps) {
  const { t } = useTranslation();
  const [failedUrl, setFailedUrl] = useState<string>();
  const lightboxRef = useRef<HTMLDivElement>(null);

  useModalFocusTrap({
    active: open && entry !== null,
    containerRef: lightboxRef,
    onEscape: onClose,
  });

  useEffect(() => {
    if (!open || !entry) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'ArrowLeft') {
        event.preventDefault();
        onStep(-1);
      } else if (event.key === 'ArrowRight') {
        event.preventDefault();
        onStep(1);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, entry, onStep]);

  if (!open || !entry) return null;

  const preview = previewBlob && failedUrl !== previewBlob.url ? previewBlob : null;
  const title = formatPhotoDateTime(entry.timestampMs) || entry.id;

  return (
    <ModalPortal>
      <div
        className="fixed inset-0 z-[155] flex flex-col bg-black/82 backdrop-blur-[2px] p-4 md:p-6 select-none"
        onMouseDown={(event) => {
          if (event.target === event.currentTarget) onClose();
        }}
      >
        <div
          ref={lightboxRef}
          role="dialog"
          aria-modal="true"
          aria-label={t('photoAlbum.previewPhoto')}
          tabIndex={-1}
          className="mx-auto flex h-full w-full max-w-6xl flex-col overflow-hidden rounded-xl border border-white/15 bg-bg-elevated text-text-primary shadow-[var(--mp-shadow-dialog)]"
        >
          <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-2.5 shrink-0">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="text-reading font-semibold tabular-nums text-text-primary truncate">
                {title}
              </span>
              <span className="rounded-full border border-border bg-bg-panel px-2 py-0.5 text-caption font-medium tabular-nums text-text-secondary">
                {index + 1} / {total}
              </span>
              {previewBlob && (
                <span className="hidden sm:inline-flex items-center rounded-full border border-border bg-bg-panel px-2 py-0.5 text-caption font-mono text-text-muted uppercase">
                  {previewBlob.ext.replace('.', '')} · {formatByteSize(previewBlob.byteLength)}
                </span>
              )}
            </div>

            <div className="flex items-center gap-2 shrink-0">
              {entry.cacheFile && entry.upFile && (
                <Segmented
                  semantic="toggle"
                  size="sm"
                  ariaLabel={t('photoAlbum.previewQualityLabel')}
                  value={previewQuality}
                  onChange={onPreviewQualityChange}
                  options={[
                    { value: 'preview', label: t('photoAlbum.previewFast') },
                    { value: 'original', label: t('photoAlbum.previewOriginal') },
                  ]}
                />
              )}
              <button
                type="button"
                className={clsx(
                  'mp-btn mp-btn-sm',
                  selected && 'border-accent bg-[var(--mp-accent-soft)] text-accent',
                )}
                onClick={() => onToggleSelect(entry)}
              >
                <Check className="h-3.5 w-3.5" />
                <span>{selected ? t('photoAlbum.selectedTag') : t('photoAlbum.selectPhoto')}</span>
              </button>
              <button
                type="button"
                className="mp-btn mp-btn-sm mp-btn-primary"
                disabled={exporting}
                onClick={() => onExportSingle(entry)}
              >
                <Download className="h-3.5 w-3.5" />
                <span>{t('photoAlbum.exportSingle')}</span>
              </button>
              <button
                type="button"
                className="mp-icon-btn"
                onClick={onClose}
                aria-label={t('common.close')}
                data-mp-tooltip={t('common.close')}
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          <div className="relative flex flex-1 min-h-0 items-center justify-center bg-black/90 p-3 overflow-hidden">
            {total > 1 && (
              <button
                type="button"
                onClick={() => onStep(-1)}
                aria-label={t('photoAlbum.prevPhoto')}
                className="absolute left-3 z-10 flex h-10 w-10 items-center justify-center rounded-full border border-white/20 bg-black/55 text-white transition-colors hover:bg-black/80"
              >
                <ChevronLeft className="h-5 w-5" />
              </button>
            )}

            {previewLoading ? (
              <div className="flex flex-col items-center gap-2 text-white/75">
                <Loader2 className="h-6 w-6 animate-spin" />
                <span className="text-body">{t('common.loading')}</span>
              </div>
            ) : preview && panorama ? (
              <PanoramaPreview
                key={preview.url}
                url={preview.url}
                title={title}
                onError={() => setFailedUrl(preview.url)}
              />
            ) : preview ? (
              <img
                src={preview.url}
                onError={() => setFailedUrl(preview.url)}
                alt={title}
                className="max-h-full max-w-full rounded-sm object-contain"
              />
            ) : (
              <div className="flex flex-col items-center gap-2 text-white/70">
                <AlertCircle className="h-6 w-6" />
                <span className="text-reading">{t('photoAlbum.decodeFailedShort')}</span>
              </div>
            )}

            {total > 1 && (
              <button
                type="button"
                onClick={() => onStep(1)}
                aria-label={t('photoAlbum.nextPhoto')}
                className="absolute right-3 z-10 flex h-10 w-10 items-center justify-center rounded-full border border-white/20 bg-black/55 text-white transition-colors hover:bg-black/80"
              >
                <ChevronRight className="h-5 w-5" />
              </button>
            )}
          </div>
        </div>
      </div>
    </ModalPortal>
  );
}

/** Keep the original image in the DOM while switching between fit and pixel inspection. */
function PanoramaPreview({ url, title, onError }: { url: string; title: string; onError: () => void }) {
  const { t } = useTranslation();
  const [actualSize, setActualSize] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef<{ x: number; y: number } | null>(null);

  useLayoutEffect(() => {
    const view = viewport.current;
    if (!view || !actualSize) return;
    view.scrollLeft = (view.scrollWidth - view.clientWidth) / 2;
    view.scrollTop = (view.scrollHeight - view.clientHeight) / 2;
  }, [actualSize]);

  return (
    <>
      <div
        ref={viewport}
        className="flex h-full w-full overflow-auto overscroll-contain"
        tabIndex={actualSize ? 0 : undefined}
        onKeyDown={(event) => {
          if (actualSize && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) event.stopPropagation();
        }}
        onPointerDown={(event) => {
          if (!actualSize || !event.isPrimary || event.button !== 0 || event.target === event.currentTarget) return;
          const view = event.currentTarget;
          view.setPointerCapture(event.pointerId);
          drag.current = { x: view.scrollLeft + event.clientX, y: view.scrollTop + event.clientY };
        }}
        onPointerMove={(event) => {
          const view = event.currentTarget;
          if (!drag.current || !view.hasPointerCapture(event.pointerId)) return;
          view.scrollLeft = drag.current.x - event.clientX;
          view.scrollTop = drag.current.y - event.clientY;
        }}
        onLostPointerCapture={() => { drag.current = null; }}
      >
        <img
          src={url}
          alt={title}
          onError={onError}
          draggable={false}
          className={clsx('m-auto shrink-0 rounded-sm', actualSize
            ? 'max-w-none touch-none cursor-grab active:cursor-grabbing'
            : 'max-h-full max-w-full object-contain')}
        />
      </div>
      <button
        type="button"
        aria-pressed={actualSize}
        aria-label={t('photoAlbum.actualSize')}
        data-mp-tooltip={t('photoAlbum.actualSize')}
        className="absolute bottom-6 right-6 rounded-md border border-white/30 bg-black/65 px-3 py-1.5 font-mono text-body text-white hover:bg-black/85 aria-pressed:bg-accent"
        onClick={() => setActualSize((value) => !value)}
      >
        1:1
      </button>
    </>
  );
}
