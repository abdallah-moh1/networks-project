import { FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiFetch } from "../lib/api";
import { generateKeyPair } from "../lib/crypto";
import {
  savePrivateKey,
  saveSession,
} from "../lib/storage";
import "./styles/login.css";

export function SignUp() {
  const navigate = useNavigate();

  const [username, setUsername] = useState("");
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] =
    useState("");

  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(
    event: FormEvent<HTMLFormElement>
  ) {
    event.preventDefault();
    setError(null);

    const trimmedUsername = username.trim();

    if (
      !trimmedUsername ||
      !firstName.trim() ||
      !lastName.trim() ||
      !password
    ) {
      setError("Please complete all fields.");
      return;
    }

    if (password.length < 8) {
      setError("Password must contain at least 8 characters.");
      return;
    }

    if (password !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }

    setLoading(true);

    try {
      const { privateKey, publicKey } = generateKeyPair();

      const response = await apiFetch("/api/auth/signup", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          username: trimmedUsername,
          first_name: firstName.trim(),
          last_name: lastName.trim(),
          password,
          public_key: publicKey,
        }),
      });

      if (response.status === 409) {
        setError("Username already exists.");
        return;
      }

      if (!response.ok) {
        setError("Registration failed. Check your details.");
        return;
      }

      const tokens = await response.json();

      savePrivateKey(trimmedUsername, privateKey);
      saveSession(trimmedUsername, tokens);

      navigate("/chats", { replace: true });
    } catch {
      setError("Unable to complete registration.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="login-page">
      <section className="login-panel">
        <h1>Sign Up</h1>

        <form
          className="login-form"
          onSubmit={handleSubmit}
        >
          <label className="login-label">
            First name
          </label>

          <input
            className="login-input"
            type="text"
            placeholder="First name"
            value={firstName}
            onChange={(event) =>
              setFirstName(event.target.value)
            }
            required
          />

          <label className="login-label">
            Last name
          </label>

          <input
            className="login-input"
            type="text"
            placeholder="Last name"
            value={lastName}
            onChange={(event) =>
              setLastName(event.target.value)
            }
            required
          />

          <label className="login-label">
            Username
          </label>

          <input
            className="login-input"
            type="text"
            placeholder="Username"
            autoComplete="username"
            value={username}
            onChange={(event) =>
              setUsername(event.target.value)
            }
            required
          />

          <label className="login-label">
            Password
          </label>

          <input
            className="login-input"
            type="password"
            placeholder="Password"
            autoComplete="new-password"
            value={password}
            onChange={(event) =>
              setPassword(event.target.value)
            }
            required
          />

          <label className="login-label">
            Confirm password
          </label>

          <input
            className="login-input"
            type="password"
            placeholder="Confirm password"
            autoComplete="new-password"
            value={confirmPassword}
            onChange={(event) =>
              setConfirmPassword(event.target.value)
            }
            required
          />

          {error && (
            <p className="login-error" role="alert">
              {error}
            </p>
          )}

          <button
            className="login-submit"
            type="submit"
            disabled={loading}
          >
            {loading ? "Creating account..." : "Sign Up"}
          </button>

          <p>
            Already have an account?{" "}
            <Link to="/login">Login</Link>
          </p>
        </form>
      </section>
    </main>
  );
}