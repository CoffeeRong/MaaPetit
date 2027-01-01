import { describe, expect, it } from 'vitest';
import { albumHeaderLayout } from '@/features/photo-album/albumHeaderLayout';

describe('album header width budget', () => {
  it.each([[250, 153], [250, 220], [289.5, 172.5]])(
    'collapses the folder before the source tabs (%s + %s px)', (tabs, directory) => {
      const icon = 34;
      const sizes = [tabs + directory, tabs + directory - 0.5, tabs + icon, tabs + icon - 0.5];
      const expected = ['full', 'icon', 'icon', 'dropdown'];
      const choose = (room: number) => albumHeaderLayout(room, tabs, directory, icon);
      expect(sizes.map(choose)).toEqual(expected);
      expect(sizes.reverse().map(choose)).toEqual(expected.reverse());
    },
  );

  it('does not introduce a folder stage on screenshot sources', () => {
    expect(albumHeaderLayout(250, 250, 0, 0)).toBe('full');
    expect(albumHeaderLayout(249, 250, 0, 0)).toBe('dropdown');
  });
});
