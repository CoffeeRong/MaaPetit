import { lazy, type ComponentProps, type ComponentType } from 'react';
import { GAME_ICONS } from '@/assets/gameIcons';
import { isTauri } from '@/utils/paths';
import { TasksPage } from '@/features/tasks/TasksPage';

/** What the shell gives to a page. One that needs none of it takes no props. */
export interface PageProps<Target = null> {
  /** Whether it is the page on screen. Once visited it stays mounted, hidden, and keeps what was typed and chosen in it */
  open: boolean;
  /** What another page opened this one at, such as a dish. `null` when it is just opened */
  target: Target | null;
  /** A new number for each time that another page opens this one, also at the same target again; 0 when none did */
  jumpSeq: number;
  /** Leaves for the home page */
  onClose: () => void;
}

export interface Page {
  /** Text key of its name, which "back to …" shows as well */
  title: string;
  /** 'desktop' if it needs the desktop app. A phone opens the client in its browser */
  worksIn: 'everywhere' | 'desktop';
  /** Forgets what was done in it as soon as another page is shown */
  startsAnew?: true;
  // Each page takes a target of its own kind, which `openPage` checks.
  component: ComponentType<PageProps<any>>;
}

export interface MenuPage extends Page {
  /** The heading that it stands under in the side bar */
  group: 'planning' | 'handbooks' | 'communityAndTools';
  /** Text key of a shorter name for the side bar */
  shortTitle?: string;
  /** A picture from the game, like the others */
  icon: string;
}

/**
 * The pages of the side bar, in its order. A new page is an entry here, a folder of its own, `features/<page>/`, and its texts,
 * `i18n/locales/<page>/`, which the six languages find by themselves. The side bar, what is shown, "back to …" and what a browser
 * returns to after a reload follow from the entry.
 * A page opens another one with `openPage` of `useShell`. What it can be opened at itself, it says in its props: `PageProps<…>`.
 */
const MENU = {
  dailyChecklist: {
    title: 'dailyChecklist.title',
    shortTitle: 'dailyChecklist.navLabel',
    icon: GAME_ICONS.checklist,
    group: 'planning',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/dailyChecklist/DailyChecklistPage')),
  },
  crop: {
    title: 'quickAssist.cropTileTitle',
    icon: GAME_ICONS.wheat,
    group: 'planning',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/crops/CropPage')),
  },
  flower: {
    title: 'quickAssist.flowerTileTitle',
    icon: GAME_ICONS.flower,
    group: 'planning',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/flowers/FlowerPage')),
  },
  cooking: {
    title: 'quickAssist.cookingTileTitle',
    icon: GAME_ICONS.dish,
    group: 'planning',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/cooking/CookingPage')),
  },
  footprints: {
    title: 'footprints.title',
    icon: GAME_ICONS.luca,
    group: 'handbooks',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/footprints/FootprintsPage')),
  },
  neighbor: {
    title: 'handbook.neighbors',
    shortTitle: 'redesign.nav.neighbor',
    icon: GAME_ICONS.npc,
    group: 'handbooks',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/neighbors/NeighborPage')),
  },
  creature: {
    title: 'handbook.creatures',
    shortTitle: 'redesign.nav.creature',
    icon: GAME_ICONS.shell,
    group: 'handbooks',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/creatures/CreaturePage')),
  },
  furniture: {
    title: 'handbook.living.furniture',
    icon: GAME_ICONS.furniture,
    group: 'handbooks',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/furniture-clothing/FurniturePage')),
  },
  clothing: {
    title: 'handbook.living.clothing',
    icon: GAME_ICONS.clothing,
    group: 'handbooks',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/furniture-clothing/ClothingPage')),
  },
  starsea: {
    title: 'handbook.starsea',
    shortTitle: 'redesign.nav.starsea',
    icon: GAME_ICONS.starsea,
    group: 'handbooks',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/starsea/StarseaPage')),
  },
  aggregator: {
    title: 'redesign.nav.marketShort',
    icon: GAME_ICONS.ticket,
    group: 'communityAndTools',
    worksIn: 'everywhere',
    startsAnew: true,
    component: lazy(() => import('@/features/aggregator/AggregatorPage').then((m) => ({ default: m.AggregatorRoute }))),
  },
  assist: {
    title: 'redesign.nav.assistShort',
    icon: GAME_ICONS.plan,
    group: 'communityAndTools',
    worksIn: 'desktop',
    startsAnew: true,
    component: lazy(() => import('@/features/assist/AssistPage')),
  },
  minigames: {
    title: 'redesign.nav.minigames',
    icon: GAME_ICONS.minigames,
    group: 'communityAndTools',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/mini-games/MiniGamesPage').then((m) => ({ default: m.MiniGamesPage }))),
  },
  album: {
    title: 'redesign.nav.album',
    icon: GAME_ICONS.album,
    group: 'communityAndTools',
    worksIn: 'desktop',
    component: lazy(() => import('@/features/photo-album/PhotoAlbumPage').then((m) => ({ default: m.PhotoAlbumPage }))),
  },
  tileArt: {
    title: 'tileArt.title',
    icon: GAME_ICONS.tileArt,
    group: 'communityAndTools',
    worksIn: 'everywhere',
    component: lazy(() => import('@/features/tile-art/TileArtPage')),
  },
  statistics: {
    title: 'redesign.nav.statistics',
    icon: GAME_ICONS.cards,
    group: 'communityAndTools',
    worksIn: 'everywhere',
    startsAnew: true,
    component: lazy(() => import('@/features/statistics/TaskStatsPage').then((m) => ({ default: m.TaskStatsPage }))),
  },
} satisfies Record<string, MenuPage>;

export const PAGES = {
  ...MENU,
  // These two have a row of their own in the side bar.
  main: {
    title: 'redesign.nav.instances',
    worksIn: 'everywhere',
    startsAnew: true,
    component: TasksPage,
  },
  settings: {
    title: 'settings.title',
    worksIn: 'everywhere',
    startsAnew: true,
    component: lazy(() => import('@/features/settings/SettingsPage').then((m) => ({ default: m.SettingsPage }))),
  },
} satisfies Record<string, Page>;

export type PageView = keyof typeof PAGES;

/** What a page can be opened at, according to its props; nothing, for most */
export type TargetOf<P extends PageView> =
  ComponentProps<(typeof PAGES)[P]['component']> extends PageProps<infer Target> ? Target : null;

const HERE = { everywhere: () => true, desktop: isTauri };
export const worksHere = (page: PageView): boolean => HERE[PAGES[page].worksIn]();

/** What stands under a heading of the side bar here */
export const menuOf = (group: MenuPage['group']): (MenuPage & { page: PageView })[] =>
  (Object.keys(MENU) as (keyof typeof MENU)[])
    .filter((page) => MENU[page].group === group && worksHere(page))
    .map((page) => ({ page, ...MENU[page] }));
