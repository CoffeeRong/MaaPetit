import { useContext, useEffect, useRef, useState, type PointerEvent } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { ArrowRight, ArrowUp, Check, ImagePlus, Pipette, Trash2 } from 'lucide-react';
import { WallpaperContext } from '@/components/BackgroundOverlay';
import { MAX_BACKGROUND_BLUR } from '@/utils/wallpaper';
import { useAppStore } from '@/stores/appStore';
import type { AccentInfo } from '@/themes';
import { closestWallpaperAccent } from './wallpaperAccent';

interface WallpaperPadProps {
  accents: AccentInfo[];
  hasImage: boolean;
  onChoose: () => void;
  onRemove: () => void;
}

export function WallpaperPad({ accents, hasImage, onChoose, onRemove }: WallpaperPadProps) {
  const wallpaper = useContext(WallpaperContext);
  const save = useAppStore(state => state.setBackgroundEffects);
  const accent = useAppStore(state => state.accentColor);
  const setAccent = useAppStore(state => state.setAccentColor);
  const { t } = useTranslation();
  const [matchName, setMatchName] = useState<string>();
  const match = accents.find(accent => accent.name === matchName);
  const matched = match && accent === match.name;
  const pointer = useRef<number | null>(null);
  const [bounds, setBounds] = useState<DOMRect | null>(null);
  const preview = wallpaper?.preview;
  useEffect(() => {
    const cancel = () => {
      if (pointer.current === null) return;
      pointer.current = null;
      setBounds(null);
      preview?.(null);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && pointer.current !== null) {
        event.preventDefault();
        event.stopPropagation();
        cancel();
      }
    };
    window.addEventListener('blur', cancel);
    window.addEventListener('resize', cancel);
    window.addEventListener('keydown', escape, true);
    return () => {
      if (pointer.current !== null) preview?.(null);
      window.removeEventListener('blur', cancel);
      window.removeEventListener('resize', cancel);
      window.removeEventListener('keydown', escape, true);
    };
  }, [preview]);
  const title = <div className="mp-set-row-label">{t('settings.backgroundImage')}</div>;
  const choose = (
    <button type="button" className="mp-btn mp-btn-sm" onClick={onChoose}>
      <ImagePlus size={15} aria-hidden="true" />
      {t(hasImage ? 'settings.changeBackgroundImage' : 'settings.selectBackgroundImage')}
    </button>
  );
  const remove = hasImage && (
    <button type="button" className="mp-ghost-icon hover:!text-error" onClick={onRemove}
      aria-label={t('settings.removeBackgroundImage')} data-mp-tooltip={t('settings.removeBackgroundImage')}>
      <Trash2 size={15} aria-hidden="true" />
    </button>
  );
  if (!wallpaper || !hasImage) {
    return (
      <div className="mp-card">
        <div className="mp-set-row">
          {title}
          <div className="mp-set-row-right">{choose}{remove}</div>
        </div>
      </div>
    );
  }

  const { image, effects: { opacity, blur } } = wallpaper;
  const opacityLabel = t('settings.backgroundOpacity');
  const blurLabel = t('settings.backgroundBlur');
  const position = (event: PointerEvent<HTMLDivElement>, rect: DOMRect) => {
    const fraction = (v: number) => Math.min(1, Math.max(0, v));
    return {
      opacity: Math.round(100 * fraction((event.clientX - rect.left) / rect.width)),
      blur: Math.round(MAX_BACKGROUND_BLUR * fraction((rect.bottom - event.clientY) / rect.height)),
    };
  };
  const thumb = (
    <span className="mp-wallpaper-thumb" style={{ left: `${opacity}%`, bottom: `${blur / MAX_BACKGROUND_BLUR * 100}%` }} />
  );

  return (
    <div className="mp-card mp-wallpaper-card">
      <div className="mp-wallpaper-pad" role="group" tabIndex={0}
        aria-label={`${opacityLabel} ${opacity}%, ${blurLabel} ${blur}px`}
        onKeyDown={event => {
          const step = event.shiftKey ? 5 : 1;
          switch (event.key) {
            case 'ArrowLeft': save(opacity - step, blur); break;
            case 'ArrowRight': save(opacity + step, blur); break;
            case 'ArrowUp': save(opacity, blur + step); break;
            case 'ArrowDown': save(opacity, blur - step); break;
            default: return;
          }
          event.preventDefault();
        }}
        onPointerDown={event => {
          if (event.button !== 0 || pointer.current !== null) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          pointer.current = event.pointerId;
          const rect = event.currentTarget.getBoundingClientRect();
          setBounds(rect);
          wallpaper.preview(position(event, rect));
        }}
        onPointerMove={event => {
          if (bounds && pointer.current === event.pointerId) wallpaper.preview(position(event, bounds));
        }}
        onPointerUp={event => {
          if (!bounds || pointer.current !== event.pointerId) return;
          const end = position(event, bounds);
          save(end.opacity, end.blur);
        }}
        onLostPointerCapture={() => {
          pointer.current = null;
          setBounds(null);
          wallpaper.preview(null);
        }}>
        <div className="mp-wallpaper-sample" aria-hidden="true">
          <img src={image} alt="" onLoad={event => setMatchName(closestWallpaperAccent(event.currentTarget, accents)?.name)} />
          <img src={image} alt="" />
        </div>
        {thumb}
      </div>
      <div className="mp-wallpaper-help">
        {title}
        <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-text-secondary">
          <span className="inline-flex items-center gap-1"><ArrowRight size={14} aria-hidden="true" />{opacityLabel}</span>
          <span className="inline-flex items-center gap-1"><ArrowUp size={14} aria-hidden="true" />{blurLabel}</span>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2">
          {choose}
          {match && (
            <div className="inline-grid" data-mp-tooltip={match.label}>
              <button
                type="button"
                className="mp-btn mp-btn-sm col-start-1 row-start-1"
                style={{ visibility: matched ? 'hidden' : 'visible' }}
                onClick={() => setAccent(match.name)}
              >
                <Pipette size={15} aria-hidden="true" />
                {t('settings.matchWallpaper')}
              </button>
              <span
                role="status"
                className="col-start-1 row-start-1 inline-flex items-center justify-center gap-1.5 text-body font-medium text-accent"
                style={{ visibility: matched ? 'visible' : 'hidden' }}
              >
                <Check size={15} aria-hidden="true" />
                {t('settings.wallpaperMatched')}
              </span>
            </div>
          )}
          {remove}
        </div>
      </div>
      {bounds && createPortal(
        <div className="mp-wallpaper-guide" aria-hidden="true"
          style={{ left: bounds.left, top: bounds.top, width: bounds.width, height: bounds.height }}>
          {thumb}
        </div>,
        document.body,
      )}
    </div>
  );
}
