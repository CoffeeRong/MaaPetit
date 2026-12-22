import { useCallback, useEffect, useMemo, useState, type RefObject, type UIEvent } from 'react';

export const SCROLL_BOTTOM_TOLERANCE_PX = 16;

/**
 * Returns true only when the scroll container has real layout dimensions and
 * its viewport has reached (or already fits) the bottom within tolerance.
 */
export function isElementScrolledToBottom(
  el: Pick<HTMLElement, 'clientHeight' | 'scrollHeight' | 'scrollTop'> | null | undefined,
  tolerancePx = SCROLL_BOTTOM_TOLERANCE_PX,
): boolean {
  if (!el) return false;
  if (el.clientHeight <= 0 || el.scrollHeight <= 0) return false;
  return el.scrollTop + el.clientHeight >= el.scrollHeight - tolerancePx;
}

interface UseMultiTabScrollToBottomOptions<K extends string> {
  enabled: boolean;
  keys: readonly K[];
  activeKey: K;
  containerRef: RefObject<HTMLDivElement | null>;
  /** Change this value (e.g. modal open toggle) to reset per-tab progress. */
  resetKey?: string | number | boolean;
  /** Extra dependencies that alter scroll content height (e.g. language). */
  contentKey?: string | number;
  tolerancePx?: number;
}

export interface MultiTabScrollToBottomState<K extends string> {
  scrolledMap: Record<K, boolean>;
  scrolledCount: number;
  allScrolled: boolean;
  handleScroll: (event: UIEvent<HTMLDivElement>) => void;
  checkCurrent: () => void;
}

function buildInitialMap<K extends string>(keys: readonly K[]): Record<K, boolean> {
  const map = {} as Record<K, boolean>;
  for (const key of keys) {
    map[key] = false;
  }
  return map;
}

/**
 * Tracks per-tab scroll-to-bottom completion with zero-height layout protection.
 * Shared by FirstRunSetup (3 offline legal tabs) and AnnouncementModal (single or multi-tab).
 */
export function useMultiTabScrollToBottom<K extends string>({
  enabled,
  keys,
  activeKey,
  containerRef,
  resetKey,
  contentKey,
  tolerancePx = SCROLL_BOTTOM_TOLERANCE_PX,
}: UseMultiTabScrollToBottomOptions<K>): MultiTabScrollToBottomState<K> {
  const keysSignature = keys.join('\0');
  const [scrolledMap, setScrolledMap] = useState<Record<K, boolean>>(() => buildInitialMap(keys));

  useEffect(() => {
    setScrolledMap(buildInitialMap(keys));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keysSignature, enabled, resetKey]);

  const markKeyIfAtBottom = useCallback(
    (el: HTMLDivElement | null, key: K) => {
      if (!enabled || !isElementScrolledToBottom(el, tolerancePx)) return;
      setScrolledMap((prev) => (prev[key] ? prev : { ...prev, [key]: true }));
    },
    [enabled, tolerancePx],
  );

  const checkCurrent = useCallback(() => {
    markKeyIfAtBottom(containerRef.current, activeKey);
  }, [activeKey, containerRef, markKeyIfAtBottom]);

  const handleScroll = useCallback(
    (event: UIEvent<HTMLDivElement>) => {
      markKeyIfAtBottom(event.currentTarget, activeKey);
    },
    [activeKey, markKeyIfAtBottom],
  );

  // If the active tab's content fits without needing to scroll, mark it read after layout.
  useEffect(() => {
    if (!enabled || typeof requestAnimationFrame !== 'function') return;
    const raf = requestAnimationFrame(() => {
      markKeyIfAtBottom(containerRef.current, activeKey);
    });
    return () => {
      if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(raf);
    };
  }, [enabled, activeKey, contentKey, keysSignature, resetKey, containerRef, markKeyIfAtBottom]);

  const scrolledCount = useMemo(
    () => keys.filter((key) => Boolean(scrolledMap[key])).length,
    [keys, scrolledMap],
  );
  const allScrolled = !enabled || (keys.length > 0 && scrolledCount === keys.length);

  return {
    scrolledMap,
    scrolledCount,
    allScrolled,
    handleScroll,
    checkCurrent,
  };
}
