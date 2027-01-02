import { readFileSync } from 'node:fs';
import { act, createElement } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { MovementStepFields } from '@/components/options/MovementStepFields';
import { useAppStore } from '@/stores/appStore';
import { makeWorkbenchDom } from './stubs/workbenchDom';

const load = (file: string) => JSON.parse(readFileSync(new URL('../../' + file, import.meta.url), 'utf8'));

afterEach(() => {
  useAppStore.setState(useAppStore.getInitialState(), true);
  vi.unstubAllGlobals();
});

it('shows the room target in the system language and refreshes it when translations or preferences change', async () => {
  const { document } = makeWorkbenchDom();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', document);
  vi.stubGlobal('window', document.defaultView);
  vi.stubGlobal('navigator', { languages: ['zh-CN'], userAgent: 'test' });
  const english = load('resource/i18n/en_us.json');
  useAppStore.setState({
    language: 'system',
    projectInterface: load('tasks/Routine.json'),
    interfaceTranslations: { en_us: english },
  });

  const { createRoot } = await import('react-dom/client');
  const root = createRoot(document.body.appendChild(document.createElement('div')) as unknown as HTMLElement);
  const onChange = vi.fn();
  const label = () => document.body.elements('button')[0].textContent;
  try {
    await act(async () => root.render(createElement(MovementStepFields, {
      step: ['neighbor_anchor', '绵朵莉'], index: 0, disabled: false, invalid: false, onChange,
    })));
    await act(async () => useAppStore.getState().setInterfaceTranslations('zh_cn', load('resource/i18n/zh_cn.json')));
    expect(label()).toContain('绵朵莉');
    await act(async () => useAppStore.setState({ language: 'en-US' }));
    expect(label()).toContain(english['option.NpcChat_Target.case.mianduoli']);
    await act(async () => useAppStore.setState({ language: 'zh-CN' }));
    expect(label()).toContain('绵朵莉');
    expect(onChange).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
  }
});
