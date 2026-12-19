import { expect, it } from 'vitest';
import { resolveSettingsTarget, searchSettings } from '@/components/settings/navigation';
import zh from '@/i18n/locales/zh-CN';
import en from '@/i18n/locales/en-US';

function search(query: string, desktop = true, updates = true, locale: object = zh) {
  return searchSettings(desktop, updates, query, (key) => {
    const value = key.split('.').reduce<unknown>((obj, part) => Reflect.get(obj as object, part), locale);
    expect(typeof value, key).toBe('string');
    return String(value);
  });
}

it('routes translated labels and pinyin through settings navigation', () => {
  expect(resolveSettingsTarget(search('  主题 ')[0].target)).toEqual({
    section: 'appearance', anchor: 'card-theme',
  });
  expect(search('zhuti').map(item => item.target)).toContain('appearance#theme');
  expect(search('THEME', true, true, en)[0].target).toBe('appearance#theme');
  expect(search('webhook')[0].target).toBe('notification');
});

it('excludes unavailable pages and desktop controls', () => {
  expect(search('悬浮窗', false)).toEqual([]);
  expect(search('代理', true, false)).toEqual([]);
  expect(search('托盘', false).some(item => item.key === 'settings.minimizeToTray')).toBe(false);
  expect(search('   ')).toEqual([]);
  expect(search('xyz987654')).toEqual([]);
});
