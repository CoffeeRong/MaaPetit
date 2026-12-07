// 凭据服务：MirrorChyan CDK / GitHub PAT 的统一入口
//
// 完整凭据只写入由 Rust `CredentialService` 管理的操作系统凭据库
// （Windows Credential Manager / macOS Keychain / Linux Secret Service）。
// 前端只接收“是否已配置”“末四位”等非敏感元数据，不接收、不持久化明文。

import { invoke } from '@tauri-apps/api/core';

import { consumeSelfSave, markSelfSave } from '@/services/configService';
import { isTauri } from '@/utils/paths';

/** 与 Rust `CredentialKind` 的反序列化别名保持一致 */
export type CredentialKind = 'cdk' | 'githubPat';

/** 与 Rust `CredentialStatus`（serde camelCase）保持一致 */
export interface CredentialStatus {
  storage: 'os' | 'unavailable';
  available: boolean;
  cdkConfigured: boolean;
  cdkLast4?: string;
  githubPatConfigured: boolean;
  githubPatLast4?: string;
  credentialVersion: number;
  legacyPending: boolean;
  error?: string;
}

function requireDesktop(): void {
  if (!isTauri()) {
    throw new Error('安全凭据存储仅支持桌面端，当前 Web 界面不可用');
  }
}

/** 保存新凭据；成功返回最新状态（只含末四位等元数据） */
export async function setCredential(
  kind: CredentialKind,
  value: string
): Promise<CredentialStatus> {
  requireDesktop();
  markSelfSave();
  try {
    return await invoke<CredentialStatus>('set_credential', { kind, value });
  } catch (error) {
    consumeSelfSave();
    throw error;
  }
}

/** 删除系统凭据库中的凭据并清理元数据 */
export async function deleteCredential(kind: CredentialKind): Promise<CredentialStatus> {
  requireDesktop();
  markSelfSave();
  try {
    return await invoke<CredentialStatus>('delete_credential', { kind });
  } catch (error) {
    consumeSelfSave();
    throw error;
  }
}

/** 查询凭据配置状态；不会返回完整凭据 */
export async function getCredentialStatus(): Promise<CredentialStatus> {
  requireDesktop();
  return invoke<CredentialStatus>('credential_status');
}
