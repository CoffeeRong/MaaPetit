/**
 * Generate an RFC 4122 v4 UUID across both Secure Contexts (`https:`, `localhost`, Tauri)
 * and Non-Secure Contexts (plain `http://<LAN-IP>:<port>` Web UI where `crypto.randomUUID`
 * is withheld by browsers while `crypto.getRandomValues` remains available).
 */
export interface RandomUUIDCryptoLike {
  randomUUID?: (() => string) | undefined;
  getRandomValues?: (<T extends Uint8Array>(array: T) => T) | undefined;
}

const HEX_TABLE: string[] = Array.from({ length: 256 }, (_, i) =>
  i.toString(16).padStart(2, '0'),
);

export function formatUuidV4FromBytes(bytes: Uint8Array): string {
  const b = new Uint8Array(16);
  b.set(bytes.subarray(0, 16));
  // Per RFC 4122 §4.4: set version to 4 (0100xxxx) and variant to RFC 4122 (10xxxxxx).
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  return (
    HEX_TABLE[b[0]] +
    HEX_TABLE[b[1]] +
    HEX_TABLE[b[2]] +
    HEX_TABLE[b[3]] +
    '-' +
    HEX_TABLE[b[4]] +
    HEX_TABLE[b[5]] +
    '-' +
    HEX_TABLE[b[6]] +
    HEX_TABLE[b[7]] +
    '-' +
    HEX_TABLE[b[8]] +
    HEX_TABLE[b[9]] +
    '-' +
    HEX_TABLE[b[10]] +
    HEX_TABLE[b[11]] +
    HEX_TABLE[b[12]] +
    HEX_TABLE[b[13]] +
    HEX_TABLE[b[14]] +
    HEX_TABLE[b[15]]
  );
}

export function randomUUID(
  cryptoObj: RandomUUIDCryptoLike | undefined = globalThis.crypto,
): string {
  if (cryptoObj && typeof cryptoObj.randomUUID === 'function') {
    return cryptoObj.randomUUID();
  }
  const bytes = new Uint8Array(16);
  if (cryptoObj && typeof cryptoObj.getRandomValues === 'function') {
    cryptoObj.getRandomValues(bytes);
  } else {
    for (let i = 0; i < 16; i++) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  return formatUuidV4FromBytes(bytes);
}
