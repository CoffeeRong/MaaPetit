import { afterEach, describe, expect, it, vi } from 'vitest';
import { getStoredLanguagePreference, setLanguage, uiLanguage } from '@/i18n';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('uiLanguage', () => {
  it('returns exact supported tags unchanged', () => {
    expect(uiLanguage('zh-TW')).toBe('zh-TW');
    expect(uiLanguage('vi-VN')).toBe('vi-VN');
    expect(uiLanguage()).toBe('en-US');
  });

  it('maps language prefixes to a supported tag', () => {
    expect(uiLanguage('zh')).toBe('zh-CN');
    expect(uiLanguage('en')).toBe('en-US');
    expect(uiLanguage('vi')).toBe('vi-VN');
    expect(uiLanguage('ja-JP-u-ca-japanese')).toBe('ja-JP');
  });

  it('falls back to en-US for unknown tags', () => {
    expect(uiLanguage('fr-FR')).toBe('en-US');
    expect(uiLanguage('pt')).toBe('en-US');
  });

  it('follows the host language for empty and system values', () => {
    vi.stubGlobal('navigator', { languages: ['ja-JP'], language: 'ja-JP' });
    expect(uiLanguage(null)).toBe('ja-JP');
    expect(uiLanguage('system')).toBe('ja-JP');
    vi.stubGlobal('navigator', { languages: ['pt-BR', 'en-US'], language: 'pt-BR' });
    expect(uiLanguage(undefined)).toBe('en-US');
  });
});

describe('language preference storage', () => {
  it('persists and reads back explicit and system preferences', () => {
    const store = new Map<string, string>();
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
    } as unknown as Storage);
    setLanguage('vi-VN');
    expect(getStoredLanguagePreference()).toBe('vi-VN');
    setLanguage('system');
    expect(getStoredLanguagePreference()).toBe('system');
  });

  it('ignores preferences that are not supported languages', () => {
    const store = new Map<string, string>([['mxu-language', 'fr-FR']]);
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
    } as unknown as Storage);
    expect(getStoredLanguagePreference()).toBeNull();
  });

  it('keeps the switch working when restricted storage throws', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => {
        throw new Error('blocked');
      },
      setItem: () => {
        throw new Error('blocked');
      },
    });
    expect(getStoredLanguagePreference()).toBeNull();
    expect(() => setLanguage('ko-KR')).not.toThrow();
    expect(uiLanguage()).toBe('ko-KR');
  });
});
