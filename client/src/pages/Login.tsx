import { Link, useNavigate } from "react-router-dom";
import { AuthForm } from "../components/AuthForm";
import { postJson } from "../lib/api";
import { saveSession } from "../lib/storage";

const FIELDS = [
  { name: "username", label: "Username", autoComplete: "username" },
  { name: "password", label: "Password", type: "password", autoComplete: "current-password" },
];

export default function Login() {
  const navigate = useNavigate();

  async function login({ username, password }: Record<string, string>) {
    const name = username.trim();
    if (!name || !password) return "Enter your username and password.";
    const res = await postJson("/api/auth/login", { username: name, password });
    if (res.status === 401) return "Incorrect username or password.";
    if (!res.ok) return "Login failed. Please try again.";
    saveSession(name, await res.json());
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
