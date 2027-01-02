import { act, createElement } from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n, { setLanguage } from '@/i18n';
import { CreatureWorkbenchModal } from '@/features/creatures/CreatureWorkbenchModal';
import { CreaturePlannerPanel } from '@/features/creatures/CreaturePlannerPanel';
import { createDefaultCreatureFilters } from '@/records/creaturePlan/creatureFilters';
import { buildPlanFromFilters } from '@/records/creaturePlan/creaturePlanner';
import { creatures, isCreatureAvailableInSeason } from '@/catalog/handbookCreatures';
import { makeWorkbenchDom, WorkbenchEvent, WorkbenchElement } from './stubs/workbenchDom';

vi.mock('@/components/items/HandbookItemIcon', () => ({ HandbookItemIcon: () => null }));
vi.mock('@/utils/hostClient', async (original) => (await import('./stubs/marksHost')).withMarks(await original<object>()));

const SUMMER_DATE_MS = new Date(2026, 6, 15, 12, 0, 0).getTime();
const WINTER_DATE_MS = new Date(2026, 0, 15, 12, 0, 0).getTime();

let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root;
const noop = () => {};

function enableDropdowns() {
  vi.stubGlobal('getComputedStyle', () => ({ getPropertyValue: () => '0px' }));
  Object.assign(dom.document.defaultView, { innerWidth: 1200, innerHeight: 900 });
  const origCreate = dom.document.createElement.bind(dom.document);
  dom.document.createElement = (tag: string) => {
    const node = origCreate(tag);
    const origMatches = node.matches.bind(node);
    return Object.assign(node, {
      matches: (selector: string) => selector.split(',').some((part) => {
        const attr = /^\[([\w-]+)(?:="([^"]+)")?\]$/.exec(part.trim());
        if (!attr) return origMatches(part);
        const value = node.getAttribute(attr[1]);
        return value !== null && (attr[2] === undefined || attr[2] === value);
      }),
      querySelector: (selector: string) => node.elements().find((entry) => entry.matches(selector)) ?? null,
    });
  };
}

beforeEach(async () => {
  setLanguage('zh-CN');
  vi.spyOn(Date, 'now').mockReturnValue(SUMMER_DATE_MS);
  dom = makeWorkbenchDom();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  vi.stubGlobal('HTMLElement', WorkbenchElement);
  vi.stubGlobal('requestAnimationFrame', dom.scheduleFrame);
  vi.stubGlobal('cancelAnimationFrame', dom.cancelFrame);
  enableDropdowns();
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
});

afterEach(async () => {
  await act(async () => root.unmount());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const buttons = () => dom.document.body.elements('button');
const findByAttr = (attr: string, value?: string) =>
  dom.document.body.elements().find((el) => {
    const raw = el.getAttribute(attr);
    return raw !== null && (value === undefined || raw === value);
  });
const findAllByAttrPrefix = (attr: string, prefix: string) =>
  dom.document.body.elements().filter((el) => el.getAttribute(attr)?.startsWith(prefix));

async function click(el: WorkbenchElement | undefined, label: string) {
  expect(el, label).toBeDefined();
  await act(async () => el!.click());
  dom.flushFrames();
}

function findCombobox(ariaPrefix: string) {
  return buttons().find(
    (el) => el.getAttribute('role') === 'combobox' && el.getAttribute('aria-label')?.startsWith(ariaPrefix),
  );
}

async function openDropdown(ariaPrefix: string) {
  const trigger = findCombobox(ariaPrefix);
  expect(trigger, `combobox ${ariaPrefix}`).toBeDefined();
  Object.assign(trigger!, {
    getBoundingClientRect: () => ({ top: 100, bottom: 132, left: 20, right: 180, width: 160 }),
  });
  await click(trigger, `open ${ariaPrefix}`);
  return buttons().filter(el => el.getAttribute('role') === 'option');
}

async function selectDropdownOption(ariaPrefix: string, optionLabel: string) {
  const option = (await openDropdown(ariaPrefix)).find(
    el => el.textContent.trim() === optionLabel || el.textContent.trim().startsWith(optionLabel + ' ('),
  );
  await click(option, `option ${optionLabel}`);
}

describe('CreatureWorkbenchModal independent condition controls', () => {
  async function openFilters() {
    await act(async () =>
      root.render(createElement(CreatureWorkbenchModal, { open: true, onClose: noop, variant: 'page' })),
    );
    dom.flushFrames();
    await click(findByAttr('data-creature-filters-toggle'), 'advanced filters');
  }

  const time = i18n.t('handbook.labels.time', { lng: 'zh-CN' });
  const weather = i18n.t('handbook.labels.weather', { lng: 'zh-CN' });
  const tag = (key: string, id: string) => buttons().find(el => el.getAttribute('data-facet') === key && el.getAttribute('data-value') === id);
  it('keeps full-book categories and sets while browsing the winter fish pool', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(WINTER_DATE_MS);
    await openFilters();
    expectCount(255);
    await click(tag('category', 'fish'), 'water');
    expectCount(117);
    await click(buttons().find(el => el.textContent.includes('生物收集')), 'collection');
    const dialog = findByAttr('data-testid', 'handbook-progress')!;
    const totals = (label: string) => dialog.elements('section').find(el => el.getAttribute('aria-label') === label)!
      .elements().filter(el => el.getAttribute('role') === 'progressbar').map(el => Number(el.getAttribute('aria-valuemax')));
    expect(totals('分类')).toEqual([139, 96, 82]);
    expect(totals('图鉴分组').every(total => total > 0)).toBe(true);
    expect(totals('图鉴分组').reduce((n, total) => n + total, 0)).toBe(317);
    await click(dialog.elements('button').find(el => el.getAttribute('aria-label') === '关闭'), 'close');
    expect(tag('category', 'fish')!.getAttribute('aria-pressed')).toBe('true');
  });

  const expectCount = (total: number) => {
    const summary = i18n.t('handbook.poolSummary', { total, missing: 0, rare: 0, avgPrice: 0 });
    expect(dom.document.body.textContent).toContain(summary.split('·')[0].trim());
  };

  it('keeps the combination editor second in short, long and custom menus', async () => {
    await openFilters();
    const edit = i18n.t('filters.editSelection');
    const menu = async (title: string) => {
      const options = await openDropdown(title);
      expect(options.slice(0, 2).map(o => o.textContent)).toEqual([i18n.t('handbook.labels.any'), edit]);
      expect(options.filter(o => o.textContent === edit)).toHaveLength(1);
      return options;
    };
    const first = findByAttr('data-filter-group')!;
    expect(first.getAttribute('data-filter-group')).toBe('quality');
    expect(first.textContent).toBe('品质');
    expect(findByAttr('data-filter-row', 'habitat')).toBeDefined();
    await click(tag('category', 'fish'), 'water');
    expect(findByAttr('data-filter-group')?.getAttribute('data-filter-group')).toBe('quality');
    expect(findByAttr('data-filter-row', 'habitat')).toBeUndefined();
    const habitats = await menu(i18n.t('handbook.labels.habitat'));
    expect(habitats.length).toBe(7);
    await click(habitats[0], 'clear habitat');
    await click(tag('category', 'fish'), 'all creatures');
    await selectDropdownOption(i18n.t('handbook.labels.area'), i18n.t('handbook.labels.starsea'));
    const area = findByAttr('data-filter-group', 'area')!;
    expect(area.elements('button').filter(el => el.getAttribute('role') === 'combobox')).toHaveLength(3);
    const islets = await menu(i18n.t('handbook.starseaIsletFilter'));
    expect(islets.length).toBeGreaterThan(7);
    await click(islets[0], 'clear islet');
    await click((await menu(time))[1], 'edit time');
    await act(async () => { tag('time', 'day')!.dispatchEvent(new WorkbenchEvent('contextmenu')); });
    await click(buttons().find(el => el.textContent === i18n.t('common.done')), 'finish');
    const custom = await menu(time);
    expect(custom[1].getAttribute('aria-selected')).toBe('true');
    expect(findByAttr('data-remove-filter', 'time')?.textContent).toContain('排除');
    await click(custom[0], 'clear time');
  });

  it('orders presets and individual tags by the counts left by the other conditions', async () => {
    vi.mocked(Date.now).mockReturnValue(WINTER_DATE_MS);
    await openFilters();
    const counts = (options: WorkbenchElement[]) => options.slice(2).map(option => Number(/\((\d+)\)/.exec(option.textContent)?.[1]));
    const times = await openDropdown(time);
    expect(counts(times)).toEqual([233, 225, 203, 30, 22]);
    await click(times[3], 'daytime including all-day');
    expectCount(225);
    const weatherOptions = await openDropdown(weather);
    // Ten winter snow specialists: eight all-day, one day only, one night only.
    expect(counts(weatherOptions)).toEqual([225, 216, 9]);
    await click(weatherOptions[4], 'snow only');
    expectCount(9);
    const filtered = await openDropdown(time);
    expect(counts(filtered)).toEqual([9, 9, 8, 1, 1]);
    expect(filtered[2].textContent).toContain('白天可遇');
    expect(filtered[3].textContent).toContain('夜晚可遇');
    expect(filtered.find(el => el.getAttribute('aria-selected') === 'true')?.textContent).toContain('白天可遇');
  });

  it('uses one entry for both encounter presets and the exact time and weather tags', async () => {
    vi.mocked(Date.now).mockReturnValue(WINTER_DATE_MS);
    await openFilters();
    expect(findByAttr('data-creature-exclude-toggle')).toBeUndefined();
    expectCount(255);
    expect(tag('weather', 'rain')).toBeUndefined();
    expect(tag('weather', 'snow')).toBeUndefined();
    expect(tag('time', 'day')).toBeUndefined();
    const edit = i18n.t('filters.editSelection');
    const done = () => click(buttons().find(el => el.textContent === i18n.t('common.done')), 'finish combinations');
    await selectDropdownOption(i18n.t('handbook.labels.season'), edit);
    expect(dom.document.body.textContent).toContain('反选任意季节也会排除全年。');
    expect(tag('season', 'winter')).toBeDefined();
    await done();
    await selectDropdownOption(time, '白天可遇 (225)全天 + 白天限定');
    expectCount(225);
    expect(findByAttr('data-remove-filter', 'time')?.textContent).toContain('白天可遇');
    await selectDropdownOption(time, edit);
    expect(tag('time', 'all')?.getAttribute('aria-pressed')).toBe('true');
    expect(tag('time', 'day')?.getAttribute('aria-pressed')).toBe('true');
    await click(tag('time', 'all'), 'remove all-day');
    expectCount(22);
    await done();
    expect(findByAttr('data-remove-filter', 'time')?.textContent).toContain('白天限定');
    await selectDropdownOption(weather, '雪天可遇');
    await selectDropdownOption(weather, edit);
    expect(tag('weather', 'rain')).toBeUndefined();
    await click(tag('weather', 'all'), 'snow only');
    await done();
    expectCount(1);
    expect(dom.document.body.textContent).toContain('掌头海葵');
    await selectDropdownOption(time, '夜晚可遇');
    expect(findByAttr('data-remove-filter', 'time')?.textContent).toContain('夜晚可遇');
    expect(findByAttr('data-remove-filter', 'weather')?.textContent).toContain('雪天限定');
    expectCount(9);
    await click(findByAttr('data-clear-filters'), 'reset');
    expectCount(255);
  });

  it('right-click excludes any season including year-round entries and the summary removes just that tag', async () => {
    vi.mocked(Date.now).mockReturnValue(WINTER_DATE_MS);
    await openFilters();
    await selectDropdownOption(i18n.t('handbook.labels.season'), i18n.t('filters.editSelection'));
    await click(tag('season', 'winter'), 'winter');
    expectCount(255);
    const menu = new WorkbenchEvent('contextmenu');
    await act(async () => { tag('season', 'spring')!.dispatchEvent(menu); });
    expect(menu.defaultPrevented).toBe(true);
    expectCount(34);
    expect(tag('season', 'spring')!.getAttribute('aria-label')).toContain('排除');
    expect(findByAttr('data-remove-filter', 'season')).toBeDefined();
    await click(buttons().find(el => el.textContent === i18n.t('common.done')), 'finish seasons');
    await click(findByAttr('data-creature-filters-toggle'), 'collapse');
    await click(buttons().find(el => el.getAttribute('data-remove-filter') === 'season' && el.getAttribute('data-value') === 'spring'), 'remove exclusion');
    expectCount(255);
  });

  it('combines live time and manual tags without discarding either, including an empty result', async () => {
    vi.mocked(Date.now).mockReturnValue(WINTER_DATE_MS);
    await openFilters();
    await selectDropdownOption(time, i18n.t('filters.editSelection'));
    await click(tag('time', 'day'), 'day only');
    await click(buttons().find(el => el.textContent === i18n.t('common.done')), 'finish time');
    expectCount(22);
    await click(findByAttr('data-creature-now'), 'toggle current');
    const now = findByAttr('data-remove-filter', 'now')!;
    expectCount(now.textContent.includes(i18n.t('handbook.labels.day')) ? 22 : 0);
    expect(findByAttr('data-remove-filter', 'time')).toBeDefined();
    await click(now, 'remove live time');
    expectCount(22);
    await click(findByAttr('data-remove-filter', 'time'), 'remove manual time');
    expectCount(255);
  });

  it('removes a whole preset at once and permits backing out of a zero-match combination', async () => {
    vi.mocked(Date.now).mockReturnValue(WINTER_DATE_MS);
    await openFilters();
    await selectDropdownOption(time, '白天可遇');
    expectCount(225);
    expect(findAllByAttrPrefix('data-remove-filter', 'time')).toHaveLength(1);
    await click(findByAttr('data-remove-filter', 'time'), 'remove preset');
    expectCount(255);
    await selectDropdownOption(weather, i18n.t('filters.editSelection'));
    for (const id of ['all', 'snow']) await act(async () => {
      tag('weather', id)!.dispatchEvent(new WorkbenchEvent('contextmenu'));
    });
    await click(buttons().find(el => el.textContent === i18n.t('common.done')), 'finish');
    expectCount(0);
    const noResults = () => dom.document.body.elements().find(el =>
      el.getAttribute('role') === 'status' && el.textContent === i18n.t('handbook.noResults'));
    expect(noResults()).toBeDefined();
    await click(buttons().find(el => el.getAttribute('data-remove-filter') === 'weather' && el.getAttribute('data-value') === 'snow'), 'remove snow');
    expectCount(10);
    expect(noResults()).toBeUndefined();
    await click(findByAttr('data-clear-filters'), 'clear filters');
    expectCount(255);
  });

  it('pins all possible catches when browsing only rain specialists', async () => {
    await openFilters();
    await selectDropdownOption(weather, i18n.t('filters.editSelection'));
    await click(tag('weather', 'rain'), 'rain only');
    await click(buttons().find(el => el.textContent === i18n.t('common.done')), 'finish weather');
    const rainy = creatures.filter(item => isCreatureAvailableInSeason(item, 'summer') && item.weather === 'rain');
    expectCount(rainy.length);
    const expectedPoolSize = creatures.filter(item => isCreatureAvailableInSeason(item, 'summer') &&
      (item.weather === 'all' || item.weather === 'rain')).length;

    const pinBtn = buttons().find((el) => el.textContent.includes(i18n.t('handbook.pinCurrentScenario')));
    await click(pinBtn, 'pin rainy scenario');
    expect(buttons().some((el) => el.textContent.includes(i18n.t('handbook.pinnedToCompare')))).toBe(true);

    // Switch to Planner tab and verify pinned card shows rainy weather and exact pool size
    const plannerTab = buttons().find((el) => el.textContent.includes(i18n.t('handbook.creaturePlannerTab')));
    await click(plannerTab, 'planner tab');

    const pinnedArticle = dom.document.body.elements('article')[0];
    expect(pinnedArticle).toBeDefined();
    expect(pinnedArticle.textContent).toContain(i18n.t('handbook.labels.rain'));
    expect(pinnedArticle.textContent).not.toContain(i18n.t('handbook.labels.anyWeather'));
    expect(pinnedArticle.textContent).toContain(String(expectedPoolSize));
  });

  it('hides rain-only creatures in Game Album view while preserving seasonal set totals', async () => {
    await act(async () =>
      root.render(createElement(CreatureWorkbenchModal, { open: true, onClose: noop, variant: 'page' })),
    );
    dom.flushFrames();

    const rainCreature = creatures.find(
      (item) => item.weather === 'rain' && item.set !== null && isCreatureAvailableInSeason(item, 'summer'),
    )!;
    const setMembers = creatures.filter((item) => item.set === rainCreature.set && isCreatureAvailableInSeason(item, 'summer'));
    const nonRainSibling = setMembers.find(
      (item) => item.weather !== 'rain' && isCreatureAvailableInSeason(item, 'summer'),
    )!;

    // Switch to Game Album layout
    const albumBtn = buttons().find((el) => el.getAttribute('aria-label') === i18n.t('handbook.creatureAlbum'));
    await click(albumBtn, 'album layout');
    expect(dom.document.body.textContent).toContain(rainCreature.names['zh-CN']);
    expect(dom.document.body.textContent).toContain(nonRainSibling.names['zh-CN']);
    expect(dom.document.body.textContent).toContain(`0 / ${setMembers.length}`);

    // Ordinary weather hides rain specialists but preserves the album's seasonal set size.
    await click(findByAttr('data-creature-filters-toggle'), 'advanced filters');
    await selectDropdownOption(weather, i18n.t('handbook.labels.clear'));
    expect(dom.document.body.textContent).not.toContain(rainCreature.names['zh-CN']);
    expect(dom.document.body.textContent).toContain(nonRainSibling.names['zh-CN']);
    expect(dom.document.body.textContent).toContain(`0 / ${setMembers.length}`);
  });
});

describe('CreaturePlannerPanel exclusion linkage UI', () => {
  it('retains full season/time/weather exclusions, filters targets, omits excluded plans, and syncs pinned comparisons', async () => {
    setLanguage('en-US');
    const rainTarget = creatures.find((item) => item.weather === 'rain' && item.where !== 'starsea')!;
    const clearTarget = creatures.find((item) => item.weather === 'all' && item.where === 'home' && item.kind === 'fish')!;
    const targets = [rainTarget.id, clearTarget.id];
    const pinnedRainyPlan = buildPlanFromFilters(
      { ...createDefaultCreatureFilters('all'), weather: 'rain' },
      new Set(),
      { targetIds: targets },
    );
    const onAddTargets = vi.fn();

    await act(async () =>
      root.render(createElement(CreaturePlannerPanel, {
        language: 'en-US',
        area: 'all',
        onAreaChange: noop,
        owned: new Set(),
        targetIds: targets,
        pinnedPlans: [pinnedRainyPlan],
        onToggleTarget: noop,
        onAddTargets,
        onRemoveTargets: noop,
        onClearTargets: noop,
        onToggleOwned: noop,
        onOpenCreature: noop,
        onTogglePinPlan: noop,
        onClearPinnedPlans: noop,
      })),
    );
    dom.flushFrames();

    expect(dom.document.body.textContent).toContain('Filtered targets 2/2');
    expect(dom.document.body.textContent).toContain('2/2');

    // Open exclude panel: Planner keeps full season + time + weather exclusion controls
    await click(findByAttr('data-creature-exclude-toggle'), 'planner exclude toggle');
    expect(findAllByAttrPrefix('data-creature-exclude-option', 'season:')).toHaveLength(4);
    expect(findAllByAttrPrefix('data-creature-exclude-option', 'time:')).toHaveLength(2);
    expect(findAllByAttrPrefix('data-creature-exclude-option', 'weather:')).toHaveLength(3);

    await click(findByAttr('data-creature-exclude-option', 'weather:rain'), 'planner exclude rain');

    // Target summary and pinned comparison stay aligned on the 1 remaining target
    expect(dom.document.body.textContent).toContain('Filtered targets 1/2');
    expect(dom.document.body.textContent).toContain('1/1');
    expect(dom.document.body.textContent).not.toContain('2/2');

    // Recommended plan condition pills must never contain Rain or Any weather
    const planArticles = dom.document.body.elements('article').slice(1); // skip pinned compare article
    expect(planArticles.length).toBeGreaterThan(0);
    for (const article of planArticles) {
      const condPills = article.elements('span')
        .filter((el) => el.className.includes('mp-pill neutral'))
        .map((el) => el.textContent.trim());
      expect(condPills.some((text) => text === 'Rain' || text === 'Any weather' || text.includes('Rain'))).toBe(false);
    }

    // One-click filtered import button appears for exclusions-only filter and excludes rain-only creatures
    const expectedNoRainCount = creatures.filter((item) => item.weather !== 'rain').length;
    const importLabel = i18n.t('handbook.plannerImportFiltered', { count: expectedNoRainCount });
    const importFilteredBtn = buttons().find((el) => el.textContent.trim() === importLabel);
    await click(importFilteredBtn, 'import filtered');
    expect(onAddTargets).toHaveBeenCalledTimes(1);
    const importedIds = onAddTargets.mock.calls[0][0] as string[];
    expect(importedIds).toHaveLength(expectedNoRainCount);
    expect(importedIds).not.toContain(rainTarget.id);
    expect(importedIds).toContain(clearTarget.id);

    // Excluding all 3 weathers shows empty state & warning without crashing
    await click(findByAttr('data-creature-exclude-option', 'weather:clear'), 'planner exclude clear');
    await click(findByAttr('data-creature-exclude-option', 'weather:snow'), 'planner exclude snow');
    expect(findByAttr('data-creature-exclude-all-warning', 'weather')).toBeDefined();
    expect(dom.document.body.textContent).toContain('Filtered targets 0/2');
  });

  it('resolves conflicts cleanly between positive season/time/weather dropdowns and exclusions in planner view', async () => {
    setLanguage('en-US');
    await act(async () =>
      root.render(createElement(CreaturePlannerPanel, {
        language: 'en-US',
        area: 'all',
        onAreaChange: noop,
        owned: new Set(),
        targetIds: [],
        pinnedPlans: [],
        onToggleTarget: noop,
        onAddTargets: noop,
        onRemoveTargets: noop,
        onClearTargets: noop,
        onToggleOwned: noop,
        onOpenCreature: noop,
        onTogglePinPlan: noop,
        onClearPinnedPlans: noop,
      })),
    );
    dom.flushFrames();

    await click(findByAttr('data-creature-exclude-toggle'), 'planner exclude toggle');

    const weatherLabel = i18n.t('handbook.labels.weather');
    const seasonLabel = i18n.t('handbook.labels.season');
    const timeLabel = i18n.t('handbook.labels.time');

    // Exclude Rain -> selecting positive Rain clears Rain exclusion
    await click(findByAttr('data-creature-exclude-option', 'weather:rain'), 'exclude rain');
    expect(findByAttr('data-creature-exclude-chip', 'weather:rain')).toBeDefined();
    await selectDropdownOption(weatherLabel, i18n.t('handbook.labels.rain'));
    expect(findByAttr('data-creature-exclude-chip', 'weather:rain')).toBeUndefined();
    expect(findCombobox(weatherLabel)?.textContent.trim()).toBe(i18n.t('handbook.labels.rain'));

    // With positive Rain selected -> excluding Rain resets positive dropdown to Any
    await click(findByAttr('data-creature-exclude-option', 'weather:rain'), 're-exclude rain');
    expect(findByAttr('data-creature-exclude-chip', 'weather:rain')).toBeDefined();
    expect(findCombobox(weatherLabel)?.textContent).toContain(i18n.t('handbook.labels.any'));

    // Season positive <-> exclude conflict
    await selectDropdownOption(seasonLabel, i18n.t('handbook.labels.winter'));
    expect(findCombobox(seasonLabel)?.textContent.trim()).toBe(i18n.t('handbook.labels.winter'));
    await click(findByAttr('data-creature-exclude-option', 'season:winter'), 'exclude winter');
    expect(findByAttr('data-creature-exclude-chip', 'season:winter')).toBeDefined();
    expect(findCombobox(seasonLabel)?.textContent).toContain(i18n.t('handbook.labels.any'));
    await selectDropdownOption(seasonLabel, i18n.t('handbook.labels.winter'));
    expect(findByAttr('data-creature-exclude-chip', 'season:winter')).toBeUndefined();

    // Time positive <-> exclude conflict
    await selectDropdownOption(timeLabel, i18n.t('handbook.labels.night'));
    expect(findCombobox(timeLabel)?.textContent.trim()).toBe(i18n.t('handbook.labels.night'));
    await click(findByAttr('data-creature-exclude-option', 'time:night'), 'exclude night');
    expect(findByAttr('data-creature-exclude-chip', 'time:night')).toBeDefined();
    expect(findCombobox(timeLabel)?.textContent).toContain(i18n.t('handbook.labels.any'));
    await selectDropdownOption(timeLabel, i18n.t('handbook.labels.night'));
    expect(findByAttr('data-creature-exclude-chip', 'time:night')).toBeUndefined();
  });
});
