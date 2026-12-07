import { describe, expect, it } from 'vitest';

import { parseJsonc, parseJsoncStrict } from '@/utils/jsonc';

describe('parseJsoncStrict', () => {
  it('parses valid JSONC objects', () => {
    expect(parseJsoncStrict<{ settings: { channel: string } }>(
      '{\n // comment\n "settings": { "channel": "beta", },\n}',
    )).toEqual({ settings: { channel: 'beta' } });
  });

  it('returns null for malformed content', () => {
    expect(parseJsoncStrict('{ "settings": ')).toBeNull();
  });

  it('returns null for comment-only content', () => {
    expect(parseJsoncStrict('// cdk=CDK-SECRET\n')).toBeNull();
    expect(parseJsoncStrict('')).toBeNull();
  });

  it('does not change the lenient parser behavior', () => {
    expect(parseJsonc<{ a: number }>('{ "a": 1 }')).toEqual({ a: 1 });
  });
});
