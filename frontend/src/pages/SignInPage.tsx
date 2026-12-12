import { useId, useState, type FormEvent } from "react";
import { useAuth } from "../auth/AuthContext";
import { SEEDED_TENANT, SEEDED_USERS } from "../auth/seededUsers";

export function SignInPage({ notice }: { notice?: string }) {
  const { signIn } = useAuth();
  const id = useId();
  const [email, setEmail] = useState(SEEDED_USERS[0].email);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (pending) return;
    setPending(true);
    setError(null);
    const err = await signIn(SEEDED_TENANT, email);
    if (err) {
      setError(err);
      setPending(false);
    }
  }

  return (
    <main id="main" className="signin">
      <form className="card signin-card" onSubmit={submit} aria-labelledby={`${id}-title`}>
        <h1 id={`${id}-title`}>Sign in to IntakeFlow</h1>
        <p className="muted">
          Local development sign-in for seeded fictional users. It works only when the API runs with{" "}
          <code>AUTH_MODE=local</code> and is not a production mechanism.
        </p>
        {notice && (
          <div role="status" className="notice">
            {notice}
          </div>
        )}
        <fieldset disabled={pending}>
          <legend>Seeded demo user (tenant {SEEDED_TENANT})</legend>
          {SEEDED_USERS.map((u) => (
            <label key={u.email} className="radio-row">
              <input type="radio" name="user" value={u.email} checked={email === u.email} onChange={() => setEmail(u.email)} />
              <span>
                <strong>{u.name}</strong> <span className="muted">· {u.role}</span>
                <br />
                <span className="muted small">{u.email}</span>
              </span>
            </label>
          ))}
        </fieldset>
        {error && (
          <div role="alert" className="alert">
            {error}
          </div>
        )}
        <button type="submit" className="btn-primary" disabled={pending}>
          {pending ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}
