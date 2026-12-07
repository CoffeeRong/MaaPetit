// Test stub: theme wiring does not touch the DOM.
export type ThemeMode = 'light' | 'dark';
export interface AccentColor {
  name: string;
  [key: string]: unknown;
}
export interface CustomAccent {
  name: string;
  [key: string]: unknown;
}

export function applyTheme(_mode: ThemeMode, _accent?: string): void {}
export function clearCustomAccents(): void {}
export function registerCustomAccent(_accent: CustomAccent): void {}
export function resolveThemeMode(theme: string): ThemeMode {
  return theme === 'dark' ? 'dark' : 'light';
}
export function unregisterCustomAccent(_name: string): void {}
