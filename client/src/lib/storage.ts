import { clearSharedKeys } from "./crypto";

export interface AuthTokens {
  first_name?: string;
  last_name?: string;
  access_token: string;
  refresh_token: string;
}

export function getUsername(): string | null {
  return localStorage.getItem("username");
}

export function getAccessToken(): string | null {
  return localStorage.getItem("access_token");
}

export function getRefreshToken(): string | null {
  return localStorage.getItem("refresh_token");
}

export function setAccessToken(token: string): void {
  localStorage.setItem("access_token", token);
}

export function setTokens(tokens: AuthTokens): void {
  localStorage.setItem("access_token", tokens.access_token);
  localStorage.setItem("refresh_token", tokens.refresh_token);
}

export function saveSession(
  username: string,
  tokens: AuthTokens
): void {
  clearSharedKeys();

  localStorage.setItem("username", username);
localStorage.setItem("first_name", tokens.first_name ?? "");
localStorage.setItem("last_name", tokens.last_name ?? "");
setTokens(tokens);

  const privateKey = localStorage.getItem(
    `private_key:${username}`
  );

  if (privateKey) {
    localStorage.setItem("private_key", privateKey);
  } else {
    localStorage.removeItem("private_key");
  }
}

export function getFullName(): string {
  const firstName = localStorage.getItem("first_name") ?? "";
  const lastName = localStorage.getItem("last_name") ?? "";

  return `${firstName} ${lastName}`.trim() || getUsername() || "";
}

export function savePrivateKey(
  username: string,
  privateKey: string
): void {
  localStorage.setItem(
    `private_key:${username}`,
    privateKey
  );

  if (getUsername() === username) {
    localStorage.setItem("private_key", privateKey);
  }
}

export function getPrivateKey(): string | null {
  const username = getUsername();

  if (!username) return null;

  return localStorage.getItem(`private_key:${username}`);
}

export function getPendingMessages<T = unknown>(
  username: string
): T[] {
  const value = localStorage.getItem(
    `pending_messages:${username}`
  );

  if (!value) return [];

  try {
    const parsed = JSON.parse(value);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function savePendingMessages<T>(
  username: string,
  messages: T[]
): void {
  localStorage.setItem(
    `pending_messages:${username}`,
    JSON.stringify(messages)
  );
}

export function clearSession(): void {
  localStorage.removeItem("username");
  localStorage.removeItem("first_name");
  localStorage.removeItem("last_name");
  localStorage.removeItem("access_token");
  localStorage.removeItem("refresh_token");
  localStorage.removeItem("private_key");

  clearSharedKeys();
}

export function logout(): void {
  clearSession();
  window.location.replace("/login");
}
