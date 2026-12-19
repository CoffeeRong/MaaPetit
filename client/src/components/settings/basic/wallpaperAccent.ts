import type { AccentInfo } from '@/themes';

// Compare hue independently of the wallpaper's brightness. Neutral pixels have no vote.
function hue(r: number, g: number, b: number) {
  return Math.atan2(Math.sqrt(3) * (g - b), 2 * r - g - b);
}

export function closestWallpaperAccent(image: HTMLImageElement, accents: AccentInfo[]) {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 32;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.drawImage(image, 0, 0, 32, 32);
  const pixels = ctx.getImageData(0, 0, 32, 32).data;
  const palette = accents.filter(a => !a.isCustom).map(accent => {
    const rgb = parseInt(accent.color.slice(1), 16);
    return { accent, angle: hue(rgb >> 16, (rgb >> 8) & 255, rgb & 255), score: 0 };
  });
  for (let i = 0; i < pixels.length; i += 4) {
    const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2];
    const chroma = Math.max(r, g, b) - Math.min(r, g, b);
    if (chroma < 16 || pixels[i + 3] < 128) continue;
    const angle = hue(r, g, b);
    for (const entry of palette) {
      entry.score += chroma * Math.max(0, Math.cos(angle - entry.angle)) ** 6;
    }
  }
  const best = palette.sort((a, b) => b.score - a.score)[0];
  return best?.score ? best.accent : undefined;
}
