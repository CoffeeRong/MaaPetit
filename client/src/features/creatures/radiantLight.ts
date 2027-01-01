/** 一张循环光带供整个图鉴共用。只在首次显示时生成，不读取生物图像的像素。 */
const size = 96;
const period = size * 2;
const sweepMs = 6400;
const frameMs = 1000 / 24;

function makeLight() {
  const strip = document.createElement('canvas');
  strip.width = period + size;
  strip.height = size;
  const ctx = strip.getContext('2d');
  if (!ctx) return null;
  const pixels = ctx.createImageData(strip.width, size);
  const turn = 2 * Math.PI;
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < period; x++) {
      // 弯曲的斜向反光，宽窄和明暗沿轮廓变化。每个周期有两片强光和一些较弱的反光。
      const v = y / size;
      const u = x / period;
      const phase = turn * (u - 0.18 * v + 0.035 * Math.sin(turn * (u + v)));
      const wave = (1 + Math.cos(2 * phase + 0.48 * Math.sin(3 * phase + v * 5))) / 2;
      const hue = 3 * phase + 1.2 * Math.sin(phase - v * 4);
      const glint = wave ** 5;
      const i = 4 * (y * strip.width + x);
      pixels.data[i] = 199 + 57 * Math.cos(hue) + 18 * glint;
      pixels.data[i + 1] = 210 + 44 * Math.cos(hue - turn / 3) + 12 * glint;
      pixels.data[i + 2] = 214 + 53 * Math.cos(hue + turn / 3) + 18 * glint;
      pixels.data[i + 3] = 10 + 94 * wave ** 2 + 53 * glint;
    }
    // 复制开头的一屏，移动到末尾时可以连续取样。
    const row = y * strip.width * 4;
    pixels.data.copyWithin(row + period * 4, row, row + size * 4);
  }
  ctx.putImageData(pixels, 0, 0);
  return strip;
}

interface Surface {
  image: HTMLImageElement;
  phase: number;
  ctx?: CanvasRenderingContext2D;
}

const mounted = new Map<HTMLCanvasElement, Surface>();
const visible = new Set<HTMLCanvasElement>();
let observer: IntersectionObserver | undefined;
let reduced: MediaQueryList | undefined;
let light: HTMLCanvasElement | null = null;
let frame: number | null = null;
let lastDraw = -Infinity;

function draw(time: number) {
  frame = null;
  if (time - lastDraw >= frameMs) {
    lastDraw = time;
    light ??= makeLight();
    if (!light) return;
    for (const canvas of visible) {
      const surface = mounted.get(canvas)!;
      const { image, phase } = surface;
      if (!image.complete || !image.naturalWidth || !image.naturalHeight) continue;
      if (!surface.ctx) {
        canvas.width = canvas.height = size;
        const ctx = canvas.getContext('2d');
        if (!ctx) { visible.delete(canvas); continue; }
        surface.ctx = ctx;
      }
      const { ctx } = surface;
      const scale = size / Math.max(image.naturalWidth, image.naturalHeight);
      const w = image.naturalWidth * scale, h = image.naturalHeight * scale;
      // 复用已加载的原图及透明轮廓，保持 object-contain 的位置，不覆盖品质底色和角标。
      ctx.globalCompositeOperation = 'copy';
      ctx.drawImage(image, (size - w) / 2, (size - h) / 2, w, h);
      ctx.globalCompositeOperation = 'source-in';
      const x = ((time / sweepMs + phase) % 1) * period;
      ctx.drawImage(light, x, 0, size, size, 0, 0, size, size);
    }
  }
  if (visible.size) frame = requestAnimationFrame(draw);
}

function syncPlayback() {
  if (visible.size && !document.hidden && !reduced?.matches) {
    if (frame === null) frame = requestAnimationFrame(draw);
  } else {
    if (frame !== null) cancelAnimationFrame(frame);
    frame = null;
    lastDraw = -Infinity;
    for (const canvas of visible) mounted.get(canvas)?.ctx?.clearRect(0, 0, size, size);
  }
}

/** 所有可见图标共用一次调度。离屏或收起分组就释放画布，最后一个卸载时移除监听。 */
export function observeRadiance(canvas: HTMLCanvasElement, image: HTMLImageElement): () => void {
  if (typeof IntersectionObserver === 'undefined' || typeof requestAnimationFrame !== 'function') return () => {};
  if (!observer) {
    reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)');
    reduced?.addEventListener?.('change', syncPlayback);
    document.addEventListener('visibilitychange', syncPlayback);
    observer = new IntersectionObserver(entries => {
      for (const entry of entries) {
        const target = entry.target as HTMLCanvasElement;
        const surface = mounted.get(target);
        if (!surface) continue;
        if (entry.isIntersecting) visible.add(target);
        else {
          visible.delete(target);
          if (surface.ctx) {
            target.width = target.height = 0;
            surface.ctx = undefined;
          }
        }
      }
      syncPlayback();
    });
  }
  mounted.set(canvas, { image, phase: (mounted.size * 0.382) % 1 });
  // 缓存已经命中或图片还在懒加载，只有载入成功才需要动画。
  const ready = () => observer?.observe(canvas);
  if (image.complete && image.naturalWidth) ready();
  else image.addEventListener('load', ready, { once: true });
  return () => {
    image.removeEventListener('load', ready);
    observer?.unobserve(canvas);
    visible.delete(canvas);
    mounted.delete(canvas);
    if (!mounted.size) {
      observer?.disconnect();
      observer = undefined;
      document.removeEventListener('visibilitychange', syncPlayback);
      reduced?.removeEventListener?.('change', syncPlayback);
      reduced = undefined;
      light = null;
    }
    syncPlayback();
  };
}
