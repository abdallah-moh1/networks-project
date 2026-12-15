// client/src/lib/crypto.ts — Person 3: end-to-end encryption
// X25519 key agreement + HKDF-SHA256 + ChaCha20-Poly1305 (pure JS, works over plain http://)

import { x25519 } from '@noble/curves/ed25519';
import { hkdf } from '@noble/hashes/hkdf';
import { scryptAsync } from '@noble/hashes/scrypt';
import { sha256 } from '@noble/hashes/sha2';
import { chacha20poly1305 } from '@noble/ciphers/chacha';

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

// ---------- 1. Keypair (called by Person 1 on signup) ----------
// privateKey stays on the phone (localStorage); publicKey is uploaded to the server.
export function generateKeyPair(): { privateKey: string; publicKey: string } {
  const priv = randomBytes(32); // x25519 clamps the key internally
  const pub = x25519.getPublicKey(priv);
  return { privateKey: toB64(priv), publicKey: toB64(pub) };
}

// ---------- 2. Shared key per chat partner (cached in memory) ----------
// my private key + their public key  ==  their private key + my public key
// so both phones get the same secret without it ever crossing the network.
const sharedKeyCache = new Map<string, Uint8Array>();
const HKDF_INFO = new TextEncoder().encode('csen503-chat-v1');

export function deriveSharedKey(
  partner: string,
  myPrivateKeyB64: string,
  partnerPublicKeyB64: string,
): Uint8Array {
  const cacheKey = `${partner}:${partnerPublicKeyB64}`; // new entry if the partner rotates keys
  const cached = sharedKeyCache.get(cacheKey);
  if (cached) return cached;

  // TODO: Person 1 must verify this public key belongs to the authenticated identity.
  const secret = x25519.getSharedSecret(fromB64(myPrivateKeyB64), fromB64(partnerPublicKeyB64));
  const key = hkdf(sha256, secret, undefined, HKDF_INFO, 32); // turn raw secret into a clean 32-byte key
  sharedKeyCache.set(cacheKey, key);
  return key;
}

export function clearSharedKeys(): void {
  sharedKeyCache.clear();
}

// ---------- telemetry hook (Person 4 plugs logMetric in later; no-op until then) ----------
type MetricFn = (name: string, value: number, extra?: Record<string, number>) => void;
let metric: MetricFn = () => {};
export function setCryptoMetricHook(fn: MetricFn): void {
  metric = fn;
}

// ---------- 3. Encrypt / decrypt (ChaCha20-Poly1305) ----------
// Output field names match the send_message / new_message WebSocket frames.
export function encryptMessage(
  key: Uint8Array,
  plaintext: string,
): { encryption_nonce: string; ciphertext: string } {
  const t0 = performance.now();
  const pt = new TextEncoder().encode(plaintext); // UTF-8: Arabic, emoji, \n, quotes all survive
  const nonce = randomBytes(12); // fresh random nonce per message, never reused
  const ct = chacha20poly1305(key, nonce).encrypt(pt);
  metric('encrypt_ms', performance.now() - t0, { plaintext_bytes: pt.length, ciphertext_bytes: ct.length });
  return { encryption_nonce: toB64(nonce), ciphertext: toB64(ct) };
}

export function decryptMessage(key: Uint8Array, nonceB64: string, ciphertextB64: string): string {
  const t0 = performance.now();
  const ct = fromB64(ciphertextB64);
  const pt = chacha20poly1305(key, fromB64(nonceB64)).decrypt(ct); // throws if tampered or wrong key
  metric('decrypt_ms', performance.now() - t0, { ciphertext_bytes: ct.length });
  return new TextDecoder().decode(pt);
}


// Password-protected private-key backup (N=8192 keeps Safari/mobile RAM <=8 MiB without UI lag).
const SCRYPT_N = 8192;
const SCRYPT_LEGACY_N = 131072;
const ALLOWED_SCRYPT_N = new Set([4096, 8192, 16384, 32768, 65536, 131072]);

export function matchesPublicKey(
  privateKeyB64: string,
  expectedPublicKeyB64: string,
): boolean {
  try {
    return toB64(x25519.getPublicKey(fromB64(privateKeyB64))) === expectedPublicKeyB64;
  } catch {
    return false;
  }
}

export async function encryptPrivateKey(
  privateKey: string,
  password: string,
): Promise<string> {
  const salt = randomBytes(16);
  const nonce = randomBytes(12);
  const key = await scryptAsync(password, salt, {
    N: SCRYPT_N, r: 8, p: 1, dkLen: 32,
    asyncTick: 10,
    maxmem: 64 * 1024 * 1024,
  });
  try {
    const ciphertext = chacha20poly1305(key, nonce)
      .encrypt(fromB64(privateKey));
    return JSON.stringify({
      version: 1,
      n: SCRYPT_N,
      salt: toB64(salt),
      nonce: toB64(nonce),
      ciphertext: toB64(ciphertext),
    });
  } finally {
    key.fill(0);
  }
}

export async function recoverPrivateKey(
  backup: string,
  password: string,
  expectedPublicKey: string,
): Promise<string> {
  const data = JSON.parse(backup);
  if (data.version !== 1) throw new Error("Unsupported key backup");

  const n = data.n === undefined ? SCRYPT_LEGACY_N : Number(data.n);
  if (!Number.isInteger(n) || !ALLOWED_SCRYPT_N.has(n)) {
    throw new Error("Invalid key backup parameters");
  }

  const salt = fromB64(data.salt);
  const nonce = fromB64(data.nonce);
  const ciphertext = fromB64(data.ciphertext);

  if (salt.length !== 16 || nonce.length !== 12 ||
      ciphertext.length !== 48) {
    throw new Error("Invalid key backup");
  }

  const key = await scryptAsync(password, salt, {
    N: n, r: 8, p: 1, dkLen: 32,
    asyncTick: 10,
    maxmem: 256 * 1024 * 1024,
  });

  try {
    const privateKey = chacha20poly1305(key, nonce)
      .decrypt(ciphertext);

    if (privateKey.length !== 32 ||
        toB64(x25519.getPublicKey(privateKey)) !== expectedPublicKey) {
      throw new Error("Recovered key does not match account");
    }

    return toB64(privateKey);
  } finally {
    key.fill(0);
  }
}
