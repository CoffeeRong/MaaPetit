import DOMPurify from 'dompurify';

export const PURIFY_CONFIG = { ADD_ATTR: ['target', 'rel', 'style'] };

export function purifyHtml(html: string): string {
  if (DOMPurify.isSupported !== true) return '';
  return DOMPurify.sanitize(html, PURIFY_CONFIG);
}
