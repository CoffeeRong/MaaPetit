import { readFileSync } from 'node:fs';
import { act, createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FirstRunSetup, getPrivacyPolicyUrl } from '@/components/FirstRunSetup';
import { needsFirstRunSetup, SETUP_VERSION, SETUP_VERSION_NOTICE } from '@/hooks/app/useAppBindings';
import { useAppStore } from '@/stores/appStore';
import { hasValidTelemetryConsent, TELEMETRY_POLICY_VERSION } from '@/stores/telemetrySwitch';
import { readSettings } from '@/stores/settings';
import { defaultMirrorChyanSettings, defaultWindowPinSettings, type AppSettings } from '@/types/config';
import { makeWorkbenchDom } from './stubs/workbenchDom';

const mocks = vi.hoisted(() => ({
  invoke: vi.fn(async () => undefined),
  isTauri: vi.fn(() => true),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en-US' } }),
}));
vi.mock('@/utils/paths', async (original) => ({
  ...(await original<object>()),
  isTauri: () => mocks.isTauri(),
}));
vi.mock('@tauri-apps/api/core', () => ({
  invoke: mocks.invoke,
}));
vi.mock('@/stores/configFile', async (original) => ({
  ...(await original<object>()),
  saveConfig: vi.fn(async () => ({ ok: true })),
}));
vi.mock('@/components/ui/Modal', () => ({
  ModalPortal: ({ children }: { children: unknown }) => children,
  useModalFocusTrap: () => undefined,
}));
vi.mock('@/components/TitleBar', () => ({
  TitleBar: () => null,
}));

const releaseInterface = {
  interface_version: 2,
  name: 'MaaPetit',
  version: '1.0.0',
  controller: [],
  resource: [],
  task: [],
};

const debugInterface = {
  ...releaseInterface,
  version: 'DEBUG_VERSION',
};

function mountSetup() {
  const dom = makeWorkbenchDom();
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal(
    'window',
    Object.assign(dom.document.defaultView, {
      location: new URL('http://127.0.0.1:12701/'),
      matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    }),
  );
  const container = dom.document.createElement('div');
  dom.document.body.appendChild(container);
  const root = createRoot(container as unknown as Element);
  return { container, root };
}

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubEnv('DEV', false);
  mocks.invoke.mockReset();
  mocks.isTauri.mockReturnValue(true);
  useAppStore.setState(useAppStore.getInitialState(), true);
  useAppStore.setState({
    projectInterface: releaseInterface,
    configPersistenceReady: true,
  });
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe('first-run and upgrade privacy onboarding', () => {
  it('requires setup for brand-new users and setupVersion 1 upgrades without valid consent', () => {
    expect(needsFirstRunSetup(0, releaseInterface, undefined)).toBe(true);
    expect(needsFirstRunSetup(SETUP_VERSION_NOTICE, releaseInterface, undefined)).toBe(true);
    expect(needsFirstRunSetup(SETUP_VERSION_NOTICE, debugInterface, undefined)).toBe(false);
    expect(needsFirstRunSetup(SETUP_VERSION_NOTICE, null, undefined)).toBe(false);
    expect(
      needsFirstRunSetup(SETUP_VERSION_NOTICE, releaseInterface, {
        policyVersion: TELEMETRY_POLICY_VERSION,
        confirmedAt: 1_700_000_000_000,
      }),
    ).toBe(false);
    expect(needsFirstRunSetup(SETUP_VERSION, releaseInterface, undefined)).toBe(false);

    mocks.isTauri.mockReturnValue(false);
    expect(needsFirstRunSetup(SETUP_VERSION_NOTICE, releaseInterface, undefined)).toBe(false);
  });

  it('commits independent telemetry preferences with consent and supports disable-all', async () => {
    const before = useAppStore.getState();
    expect(before.helpImproveSoftware).toBe(false);
    expect(before.helpImproveUsageTelemetry).toBe(false);
    expect(before.helpImproveCoastalSamples).toBe(false);
    expect(before.telemetryConsent).toBeUndefined();

    useAppStore.getState().applyTelemetryPreferences({
      helpImproveSoftware: false,
      helpImproveUsageTelemetry: true,
      helpImproveCoastalSamples: false,
    });

    const afterApply = useAppStore.getState();
    expect(afterApply.helpImproveSoftware).toBe(false);
    expect(afterApply.helpImproveUsageTelemetry).toBe(true);
    expect(afterApply.helpImproveCoastalSamples).toBe(false);
    expect(afterApply.telemetryConsent?.policyVersion).toBe(TELEMETRY_POLICY_VERSION);
    expect(typeof afterApply.telemetryConsent?.confirmedAt).toBe('number');
    await vi.waitFor(() => {
      expect(mocks.invoke).toHaveBeenCalledWith('telemetry_set_enabled', { enabled: false, routeTelemetryEnabled: false });
    });

    useAppStore.getState().disableAllHelpImprove();
    const afterDisable = useAppStore.getState();
    expect(afterDisable.helpImproveSoftware).toBe(false);
    expect(afterDisable.helpImproveUsageTelemetry).toBe(false);
    expect(afterDisable.helpImproveCoastalSamples).toBe(false);
  });

  it('shows only the privacy step for upgraded users, keeps switches off by default, and commits on finish', async () => {
    useAppStore.setState({
      onboardingCompleted: true,
      setupVersion: SETUP_VERSION_NOTICE,
    });

    const { container, root } = mountSetup();

    await act(async () => {
      root.render(createElement(FirstRunSetup));
    });

    const text = container.textContent ?? '';
    expect(text).toContain('firstRun.privacyTitle');
    expect(text).toContain('firstRun.privacyUpgradeBanner');

    const buttons = Array.from(container.querySelectorAll('button')) as HTMLButtonElement[];
    const switches = buttons.filter((btn) => btn.getAttribute('role') === 'switch');
    expect(switches).toHaveLength(3);
    expect(switches.map((btn) => btn.getAttribute('aria-checked'))).toEqual(['false', 'false', 'false']);

    // Toggling locally in the wizard must not mutate the store before finishing.
    await act(async () => {
      switches[1].click();
    });
    expect(switches.map((btn) => btn.getAttribute('aria-checked'))).toEqual(['false', 'true', 'false']);
    expect(useAppStore.getState().helpImproveUsageTelemetry).toBe(false);
    expect(useAppStore.getState().telemetryConsent).toBeUndefined();

    const finishBtn = buttons.find((btn) => btn.textContent?.includes('firstRun.privacyConfirmContinue'));
    expect(finishBtn).toBeTruthy();

    await act(async () => {
      finishBtn!.click();
    });

    const finalState = useAppStore.getState();
    expect(finalState.setupVersion).toBe(SETUP_VERSION);
    expect(finalState.onboardingCompleted).toBe(true);
    expect(finalState.helpImproveSoftware).toBe(false);
    expect(finalState.helpImproveUsageTelemetry).toBe(true);
    expect(finalState.helpImproveCoastalSamples).toBe(false);
    expect(finalState.telemetryConsent?.policyVersion).toBe(TELEMETRY_POLICY_VERSION);

    await act(async () => {
      root.unmount();
    });
  });

  it('keeps telemetryConsent undefined when upgraded user confirms with all switches off', async () => {
    useAppStore.setState({
      onboardingCompleted: true,
      setupVersion: SETUP_VERSION_NOTICE,
    });

    const { container, root } = mountSetup();

    await act(async () => {
      root.render(createElement(FirstRunSetup));
    });

    const buttons = Array.from(container.querySelectorAll('button')) as HTMLButtonElement[];
    const finishBtn = buttons.find((btn) => btn.textContent?.includes('firstRun.privacyConfirmContinue'));
    expect(finishBtn).toBeTruthy();

    await act(async () => {
      finishBtn!.click();
    });

    const finalState = useAppStore.getState();
    expect(finalState.setupVersion).toBe(SETUP_VERSION);
    expect(finalState.helpImproveSoftware).toBe(false);
    expect(finalState.helpImproveUsageTelemetry).toBe(false);
    expect(finalState.helpImproveCoastalSamples).toBe(false);
    expect(finalState.telemetryConsent).toBeUndefined();

    await act(async () => {
      root.unmount();
    });
  });

  it('falls back cleanly to activeStep when steps shrink from new-user flow to upgrade privacy step', async () => {
    useAppStore.setState({
      onboardingCompleted: false,
      setupVersion: 0,
    });

    const { container, root } = mountSetup();

    await act(async () => {
      root.render(createElement(FirstRunSetup));
    });

    expect(container.textContent ?? '').not.toContain('firstRun.privacyUpgradeBanner');

    // Simulate async config hydration narrowing the wizard to upgrade privacy-only mode.
    await act(async () => {
      useAppStore.setState({
        onboardingCompleted: true,
        setupVersion: SETUP_VERSION_NOTICE,
      });
    });

    expect(container.textContent ?? '').toContain('firstRun.privacyTitle');
    expect(container.textContent ?? '').toContain('firstRun.privacyUpgradeBanner');

    await act(async () => {
      root.unmount();
    });
  });

  it('matches the shared telemetry_consent.json fixture across consent and switch gating', () => {
    const fixture = JSON.parse(
      readFileSync(new URL('../../tests/fixtures/telemetry_consent.json', import.meta.url), 'utf8'),
    ) as {
      policyVersion: string;
      cases: Array<{
        name: string;
        settings: Record<string, unknown>;
        expectedConsent: boolean;
        expectedSoftware: boolean;
      }>;
    };
    expect(fixture.policyVersion).toBe(TELEMETRY_POLICY_VERSION);
    for (const c of fixture.cases) {
      expect(hasValidTelemetryConsent(c.settings.telemetryConsent), c.name).toBe(c.expectedConsent);
      const parsed = readSettings({
        saved: c.settings as AppSettings,
        appearance: null,
        layout: null,
        browser: false,
        goesOn: false,
        now: {
          projectInterface: releaseInterface,
          lockedSecrets: [],
          windowPin: defaultWindowPinSettings,
        },
        withoutCredentials: () => defaultMirrorChyanSettings,
      });
      expect(parsed.helpImproveSoftware, c.name).toBe(c.expectedSoftware);
    }
  });

  it('toggles each individual telemetry setter independently and enforces debug-build blocking', () => {
    useAppStore.getState().setHelpImproveSoftware(true);
    expect(useAppStore.getState().helpImproveSoftware).toBe(true);
    expect(useAppStore.getState().helpImproveUsageTelemetry).toBe(false);
    expect(useAppStore.getState().helpImproveCoastalSamples).toBe(false);
    expect(useAppStore.getState().telemetryConsent?.policyVersion).toBe(TELEMETRY_POLICY_VERSION);

    useAppStore.getState().setHelpImproveUsageTelemetry(true);
    expect(useAppStore.getState().helpImproveUsageTelemetry).toBe(true);
    expect(useAppStore.getState().helpImproveCoastalSamples).toBe(false);

    useAppStore.getState().setHelpImproveCoastalSamples(true);
    expect(useAppStore.getState().helpImproveCoastalSamples).toBe(true);

    // On a debug build, individual setters and applyTelemetryPreferences must force false.
    useAppStore.setState({
      projectInterface: debugInterface,
      helpImproveSoftware: false,
      helpImproveUsageTelemetry: false,
      helpImproveCoastalSamples: false,
      telemetryConsent: undefined,
    });
    useAppStore.getState().setHelpImproveSoftware(true);
    useAppStore.getState().setHelpImproveUsageTelemetry(true);
    useAppStore.getState().setHelpImproveCoastalSamples(true);
    expect(useAppStore.getState().helpImproveSoftware).toBe(false);
    expect(useAppStore.getState().helpImproveUsageTelemetry).toBe(false);
    expect(useAppStore.getState().helpImproveCoastalSamples).toBe(false);
    expect(useAppStore.getState().telemetryConsent).toBeUndefined();

    useAppStore.getState().applyTelemetryPreferences({
      helpImproveSoftware: true,
      helpImproveUsageTelemetry: true,
      helpImproveCoastalSamples: true,
    });
    expect(useAppStore.getState().helpImproveSoftware).toBe(false);
    expect(useAppStore.getState().helpImproveUsageTelemetry).toBe(false);
    expect(useAppStore.getState().helpImproveCoastalSamples).toBe(false);
    expect(useAppStore.getState().telemetryConsent).toBeUndefined();
  });

  it('includes the privacy step in the new-user wizard on release builds and omits it on debug builds', async () => {
    useAppStore.setState({
      onboardingCompleted: false,
      setupVersion: 0,
      projectInterface: releaseInterface,
    });

    const { container, root } = mountSetup();
    await act(async () => {
      root.render(createElement(FirstRunSetup));
    });

    expect(container.textContent ?? '').toContain('firstRun.stepPrivacy');

    // Step 1 (notice) -> check accept box and click agreeContinue to reach step 2 (privacy)
    const acceptCheckbox = (Array.from(container.querySelectorAll('input')) as HTMLInputElement[]).find(
      (input) => input.type === 'checkbox',
    );
    expect(acceptCheckbox).toBeTruthy();
    await act(async () => {
      acceptCheckbox!.checked = true;
      acceptCheckbox!.click();
    });

    const nextBtn = (Array.from(container.querySelectorAll('button')) as HTMLButtonElement[]).find(
      (btn) => btn.textContent?.includes('firstRun.agreeContinue'),
    );
    expect(nextBtn).toBeTruthy();
    expect(nextBtn!.getAttribute('disabled')).toBeNull();
    await act(async () => {
      nextBtn!.click();
    });

    expect(container.textContent ?? '').toContain('firstRun.privacyTitle');
    expect(container.textContent ?? '').not.toContain('firstRun.privacyUpgradeBanner');

    // On a debug build, new-user wizard omits the privacy step.
    await act(async () => {
      useAppStore.setState({ projectInterface: debugInterface });
    });
    expect(container.textContent ?? '').not.toContain('firstRun.stepPrivacy');
    expect(container.textContent ?? '').not.toContain('firstRun.privacyTitle');

    await act(async () => {
      root.unmount();
    });
  });

  it('resolves privacy policy URL from system language and handles undefined safely', () => {
    vi.stubGlobal('navigator', { language: 'zh-CN', languages: ['zh-CN'] });
    expect(getPrivacyPolicyUrl('system')).toContain('/docs/zh-cn/manual/privacy-policy.md');
    expect(getPrivacyPolicyUrl(undefined)).toContain('/docs/zh-cn/manual/privacy-policy.md');

    vi.stubGlobal('navigator', { language: 'en-US', languages: ['en-US'] });
    expect(getPrivacyPolicyUrl('system')).toContain('/docs/en-us/manual/privacy-policy.md');
    expect(getPrivacyPolicyUrl(undefined)).toContain('/docs/en-us/manual/privacy-policy.md');

    expect(getPrivacyPolicyUrl('zh-TW')).toContain('/docs/zh-cn/manual/privacy-policy.md');
    expect(getPrivacyPolicyUrl('ja-JP')).toContain('/docs/en-us/manual/privacy-policy.md');
  });
});
