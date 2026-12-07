import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Mutable flag read by the mocked @/utils/paths. vi.hoisted is required
// because vi.mock factories are hoisted above ordinary top-level variables.
const pathState = vi.hoisted(() => ({ tauriAvailable: true }));
const invokeMock = vi.hoisted(() => vi.fn());

vi.mock('@tauri-apps/api/core', () => ({ invoke: invokeMock }));

vi.mock('@/utils/paths', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/utils/paths')>();
  return {
    ...actual,
    isTauri: () => pathState.tauriAvailable,
  };
});

import { consumeSelfSave } from '@/services/configService';
import {
  deleteCredential,
  getCredentialStatus,
  setCredential,
  type CredentialStatus,
} from '@/services/credentialService';

const status: CredentialStatus = {
  storage: 'os',
  available: true,
  cdkConfigured: true,
  cdkLast4: '1234',
  githubPatConfigured: false,
  credentialVersion: 3,
  legacyPending: false,
};

beforeEach(() => {
  invokeMock.mockReset();
  invokeMock.mockResolvedValue(status);
  pathState.tauriAvailable = true;
  while (consumeSelfSave()) {
    // drain pending self-save counters between tests
  }
});

afterEach(() => {
  pathState.tauriAvailable = true;
});

describe('credentialService Tauri command wrappers', () => {
  it('setCredential invokes set_credential with the kind and the raw value', async () => {
    await setCredential('cdk', '  abcdef  ');
    expect(invokeMock).toHaveBeenCalledTimes(1);
    expect(invokeMock).toHaveBeenCalledWith('set_credential', {
      kind: 'cdk',
      value: '  abcdef  ',
    });
  });

  it('deleteCredential invokes delete_credential', async () => {
    await deleteCredential('githubPat');
    expect(invokeMock).toHaveBeenCalledTimes(1);
    expect(invokeMock).toHaveBeenCalledWith('delete_credential', { kind: 'githubPat' });
  });

  it('getCredentialStatus invokes credential_status without arguments', async () => {
    await getCredentialStatus();
    expect(invokeMock).toHaveBeenCalledTimes(1);
    // The wrapper calls invoke() without an args object; the real
    // @tauri-apps/api/core defaults that to {} before hitting the IPC layer.
    expect(invokeMock).toHaveBeenCalledWith('credential_status');
  });

  it('refuses to call Tauri when not running inside the desktop shell', async () => {
    pathState.tauriAvailable = false;
    await expect(setCredential('cdk', 'abc')).rejects.toThrow('仅支持桌面端');
    expect(invokeMock).not.toHaveBeenCalled();
  });

  it('marks self-save on set/delete success and releases the mark on failure', async () => {
    await setCredential('cdk', 'secret-123456789');
    expect(consumeSelfSave()).toBe(true);
    expect(consumeSelfSave()).toBe(false);

    await deleteCredential('cdk');
    expect(consumeSelfSave()).toBe(true);

    invokeMock.mockRejectedValueOnce(new Error('vault unavailable'));
    await expect(setCredential('cdk', 'secret-123456789')).rejects.toThrow('vault unavailable');
    expect(consumeSelfSave()).toBe(false);
  });
});
