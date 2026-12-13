import { Link, useNavigate } from "react-router-dom";
import { AuthForm } from "../components/AuthForm";
import { postJson } from "../lib/api";
import { generateKeyPair, encryptPrivateKey } from "../lib/crypto";
import { savePrivateKey, saveSession } from "../lib/storage";

const FIELDS = [
  { name: "first_name", label: "First name" },
  { name: "last_name", label: "Last name" },
  { name: "username", label: "Username", autoComplete: "username" },
  { name: "password", label: "Password", type: "password", autoComplete: "new-password" },
  { name: "confirm", label: "Confirm password", type: "password", autoComplete: "new-password" },
];

export default function SignUp() {
  const navigate = useNavigate();

  async function signUp(v: Record<string, string>) {
    const [username, first_name, last_name] = [v.username, v.first_name, v.last_name].map((s) => s.trim());
    if (!username || !first_name || !last_name || !v.password) return "Please complete all fields.";
    if (v.password.length < 8) return "Password must contain at least 8 characters.";
    if (v.password !== v.confirm) return "Passwords do not match.";

    // Only a password-encrypted backup of the private key leaves this device.
    const { privateKey, publicKey } = generateKeyPair();
    const res = await postJson("/api/auth/signup", {
      username,
      first_name,
      last_name,
      password: v.password,
      public_key: publicKey,
      encrypted_private_key: await encryptPrivateKey(privateKey, v.password),
    });
    if (res.status === 409) return "Username already exists.";
    if (!res.ok) return "Registration failed. Check your details.";

    savePrivateKey(username, privateKey);
    saveSession(username, await res.json());
    navigate("/chats", { replace: true });
    return null;
  }

  return (
    <AuthForm
      title="Sign Up"
      fields={FIELDS}
      submitLabel="Sign Up"
      busyLabel="Creating account..."
      onSubmit={signUp}
      footer={
        <>
          Already have an account? <Link to="/login">Login</Link>
        </>
      }
    />
  );
}
