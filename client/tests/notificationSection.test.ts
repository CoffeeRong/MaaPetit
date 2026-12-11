import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import { NotificationSection } from '@/components/settings/NotificationSection';
import { defaultExternalNotificationSettings } from '@/types/config';

const settings = vi.hoisted(() => ({
  detailLevel: 'detailed' as 'detailed' | 'compact',
}));

vi.mock('@/utils/paths', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/utils/paths')>(),
  isTauri: () => true,
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock('@/stores/appStore', async () => {
  const { defaultExternalNotificationSettings } = await import('@/types/config');
  return {
    useAppStore: (select: (state: unknown) => unknown) => select({
      externalNotification: {
        configs: [],
        delivery: { ...defaultExternalNotificationSettings.delivery, detailLevel: settings.detailLevel },
      },
    }),
  };
});

it('keeps fishing statistics enabled in both detail modes', () => {
  expect(defaultExternalNotificationSettings.delivery.includeFishingStats).toBe(true);
  settings.detailLevel = 'compact';
  const compact = renderToStaticMarkup(createElement(NotificationSection));
  const compactControl = compact.match(/<input[^>]*name="notification-include-fishing"[^>]*>/)?.[0];
  expect(compactControl).not.toContain('disabled=""');
  expect(compactControl).toContain('checked=""');
  expect(compact).not.toContain('notificationReport.includeConfigName');

  settings.detailLevel = 'detailed';
  const detailed = renderToStaticMarkup(createElement(NotificationSection));
  const detailedControl = detailed.match(/<input[^>]*name="notification-include-fishing"[^>]*>/)?.[0];
  expect(detailedControl).toContain('checked=""');
  expect(detailedControl).not.toContain('disabled=""');
});
