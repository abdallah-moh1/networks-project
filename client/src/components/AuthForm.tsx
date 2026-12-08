import { useState, type FormEvent, type ReactNode } from "react";
import "../styles/auth.css";

export interface Field {
  name: string;
  label: string;
  type?: string;
  autoComplete?: string;
}

interface Props {
  title: string;
  fields: Field[];
  submitLabel: string;
  busyLabel: string;
  // Returns an error message to show, or null on success.
  onSubmit: (values: Record<string, string>) => Promise<string | null>;
  footer: ReactNode;
}

// Shared form for Login and Sign up. Inputs are uncontrolled (read once on
// submit), so typing doesn't re-render the page.
export function AuthForm({ title, fields, submitLabel, busyLabel, onSubmit, footer }: Props) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const values = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
    setError(null);
    setBusy(true);
    try {
      setError(await onSubmit(values));
    } catch {
      setError("Unable to connect to the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login-page">
      <section className="login-panel">
        <h1>{title}</h1>
        <form className="login-form" onSubmit={handleSubmit}>
          {fields.map(({ name, label, type = "text", autoComplete }) => (
            <div key={name}>
              <label className="login-label" htmlFor={`auth-${name}`}>
                {label}
              </label>
              <input
                id={`auth-${name}`}
                name={name}
                className="login-input"
                type={type}
                placeholder={label}
                autoComplete={autoComplete}
                required
              />
            </div>
          ))}
          {error && (
            <p className="login-error" role="alert">
              {error}
            </p>
          )}
          <button className="login-submit" type="submit" disabled={busy}>
            {busy ? busyLabel : submitLabel}
          </button>
          <p>{footer}</p>
        </form>
      </section>
    </main>
  );
}
