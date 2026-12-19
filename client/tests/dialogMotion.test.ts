import { describe, expect, it } from 'vitest';
import { guardDialogEntry, interpolateRect } from '../src/utils/dialogMotion';
import { motionAllowed } from '../src/utils/controlMotion';

describe('dialog motion', () => {
  const source = { left: 780, top: 580, width: 40, height: 32 } as DOMRect;
  const panel = { left: 200, top: 140, width: 480, height: 300 } as DOMRect;

  it('starts and ends exactly at the control and panel bounds', () => {
    expect(interpolateRect(source, panel, 0)).toEqual({ x: 780, y: 580, width: 40, height: 32 });
    expect(interpolateRect(source, panel, 1)).toEqual({ x: 200, y: 140, width: 480, height: 300 });
  });

  it('retraces the same coordinates when interrupted', () => {
    expect(interpolateRect(source, panel, .25)).toEqual(interpolateRect(panel, source, .75));
  });

  it('does not start animations outside the browser', () => {
    expect(motionAllowed()).toBe(false);
  });

  it('blocks premature confirmation without losing Escape or Tab, then restores activation', () => {
    const panel = Object.assign(new EventTarget(), { dataset: {} as DOMStringMap });
    const release = guardDialogEntry(panel as HTMLElement);
    const key = (key: string) => panel.dispatchEvent(Object.assign(new Event('keydown', { cancelable: true }), { key }));
    const click = () => panel.dispatchEvent(new Event('click', { cancelable: true }));
    expect(panel.dataset.mpEntering).toBe('true');
    expect(click()).toBe(false);
    expect(key('Enter')).toBe(false);
    expect(key(' ')).toBe(false);
    expect(key('Escape')).toBe(true);
    expect(key('Tab')).toBe(true);
    release();
    expect(panel.dataset.mpEntering).toBeUndefined();
    expect(key('Enter')).toBe(true);
    expect(click()).toBe(true);
  });
});
