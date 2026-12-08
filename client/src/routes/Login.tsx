import { FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiFetch } from "../lib/api";
import { saveSession } from "../lib/storage";
import "./styles/login.css";

export function Login() {
  const navigate = useNavigate();

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(
    event: FormEvent<HTMLFormElement>
  ) {
    event.preventDefault();
    setError(null);

    const trimmedUsername = username.trim();

    if (!trimmedUsername || !password) {
      setError("Enter your username and password.");
      return;
    }

    setLoading(true);

    try {
      const response = await apiFetch("/api/auth/login", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          username: trimmedUsername,
          password,
        }),
      });

      if (response.status === 401) {
        setError("Incorrect username or password.");
        return;
      }

      if (!response.ok) {
        setError("Login failed. Please try again.");
        return;
      }

      const tokens = await response.json();

      saveSession(trimmedUsername, tokens);

      navigate("/chats", { replace: true });
    } catch {
      setError("Unable to connect to the server.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="login-page">
      <section className="login-panel">
        <h1>Login</h1>

        <form
          className="login-form"
          onSubmit={handleSubmit}
        >
          <label
            className="login-label"
            htmlFor="login-username"
          >
            Username
          </label>

          <input
            id="login-username"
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

          <label
            className="login-label"
            htmlFor="login-password"
          >
            Password
          </label>

          <input
            id="login-password"
            className="login-input"
            type="password"
            placeholder="Password"
            autoComplete="current-password"
            value={password}
            onChange={(event) =>
              setPassword(event.target.value)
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
            {loading ? "Logging in..." : "Login"}
          </button>

          <p>
            Don't have an account?{" "}
            <Link to="/signup">Sign up</Link>
          </p>
        </form>
      </section>
    </main>
  );
}