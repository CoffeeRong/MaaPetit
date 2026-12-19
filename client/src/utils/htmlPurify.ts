import DOMPurify from 'dompurify';

export const PURIFY_CONFIG = { ADD_ATTR: ['target', 'rel', 'style'] };

// Resource Markdown can contain raw HTML as well as generated links and images.
// Only expose the sanitized value as plain text to the app's tooltip renderer.
if (DOMPurify.isSupported) {
  DOMPurify.addHook('afterSanitizeAttributes', (node) => {
    const title = node.getAttribute('title');
    if (title === null) return;
    node.removeAttribute('title');
    if (title) node.setAttribute('data-mp-tooltip', title);
  });
}

export function purifyHtml(html: string): string {
  if (DOMPurify.isSupported !== true) return '';
  return DOMPurify.sanitize(html, PURIFY_CONFIG);
}
