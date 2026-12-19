import { thumbnailProps } from '@/components/ui/thumbnail';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import clsx from 'clsx';
import {
  aggregatorIconFallback,
  resolveExactItemIcon,
} from '@/components/aggregator/aggregatorIcons';

export interface ItemIconProps {
  /** Canonical Wiki item name or explicit category alias (never uses fuzzy substring matching). */
  name: string;
  /** Square icon pixel dimension. Defaults to 20. */
  size?: number;
  className?: string;
  /** Decorative icons alongside visible item text omit alt text for screen readers. Defaults to true. */
  decorative?: boolean;
  title?: string;
  /** Optional fallback element when no Wiki icon matches or both primary & fallback URLs fail. */
  fallback?: ReactNode;
  /** Apply subtle sprite drop-shadow for crisp contrast on light and dark surfaces. Defaults to true. */
  shadow?: boolean;
}

const failedIconUrls = new Set<string>();

export function ItemIcon({
  name,
  size = 20,
  className,
  decorative = true,
  title,
  fallback = null,
  shadow = true,
}: ItemIconProps) {
  const icon = useMemo(() => resolveExactItemIcon(name), [name]);
  const [failedUrl, setFailedUrl] = useState<string | null>(() =>
    icon && failedIconUrls.has(icon.url) ? icon.url : null,
  );

  useEffect(() => {
    setFailedUrl(icon && failedIconUrls.has(icon.url) ? icon.url : null);
  }, [icon?.url]);

  if (!icon || failedUrl === icon.url || failedIconUrls.has(icon.url)) {
    return <>{fallback}</>;
  }

  return (
    <img
      {...thumbnailProps}
      key={icon.url}
      data-icon-url={icon.url}
      src={icon.url}
      alt={decorative ? '' : (title ?? name)}
      aria-hidden={decorative ? true : undefined}
      data-mp-tooltip={title}
      width={size}
      height={size}
      loading="lazy"
      decoding="async"
      referrerPolicy="no-referrer"
      style={{ width: size, height: size }}
      className={clsx(
        'inline-block shrink-0 object-contain select-none',
        shadow && 'mp-sprite-shadow',
        className,
      )}
      onError={async (event) => {
        const image = event.currentTarget;
        const expectedUrl = icon.url;
        const markFailed = () => {
          failedIconUrls.add(expectedUrl);
          if (!image.isConnected || image.dataset?.iconUrl !== expectedUrl) return;
          image.hidden = true;
          setFailedUrl(expectedUrl);
        };
        if (image.dataset?.fallbackAttempted) {
          markFailed();
          return;
        }
        if (image.dataset) {
          image.dataset.fallbackAttempted = 'true';
        }
        try {
          const source = await aggregatorIconFallback(icon);
          if (image.isConnected && image.dataset?.iconUrl === expectedUrl) {
            image.src = source;
          }
        } catch {
          markFailed();
        }
      }}
    />
  );
}
