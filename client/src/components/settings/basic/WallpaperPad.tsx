import { useContext, useEffect, useRef, useState, type PointerEvent } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { ArrowRight, ArrowUp, Pipette } from 'lucide-react';
import { WallpaperContext } from '@/components/BackgroundOverlay';
import { MAX_BACKGROUND_BLUR } from '@/utils/wallpaper';
import { useAppStore } from '@/stores/appStore';
import type { AccentInfo } from '@/themes';
import { closestWallpaperAccent } from './wallpaperAccent';

export function WallpaperPad({ accents }: { accents: AccentInfo[] }) {
  const wallpaper = useContext(WallpaperContext);
  const save = useAppStore(state => state.setBackgroundEffects);
  const setAccent = useAppStore(state => state.setAccentColor);
  const { t } = useTranslation();
  const [matchName, setMatchName] = useState<string>();
  const match = accents.find(accent => accent.name === matchName);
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
  if (!wallpaper) return null;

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
    <>
      <div className="mp-wallpaper-help">
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-text-secondary">
          <span className="inline-flex items-center gap-1"><ArrowRight size={15} />{opacityLabel}</span>
          <span className="inline-flex items-center gap-1"><ArrowUp size={15} />{blurLabel}</span>
        </div>
        {match && (
          <button type="button" className="mp-btn mp-btn-sm self-start"
            onClick={() => setAccent(match.name)}>
            <Pipette className="size-3.5" aria-hidden="true" />
            {t('settings.matchWallpaper')}
            <span className="size-3 rounded-full" style={{ background: match.color }} />
            {match.label}
          </button>
        )}
      </div>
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
      {bounds && createPortal(
        <div className="mp-wallpaper-guide" aria-hidden="true"
          style={{ left: bounds.left, top: bounds.top, width: bounds.width, height: bounds.height }}>
          {thumb}
        </div>,
        document.body,
      )}
    </>
  );
}
