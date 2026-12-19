import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';

const root = resolve(import.meta.dirname, '../src');
const source = (file: string) => readFileSync(resolve(root, file), 'utf8');
const files = readdirSync(root, { recursive: true, encoding: 'utf8' })
  .map(file => file.replaceAll('\\', '/'))
  .filter(file => /\.(tsx?|css)$/.test(file));
const css = files.filter(file => file.endsWith('.css')).map(source).join('\n');

it('resolves app token references and declares each global scale once', () => {
  const runtime = files.filter(file => !file.endsWith('.css')).map(source).join('\n');
  const definitions = new Set([
    ...Array.from(css.matchAll(/^\s*(--[\w-]+):\s*([^;]+);/gm))
      .filter(([, key, value]) => value !== 'var(' + key + ')')
      .map(match => match[1]),
    ...Array.from(runtime.matchAll(/setProperty\(\s*['"](--[\w-]+)['"]/g), m => m[1]),
    ...Array.from(runtime.matchAll(/['"](--[\w-]+)['"]:/g), m => m[1]),
  ]);
  const references = new Set(files.flatMap(file =>
    Array.from(source(file).matchAll(/var\((--(?:mp|color|radius|text)-[\w-]+)/g), m => m[1])));
  expect([...references].filter(key => !definitions.has(key))).toEqual([]);

  const scales = Array.from(css.matchAll(/^\s*(--(?:radius|text|mp-control)-[\w-]+):/gm), m => m[1]);
  expect(scales.filter((key, i) => scales.indexOf(key) !== i)).toEqual([]);
});

const overlayFiles = new Set([
  'windows/MinimapOverlay.tsx', 'components/FishingOverlayApp.tsx', 'components/DebugOverlayApp.tsx',
  'components/fishing/FishingDynamicIsland.tsx', 'components/fishing/IslandComparisonDrawer.tsx',
  'components/fishing/IslandSpeciesDrawer.tsx',
]);

it('keeps desktop pages on shared scales, foreground pairs and control variants', () => {
  const violations: string[] = [];
  for (const file of files.filter(file => file.endsWith('.tsx'))) {
    const text = source(file);
    if (!overlayFiles.has(file) && /(?:text|rounded(?:-\w+)?)-\[[\d.]+px\]/.test(text)) {
      violations.push(file + ' bypasses typography or radius tokens');
    }
    for (const line of text.split('\n')) {
      if (/\bmp-(?:btn|icon-btn|input|select-trigger)\b[^"'\x60]*!(?:p[xy]?|h|w|text|bg|border|rounded)-/.test(line)
        || /\bbg-(?:accent|success|error|warning)\s+[^"'\x60]*\btext-white\b/.test(line)) {
        violations.push(file + ' ' + line.trim());
      }
    }
  }
  expect(violations).toEqual([]);
});
