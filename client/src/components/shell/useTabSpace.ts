import { useCallback, useRef, useState } from 'react';
import type { FitTabRail } from '@/components/ui/tabRailSpace';

/** Always decide against the expanded rail. Using the extra space it just freed
 * would immediately undo the collapse, especially during the width transition. */
export function roomWithSidebar(room: number, actual: number, target: number) {
  return Math.floor(room + actual - target);
}

interface TabBudget { viewport: number; room: number; required: number }

/** When a narrow header drops its title or wraps a toolbar, the new space
 * must not bring tabs back before the window grows past the previous limit. */
export function tabBudget(previous: TabBudget | undefined, next: TabBudget): TabBudget {
  if (previous && previous.required === next.required && next.viewport <= previous.viewport
      && previous.room < next.required && previous.room < next.room) return previous;
  return next;
}

/** Only the visible desktop page can request a narrower sidebar. The header and
 * a toolbar (e.g. report types) may both need space on the same page. */
export function useTabSpace() {
  const requests = useRef(new Set<HTMLElement>());
  const budgets = useRef(new WeakMap<HTMLElement, TabBudget>());
  const [needsSpace, setNeedsSpace] = useState(false);
  const manual = useRef(false);
  const fit = useCallback<FitTabRail>((rail, required) => {
    const header = rail.closest?.('.mp-page-header');
    const shell = rail.closest?.('.mp-nav-shell');
    const side = shell?.querySelector<HTMLElement>(':scope > .mp-nav-rail');
    const request = (needed: boolean) => {
      const previous = requests.current.size;
      if (needed) requests.current.add(rail);
      else requests.current.delete(rail);
      if (Boolean(previous) !== Boolean(requests.current.size)) setNeedsSpace(requests.current.size > 0);
    };
    const toolbarHeader = !header && rail.closest?.('.mp-page-toolbar')?.closest('.mp-page')?.querySelector(':scope > .mp-page-header');
    if (required === null || !side || (!header && !toolbarHeader)) {
      budgets.current.delete(rail);
      header?.removeAttribute('data-compact-actions');
      if (toolbarHeader) toolbarHeader.removeAttribute('data-toolbar-space');
      request(false);
      return rail.clientWidth;
    }

    const zoom = side.currentCSSZoom || 1;
    const style = getComputedStyle(side);
    const expanded = parseFloat(style.getPropertyValue('--mp-sidebar-width'));
    const folded = parseFloat(style.getPropertyValue('--mp-sidebar-collapsed-width'));
    const actual = side.getBoundingClientRect().width / zoom;
    const room = () => roomWithSidebar(rail.getBoundingClientRect().width / zoom, actual, expanded);
    // Read the actual controls in both presentations, without mounting a second
    // set of buttons or changing the menu's measured tab widths.
    const viewport = document.documentElement.clientWidth;
    if (header && viewport > 1179) {
      header.removeAttribute('data-compact-actions');
      if (room() < required) header.setAttribute('data-compact-actions', '');
    } else {
      header?.setAttribute('data-compact-actions', '');
    }
    const needsSidebar = room() < required;
    if (toolbarHeader) toolbarHeader.toggleAttribute('data-toolbar-space', needsSidebar);
    request(needsSidebar);
    if (manual.current || !needsSidebar) {
      budgets.current.delete(rail);
      return rail.clientWidth;
    }
    // Do not send tabs into the menu for just a few frames while the rail
    // travels from its expanded width to the width already chosen for it.
    const budget = tabBudget(budgets.current.get(rail), {
      viewport, required, room: roomWithSidebar(rail.getBoundingClientRect().width / zoom, actual, folded),
    });
    budgets.current.set(rail, budget);
    return budget.room;
  }, []);
  return { fit, needsSpace, manual };
}
