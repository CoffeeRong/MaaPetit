import type { SyntheticEvent } from 'react';

// Keep the reserved space visible while either the primary or fallback URL loads.
// A cached image can already be complete when React attaches the ref.
function revealThumbnail(image: HTMLImageElement | null) {
  if (image?.complete && image.naturalWidth > 0) {
    image.removeAttribute('data-thumbnail-pending');
  }
}

export const thumbnailProps = {
  'data-thumbnail-pending': '',
  ref: revealThumbnail,
  onLoad: (event: SyntheticEvent<HTMLImageElement>) => revealThumbnail(event.currentTarget),
};
