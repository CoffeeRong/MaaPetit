import { createContext } from 'react';

/** A parent can make room before a menu rail starts hiding tabs.
 * A null request releases the space when a page is hidden or unmounted. */
export type FitTabRail = (rail: HTMLElement, required: number | null) => number;
export const TabRailSpace = createContext<FitTabRail | null>(null);
