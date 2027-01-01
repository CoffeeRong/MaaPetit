import { thumbnailProps } from '@/components/ui/thumbnail';
import { useCallback, useRef, useState, type ComponentType, type ReactNode, type RefObject } from 'react';
import { ImageOff } from 'lucide-react';
import clsx from 'clsx';
import { tryIconFallback, type ItemPicture } from './itemIcons';
import { resolveHandbookIcon } from './handbookIcons';

/** Optional decoration over the same image, including its fallback. No second image request. */
export type IconOverlay = ComponentType<{ image: RefObject<HTMLImageElement | null> }>;

interface HandbookItemIconProps {
  overlay?: IconOverlay;
  name: string;
  label?: string;
  size?: number;
  rounded?: boolean;
  className?: string;
  fallbackIcon?: ReactNode;
}

function IconImage({ icon, placeholder, size, overlay: Overlay }: {
  overlay?: IconOverlay;
  icon: ItemPicture;
  placeholder: ReactNode;
  size: number;
}) {
  const [failed, setFailed] = useState(false);
  const image = useRef<HTMLImageElement | null>(null);
  const attach = useCallback((node: HTMLImageElement | null) => {
    image.current = node;
    thumbnailProps.ref(node);
  }, []);
  if (failed) return placeholder;
  return (
    <>
      <img
        {...thumbnailProps} ref={Overlay ? attach : thumbnailProps.ref}
        src={icon.url} alt="" width={size} height={size} loading="lazy" decoding="async"
        referrerPolicy="no-referrer" className="h-full w-full object-contain"
        onError={({ currentTarget }) => {
          if (!tryIconFallback(currentTarget, icon)) setFailed(true);
        }}
      />
      {Overlay && <span className="pointer-events-none absolute inset-0.5" aria-hidden="true"><Overlay image={image} /></span>}
    </>
  );
}

export function HandbookItemIcon({ name, label, size = 48, rounded = false, className, fallbackIcon, overlay }: HandbookItemIconProps) {
  const icon = resolveHandbookIcon(name);
  const placeholder = fallbackIcon ?? (
    <ImageOff className="h-2/5 w-2/5 opacity-70" strokeWidth={1.75} />
  );
  return (
    <span
      role={label ? 'img' : undefined}
      aria-hidden={label ? undefined : true}
      aria-label={label}
      data-mp-tooltip={label}
      style={{ width: size, height: size }}
      className={clsx(
        'inline-flex shrink-0 items-center justify-center overflow-hidden bg-bg-tertiary p-0.5 font-semibold text-text-secondary',
        overlay && 'relative',
        rounded ? 'rounded-full' : 'rounded-lg',
        label && '[&>*]:pointer-events-none',
        className,
      )}
    >
      {icon ? <IconImage key={icon.url} icon={icon} size={size} placeholder={placeholder} overlay={overlay} /> : placeholder}
    </span>
  );
}
