/** Who is signed in. Nothing in the app renders until this is known. */

import {
  createContext,
  useContext,
  useEffect,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import { signIn, signOut, whenExpired, whoAmI, type User } from "./api";
import { Button, ErrorNote, Spinner } from "../components/primitives";

const Session = createContext<{ user: User; leave: () => void } | null>(null);

export function useSession() {
  const value = useContext(Session);
  if (!value) throw new Error("useSession outside a signed-in screen");
  return value;
}

/** May this person prepare a case: correct, resolve, sign off, draft? */
export function useCanReview() {
  return useSession().user.role !== "analyst";
}

export function SignedIn({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [note, setNote] = useState("");

  useEffect(() => {
    whenExpired(() => {
      setNote("Your session has ended. Sign in again to continue.");
      setUser(null);
    });
    whoAmI()
      .then(setUser)
      .catch((cause) => {
        setNote((cause as Error).message);
        setUser(null);
      });
  }, []);

  if (user === undefined) return <Spinner label="Checking your session" />;
  if (user === null)
    return (
      <Login
        note={note}
        onDone={(next) => {
          setNote("");
          setUser(next);
        }}
      />
    );
  return (
    <Session.Provider
      value={{ user, leave: () => void signOut().finally(() => setUser(null)) }}
    >
      {children}
    </Session.Provider>
  );
}

function Login({ note, onDone }: { note: string; onDone: (user: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      onDone(await signIn(username.trim(), password));
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const field = "mt-1 w-full rounded border border-slate-300 px-3 py-1.5 text-sm";
  return (
    <form onSubmit={submit} className="mx-auto max-w-sm px-6 py-24">
      <h1 className="text-2xl font-semibold text-ink">Prospect</h1>
      <p className="mt-2 text-sm text-slate-600">
        Every decision is recorded against the account that made it.
      </p>
      {(error || note) && (
        <div className="mt-4">
          <ErrorNote error={error || note} />
        </div>
      )}
      <label className="mt-6 block text-xs text-slate-600">
        Username
        <input
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          autoComplete="username"
          autoFocus
          className={field}
        />
      </label>
      <label className="mt-3 block text-xs text-slate-600">
        Password
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
          className={field}
        />
      </label>
      <div className="mt-5">
        <Button type="submit" variant="primary" disabled={busy || !username || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </Button>
      </div>
    </form>
  );
}
