/**
 * The program starts with whatever file the player has. When a file has no flows (`!shouldImport` in `useAppStartup`),
 * startup still hydrates `gameServer` and consent-gated telemetry state into the store and passes the same gated decision to `initTelemetry`.
 */
import { act, createElement, useRef } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useAppBindings } from '@/hooks/app/useAppBindings';
import { useAppStartup } from '@/hooks/app/useAppStartup';
import { useAppStore } from '@/stores/appStore';
import type { AppSettings, MxuConfig } from '@/types/config';
import { makeWorkbenchDom } from './stubs/workbenchDom';

const host = vi.hoisted(() => ({ config: {} as unknown, initTelemetry: vi.fn() }));
vi.mock('@/services/telemetryService', async (original) => ({ ...(await original<object>()), initTelemetry: host.initTelemetry }));
vi.mock('@/services/interfaceLoader', () => ({
  autoLoadInterface: async () => ({
    interface: { interface_version: 2, name: 'MaaPetit', version: '1.0.0', controller: [], resource: [], task: [], telemetry: { sentry: { dsn: 'https://example.com/1' } } },
    translations: {}, basePath: '.', dataPath: 'data',
  }),
}));
const quiet = vi.hoisted(() => ({ debug() {}, info() {}, warn() {}, error() {}, trace() {} }));
vi.mock('@/utils/logger', async (original) => ({ ...(await original<object>()), loggers: new Proxy({}, { get: () => quiet }) }));
vi.mock('@/stores/configFile', async (original) => ({ ...(await original<object>()), loadConfig: async () => ({ config: host.config, lockedSecrets: [] }), saveConfig: async () => ({ ok: true }) }));

const FLOW = { id: 'a', name: '每日', tasks: [] };
/** The program starts with this file. What did it tell the host about reporting faults? */
async function start(settings: Partial<AppSettings>, instances: unknown[]) {
  host.config = { version: '1.0', instances, settings: { theme: 'light', language: 'zh-CN', ...settings } } as unknown as MxuConfig;
  useAppStore.setState(useAppStore.getInitialState(), true);
  host.initTelemetry.mockReset();
  const App = () => {
    useAppStartup(useAppBindings(), { pendingLockedBannerRef: useRef(0), pendingRecoveryRef: useRef(null) }, () => undefined);
    return null;
  };
  const dom = makeWorkbenchDom();
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', Object.assign(dom.document.defaultView, { location: new URL('http://127.0.0.1:12701/') }));
  const root = createRoot(dom.document.createElement('div') as unknown as Element);
  await act(async () => root.render(createElement(App)));
  await vi.waitFor(() => expect(useAppStore.getState().configPersistenceReady, 'it has started').toBe(true), { timeout: 4000 });
  await act(async () => root.unmount());
  const state = useAppStore.getState();
  return {
    enabled: host.initTelemetry.mock.calls.map(([config]) => (config as { enabled: boolean }).enabled),
    telemetryConsent: state.telemetryConsent,
    helpImproveSoftware: state.helpImproveSoftware,
    helpImproveUsageTelemetry: state.helpImproveUsageTelemetry,
    helpImproveCoastalSamples: state.helpImproveCoastalSamples,
  };
}

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubEnv('DEV', false); // as for the players: a build that is still tested reports nothing at all
  vi.stubGlobal('fetch', async () => new Response('{}'));
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

it.each([['without a flow', []], ['with one', [FLOW]]])('reports nothing without explicit consent, with a file %s', async (_, instances) => {
  const consent = { policyVersion: '1.0', confirmedAt: 1766000000002 };
  expect(await start({}, instances)).toEqual({
    enabled: [false],
    telemetryConsent: undefined,
    helpImproveSoftware: false,
    helpImproveUsageTelemetry: false,
    helpImproveCoastalSamples: false,
  });
  expect(await start({ helpImproveSoftware: false }, instances)).toEqual({
    enabled: [false],
    telemetryConsent: undefined,
    helpImproveSoftware: false,
    helpImproveUsageTelemetry: false,
    helpImproveCoastalSamples: false,
  });
  expect(await start({ helpImproveSoftware: true, helpImproveUsageTelemetry: true, helpImproveCoastalSamples: true }, instances)).toEqual({
    enabled: [false],
    telemetryConsent: undefined,
    helpImproveSoftware: false,
    helpImproveUsageTelemetry: false,
    helpImproveCoastalSamples: false,
  });
  expect(await start({ helpImproveSoftware: true, telemetryConsent: { policyVersion: '0.9', confirmedAt: 1766000000002 } }, instances)).toEqual({
    enabled: [false],
    telemetryConsent: undefined,
    helpImproveSoftware: false,
    helpImproveUsageTelemetry: false,
    helpImproveCoastalSamples: false,
  });
  expect(await start({ helpImproveSoftware: true, telemetryConsent: consent }, instances)).toEqual({
    enabled: [true],
    telemetryConsent: consent,
    helpImproveSoftware: true,
    helpImproveUsageTelemetry: false,
    helpImproveCoastalSamples: false,
  });
  expect(await start({ helpImproveSoftware: false, telemetryConsent: consent }, instances)).toEqual({
    enabled: [false],
    telemetryConsent: consent,
    helpImproveSoftware: false,
    helpImproveUsageTelemetry: false,
    helpImproveCoastalSamples: false,
  });
});
