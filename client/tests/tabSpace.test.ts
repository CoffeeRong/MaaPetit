import { describe, expect, it } from 'vitest';
import { roomWithSidebar, tabBudget } from '@/components/shell/useTabSpace';
import { computeVisibleTabCount } from '@/components/ui/TabRail';

describe('desktop tab space', () => {
  it('uses the final sidebar size for every animation frame', () => {
    const widths = [196, 183.375, 142, 110.875, 60.5, 56];
    for (const sidebar of widths) {
      const room = 638.75 - sidebar;
      expect(roomWithSidebar(room, sidebar, 196)).toBe(442);
      expect(roomWithSidebar(room, sidebar, 56)).toBe(582);
    }
  });

  it('never brings tabs back while shrinking through title and gutter changes', () => {
    const tabWidths = [98, 98, 98, 98];
    let previous: ReturnType<typeof tabBudget> | undefined;
    const counts = [[1080, 500], [970, 400], [960, 362], [959, 384], [900, 285], [790, 380], [770, 220]]
      .map(([viewport, room]) => {
        previous = tabBudget(previous, { viewport, room, required: 416 });
        return computeVisibleTabCount({
          tabWidths, availableWidth: previous.room, compactTriggerWidth: 60, activeIndex: 0,
        }).visibleCount;
      });
    expect(counts).toEqual([4, 3, 2, 2, 2, 2, 1]);
  });

  it('lets the tabs expand when the window grows or the tab content changes', () => {
    const previous = { viewport: 960, room: 301, required: 404 };
    expect(tabBudget(previous, { ...previous, viewport: 980, room: 355 }).room).toBe(355);
    expect(tabBudget(previous, { ...previous, required: 320, room: 335 }).room).toBe(335);
  });
});
