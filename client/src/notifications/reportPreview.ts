import i18n, { uiLanguage } from '@/i18n';
import { localizedItemName } from '@/utils/handbook';
import examples from './reportExamples.json';

export interface ReportPreviewExample {
  title: string;
  content: string;
  markdown?: string;
}

function sampleFish(language: string) {
  const separator = i18n.getFixedT(language)('residentAssist.itemSeparator');
  const named = (zhName: string, enName: string, count: number) =>
    `${localizedItemName(zhName, enName, language)} ×${count}`;
  return {
    goldFish: `${named('金鳟', 'Golden Rainbow Trout', 2)}${separator}${named('红鲑', 'Sockeye Salmon', 1)}`,
    purpleFish: named('虹鳟', 'Rainbow Trout', 7),
  };
}

/** Static samples stay for zh-CN and en-US. Other UI languages compose the same shape from the dictionary. */
function composedPreview(
  language: string,
  detailLevel: 'compact' | 'detailed',
  includeFishingStats: boolean,
  event: 'progress' | 'failure',
): ReportPreviewExample {
  const t = i18n.getFixedT(language);
  const lines = [
    t(event === 'progress'
      ? 'notificationReport.previewSampleProgressTime'
      : 'notificationReport.previewSampleFailureTime'),
  ];
  if (event === 'failure' && detailLevel === 'compact') {
    lines.push(
      t('notificationReport.previewSampleSucceededRatio'),
      t('notificationReport.previewSampleFailedJobs'),
    );
  }
  if (event === 'failure' && detailLevel === 'detailed') {
    lines.push(
      t('notificationReport.previewSampleConfirmed'),
      t('notificationReport.previewSampleSucceededJobs'),
      t('notificationReport.previewSampleFailedDetail'),
      t('notificationReport.previewSampleCheckHistory'),
    );
  }
  if (includeFishingStats) {
    lines.push(detailLevel === 'compact'
      ? t('notificationReport.previewSampleFishingCompact')
      : t('notificationReport.previewSampleFishingDetailed', sampleFish(language)));
  }
  lines.push(t('notificationReport.reportSignOff'));
  return {
    title: t(event === 'progress'
      ? 'notificationReport.previewSampleProgressTitle'
      : 'notificationReport.previewSampleFailureTitle'),
    content: lines.join('\n'),
  };
}

const EN_SAMPLE_FISH_NAMES: readonly [string, string][] = [
  ['金鳟', 'Golden Rainbow Trout'],
  ['红鲑', 'Sockeye Salmon'],
  ['虹鳟', 'Rainbow Trout'],
];

function localizeEnExample(sample: ReportPreviewExample): ReportPreviewExample {
  const replace = (text: string) =>
    EN_SAMPLE_FISH_NAMES.reduce((acc, [zh, en]) => acc.replaceAll(zh, en), text);
  return {
    title: sample.title,
    content: replace(sample.content),
    ...(sample.markdown !== undefined ? { markdown: replace(sample.markdown) } : {}),
  };
}

export function reportPreview(
  language: string | undefined,
  detailLevel: 'compact' | 'detailed',
  includeFishingStats: boolean,
  event: 'tree' | 'progress' | 'failure' = 'failure',
): ReportPreviewExample {
  const resolved = uiLanguage(language);
  if (event === 'tree') {
    if (resolved === 'zh-CN' || resolved === 'en-US') return examples[`tree/${resolved}`];
    const t = i18n.getFixedT(resolved);
    return { title: t('notificationReport.treePreview'), content: t('notificationReport.treeSample') };
  }
  if (resolved === 'zh-CN' || resolved === 'en-US') {
    const key = `${event}/${resolved}/${detailLevel}/${includeFishingStats ? 'with' : 'without'}` as const;
    return resolved === 'en-US' ? localizeEnExample(examples[key]) : examples[key];
  }
  return composedPreview(resolved, detailLevel, includeFishingStats, event);
}

/** Catch-notification sample language. Every supported UI language has its own copy. */
export function catchPreviewLanguage(language: string) {
  return uiLanguage(language);
}

// Mirrors maapetit_notification::markdown_escape: inline markers are always escaped,
// while block markers (#, +, -, >) are only escaped at the start of a line.
function escapeMarkdown(text: string): string {
  let result = '';
  let lineStart = true;
  for (const ch of text) {
    if ((lineStart && '#+->'.includes(ch)) || '\\*_{}[]!|<`~'.includes(ch)) {
      result += '\\';
    }
    result += ch;
    lineStart = ch === '\n' || (lineStart && ch === ' ');
  }
  return result;
}

export function reportMarkdownPreview({ title, content, markdown }: ReportPreviewExample) {
  if (markdown !== undefined) return markdown;
  return `**${escapeMarkdown(title)}**\n\n${escapeMarkdown(content)}`;
}
