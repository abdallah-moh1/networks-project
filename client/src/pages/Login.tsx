import { Link, useNavigate } from "react-router-dom";
import { AuthForm } from "../components/AuthForm";
import { postJson } from "../lib/api";
import { saveSession, savePrivateKey } from "../lib/storage";
import { encryptPrivateKey, matchesPublicKey, recoverPrivateKey } from "../lib/crypto";

const FIELDS = [
  { name: "username", label: "Username", autoComplete: "username" },
  { name: "password", label: "Password", type: "password", autoComplete: "current-password" },
];

export default function Login() {
  const navigate = useNavigate();

  async function login({ username, password }: Record<string, string>) {
    const name = username.trim();
    if (!name || !password) return "Enter your username and password.";
    const localKey = localStorage.getItem(`private_key:${name}`);
    const res = await postJson("/api/auth/login", { username: name, password });
    if (res.status === 401) return "Incorrect username or password.";
    if (!res.ok) return "Login failed. Please try again.";
    let tokens = await res.json();

    try {
      const hasValidLocalKey = Boolean(
        localKey && matchesPublicKey(localKey, tokens.public_key),
      );

      if (!tokens.encrypted_private_key && hasValidLocalKey) {
        const backup = await encryptPrivateKey(localKey!, password);
        const migration = await postJson("/api/auth/login", {
          username: name,
          password,
          encrypted_private_key: backup,
        });

        if (!migration.ok) return "Could not back up your encryption key.";
        tokens = await migration.json();
      } else if (tokens.encrypted_private_key && !hasValidLocalKey) {
        const privateKey = await recoverPrivateKey(
          tokens.encrypted_private_key,
          password,
          tokens.public_key,
        );
        savePrivateKey(name, privateKey);
      } else if (!hasValidLocalKey) {
        return "Log in on your original device first to back up your encryption key.";
      }
    } catch {
      return "Could not recover your encryption key.";
    }

    saveSession(name, tokens);
    navigate("/chats", { replace: true });
    return null;
  }

  return (
    <AuthForm
      title="Login"
      fields={FIELDS}
      submitLabel="Login"
      busyLabel="Logging in..."
      onSubmit={login}
      footer={
        <>
          Don't have an account? <Link to="/signup">Sign up</Link>
        </>
      }
    />
  );
}
