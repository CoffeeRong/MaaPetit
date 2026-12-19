import { afterEach } from 'vitest';
import { setLanguage } from '@/i18n';

// One real i18n instance. en-US matches fallbackLng and does not follow the host locale.
// A test that covers another language calls setLanguage itself.
setLanguage('en-US');

afterEach(() => {
  setLanguage('en-US');
});
