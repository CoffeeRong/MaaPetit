export const DEFAULT_BACKGROUND_BLUR = 6;
export const MAX_BACKGROUND_BLUR = 24;

export function clampBackgroundBlur(value: number | undefined): number {
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.max(0, Math.min(MAX_BACKGROUND_BLUR, Math.round(value)))
    : DEFAULT_BACKGROUND_BLUR;
}
