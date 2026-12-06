// client/src/lib/crypto.ts — Person 3: end-to-end encryption
// X25519 key agreement + HKDF-SHA256 + ChaCha20-Poly1305 (pure JS, works over plain http://)

import { x25519 } from '@noble/curves/ed25519';
import { hkdf } from '@noble/hashes/hkdf';
import { sha256 } from '@noble/hashes/sha2';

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

  const secret = x25519.getSharedSecret(fromB64(myPrivateKeyB64), fromB64(partnerPublicKeyB64));
  const key = hkdf(sha256, secret, undefined, HKDF_INFO, 32); // turn raw secret into a clean 32-byte key
  sharedKeyCache.set(cacheKey, key);
  return key;
}

export function clearSharedKeys(): void {
  sharedKeyCache.clear();
}
