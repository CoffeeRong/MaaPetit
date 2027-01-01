import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SelectDropdownProps } from '@/components/ui/SelectDropdown';
import i18n, { setLanguage } from '@/i18n';
import { useAppStore } from '@/stores/appStore';
import { creatureCollection } from '@/records/creaturePlan';
import { areaForCreature } from '@/features/creatures/useCreatureBrowser';
import { creatureAreas, creatureById, creatureHandbook, creatures, isCreatureAvailableInSeason } from '@/catalog/handbookCreatures';
import { isletsForCreature } from '@/catalog/handbookStarsea';
import { freshMarks } from './stubs/marks';
import { marksHost } from './stubs/marksHost';
import { makeWorkbenchDom, type WorkbenchElement } from './stubs/workbenchDom';

vi.mock('@/components/items/handbookIcons', () => ({
  resolveHandbookIcon: (name: string) => ({ label: name, url: '/icon/' + name, fallbackUrl: '' }),
}));
vi.mock('@/utils/hostClient', async (original) => (await import('./stubs/marksHost')).withMarks(await original<object>()));
vi.mock('@/components/ui/SelectDropdown', async (original) => ({
  ...await original<typeof import('@/components/ui/SelectDropdown')>(),
  SelectDropdown: (props: SelectDropdownProps) =>
    React.createElement(
      'div',
      { 'data-select': props.ariaLabel, 'data-value': props.value },
      props.options.map((option) =>
        React.createElement(
          'button',
          { key: option.value, 'data-option': option.value, onClick: () => props.onChange(option.value) },
          option.label,
        ),
      ),
    ),
}));

import { CreatureWorkbenchModal } from '@/features/creatures/CreatureWorkbenchModal';

let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root;
let store: Map<string, string>;

beforeEach(async () => {
  setLanguage('zh-CN');
  freshMarks();
  dom = makeWorkbenchDom();
  store = new Map();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => { store.set(key, value); },
    removeItem: (key: string) => { store.delete(key); },
  });
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  vi.stubGlobal('requestAnimationFrame', dom.scheduleFrame);
  vi.stubGlobal('cancelAnimationFrame', dom.cancelFrame);
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
});

afterEach(async () => {
  await React.act(async () => root.unmount());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const render = (node: React.ReactNode) => React.act(async () => root.render(node));
const elements = () => dom.document.body.elements() as WorkbenchElement[];
const buttons = () => elements().filter((el) => el.tagName.toLowerCase() === 'button');
const click = (el: WorkbenchElement) => React.act(async () => el.click());

describe('creature module helpers', () => {
  it('resolves the home area for known creatures and ignores unknown IDs', () => {
    const firstArea = creatureAreas[0];
    const sample = creatures.find((item) => areaForCreature(item.id) === firstArea)!;
    expect(areaForCreature(sample.id)).toBe(firstArea);
    expect(areaForCreature('not-a-creature')).toBeUndefined();
    expect(areaForCreature(null)).toBeUndefined();
  });

  it('computes set progress from seasonal members before filtering', () => {
    const target = creatures.find(item => item.set && isCreatureAvailableInSeason(item, 'winter'))!;
    const summary = creatureCollection(target, new Set([target.id]), false, 'winter');
    expect(summary.set?.id).toBe(target.set);
    expect(summary.collected).toBe(1);
    expect(summary.total).toBe(summary.linkedMembers.length);
  });
});

describe('creature workbench pagination, batch scope and deep-link navigation', () => {
  it('ignores a link to an off-season creature without narrowing the catalog to its area', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(new Date(2026, 0, 15).getTime());
    marksHost.mark(creatureHandbook.id, ['41058']);
    await render(React.createElement(CreatureWorkbenchModal, {
      open: true, variant: 'page', onClose: vi.fn(), initialCreatureId: '41058', jumpSeq: 1,
    }));
    expect(dom.document.body.textContent).not.toContain(creatureById.get('41058')!.names['zh-CN']);
    expect(dom.document.body.textContent).toContain('当前池子共 255 种');
    expect(elements().some(el => el.getAttribute('aria-label')?.endsWith(' 1/317'))).toBe(true);
  });

  it('applies batch mark to the entire filtered set across pages rather than only page 1', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(new Date(2026, 0, 15).getTime());
    await render(React.createElement(CreatureWorkbenchModal, { open: true, variant: 'page', onClose: vi.fn() }));
    const cards = elements().filter((el) => el.getAttribute('data-creature-card') !== null);
    expect(cards).toHaveLength(36);

    const winterIds = creatures.filter(item => isCreatureAvailableInSeason(item, 'winter')).map(item => item.id);
    expect(winterIds.length).toBeGreaterThan(36);

    await click(elements().find((el) => el.getAttribute('data-testid') === 'handbook-batch-mark-btn')!);
    expect([...marksHost.marked(creatureHandbook.id)].sort()).toEqual([...winterIds].sort());
  });

  it('locates a creature from stats via jumpSeq and forwards starsea jumps with highlight ID', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(new Date(2026, 0, 15).getTime());
    const target = creatures.find((item) => isCreatureAvailableInSeason(item, 'winter') && isletsForCreature(item.id).length > 0)!;
    const firstIslet = isletsForCreature(target.id)[0];
    const onJumpToStarsea = vi.fn();

    await render(React.createElement(CreatureWorkbenchModal, {
      open: true,
      variant: 'page',
      onClose: vi.fn(),
      initialCreatureId: target.id,
      jumpSeq: 1,
      onJumpToStarsea,
    }));

    expect(dom.document.body.textContent).toContain(creatureById.get(target.id)!.names['zh-CN']);
    const isletBtn = buttons().find((el) => el.textContent.includes(firstIslet.names['zh-CN']))!;
    await click(isletBtn);
    expect(onJumpToStarsea).toHaveBeenCalledWith(firstIslet.id, target.id);
  });
});

it('marks a radiant catch separately in the grid, filters the same descriptor and protects collection', async () => {
  vi.spyOn(Date, 'now').mockReturnValue(new Date(2026, 0, 15).getTime());
  await render(React.createElement(CreatureWorkbenchModal, { open: true, variant: 'page', onClose: vi.fn() }));
  const first = elements().find(el => el.getAttribute('data-creature-radiant') !== null)!;
  const id = first.getAttribute('data-creature-radiant')!;
  const spark = () => buttons().find(el => el.getAttribute('data-creature-radiant') === id)!;
  const collect = () => elements().find(el => el.getAttribute('data-creature-card') === id)!
    .elements('button').find(el => el.getAttribute('data-collect-icon') !== null)!;
  const filter = (v: string) => buttons().find(el => el.getAttribute('data-facet') === 'spark' && el.getAttribute('data-value') === v)!;
  const overlays = () => elements().filter(el => el.getAttribute('data-radiant-light') !== null);
  expect(spark().getAttribute('aria-pressed')).toBe('false');
  expect(spark().className).toContain('bg-transparent');
  expect(overlays()).toHaveLength(0);
  await click(spark());
  expect(overlays()).toHaveLength(1);
  await React.act(async () => useAppStore.setState({ creatureRadiantEffects: false }));
  expect(overlays()).toHaveLength(0);
  expect(spark().getAttribute('aria-pressed')).toBe('true');
  await React.act(async () => useAppStore.setState({ creatureRadiantEffects: true, interfaceMotionEnabled: false }));
  expect(overlays()).toHaveLength(0);
  await React.act(async () => useAppStore.setState({ interfaceMotionEnabled: true }));
  expect(overlays()).toHaveLength(1);
  expect(spark().getAttribute('aria-pressed')).toBe('true');
  expect(collect().getAttribute('data-collect-icon')).toBe('yes');
  await click(collect());
  expect(collect().getAttribute('data-collect-icon')).toBe('yes');
  await click(filter('no'));
  expect(overlays()).toHaveLength(0);
  expect(spark()).toBeUndefined();
  await click(filter('yes'));
  expect(spark()).toBeDefined();
  expect(buttons().filter(el => el.getAttribute('data-creature-radiant') !== null)).toHaveLength(1);
  await click(spark());
  expect(spark()).toBeUndefined();
  await click(filter('no'));
  expect(collect().getAttribute('data-collect-icon')).toBe('yes');
  await click(collect());
  expect(collect().getAttribute('data-collect-icon')).toBe('no');
});
