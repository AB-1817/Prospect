/** Who is signed in. Nothing in the app renders until this is known. */

import {
  createContext,
  useContext,
  useEffect,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import {
  api,
  chooseRole,
  signIn,
  signOut,
  whenExpired,
  whoAmI,
  type Role,
  type User,
} from "./api";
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
      setNote("Your session has ended. Choose a role again to continue.");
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
      <Door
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

interface RoleOffer {
  role: Role;
  title: string;
  can: string;
  cannot: string;
}

interface Doorway {
  enabled: boolean;
  warning: string;
  roles: RoleOffer[];
}

/**
 * The front door.
 *
 * Three roles, no password: this is a demonstration, and the point of the
 * screen is that the system knows which role is acting, not that it has
 * authenticated a person. The warning says so rather than leaving a viewer
 * to assume otherwise, and the password form is still there for an
 * installation that switches the roles off.
 */
function Door({ note, onDone }: { note: string; onDone: (user: User) => void }) {
  const [offer, setOffer] = useState<Doorway | null>(null);
  const [confirming, setConfirming] = useState<RoleOffer | null>(null);
  const [withPassword, setWithPassword] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .get<Doorway>("/api/auth/roles")
      .then((body) => {
        setOffer(body);
        if (!body.enabled) setWithPassword(true);
      })
      .catch(() => setWithPassword(true));
  }, []);

  async function enter(role: Role) {
    setBusy(true);
    setError("");
    try {
      onDone(await chooseRole(role));
    } catch (cause) {
      setError((cause as Error).message);
      setBusy(false);
    }
  }

  if (withPassword)
    return (
      <Password
        note={note}
        onDone={onDone}
        onBack={offer?.enabled ? () => setWithPassword(false) : undefined}
      />
    );

  return (
    <div className="mx-auto max-w-3xl px-6 py-16">
      <h1 className="text-2xl font-semibold text-ink">Prospect</h1>
      <p className="mt-2 max-w-xl text-sm text-slate-600">
        An IPO appraisal is assembled here, not decided here. Who are you?
      </p>
      {(error || note) && (
        <div className="mt-4">
          <ErrorNote error={error || note} />
        </div>
      )}

      {!offer ? (
        <Spinner />
      ) : confirming ? (
        <div className="mt-8 rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
          <h2 className="text-lg font-semibold text-ink">
            Continue as the {confirming.title.toLowerCase()}?
          </h2>
          <p className="mt-2 text-sm text-slate-600">{confirming.can}</p>
          <p className="mt-1 text-sm text-assumed">
            <span className="font-medium">Cannot: </span>
            {confirming.cannot}
          </p>
          <p className="mt-3 text-[11px] text-slate-500">
            Everything you do from here is recorded against the{" "}
            {confirming.role} account and appears in the audit trail.
          </p>
          <div className="mt-5 flex gap-2">
            <Button
              variant="primary"
              onClick={() => enter(confirming.role)}
              disabled={busy}
            >
              {busy ? "Entering…" : `Yes, continue as ${confirming.title}`}
            </Button>
            <Button variant="quiet" onClick={() => setConfirming(null)}>
              Choose a different role
            </Button>
          </div>
        </div>
      ) : (
        <ul className="mt-8 space-y-3">
          {offer.roles.map((role) => (
            <li key={role.role}>
              <button
                onClick={() => setConfirming(role)}
                className="block w-full rounded-lg border border-slate-200 bg-white px-5 py-4 text-left shadow-sm transition hover:border-ink hover:bg-slate-50"
              >
                <span className="text-base font-semibold text-ink">
                  {role.title}
                </span>
                <span className="mt-1 block text-xs text-slate-600">
                  {role.can}
                </span>
                <span className="mt-0.5 block text-xs text-slate-500">
                  <span className="font-medium text-assumed">Cannot: </span>
                  {role.cannot}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {offer?.enabled && (
        <p className="mt-6 max-w-2xl text-[11px] text-slate-500">
          {offer.warning}{" "}
          <button
            onClick={() => setWithPassword(true)}
            className="underline underline-offset-2 hover:text-ink"
          >
            Sign in with a username instead
          </button>
          .
        </p>
      )}
    </div>
  );
}

function Password({
  note,
  onDone,
  onBack,
}: {
  note: string;
  onDone: (user: User) => void;
  onBack?: () => void;
}) {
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
      <div className="mt-5 flex gap-2">
        <Button type="submit" variant="primary" disabled={busy || !username || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </Button>
        {onBack && (
          <Button variant="quiet" onClick={onBack}>
            Back to choosing a role
          </Button>
        )}
      </div>
    </form>
  );
}
