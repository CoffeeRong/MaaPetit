export const DEFAULT_BACKGROUND_BLUR = 6;
export const MAX_BACKGROUND_BLUR = 24;

export function clampBackgroundBlur(value: number | undefined): number {
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.max(0, Math.min(MAX_BACKGROUND_BLUR, Math.round(value)))
    : DEFAULT_BACKGROUND_BLUR;
}

export function sampleWallpaper(image: HTMLImageElement) {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 32;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.drawImage(image, 0, 0, 32, 32);
  try {
    return ctx.getImageData(0, 0, 32, 32).data;
  } catch {
    // A cross-origin image can be displayed even if the canvas cannot be read.
    return;
  }
}

/** Average distance from white. Transparent pixels reveal the light canvas. */
export function wallpaperDarkness(pixels: Uint8ClampedArray) {
  let total = 0;
  for (let i = 0; i < pixels.length; i += 4) {
    const luma = 0.2126 * pixels[i] + 0.7152 * pixels[i + 1] + 0.0722 * pixels[i + 2];
    total += (1 - luma / 255) * (pixels[i + 3] / 255);
  }
  return total / (pixels.length / 4);
}
