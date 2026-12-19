import { createContext, useState, type ReactNode } from 'react';
import { useAppStore } from '@/stores/appStore';
import { sampleWallpaper, wallpaperDarkness } from '@/utils/wallpaper';

interface Effects {
  opacity: number;
  blur: number;
}

export const WallpaperContext = createContext<{
  image: string;
  effects: Effects;
  preview: (effects: Effects | null) => void;
} | null>(null);

export function BackgroundOverlay({ imageDataUrl, children }: { imageDataUrl?: string; children: ReactNode }) {
  const opacity = useAppStore(state => state.backgroundOpacity);
  const blur = useAppStore(state => state.backgroundBlur);
  const [draft, preview] = useState<Effects | null>(null);
  const effects = draft ?? { opacity, blur };
  const [darkness, setDarkness] = useState(0);
  // Below this threshold the shell tint leaves too little contrast for a white selection.
  const liftSelection = darkness * effects.opacity >= 30;

  return (
    <WallpaperContext.Provider value={imageDataUrl ? { image: imageDataUrl, effects, preview } : null}>
      {imageDataUrl && (
        <div data-wallpaper-preview={draft ? true : undefined} data-lift-selection={liftSelection || undefined}
          aria-hidden="true" className="absolute inset-0 overflow-hidden pointer-events-none">
          <img
            src={imageDataUrl}
            onLoad={event => {
              const pixels = sampleWallpaper(event.currentTarget);
              setDarkness(pixels ? wallpaperDarkness(pixels) : 0);
            }}
            alt=""
            className="h-full w-full object-cover"
            style={{
              opacity: effects.opacity / 100,
              filter: effects.blur ? `blur(${effects.blur}px)` : undefined,
            }}
          />
        </div>
      )}
      {children}
    </WallpaperContext.Provider>
  );
}
