// Test stub: no i18next/react dependency in the Node harness.
const i18n = {
  language: 'zh-CN',
  t: (key: string) => key,
  changeLanguage: async (_lang: string) => {},
  on: (_event: string, _cb: unknown) => {},
  off: (_event: string, _cb: unknown) => {},
};

export default i18n;
export const getInterfaceLangKey = (): string => 'zh-CN';
export const setLanguage = async (_lang: string): Promise<void> => {};
