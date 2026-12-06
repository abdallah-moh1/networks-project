// client/src/lib/crypto.ts — Person 3: end-to-end encryption
// X25519 key agreement + HKDF-SHA256 + ChaCha20-Poly1305 (pure JS, works over plain http://)

// ---------- helpers: the server stores keys, nonces and ciphertext as base64 TEXT ----------
export function toB64(bytes: Uint8Array): string {
  let s = '';
  for (let i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
  return btoa(s);
}

export function fromB64(b64: string): Uint8Array {
  const s = atob(b64);
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

// crypto.getRandomValues works on plain HTTP (only crypto.subtle needs HTTPS)
export function randomBytes(n: number): Uint8Array {
  return crypto.getRandomValues(new Uint8Array(n));
}
