import { decryptSecret, encryptSecret } from '@/utils/secretCrypto';

// 与 CDK 相同的混淆方式，但使用独立密钥，避免两类凭据互相影响。
const BASE_KEY = 'MXU-GITHUB-PAT';

function buildKey(projectName?: string): string {
  return projectName ? `${BASE_KEY}-${projectName}` : BASE_KEY;
}

export function encryptGithubPat(plaintext: string, projectName?: string): string {
  return encryptSecret(plaintext, buildKey(projectName));
}

export function decryptGithubPat(encrypted: string, projectName?: string): string {
  return decryptSecret(encrypted, buildKey(projectName));
}
