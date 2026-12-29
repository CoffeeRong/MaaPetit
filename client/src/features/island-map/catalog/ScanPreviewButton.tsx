import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Image, Maximize, Minus, Plus, X } from 'lucide-react';
import type { ScanPreview } from './useIslandCatalog';

export default function ScanPreviewButton({ preview }: { preview: ScanPreview }) {
  const { t } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [image, setImage] = useState<string | null>();
  useEffect(() => {
    if (!open) return;
    let alive = true;
    void preview.load().then((url) => {
      if (alive) setImage(url);
    }).catch(() => { if (alive) setImage(null); });
    return () => { alive = false; };
  }, [open, preview]);
  return (
    <>
      <button className="atlas-command" title={t('islandMap.scanPreview')} aria-label={t('islandMap.scanPreview')}
        onClick={() => { dialog.current?.showModal(); setOpen(true); }} aria-haspopup="dialog">
        <Image /><span>{t('islandMap.scanPreview')}</span>
      </button>
      <dialog ref={dialog} className="atlas-preview" aria-labelledby="scan-preview-title" aria-describedby="scan-preview-note"
        onClose={() => { setOpen(false); setImage(undefined); setZoom(1); }}>
        <header>
          <h2 id="scan-preview-title"><Image /><span>{t('islandMap.scanPreview')}</span></h2>
          <time>{new Date(preview.modified).toLocaleString()}</time>
          <button disabled={!image || zoom <= 1} aria-label={t('islandMap.zoomOut')} title={t('islandMap.zoomOut')}
            onClick={() => setZoom(zoom - 0.5)}><Minus /></button>
          <button disabled={!image || zoom >= 4} aria-label={t('islandMap.zoomIn')} title={t('islandMap.zoomIn')}
            onClick={() => setZoom(zoom + 0.5)}><Plus /></button>
          <button disabled={!image} title={t('islandMap.fit')} onClick={() => setZoom(1)}><Maximize />{zoom * 100}%</button>
          <button aria-label={t('islandMap.closePreview')} title={t('islandMap.closePreview')}
            onClick={() => dialog.current?.close()}><X /></button>
        </header>
        <p id="scan-preview-note">{t('islandMap.scanPreviewNote')}</p>
        <div tabIndex={0} role="region" aria-label={t('islandMap.scanPreview')}>
          {image ? <img src={image} alt={t('islandMap.scanPreview')} onError={() => setImage(null)}
            style={{ width: zoom * 100 + '%', height: zoom * 100 + '%' }} />
            : <p role="status">{t(image === null ? 'islandMap.previewMissing' : 'islandMap.working')}</p>}
        </div>
      </dialog>
    </>
  );
}
