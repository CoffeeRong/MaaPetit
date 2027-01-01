import { afterEach, expect, it, vi } from 'vitest';
import { observeRadiance } from '@/features/creatures/radiantLight';

const cleanups: (() => void)[] = [];
afterEach(() => {
  while (cleanups.length) cleanups.pop()?.();
  vi.unstubAllGlobals();
});

function fixture() {
  const frames = new Map<number, FrameRequestCallback>();
  let serial = 0;
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    frames.set(++serial, callback);
    return serial;
  });
  vi.stubGlobal('cancelAnimationFrame', (id: number) => frames.delete(id));
  const tick = (t: number) => {
    const pending = [...frames.values()];
    frames.clear();
    pending.forEach(callback => callback(t));
  };
  let show: (canvas: HTMLCanvasElement, visible: boolean) => void;
  const disconnect = vi.fn();
  const observe = vi.fn();
  vi.stubGlobal('IntersectionObserver', class {
    constructor(callback: (entries: { target: Element; isIntersecting: boolean }[]) => void) {
      show = (target, isIntersecting) => callback([{ target, isIntersecting }]);
    }
    observe = observe;
    unobserve = vi.fn();
    disconnect = disconnect;
  });
  const media = Object.assign(new EventTarget(), { matches: false });
  vi.stubGlobal('window', { matchMedia: () => media });
  const texture = {
    createImageData: (width: number, height: number) => ({ data: new Uint8ClampedArray(width * height * 4) }),
    putImageData: vi.fn(),
  };
  const createElement = vi.fn(() => ({ width: 0, height: 0, getContext: () => texture }));
  const page = Object.assign(new EventTarget(), { hidden: false, createElement });
  vi.stubGlobal('document', page);

  function attach(complete = true) {
    const image = Object.assign(new EventTarget(), { naturalWidth: 128, naturalHeight: 64, complete }) as HTMLImageElement;
    const operations: string[] = [];
    const ctx = {
      globalCompositeOperation: '',
      clearRect: vi.fn(),
      drawImage: vi.fn(function (this: { globalCompositeOperation: string }, ..._args: unknown[]) {
        operations.push(this.globalCompositeOperation);
      }),
    };
    const canvas = { width: 0, height: 0, getContext: () => ctx } as unknown as HTMLCanvasElement;
    cleanups.push(observeRadiance(canvas, image));
    return { image, canvas, ctx, operations, visible: (value: boolean) => show(canvas, value) };
  }
  return { attach, frames, disconnect, page, observe, texture, tick, media };
}

it('shares one loop and a seamless strip, clips to the loaded image and limits redraws', () => {
  const { attach, frames, page, texture, tick } = fixture();
  const icons = Array.from({ length: 255 }, () => attach());
  const [a, b, hidden] = icons;
  expect(frames.size).toBe(0);
  a.visible(true);
  b.visible(true);
  expect(frames.size).toBe(1);
  tick(0);
  expect(page.createElement).toHaveBeenCalledTimes(1);
  const strip = texture.putImageData.mock.calls[0][0].data as Uint8ClampedArray;
  const w = a.canvas.width;
  for (let y = 0; y < w; y++) {
    const start = y * w * 3 * 4;
    expect(strip.slice(start, start + 4 * w)).toEqual(strip.slice(start + 8 * w, start + 12 * w));
  }
  expect(a.operations).toEqual(['copy', 'source-in']);
  expect(a.ctx.drawImage.mock.calls[0]).toEqual([a.image, 0, w / 4, w, w / 2]);
  expect(a.ctx.drawImage.mock.calls[1][1]).not.toEqual(b.ctx.drawImage.mock.calls[1][1]);
  tick(16);
  expect(a.ctx.drawImage).toHaveBeenCalledTimes(2);
  tick(50);
  expect(a.ctx.drawImage).toHaveBeenCalledTimes(4);
  expect(hidden.ctx.drawImage).not.toHaveBeenCalled();
  a.visible(false);
  tick(100);
  expect(a.canvas.width).toBe(0);
  expect(a.ctx.drawImage).toHaveBeenCalledTimes(4);
  expect(b.ctx.drawImage).toHaveBeenCalledTimes(6);
  b.visible(false);
  expect(frames.size).toBe(0);
});

it('stops for hidden pages and reduced motion and releases the last observer', () => {
  const { attach, frames, media, page, tick, disconnect } = fixture();
  const icon = attach();
  icon.visible(true);
  tick(100);
  page.hidden = true;
  page.dispatchEvent(new Event('visibilitychange'));
  expect(frames.size).toBe(0);
  page.hidden = false;
  page.dispatchEvent(new Event('visibilitychange'));
  expect(frames.size).toBe(1);
  media.matches = true;
  media.dispatchEvent(new Event('change'));
  expect(frames.size).toBe(0);
  expect(icon.ctx.clearRect).toHaveBeenCalled();
  media.matches = false;
  media.dispatchEvent(new Event('change'));
  expect(frames.size).toBe(1);
  cleanups.pop()!();
  expect(frames.size).toBe(0);
  expect(disconnect).toHaveBeenCalledOnce();
});

it('waits for lazy and fallback images, and ignores a late load after disabling', () => {
  const { attach, observe, frames } = fixture();
  const slow = attach(false);
  const removed = attach(false);
  expect(observe).not.toHaveBeenCalled();
  cleanups.pop()!();
  removed.image.dispatchEvent(new Event('load'));
  expect(observe).not.toHaveBeenCalled();
  slow.image.dispatchEvent(new Event('load'));
  expect(observe).toHaveBeenCalledWith(slow.canvas);
  expect(frames.size).toBe(0);
});
