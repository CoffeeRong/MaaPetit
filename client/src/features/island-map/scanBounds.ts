import type { RectTuple } from '@/island/minimapTypes';

// Largest rectangle of fully covered scan pixels. Track the height of each
// consecutive opaque column and pop a run when the next column is shorter.
export function coveredRectangle({ width, height, data }: Pick<ImageData, 'width' | 'height' | 'data'>): RectTuple | undefined {
  const heights = new Uint32Array(width + 1);
  const stack = new Uint32Array(width);
  let best: RectTuple | undefined;
  let area = 0;
  for (let y = 0; y < height; y++) {
    let count = 0;
    for (let x = 0; x <= width; x++) {
      if (x < width) {
        const i = (y * width + x) * 4;
        // Registered scans use alpha. Older scans have black wedges.
        const valid = data[i + 3] >= 254 && Math.max(data[i], data[i + 1], data[i + 2]) > 6;
        heights[x] = valid ? heights[x] + 1 : 0;
      }
      while (count && heights[stack[count - 1]] > heights[x]) {
        const h = heights[stack[--count]];
        const left = count ? stack[count - 1] + 1 : 0;
        const w = x - left;
        if (w * h > area) {
          best = [left, y + 1 - h, w, h];
          area = w * h;
        }
      }
      if (x < width) stack[count++] = x;
    }
  }
  // A large hole or a disconnected scan is not a margin. Keep the full
  // image available in that case, just as for an already rectangular scan.
  if (!best || area === width * height || best[2] < width * 0.8 || best[3] < height * 0.8) return;
  return best;
}

export function scanBounds(image: HTMLImageElement, worldW: number, worldH: number): RectTuple | undefined {
  const { naturalWidth, naturalHeight } = image;
  if (!naturalWidth || !naturalHeight) return;
  // Read a bounded thumbnail once per decoded scan, never during a drag.
  const ratio = Math.min(1, 1024 / Math.max(naturalWidth, naturalHeight));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(naturalWidth * ratio));
  canvas.height = Math.max(1, Math.round(naturalHeight * ratio));
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) return;
  const { width, height } = canvas;
  ctx.drawImage(image, 0, 0, width, height);
  const bounds = coveredRectangle(ctx.getImageData(0, 0, width, height));
  if (!bounds) return;
  const [x, y, w, h] = bounds;
  // Inset trimmed edges by one sample to avoid resampling the transparent seam.
  const left = x ? Math.ceil((x + 1) * worldW / width) : 0;
  const top = y ? Math.ceil((y + 1) * worldH / height) : 0;
  const right = x + w < width ? Math.floor((x + w - 1) * worldW / width) : worldW;
  const bottom = y + h < height ? Math.floor((y + h - 1) * worldH / height) : worldH;
  if (right > left && bottom > top) return [left, top, right - left, bottom - top];
}
