import { expect } from 'vitest';
import { ALBUM_SECTIONS, CREATURE_TABS, type AlbumResults } from '@/records/album/albumSync';
import { startAlbum, useAlbum, type AlbumChoices } from '@/flows/album';
import { loadMarks } from '@/records/marks/handbookMarksStore';
import type { TaskPage } from '../pages';

export default {
  start: async () => {
    await loadMarks(); // as the page of the handbook has done
    useAlbum.setState({
      speed: 1, sections: ALBUM_SECTIONS.map(({ key }) => key), creatureTabs: [...CREATURE_TABS], skipUnchanged: true,
    } satisfies Required<AlbumChoices>);
    return startAlbum();
  },
  shows: ({ results }) => {
    const names = Object.values(results as AlbumResults).flatMap(({ names }) => names);
    const { lastPlan, pendingStale, review } = useAlbum.getState();
    expect([lastPlan?.totalMatched ?? 0, lastPlan?.totalUnmatched ?? 0]).toEqual(names.length ? [names.length - 1, 1] : [0, 0]);
    if (names.length) {
      expect(lastPlan?.radiant).toEqual(['41001']);
      expect(review?.rows).toMatchObject([{ tab: 'star', index: 1, raw: 'n海胆', image: 'data:image/jpeg;base64,/9j/AQID' }]);
    }
    // The game does not have the one that was marked, and it is certain that this is the account
    expect(pendingStale?.stale.map(({ ids }) => ids)).toEqual(names.length ? [['41003']] : undefined);
  },
  adds: ['picked'], // by the player, for a name that was not certain
} satisfies TaskPage;
