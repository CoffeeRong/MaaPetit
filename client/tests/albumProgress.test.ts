import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { formatAlbumSyncMessage, type AlbumResults } from '@/records/album/albumSync';
import { albumRights, type AlbumOwner } from '@/records/album/albumRights';
import { commitAlbumSync, planAlbumSync, unmarkStale } from '@/flows/albumMarks';
import { readMarks } from '@/records/marks/handbookMarksStore';
import { creatureHandbook, creatures } from '@/catalog/handbookCreatures';
import { cropHandbook } from '@/catalog/handbookCrops';
import { CROP_CATALOG } from '@/catalog/cropPlantingData';
import { RECIPES } from '@/catalog/recipes';
import { flowerHandbook, flowerTargets } from '@/catalog/handbookFlowers';
import { flowerKey, getAllBaseFlowerKeys, getFlowerIconName } from '@/catalog/flowerHybrid';
import { setLanguage } from '@/i18n';
import { planOf } from './stubs/album';
import { dishes } from './stubs/dishMarks';
import { freshMarks } from './stubs/marks';
import { marksHost } from './stubs/marksHost';

vi.mock('@/utils/hostClient', async (original) => (await import('./stubs/marksHost')).withMarks(await original<object>()));
vi.mock('@/records/cooking/dishMarksStore', async () => (await import('./stubs/dishMarks')).dishMarksStore);

const sampleFish = creatures.filter((c) => c.kind === 'fish').slice(0, 2);
const sampleInsect = creatures.filter((c) => c.kind === 'insect').slice(0, 2);
const sampleShore = creatures.filter((c) => c.kind === 'shore').slice(0, 2);
const sampleCrop = CROP_CATALOG.flatMap((c) => c.fruits).slice(0, 2);
const sampleFlower = [...flowerTargets.values()].slice(0, 2);
const sampleDish = RECIPES.slice(0, 2);

const ACCOUNT = 'CN:500000001';
/** The agent's word whose album it read, and that everything was marked before that */
const OWNER: AlbumOwner = { account: ACCOUNT, account_certain: true, started_at: '2026-12-01T00:00:00Z' };
/** A page read to its end. The total is as large as any list of the handbook. */
const page = (...names: string[]) => ({ count: names.length, total: 2000, names, whole: true });
/** What a sync does, except to ask */
const sync = async (results: AlbumResults) => {
  const { account, plan } = await planAlbumSync(results, OWNER);
  await commitAlbumSync(account, plan);
  return plan;
};

beforeEach(() => {
  freshMarks();
  dishes.reset();
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('albumProgress', () => {
  it.each(['z香鱼', '香鱼A', 'ｚ香鱼'])('accepts a unique outside letter, but lists nothing to unmark on such a guess: %s', (raw) => {
    const results = { fish: page(raw) };
    const plan = planOf(results, { creature: ['41052'] });
    expect(plan.changes[0]).toMatchObject({ add: ['41024'] });
    expect(plan.stale).toEqual([]);
    expect(planOf({ fish: page('香鱼') }, { creature: ['41052'] }).stale).toMatchObject([{ group: 'creature', ids: ['41052'] }]);
    expect(results.fish.names).toEqual([raw]);
  });

  it.each(['zz香鱼', '香z鱼', 'z香鱼b', 'n鱼', 'x雏菊', '香鱼zz', 'z香渔'])('does not chain OCR guesses: %s', (raw) => {
    const plan = planOf({ fish: { count: 1, names: [raw] } });
    expect(plan.totalMatched).toBe(0);
  });

  it('does not silently choose between a stray prefix and a misread first character', () => {
    const plan = planOf({ star: { count: 1, names: ['n海胆'] } });
    expect(plan.totalMatched).toBe(0);
    expect(plan.summaries[0].suggestions[0].candidates).toEqual(expect.arrayContaining(['海胆', '绿海胆']));
  });

  it.each([
    { names: ['n海胆', '绿海胆'], remaining: ['海胆'] },
    { names: ['海胆', 'n海胆'], remaining: ['绿海胆'] },
    { names: ['n海胆', '海胆', '绿海胆'], remaining: [] },
  ])('excludes IDs already recognized anywhere on this tab: $names', ({ names, remaining }) => {
    const plan = planOf({ star: { count: names.length, names } });
    expect(plan.totalMatched).toBe(names.length - 1);
    expect(plan.summaries[0].suggestions.flatMap((row) => row.candidates)).toEqual(remaining);
  });

  it('adds to the handbooks and the dishes, and lists the marks the game does not have', async () => {
    const existingCreature = creatures.find(
      (c) =>
        c.kind === 'fish' &&
        !sampleFish.some((s) => s.id === c.id),
    )!;
    marksHost.mark('creature', [existingCreature.id]);
    marksHost.mark('crop', [sampleCrop[1].id]);
    marksHost.mark('flower', []);

    const results: AlbumResults = {
      fish: page(sampleFish[0].names['zh-CN']),
      land: page(sampleInsect[0].names['zh-CN']),
      star: page(sampleShore[0].names['zh-CN']),
      crop: page(sampleCrop[0].name),
      flower: page(getFlowerIconName(sampleFlower[0].family, sampleFlower[0].color)),
      dishes: page(sampleDish[0].name),
    };

    setLanguage('zh-CN');
    const { account, plan } = await planAlbumSync(results, OWNER);
    expect(plan.partial).toBe(false);
    expect(plan.stale).toEqual([
      { group: 'creature', ids: [existingCreature.id], names: [existingCreature.names['zh-CN']] },
      { group: 'crop', ids: [sampleCrop[1].id], names: [sampleCrop[1].name] },
    ]);
    expect(plan.totalUnmatched).toBe(0);
    expect(plan.totalMatched).toBe(6);

    const { marks, message } = await commitAlbumSync(account, plan);
    expect(message).toBeTruthy();
    expect([...marks.of(creatureHandbook).marked].sort()).toEqual([existingCreature, sampleFish[0], sampleInsect[0], sampleShore[0]].map(({ id }) => id).sort());
    expect([...marks.of(cropHandbook).marked].sort()).toEqual([sampleCrop[0].id, sampleCrop[1].id].sort());
    expect([...marks.of(flowerHandbook).marked]).toEqual([flowerKey(sampleFlower[0].family, sampleFlower[0].color)]);
    expect(dishes.marked(ACCOUNT)).toEqual([sampleDish[0].id]);
    // The marks are one record: saved together, or none of them
    expect([marksHost.asked.length, dishes.written]).toEqual([1, [ACCOUNT]]);
  });

  it('matches mixed scripts on all six tabs', async () => {
    marksHost.mark('flower', []);
    const results = {
      fish: { count: 2, names: ['银鯧', '黑珍珠鳉'] },
      land: { count: 2, names: ['紅星藍弄蝶', '酢浆灰蝶'] },
      star: { count: 1, names: ['普通黃道蟹'] },
      crop: { count: 1, names: ['小麥'] },
      flower: { count: 1, names: ['黃雏菊', '黄雛菊'] },
      dishes: { count: 1, names: ['海鮮大铺面', '海鮮大鋪麵'] },
    };
    const plan = await sync(results);
    expect(plan.totalMatched).toBe(8);
    expect(plan.totalUnmatched).toBe(0);
    expect(plan.changes.map((change) => change.add)).toEqual([
      ['41254', '41052', '44118', '44157', '43091'],
      [30215],
      ['daisy:yellow'],
      ['海鲜大铺面'],
    ]);
    expect((await planAlbumSync(results, OWNER)).plan.changes).toEqual([]);
  });

  it('does not count a variant twice, match across tabs or guess an ambiguous color', () => {
    const results = {
      fish: { count: 2, names: ['銀鯧', '银鲳'] },
      land: { count: 1, names: ['銀鯧'] },
      flower: { count: 1, names: ['错雏菊'] },
    };
    const plan = planOf(results);
    expect(plan.totalMatched).toBe(1);
    expect(plan.totalUnmatched).toBe(2);
  });

  it('recovers fish OCR variants without guessing other short names', () => {
    const results = { fish: { count: 2, names: ['银鯧', '赤紅'] } };
    const plan = planOf(results);
    const ids = ['银鲳', '赤魟'].map((name) => creatures.find((c) => c.names['zh-CN'] === name)!.id);
    expect(plan.changes[0].add).toEqual(ids);
    expect(plan.totalUnmatched).toBe(0);
    const other = planOf({ land: results.fish, fish: { count: 1, names: ['银错'] } });
    expect(other.totalMatched).toBe(0);
    expect(other.totalUnmatched).toBe(3);
  });

  it('recovers OCR aliases, punctuation noise, and unique edit-distance-1 typos', () => {
    const bitterling = creatures.find((c) => c.names['zh-CN'] === '彩石鳑鲏');
    const rainbowMinnow = creatures.find((c) => c.names['zh-CN'] === '彩虹鱥');
    const longDish = RECIPES.find((r) => r.name.length >= 4)!;
    const oneCharTypo = longDish.name.slice(0, -1) + 'X';

    const results: AlbumResults = {
      fish: {
        count: (bitterling ? 1 : 0) + (rainbowMinnow ? 1 : 0),
        names: [
          ...(bitterling ? [' 彩石·螃皱 '] : []),
          ...(rainbowMinnow ? ['彩虹鱼'] : []),
        ],
      },
      dishes: {
        count: 1,
        names: [oneCharTypo],
      },
      flower: {
        count: 1,
        names: ['白马齿苋'],
      },
    };

    const plan = planOf(results);
    const fishSummary = plan.summaries.find((s) => s.tab === 'fish')!;
    const dishSummary = plan.summaries.find((s) => s.tab === 'dishes')!;
    const flowerSummary = plan.summaries.find((s) => s.tab === 'flower')!;

    expect(fishSummary.matched).toBe(fishSummary.expected);
    expect(dishSummary.matched).toBe(1);
    expect(flowerSummary.matched).toBe(1);
    expect(plan.totalUnmatched).toBe(0);
  });

  it('keeps matched items when some OCR names are unmatched', async () => {
    const results: AlbumResults = {
      dishes: {
        count: 2,
        names: [sampleDish[0].name, '完全不存在的菜名XYZ'],
      },
    };

    const plan = await sync(results);
    expect(plan.totalMatched).toBe(1);
    expect(plan.totalUnmatched).toBe(1);
    expect(plan.summaries[0].unmatched).toEqual(['完全不存在的菜名XYZ']);
    expect(dishes.marked(ACCOUNT)).toEqual([sampleDish[0].id]);
  });

  it('lists what a tab does not have only when all of it was read, and unmarks nothing else', async () => {
    const [first, second] = sampleDish;
    const third = RECIPES[2];
    for (const read of [
      { ...page(first.name), count: 2 },
      { ...page(first.name, first.name), count: 1 },
      page(first.name, '完全不存在的菜名XYZ'),
      page(first.name, ' '),
      page(`${RECIPES.find((recipe) => recipe.name.length >= 4)!.name.slice(0, -1)}X`), // a guess
      { ...page(first.name), picked: true as const },
      { ...page(first.name), whole: false }, // the agent could not make sure that it saw the whole tab
      { count: 1, total: 2000, names: [first.name] }, // a report of an earlier version does not say
    ]) expect(planOf({ dishes: read }, { cuisine: [first.id, second.id] }).stale).toEqual([]);

    setLanguage('zh-CN');
    dishes.mark(ACCOUNT, [first.id, second.id]);
    const { stale } = await sync({ dishes: page(first.name) });
    expect(stale).toEqual([{ group: 'cuisine', ids: [second.id], names: [second.name] }]);
    expect(dishes.marked(ACCOUNT)).toEqual([first.id, second.id]);

    // Marked by hand in the meantime: that was not asked about.
    dishes.mark(ACCOUNT, [first.id, second.id, third.id]);
    for (const _ of ['once', 'twice']) {
      await unmarkStale(ACCOUNT, stale, albumRights(OWNER));
      expect(dishes.marked(ACCOUNT)).toEqual([first.id, third.id]);
    }
    expect(marksHost.asked).toEqual([]);
  });

  it.each<[string, AlbumResults, Record<string, boolean>]>([
    ['the pages of the creatures one by one, also when there is nothing on them', { fish: page(), star: page() }, { 'creature/fish': true, 'creature/shore': true }],
    ['the crops and the flowers', { crop: page(sampleCrop[0].name), flower: page() }, { crop: true, flower: true }],
    ['no flowers when only those are known that count from the start: they would be gone', { flower: { ...page(), count: 1 } }, {}],
    ['nothing of which the player picked a few names', { fish: { ...page(sampleFish[0].names['zh-CN']), picked: true } }, {}],
  ])('says of which lists a thing without a mark is not collected: %s', (_what, results, whole) => {
    expect(planOf(results).whole).toEqual(whole);
  });

  /** Wheat was recognized, and the page says that there is one more: the one that is not marked is the very one that is collected */
  it.each<[string, string, AlbumResults['crop']]>([
    ['a name that no crop has', 'more', page(sampleCrop[0].name, '认不出的作物')],
    ['a name that could not be read', 'more', page(sampleCrop[0].name, ' ')],
    ['one name twice', 'more', page(sampleCrop[0].name, sampleCrop[0].name)],
    ['a name less than the title says', 'more', { ...page(sampleCrop[0].name), count: 2 }],
    ['a name that was only guessed', 'open', page(`${sampleCrop[0].name}z`)],
    ['the word of the agent that it may not have seen all', 'open', { ...page(sampleCrop[0].name), whole: false }],
    ['the report of an earlier version', 'open', { count: 1, total: 2000, names: [sampleCrop[0].name] }],
    ['every name, each for certain', 'all', page(sampleCrop[0].name)],
  ])('never calls a list whole for %s', (_what, said, crop) => {
    expect(planOf({ crop }).whole).toEqual({ more: { crop: false }, open: {}, all: { crop: true } }[said]);
    // With both marked nothing is missing any more, whatever could be read this time
    if (said === 'more') expect(planOf({ crop }, { crop: sampleCrop.map(({ id }) => id) }).whole).toEqual({});
  });

  /** The scan at the stove rules out the fish and the creatures of the shore that are not marked, both or neither (`cooking/collected.py`) */
  it.each([
    ['a name nobody knows', { count: 2, names: ['太阳鱼', '认不出的鱼'] }],
    ['one name fewer than its title says', { count: 2, names: ['太阳鱼'] }],
    ['a name that is only a guess', { count: 1, names: ['太阳鱼x'] }],
    ['names the player picked after the scan broke off', { count: 1, names: ['太阳鱼'], picked: true as const }],
  ])('does not take what a scan of the backpack began for all there is, after a sync that has one of the two tabs with %s', async (_what, tab) => {
    const ofBoth = async () => (await readMarks(ACCOUNT)).whole(creatureHandbook, ['fish', 'shore']);
    const both = { fish: page('太阳鱼'), star: page('机械虾') };
    const fish = { ...both.fish, ...tab };
    for (const results of [{ ...both, fish }, { ...both, star: { ...fish, names: fish.names.map((name) => name.replace('太阳鱼', '机械虾')) } }]) {
      freshMarks();
      marksHost.mark('creature', [sampleInsect[0].id], { whole: false });
      await sync(results);
      expect([marksHost.marked('creature').length, await ofBoth()]).toEqual([3, null]);
    }
    await sync(both);
    expect((await ofBoth())!.size).toBe(3);
  });

  it('says nothing about the creature tabs that were not read', () => {
    const plan = planOf({ fish: page(sampleFish[1].names['zh-CN']) }, { creature: [sampleFish[0].id, sampleInsect[0].id] });
    expect(plan.stale).toMatchObject([{ ids: [sampleFish[0].id] }]);
    expect(plan.changes[0]).toMatchObject({ add: [sampleFish[1].id] });
  });

  it('knows a flower by the id it had before: nothing to add, and nothing to unmark', async () => {
    marksHost.mark('flower', ['daisy:champagne']);
    const { plan } = await planAlbumSync({ flower: page(getFlowerIconName('daisy', 'pastel_pink')) }, OWNER);
    expect([plan.stale, plan.changes]).toEqual([[], []]);
  });

  it('saves the dishes first: when they are refused nothing is marked, and a replay adds only what is missing', async () => {
    const results = { crop: page(sampleCrop[0].name), dishes: page(sampleDish[0].name) };
    const marked = () => [marksHost.marked('crop'), dishes.marked(ACCOUNT)];
    dishes.unwritable = 'disk full';
    await expect(sync(results)).rejects.toThrow('disk full');
    expect(marked()).toEqual([[], []]);
    Object.assign(marksHost, { unwritable: 'disk full' });
    dishes.unwritable = null;
    await expect(sync(results)).rejects.toThrow('disk full');
    expect(marked()).toEqual([[], [sampleDish[0].id]]);
    marksHost.unwritable = null;
    expect((await sync(results)).totalAdded).toBe(1);
    expect(marked()).toEqual([[String(sampleCrop[0].id)], [sampleDish[0].id]]);
  });

  describe('saving the dishes in one record and the handbooks in another', () => {
    const crops = CROP_CATALOG.flatMap((c) => c.fruits).slice(0, 4).map(({ id }) => String(id));
    const [daisy] = sampleFlower;
    const results: AlbumResults = {
      crop: { count: 1, names: [sampleCrop[0].name] },
      flower: { count: 1, names: [getFlowerIconName(daisy.family, daisy.color)] },
      dishes: { count: 1, names: [sampleDish[0].name] },
    };
    const marked = () => ({ crops: marksHost.marked('crop').sort(), flowers: marksHost.marked('flower') });

    beforeEach(() => {
      marksHost.mark('crop', [crops[1], crops[2]]);
      marksHost.mark('flower', []);
    });

    it.each(['saves', 'refuses'] as const)('keeps what another page changes meanwhile, when the host %s them', async (what) => {
      dishes.meanwhile = () => {
        expect(marksHost.asked).toEqual([]); // nothing before the host has answered
        marksHost.mark('crop', [crops[1], crops[3]]); // one unmarked, one marked
      };
      if (what === 'saves') {
        await sync(results);
        expect(marked()).toEqual({ crops: [crops[1], crops[3], crops[0]].sort(), flowers: [flowerKey(daisy.family, daisy.color)] });
      } else {
        dishes.unwritable = 'disk full';
        await expect(sync(results)).rejects.toThrow('disk full');
        expect([marked(), marksHost.asked]).toEqual([{ crops: [crops[1], crops[3]].sort(), flowers: [] }, []]);
      }
    });

    it('unmarks in what is stored by then, too', async () => {
      dishes.mark(ACCOUNT, [sampleDish[0].id, sampleDish[1].id]);
      dishes.meanwhile = () => marksHost.mark('crop', [crops[1], crops[2], crops[3]]);
      await unmarkStale(ACCOUNT, [
        { group: 'crop', ids: [Number(crops[1])], names: [] }, { group: 'cuisine', ids: [sampleDish[1].id], names: [] },
      ], albumRights(OWNER));
      expect([dishes.marked(ACCOUNT), marked().crops]).toEqual([[sampleDish[0].id], [crops[2], crops[3]].sort()]);
    });

    it('says that the dishes are saved when the handbooks cannot be, none of which is then, and adds the rest later', async () => {
      setLanguage('zh-CN');
      const before = marked();
      marksHost.unwritable = 'disk full';
      await expect(sync(results)).rejects.toThrow(/菜品收集已经存好.*disk full/);
      expect([marked(), dishes.marked(ACCOUNT)]).toEqual([before, [sampleDish[0].id]]);
      // Without dishes to save there is nothing to say of them
      await expect(sync(results)).rejects.toThrow(/^disk full$/);

      marksHost.unwritable = null;
      await sync(results);
      expect(marked()).toEqual({ crops: crops.slice(0, 3).sort(), flowers: [flowerKey(daisy.family, daisy.color)] });
      expect([dishes.written, marksHost.asked.length]).toEqual([[ACCOUNT], 1]);
    });
  });

  it('reads no marks, and plans nothing, when the record of the account cannot be read', async () => {
    marksHost.unreadable = 'offline';
    await expect(planAlbumSync({ crop: page(sampleCrop[0].name) }, OWNER)).rejects.toThrow('offline');
    Object.assign(marksHost, { unreadable: null });
    dishes.unreadable = 'offline';
    await expect(planAlbumSync({ dishes: page(sampleDish[0].name) }, OWNER)).rejects.toThrow('offline');
    expect((await planAlbumSync({ crop: page(sampleCrop[0].name) }, OWNER)).plan.totalAdded).toBe(1);
  });

  it('takes the base flowers for marks only until the game says which there are', async () => {
    const base = new Set(getAllBaseFlowerKeys());
    const hybrid = [...flowerTargets.values()].find((f) => !base.has(flowerKey(f.family, f.color)))!;
    const id = flowerKey(hybrid.family, hybrid.color);
    const name = getFlowerIconName(hybrid.family, hybrid.color);

    // Not all of it was read: the default base flowers stay.
    await sync({ flower: { ...page(name), count: 2 } });
    expect(marksHost.marked('flower').sort()).toEqual([...base, id].sort());

    // All of it was: nobody marked the default ones, so there is nothing to ask about.
    for (const [names, next] of [[[name], [id]], [[], []]] as const) {
      freshMarks();
      expect((await sync({ flower: page(...names) })).stale).toEqual([]);
      const { of } = await readMarks(ACCOUNT);
      expect(of(flowerHandbook)).toMatchObject({ begun: true, marked: new Set(next) });
    }
  });

  it('matches simplified/variant creature aliases without a guess', () => {
    const plan = planOf(
      {
        fish: { count: 2, names: ['黑珍珠鳉', '黄金突额隆头鱼'] },
        land: { count: 1, names: ['酢浆灰蝶'] },
      },
    );
    expect(plan.totalMatched).toBe(3);
    expect(plan.totalUnmatched).toBe(0);
    expect(plan.totalShortfall).toBe(0);
  });

  it('surfaces blank OCR shortfalls and rejects null tab payloads', () => {
    const plan = planOf(
      {
        dishes: { count: 2, names: [sampleDish[0].name, '   '] },
      },
    );
    expect(plan.summaries[0].blankCount).toBe(1);
    expect(plan.totalShortfall).toBe(1);
    expect(formatAlbumSyncMessage(plan)).toMatch(/album\.savedWithUnmatched|1/);

    expect(() =>
      planOf({ dishes: null } as unknown as AlbumResults),
    ).toThrow();
  });

  it('folds newly added traditional variants, aliases folded curry name, and supports folded fuzzy typos', () => {
    const plan = planOf(
      {
        dishes: { count: 1, names: ['夢幻蒜蓉海鮮咖哩'] },
        land: { count: 1, names: ['酢浆灰X'] },
      },
    );
    expect(plan.totalMatched).toBe(2);
    expect(plan.totalUnmatched).toBe(0);
    expect(plan.changes.find((c) => c.group === 'cuisine')?.add).toContain('梦幻蒜蓉海鲜咖');
  });

  it('computes totalMissing per tab', () => {
    const plan = planOf(
      {
        crop: { count: 1, names: [sampleCrop[0].name] },
        dishes: { count: 2, names: [sampleDish[0].name, '不存在菜名'] },
        flower: { count: 2, names: ['   ', '   '] },
      },
    );
    // dishes: max(1 unmatched, 1 shortfall) = 1; flower: max(0 unmatched, 2 shortfall) = 2 -> totalMissing = 3
    expect(plan.totalUnmatched).toBe(1);
    expect(plan.totalShortfall).toBe(3);
    expect(plan.totalMissing).toBe(3);
  });

  it.each(['白大花马齿苋', '白马齿苋'])('matches %s to the same flower through the sync planner', (label) => {
    const plan = planOf({ flower: page(label) }, { flower: [] });
    expect(plan.changes).toMatchObject([{ group: 'flower', add: ['portulaca:white'] }]);
  });
});
