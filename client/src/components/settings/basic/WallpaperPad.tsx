import { useContext, useEffect, useRef, useState, type PointerEvent } from 'react';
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
  const preview = wallpaper?.preview;
  useEffect(() => () => preview?.(null), [preview]);
  if (!wallpaper) return null;

  const { image, effects: { opacity, blur } } = wallpaper;
  const opacityLabel = t('settings.backgroundOpacity');
  const blurLabel = t('settings.backgroundBlur');
  const position = (event: PointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const fraction = (v: number) => Math.min(1, Math.max(0, v));
    return {
      opacity: Math.round(100 * fraction((event.clientX - rect.left) / rect.width)),
      blur: Math.round(MAX_BACKGROUND_BLUR * fraction((rect.bottom - event.clientY) / rect.height)),
    };
  };
  const axes = [
    { Icon: ArrowRight, label: opacityLabel, value: opacity, max: 100, unit: '%', change: (v: number) => save(v, blur) },
    { Icon: ArrowUp, label: blurLabel, value: blur, max: MAX_BACKGROUND_BLUR, unit: 'px', change: (v: number) => save(opacity, v) },
  ];

  return (
    <div className="mp-wallpaper-controls">
      <div className="flex flex-col gap-2">
        {axes.map(({ Icon, label, value, max, unit, change }) => (
          <label key={unit} className="flex items-center gap-2 text-xs font-medium">
            <Icon className="size-4 text-text-muted" aria-hidden="true" />
            <span className="flex-1">{label}</span>
            <input type="number" min={0} max={max} value={value}
              onChange={event => change(Number(event.target.value))}
              className="w-16 rounded-md border border-border bg-bg-canvas px-1 py-1 text-right tabular-nums" />
            <span className="w-4 text-text-muted">{unit}</span>
          </label>
        ))}
        {match && (
          <button type="button" className="mp-btn mp-btn-sm mt-1 self-start"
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
          wallpaper.preview(position(event));
        }}
        onPointerMove={event => {
          if (pointer.current === event.pointerId) wallpaper.preview(position(event));
        }}
        onPointerUp={event => {
          if (pointer.current !== event.pointerId) return;
          const end = position(event);
          save(end.opacity, end.blur);
        }}
        onLostPointerCapture={() => {
          pointer.current = null;
          wallpaper.preview(null);
        }}>
        <div className="mp-wallpaper-sample" aria-hidden="true">
          <img src={image} alt="" onLoad={event => setMatchName(closestWallpaperAccent(event.currentTarget, accents)?.name)} />
          <img src={image} alt="" />
        </div>
        <span className="mp-wallpaper-thumb" style={{ left: `${opacity}%`, bottom: `${blur / MAX_BACKGROUND_BLUR * 100}%` }} />
      </div>
    </div>
  );
}
