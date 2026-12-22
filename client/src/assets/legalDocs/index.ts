import zhUserAgreement from './zh-CN/user-agreement.md?raw';
import zhRiskDisclaimer from './zh-CN/risk-disclaimer.md?raw';
import zhPrivacyPolicy from './zh-CN/privacy-policy.md?raw';
import enUserAgreement from './en-US/user-agreement.md?raw';
import enRiskDisclaimer from './en-US/risk-disclaimer.md?raw';
import enPrivacyPolicy from './en-US/privacy-policy.md?raw';
import { markdownToHtml } from '@/services/contentResolver';

export const CURRENT_CONSENT_POLICY_VERSION = '1.0';
const GITHUB_DOCS_BLOB_BASE = 'https://github.com/architect9331/MaaPetit/blob/main/docs';

export type LegalDocId = 'user-agreement' | 'risk-disclaimer' | 'privacy-policy';

export interface LegalDocumentItem {
  id: LegalDocId;
  fileName: string;
  markdown: string;
}

const DOC_FILE_TO_ID: Record<string, LegalDocId> = {
  'user-agreement.md': 'user-agreement',
  'risk-disclaimer.md': 'risk-disclaimer',
  'privacy-policy.md': 'privacy-policy',
};

const ALERT_TITLES: Record<string, { zh: string; en: string; variant: string }> = {
  IMPORTANT: { zh: '重要提示', en: 'Important', variant: 'important' },
  WARNING: { zh: '风险警示', en: 'Warning', variant: 'warning' },
  CAUTION: { zh: '特别注意', en: 'Caution', variant: 'caution' },
  NOTE: { zh: '说明', en: 'Note', variant: 'note' },
  TIP: { zh: '提示', en: 'Tip', variant: 'tip' },
};

function isChineseLocale(language?: string): boolean {
  if (!language || language === 'system') {
    if (typeof navigator !== 'undefined' && navigator.language) {
      return navigator.language.toLowerCase().startsWith('zh');
    }
    return true;
  }
  return language.toLowerCase().startsWith('zh');
}

export function getOfflineLegalDocuments(language?: string): LegalDocumentItem[] {
  const useZh = isChineseLocale(language);
  return [
    {
      id: 'user-agreement',
      fileName: 'user-agreement.md',
      markdown: useZh ? zhUserAgreement : enUserAgreement,
    },
    {
      id: 'risk-disclaimer',
      fileName: 'risk-disclaimer.md',
      markdown: useZh ? zhRiskDisclaimer : enRiskDisclaimer,
    },
    {
      id: 'privacy-policy',
      fileName: 'privacy-policy.md',
      markdown: useZh ? zhPrivacyPolicy : enPrivacyPolicy,
    },
  ];
}

/**
 * Resolve a relative `.md` link inside the offline legal documents (e.g. `risk-disclaimer.md`
 * or `./privacy-policy.md#section`) to the corresponding tab id.
 */
export function resolveLegalDocLink(href: string | null | undefined): LegalDocId | null {
  if (!href) return null;
  const cleaned = href.split('#')[0]?.split('?')[0]?.trim().replace(/^\.\//, '');
  if (!cleaned || cleaned.includes('..') || cleaned.includes('/')) return null;
  return DOC_FILE_TO_ID[cleaned.toLowerCase()] ?? null;
}

/**
 * Resolve non-bundled relative repo doc links (such as `../develop/non-goals.md`) to their
 * canonical GitHub URL so offline readers never produce dead relative links.
 */
export function resolveExternalDocLink(
  href: string | null | undefined,
  language?: string,
): string | null {
  if (!href) return null;
  const trimmed = href.trim();
  if (!trimmed || /^(https?:|mailto:|#)/i.test(trimmed)) return null;
  if (resolveLegalDocLink(trimmed)) return null;

  const [rawPath, hash] = trimmed.split('#');
  const langDir = isChineseLocale(language) ? 'zh-cn' : 'en-us';
  // Legal docs live under docs/{langDir}/manual/
  const segments = [langDir, 'manual'];
  for (const part of rawPath.split('/')) {
    if (!part || part === '.') continue;
    if (part === '..') {
      if (segments.length > 0) segments.pop();
    } else {
      segments.push(part);
    }
  }
  if (segments.length === 0) return null;
  const resolved = `${GITHUB_DOCS_BLOB_BASE}/${segments.join('/')}`;
  return hash ? `${resolved}#${hash}` : resolved;
}

/**
 * Rewrite non-bundled relative markdown links and transform GitHub Alert blockquotes
 * (`> [!IMPORTANT]`, `> [!WARNING]`, `> [!NOTE]`, `> [!TIP]`, `> [!CAUTION]`) into
 * clean semantic callout markup before passing to `markdownToHtml`.
 */
export function preprocessLegalMarkdown(markdown: string, language?: string): string {
  const useZh = isChineseLocale(language);

  // 1. Rewrite non-bundled relative links like `../develop/non-goals.md` to canonical GitHub URLs.
  const rewrittenLinks = markdown.replace(
    /\[([^\]]+)\]\(([^)\s]+)\)/g,
    (full, label: string, target: string) => {
      const external = resolveExternalDocLink(target, language);
      return external ? `[${label}](${external})` : full;
    },
  );

  // 2. Transform GitHub alert blockquotes into styled semantic callout blocks.
  const lines = rewrittenLinks.split(/\r?\n/);
  const output: string[] = [];
  let i = 0;

  while (i < lines.length) {
    const startMatch = lines[i].match(/^>\s*\[!(IMPORTANT|WARNING|CAUTION|NOTE|TIP)\]\s*$/i);
    if (!startMatch) {
      output.push(lines[i]);
      i += 1;
      continue;
    }
    const kind = startMatch[1].toUpperCase();
    const meta = ALERT_TITLES[kind] ?? ALERT_TITLES.NOTE;
    const innerLines: string[] = [];
    i += 1;
    while (i < lines.length && /^>\s?/.test(lines[i])) {
      innerLines.push(lines[i].replace(/^>\s?/, ''));
      i += 1;
    }
    const title = useZh ? meta.zh : meta.en;
    const innerHtml = markdownToHtml(innerLines.join('\n').trim());
    output.push(
      `<div class="mp-legal-alert mp-legal-alert-${meta.variant}"><div class="mp-legal-alert-title">${title}</div><div class="mp-legal-alert-body">${innerHtml}</div></div>`,
    );
  }

  return output.join('\n');
}

export function renderLegalMarkdownToHtml(markdown: string, language?: string): string {
  return markdownToHtml(preprocessLegalMarkdown(markdown, language));
}
