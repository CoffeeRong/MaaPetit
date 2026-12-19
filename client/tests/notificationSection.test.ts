import i18n, { detectSystemLanguage } from '@/i18n';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import { taskInterval, taskProgressSpec } from '@/notifications/taskInterval';
import { inspectChannel } from '@/notifications/channel';
import { reportMarkdownPreview, reportPreview, catchPreviewLanguage } from '@/notifications/reportPreview';
import { NotificationSection } from '@/components/settings/NotificationSection';
import { NotificationHistory } from '@/components/settings/notification/DeliveryReceipt';
import { QqMarkdownPreview } from '@/components/settings/notification/QqMarkdownPreview';
import { defaultExternalNotificationSettings } from '@/types/config';

const settings = vi.hoisted(() => ({
  desktop: true,
  body: '{}',
  tasks: false,
  webhook: false,
  locked: false,
  special: undefined as boolean | undefined,
  markdown: false,
  detailLevel: 'detailed' as 'detailed' | 'compact',
}));

function patrol(id: string, minutes: string) {
  return {
    taskName: 'fishing_coastal', id,
    optionValues: {
      CoastalFishing_IntervalNotify: { type: 'switch', value: true },
      CoastalFishing_IntervalMinutes: { type: 'input', values: { minutes } },
    },
  };
}

vi.mock('@/utils/paths', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/utils/paths')>(),
  isTauri: () => settings.desktop,
}));


vi.mock('@/stores/appStore', async () => {
  const { defaultExternalNotificationSettings } = await import('@/types/config');
  return {
    useAppStore: (select: (state: unknown) => unknown) => select({
      activeInstanceId: 'current',
      instances: settings.tasks ? [
        { id: 'other', selectedTasks: [patrol('other', '90')] },
        { id: 'current', selectedTasks: [
          patrol('first', '30'), patrol('second', '60'), patrol('invalid', '0'),
          { taskName: 'fishing_inland_lake', id: 'pond', optionValues: {} },
          { taskName: 'tree_chopping', id: 'tree1', customName: 'Grove', optionValues: {} },
          { taskName: 'tree_chopping', id: 'tree2', customName: 'Grove', optionValues: {
            TreeChopping_IntervalNotify: { type: 'switch', value: true },
          } },
          { taskName: 'fishing_bazaar_bridge', id: 'bazaar-old', optionValues: {} },
          { taskName: 'fishing_bazaar_bridge', id: 'bazaar-on', optionValues: {
            BazaarFishing_IntervalNotify: { type: 'switch', value: true },
            BazaarFishing_IntervalMinutes: { type: 'input', values: { minutes: '45' } },
          } },
        ] },
      ] : [],
      lockedSecrets: settings.locked ? [{
        field: 'headers', reason: 'keyMissing',
        scope: { kind: 'externalNotification', channelId: 'second', index: 1 },
      }] : [],
      notificationDeliveryHistory: {
        generation: 0, pendingTests: new Map(), channels: {},
        latest: settings.webhook ? { at: 0, source: 'test', results: [] } : null,
      },
      externalNotification: {
        configs: settings.markdown ? [
          { id: 'sample', type: 'qqBot', appId: '', appSecret: '', userOpenid: '', format: 'markdown' },
        ] : settings.webhook ? ['first', 'second'].map((id) => ({
          id, type: 'customWebhook', enabled: id === 'second',
          url: settings.desktop ? `https://user:private@example.org/private/${id}?token=private` : '', headers: '', body: settings.body,
        })) : [],
        delivery: { ...defaultExternalNotificationSettings.delivery, enable: !settings.desktop, sendOnRadiantCatch: settings.special, detailLevel: settings.detailLevel },
      },
    }),
  };
});

vi.mock('@/components/settings/notification/useNotificationHistory', () => ({
  useNotificationHistory: () => ({ status: 'legacy' }),
}));

function fishingToggle(markup: string): string | undefined {
  const label = i18n.t('notificationReport.includeFishingStats').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return markup.match(new RegExp(`<button[^>]*aria-label="${label}"[^>]*>`))?.[0];
}

it('keeps a paused channel testable above the results and report without exposing its URL', () => {
  settings.webhook = true;
  try {
    const markup = renderToStaticMarkup(createElement(NotificationSection));
    expect(markup).toContain('https://example.org');
    expect(markup).not.toContain('private');
    const webhook = i18n.t('notification.channelCustomWebhook');
    const automatic = i18n.t('notification.channelAutomatic');
    expect(markup).toContain(`aria-checked="false" aria-label="${webhook} #1 · ${automatic}"`);
    expect(markup).toContain(`aria-checked="true" aria-label="${webhook} #2 · ${automatic}"`);
    expect(markup).toContain(`>${i18n.t('notification.channelCustomWebhook')} #1</span>`);
    expect(markup).toContain(`>${i18n.t('notification.channelCustomWebhook')} #2</span>`);
    const ordered = [
      'notification.channelAutomatic',
      'notification.sendTest',
      'notification.lastSend',
      'notificationReport.detailLevel',
      'notificationReport.includeFishingStats',
      'notificationReport.previewTitle',
    ].map((key) => i18n.t(key).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
    expect(markup).toMatch(new RegExp(ordered.join('.*'), 's'));
  } finally {
    settings.webhook = false;
  }
});

function activeDetailLabel(markup: string): string | undefined {
  for (const key of ['notificationReport.detailCompact', 'notificationReport.detailDetailed'] as const) {
    const label = i18n.t(key);
    if (new RegExp(`aria-pressed="true"[^>]*>${label}</button>`).test(markup)) return label;
  }
  return undefined;
}

it('keeps fishing statistics enabled in both detail modes', () => {
  expect(defaultExternalNotificationSettings.delivery.includeFishingStats).toBe(true);

  settings.detailLevel = 'compact';
  const compact = renderToStaticMarkup(createElement(NotificationSection));
  const compactToggle = fishingToggle(compact);
  expect(compactToggle).toBeDefined();
  expect(compactToggle).toContain('aria-checked="true"');
  expect(compactToggle).not.toContain('disabled=""');
  expect(activeDetailLabel(compact)).toBe(i18n.t('notificationReport.detailCompact'));
  const compactSample = reportPreview(undefined, 'compact', true, 'failure');
  expect(compact).toContain(compactSample.content);
  expect(compact).toContain('Claim Mailbox');
  expect(compact).toContain('Galactic Bazaar Bridge Auto-Fishing');
  expect(compact).not.toContain('Rainbow Trout');
  expect(compact).not.toContain('<select');
  expect(compact).not.toContain('type="checkbox"');

  settings.detailLevel = 'detailed';
  const detailed = renderToStaticMarkup(createElement(NotificationSection));
  const detailedSample = reportPreview(undefined, 'detailed', true, 'failure');
  expect(detailed).toContain(detailedSample.title);
  expect(detailed).toContain('Claim Mailbox');
  expect(detailed).toContain('Galactic Bazaar Bridge Auto-Fishing');
  expect(detailed).toContain('Rainbow Trout');
  expect(detailed).not.toContain('金鳟');
  expect(detailed).not.toContain('未记录');
  expect(detailed).not.toContain('未识别渔获 0');
  expect(detailed).toContain(i18n.t('aggregator.priceSubscriptions.title'));
  const detailedToggle = fishingToggle(detailed);
  expect(detailedToggle).toBeDefined();
  expect(detailedToggle).toContain('aria-checked="true"');
  expect(detailedToggle).not.toContain('disabled=""');
  expect(activeDetailLabel(detailed)).toBe(i18n.t('notificationReport.detailDetailed'));
});

it('labels each preview outside its message border without changing the message body', () => {
  settings.detailLevel = 'detailed';
  const html = renderToStaticMarkup(createElement(NotificationSection));
  const cards = Array.from(html.matchAll(/<figcaption[^>]*>(.*?)<\/figcaption><div class="[^"]*\bborder\b[^"]*"><pre[^>]*>(.*?)<\/pre>/gs));
  expect(cards.map(card => card[1])).toEqual([
    i18n.t('notificationReport.intervalPreview'),
    i18n.t('notificationReport.treePreview'),
    i18n.t('notificationReport.endPreview'),
  ]);
  expect(cards[0][2]).toContain(reportPreview(undefined, 'detailed', true, 'progress').title);
  expect(cards[1][2]).toContain(reportPreview(undefined, 'detailed', true, 'tree').content);
  expect(cards[1][2]).toContain('47');
  expect(cards[2][2]).toContain(reportPreview(undefined, 'detailed', true, 'failure').title);
  for (const card of cards) expect(card[2]).not.toContain('notificationReport.');
});

it('marks the chosen QQ format and shows its experimental preview', () => {
  settings.markdown = true;
  try {
    const markup = renderToStaticMarkup(createElement(NotificationSection));
    expect(markup).toMatch(/aria-pressed="true"[^>]*>Markdown [(]β[)]/);
    expect(markup).toContain(i18n.t('notification.qqExperiment'));
    expect(markup).toContain('QQ Markdown');
    expect(markup).toContain('Webhook JSON');
    expect(markup.match(/<pre /g)).toHaveLength(3);
  } finally {
    settings.markdown = false;
  }
});

it('exposes the offline lab only in explicit validation builds', () => {
  try {
    for (const flag of [undefined, '0', '1']) {
      vi.stubEnv('VITE_CLAWBOT_LAB', flag);
      const markup = renderToStaticMarkup(createElement(NotificationSection));
      expect(markup.includes(i18n.t('notification.addChannel', { name: i18n.t('notification.wxName') }))).toBe(flag !== '1');
      expect(markup.includes(i18n.t('chrome.clawbot.offlineTrigger'))).toBe(flag === '1');
      expect(markup).not.toContain(i18n.t('chrome.clawbot.testSend'));
    }
  } finally {
    vi.unstubAllEnvs();
  }
});

it.each([undefined, true, false])('shows the legacy special catch preference %s independently of the master switch', value => {
  settings.special = value;
  try {
    const markup = renderToStaticMarkup(createElement(NotificationSection));
    const special = i18n.t('notification.special').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const toggle = markup.match(new RegExp(`<button[^>]*aria-label="${special}"[^>]*>`))?.[0];
    expect(toggle).toContain(`aria-checked="${value !== false}"`);
    expect(toggle).not.toContain('disabled');
    expect(markup).toContain(i18n.t('notification.noTasks'));
    expect(markup).toContain(i18n.t('notification.addWarning'));
    expect(markup).toContain(i18n.t('notification.compatibility'));
  } finally {
    settings.special = undefined;
  }
});

it('hides all fields and disables testing when only the headers are locked', () => {
  settings.webhook = settings.locked = true;
  try {
    const markup = renderToStaticMarkup(createElement(NotificationSection));
    const [first, locked] = markup.match(/<article.*?<\/article>/gs)!;
    expect(first).toContain('https://example.org');
    expect(locked).toContain(i18n.t('notification.lockedChannelSummary'));
    expect(locked).not.toMatch(/example.org|private|<input|<textarea/);
    expect(locked.match(/<button[^>]+>/g)?.every(button => button.includes('disabled'))).toBe(true);
    expect(markup).not.toContain(i18n.t('notification.addWarning'));
  } finally {
    settings.webhook = settings.locked = false;
  }
});

it('lists each interval in the current profile, including disabled and invalid values', () => {
  settings.tasks = true;
  try {
    const markup = renderToStaticMarkup(createElement(NotificationSection));
    const every = (minutes: number) => i18n.t('notification.every', { minutes }).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const coastal = i18n.t('notification.coastal');
    const lake = i18n.t('notification.inland_lake');
    const tree = i18n.t('notification.tree_chopping');
    const bazaar = i18n.t('notification.bazaar_bridge');
    const invalid = i18n.t('notification.invalid').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const off = i18n.t('notification.off');
    expect(markup).toMatch(new RegExp(
      `${coastal} #1.*${every(30)}.*${coastal} #2.*${every(60)}.*${coastal} #3.*${invalid}.*${lake} #1.*${off}.*${tree} #1 · Grove.*${off}.*${tree} #2 · Grove.*${every(30)}.*${bazaar} #1.*${off}.*${bazaar} #2.*${every(45)}`,
      's',
    ));
    expect(markup).not.toContain(i18n.t('notification.every', { minutes: 90 }));
  } finally {
    settings.tasks = false;
  }
});

it('does not infer missing credentials or expose desktop-only links on the web', () => {
  settings.desktop = false;
  settings.webhook = true;
  try {
    const markup = renderToStaticMarkup(createElement(NotificationSection));
    expect(markup).toContain(i18n.t('notification.channelsTitle', { count: 2 }));
    expect(markup).toContain(i18n.t('notification.desktopStatus'));
    expect(markup).toContain(i18n.t('notification.channelAutomatic'));
    for (const key of ['missing', 'noTargets', 'receivers', 'manage', 'sendTest', 'setup'] as const) {
      expect(markup).not.toContain(i18n.t(`notification.${key}`));
    }
  } finally {
    settings.desktop = true;
    settings.webhook = false;
  }
});

it('matches the host language fallback and omits disabled statistics', () => {
  const japanese = reportPreview('ja-JP', 'detailed', false);
  expect(japanese).toEqual({
    title: i18n.t('notificationReport.previewSampleFailureTitle', { lng: 'ja-JP' }),
    content: [
      'notificationReport.previewSampleFailureTime',
      'notificationReport.previewSampleConfirmed',
      'notificationReport.previewSampleSucceededJobs',
      'notificationReport.previewSampleFailedDetail',
      'notificationReport.previewSampleCheckHistory',
      'notificationReport.reportSignOff',
    ].map((key) => i18n.t(key, { lng: 'ja-JP' })).join('\n'),
  });
  expect(japanese.content).not.toMatch(/Failed jobs|金鳟|虹鳟/);

  const vietnamese = reportPreview('vi-VN', 'detailed', true, 'failure');
  expect(vietnamese.title).toBe('12-16 · Lịch trình · Tác vụ thất bại');
  expect(vietnamese.content).toContain('Cá Hồi Vân');
  expect(vietnamese.content).toContain('Cá Hồi Đỏ');
  expect(vietnamese.content).toContain('Thân ái, MaaPetit');
  expect(vietnamese.content).not.toMatch(/金鳟|红鲑|虹鳟|Failed jobs|Coastal/);

  expect(reportPreview('zh-CN', 'compact', false).content).toBe(
    '09:00–09:35 · 约 35 分钟\n✗ 失败：#2 领取飞件箱\n✓ 成功 1/2：#1 星空街市绕桥自动钓鱼\n\nMaaPetit 敬上',
  );
  expect(reportPreview('en-US', 'compact', false).content).toBe(
    '09:00–09:35 · about 35 min\n✗ Failed: #2 Claim Mailbox\n✓ Succeeded 1/2: #1 Galactic Bazaar Bridge Auto-Fishing\n\nRegards, MaaPetit',
  );
  expect(reportPreview('system', 'compact', false)).toEqual(
    reportPreview(detectSystemLanguage(), 'compact', false),
  );
});

const hook = { type: 'customWebhook' as const, url: 'https://example.org/private', headers: '', body: '{"text":"{title} {content} {time}"}' };
it.each([
  [{ url: 'file:///private' }, 'badUrl'],
  [{ url: 'https://' }, 'badUrl'],
  [{ url: 'https:example.org' }, 'badUrl'],
  [{ headers: 'broken' }, 'badHeaders'],
  [{ headers: 'X-Test: one\nx-test: two' }, 'badHeaders'],
  [{ headers: 'bad key: data' }, 'badHeaders'],
  [{ headers: 'X: a\u0000b' }, 'badHeaders'],
  [{ headers: 'X: 中文' }, 'badHeaders'],
  [{ body: '' }, 'badBody'],
  [{ body: '{"text":{content}}' }, 'badBody'],
  [{ body: '[{"{title}":1}]' }, 'badBody'],
] as const)('rejects an invalid webhook field without echoing it (%j)', (fields, issue) => {
  expect(inspectChannel({ ...hook, ...fields })).toEqual({ issue });
});

it('accepts nested templates, CRLF and colons in header values', () => {
  expect(inspectChannel({ ...hook, headers: 'X-Test: a:b\r\nAccept: application/json' }))
    .toEqual({ summary: 'https://example.org' });
});

it('keeps invalid templates folded and out of manual and automatic delivery', () => {
  settings.webhook = true;
  settings.body = 'private-template';
  try {
    const html = renderToStaticMarkup(createElement(NotificationSection));
    expect(html).toContain(i18n.t('notification.badBody'));
    expect(html).not.toContain('private');
    expect(html).not.toContain(i18n.t('notification.sendTest'));
    expect(html).not.toMatch(new RegExp(`mp-pill[^>]*>${i18n.t('notification.active').replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`));
  } finally {
    settings.webhook = false;
    settings.body = '{}';
  }
});

it.each(['system', 'zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'vi-VN'])(
  'uses the host catch language for %s', language => {
    expect(catchPreviewLanguage(language)).toBe(language === 'system' ? detectSystemLanguage() : language);
  },
);

it.each(['compact', 'detailed'] as const)('keeps named jobs in %s reports without leaking QQ markup', detail => {
  for (const include of [true, false]) {
    const failure = reportPreview('zh-CN', detail, include);
    const md = reportMarkdownPreview(failure);
    expect(md).toContain('❌');
    expect(md).toContain('：#2 领取飞件箱');
    expect(md).toContain('：#1 星空街市绕桥自动钓鱼');
    expect(failure.content).toContain('：#2 领取飞件箱');
    expect(failure.content).toContain('：#1 星空街市绕桥自动钓鱼');
    const english = reportPreview('en-US', detail, include);
    expect(english.content).toContain('#1 Galactic Bazaar Bridge Auto-Fishing');
    expect(reportMarkdownPreview(english)).toContain('#1 Galactic Bazaar Bridge Auto-Fishing');
    expect(failure.content).not.toMatch(/❌|🎣|###|\*\*/);
    expect(md.includes('进食 2 次')).toBe(include);
    expect(failure.content.includes('进食 2 次')).toBe(include);
  }
});

it('formats QQ Markdown previews with host layouts and line-start escaping', () => {
  expect(reportMarkdownPreview({ title: '[Report] *today*', content: '# Heading\nJob #1\nMaaPetit 敬上' }))
    .toBe('**\\[Report\\] \\*today\\***\n\n\\# Heading\nJob #1\nMaaPetit 敬上');
  for (const event of ['progress', 'failure'] as const) {
    const detailed = reportPreview('zh-CN', 'detailed', true, event);
    const md = reportMarkdownPreview(detailed);
    expect(md).toMatch(/^### /);
    expect(md).not.toContain('\\#');
    expect(md).toMatch(/\n\nMaaPetit 敬上$/);
    const compact = reportPreview('zh-CN', 'compact', true, event);
    expect(reportMarkdownPreview(compact)).toMatch(/\n\nMaaPetit 敬上$/);
  }
  const rendered = renderToStaticMarkup(createElement(QqMarkdownPreview, {
    markdown: reportMarkdownPreview(reportPreview('zh-CN', 'detailed', true, 'failure')),
  }));
  expect(rendered).toContain('<blockquote');
  expect(rendered).toContain('<hr');
  expect(rendered).toContain('<strong');
  expect(rendered).not.toContain('###');
  expect(rendered).not.toContain('**');
});

it('renders the current history, including empty, pending and omitted states', () => {
  const empty = renderToStaticMarkup(createElement(NotificationHistory, { snapshot: { automatic: [], tests: [] } }));
  expect(empty).toContain(i18n.t('notification.historyEmpty'));
  const entry = { requestId: 'auto', source: 'completed' as const, runId: null, startedAt: 1,
    finishedAt: null, channels: [
      { type: 'customWebhook' as const, id: 'abcdefgh' },
      { type: 'qqBot' as const, id: 'qqsample' },
      { type: 'clawbotLive' as const, id: 'wxsample' },
      { type: 'other' as const, id: 'fallback' },
    ], omittedChannels: 3 };
  const html = renderToStaticMarkup(createElement(NotificationHistory, { snapshot: {
    automatic: [entry], tests: [{ ...entry, requestId: 'test', source: 'test' }],
  } }));
  expect(html).toContain(i18n.t('notification.historyAutomatic'));
  expect(html).toContain(i18n.t('notification.lastSendTest'));
  expect(html).toContain(i18n.t('notification.historyPending'));
  expect(html).toContain(i18n.t('notification.historyOmittedChannels', { count: 3 }));
  expect(html).toContain(`${i18n.t('notification.channelCustomWebhook')} abcdefgh`);
  expect(html).toContain(`${i18n.t('notification.channelQqBot')} qqsample`);
  expect(html).toContain(`${i18n.t('notification.channelWeixin')} wxsample`);
  expect(html).toContain(`${i18n.t('notification.historyOtherChannel')} fallback`);
});

it('uses the Bazaar task default and rejects invalid progress intervals', () => {
  const spec = taskProgressSpec('fishing_bazaar_bridge')!;
  const toggle = { type: 'switch', value: true };
  expect(taskInterval({}, spec)).toBe('off');
  expect(taskInterval({ BazaarFishing_IntervalNotify: toggle }, spec)).toBe(30);
  for (const [minutes, expected] of [['1', 1], ['9999', 9999], ['0', 'invalid'], ['10000', 'invalid'], ['', 'invalid'], ['1.5', 'invalid'], [' 30', 'invalid']] as const) {
    expect(taskInterval({
      BazaarFishing_IntervalNotify: toggle,
      BazaarFishing_IntervalMinutes: { type: 'input', values: { minutes } },
    }, spec)).toBe(expected);
  }
});

it('renders Bot query and remote start/stop switches off by default with control gated on queries', () => {
  const html = renderToStaticMarkup(createElement(NotificationSection));
  const queryLabel = i18n.t('notification.botCommands').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const controlLabel = i18n.t('notification.botControl').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const querySwitch = html.match(new RegExp(`<button[^>]*aria-label="${queryLabel}"[^>]*>`))?.[0];
  const controlSwitch = html.match(new RegExp(`<button[^>]*aria-label="${controlLabel}"[^>]*>`))?.[0];
  expect(querySwitch).toBeTruthy();
  expect(querySwitch).toContain('aria-checked="false"');
  expect(querySwitch).not.toContain('disabled=""');
  expect(controlSwitch).toBeTruthy();
  expect(controlSwitch).toContain('aria-checked="false"');
  expect(controlSwitch).toContain('disabled=""');
});

it('matches tree interval input validation without changing legacy fishing options', () => {
  const spec = taskProgressSpec('tree_chopping')!;
  const toggle = { TreeChopping_IntervalNotify: { type: 'switch', value: true } };
  expect(taskInterval(toggle, spec)).toBe(30);
  for (const minutes of ['+1', '0001', '', '0', '10000']) {
    expect(taskInterval({ ...toggle, TreeChopping_IntervalMinutes: { type: 'input', values: { minutes } } }, spec)).toBe('invalid');
  }
});
