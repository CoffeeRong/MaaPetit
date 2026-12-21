import { visit } from 'jsonc-parser';

/** The preview and a newly added channel use the same fields. */
export function defaultWebhookBody(
  { title, content } = { title: '{title}', content: '{content}' },
  indent?: number,
) {
  return JSON.stringify({ title, content }, null, indent);
}

export function validWebhookTemplate(template: string): boolean {
  // A reviver would miss invalid keys hidden by a later duplicate property.
  // The visitor sees every decoded field, including escaped braces.
  let valid = true;
  let depth = 0;
  function enter() {
    // Match serde_json's default nesting limit.
    if (++depth >= 128) valid = false;
  }
  function leave() {
    depth--;
  }
  const unpaired = /[\uD800-\uDFFF]/u;
  try {
    visit(template, {
      onObjectBegin: enter, onObjectEnd: leave,
      onArrayBegin: enter, onArrayEnd: leave,
      onObjectProperty(key) {
        if (unpaired.test(key) || /\{(?:title|content|time)\}/.test(key)) valid = false;
      },
      onLiteralValue(value: unknown) {
        if (typeof value === 'string' && unpaired.test(value)) valid = false;
        if (typeof value === 'number' && !Number.isFinite(value)) valid = false;
      },
      onError() { valid = false; },
    }, { disallowComments: true });
    return valid;
  } catch {
    return false;
  }
}

export type WebhookFields = { url: string; body: string; headers: string };

function validHeaders(headers: string) {
  const seen = new Set<string>();
  for (const line of headers.split('\n')) {
    if (!line.trim()) continue;
    const separator = line.indexOf(':');
    if (separator < 1) return false;
    const name = line.slice(0, separator).trim().toLowerCase();
    if (['host', 'content-length', 'transfer-encoding'].includes(name)) return false;
    const value = line.slice(separator + 1).trim();
    if (!/^[a-z0-9!#$%&'*+.^_`|~-]+$/.test(name) || seen.has(name)) return false;
    if (/[^\t\x20-\x7e]/.test(value)) return false;
    seen.add(name);
  }
  return true;
}

export function webhookIssue(config: WebhookFields) {
  const url = config.url.trim();
  if (!/^https?:\/\//.test(url) || /[\x00-\x1f\x7f]/.test(url) || !URL.canParse(url)) return 'badUrl';
  if (!validHeaders(config.headers)) return 'badHeaders';
  if (!validWebhookTemplate(config.body)) return 'badBody';
  return undefined;
}
