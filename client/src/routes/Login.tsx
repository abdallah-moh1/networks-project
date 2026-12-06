import { FormEvent, useState } from "react";
import { useNavigate } from "react-router-dom";
import "./styles/login.css";

export function Login() {
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [error, setError] = useState<string | null>(null);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedUsername = username.trim();
    if (!trimmedUsername) {
      setError("Enter a username to continue.");
      return;
    }

    // TODO: Person 1: replace this temporary sign-in with real auth.
    window.localStorage.setItem("username", trimmedUsername);
    window.localStorage.setItem("access_token", trimmedUsername);
    navigate("/chats", { replace: true });
  }

  return (
    <main className="login-page">
      <section className="login-panel">
        <h1>Login</h1>
        <form className="login-form" onSubmit={handleSubmit}>
          <label className="login-label" htmlFor="login-username">
            Username
          </label>
          <input
            id="login-username"
            className="login-input"
            type="text"
            name="username"
            placeholder="Username"
            autoComplete="username"
            value={username}
            onChange={(event) => {
              setUsername(event.target.value);
              if (error) setError(null);
            }}
            required
          />
          {error && (
            <p className="login-error" role="alert">
              {error}
            </p>
          )}
          <button className="login-submit" type="submit">
            Login
          </button>
        </form>
      </section>
    </main>
  );
}
