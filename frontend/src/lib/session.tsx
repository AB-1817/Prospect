/** Who is signed in. Nothing in the app renders until this is known. */

import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import {
  api,
  chooseRole,
  signOut,
  whenExpired,
  whoAmI,
  type Role,
  type User,
} from "./api";
import { Button, ErrorNote, Icon, ProspectMark, Spinner } from "../components/primitives";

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
      <Door note={note} onDone={(next) => { setNote(""); setUser(next); }} />
    );
  return (
    <Session.Provider value={{ user, leave: () => void signOut().finally(() => setUser(null)) }}>
      {children}
    </Session.Provider>
  );
}

interface RoleOffer { role: Role; title: string; can: string; cannot: string; }
interface Doorway { enabled: boolean; warning: string; roles: RoleOffer[]; }

const FALLBACK_ROLES: RoleOffer[] = [
  {
    role: "analyst",
    title: "Analyst",
    can: "Read the case, the lineage and the audit trail.",
    cannot: "Correct a figure, resolve a conflict, or see the bank's confidential exposure position.",
  },
  {
    role: "reviewer",
    title: "Reviewer",
    can: "Correct figures against the page, resolve conflicts, sign off open items and generate a draft.",
    cannot: "Approve the release they prepared.",
  },
  {
    role: "approver",
    title: "Approver",
    can: "Approve a final release, once every blocking item is closed on the same evidence.",
    cannot: "Approve a case they helped prepare.",
  },
];

function Door({ note, onDone }: { note: string; onDone: (user: User) => void }) {
  const [offer, setOffer] = useState<Doorway | null>(null);
  const [confirming, setConfirming] = useState<RoleOffer | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.get<Doorway>("/api/auth/roles")
      .then(setOffer)
      .catch(() => setOffer({
        enabled: true,
        warning: "Anyone may choose this role: no password was asked for. Actions are recorded against the demonstration account for the role.",
        roles: FALLBACK_ROLES,
      }));
  }, []);

  async function enter(role: Role) {
    setBusy(true);
    setError("");
    try { onDone(await chooseRole(role)); }
    catch (cause) { setError((cause as Error).message); setBusy(false); }
  }

  return (
    <div className="mx-auto max-w-3xl px-6 py-16">
      <div className="flex items-center gap-2.5 text-ink">
        <ProspectMark className="size-9" />
        <div>
          <span className="block text-xl font-bold leading-none tracking-tight">PROSPECT</span>
          <span className="block text-[10px] font-bold tracking-wide text-granite">IPO INTELLIGENCE PLATFORM</span>
        </div>
      </div>
      <p className="mt-4 max-w-xl text-sm text-granite">
        An IPO appraisal is assembled here, not decided here. Who are you?
      </p>
      {(error || note) && <div className="mt-4"><ErrorNote error={error || note} /></div>}

      {!offer ? (
        <Spinner />
      ) : confirming ? (
        <div className="mt-8 animate-slide-up card p-6">
          <h2 className="text-lg font-semibold text-ink">
            Continue as the {confirming.title.toLowerCase()}?
          </h2>
          <p className="mt-2 text-sm text-granite">{confirming.can}</p>
          <p className="mt-1 text-sm text-assumed">
            <span className="font-semibold">Cannot: </span>{confirming.cannot}
          </p>
          <p className="mt-3 text-[11px] text-taupe">
            Everything you do from here is recorded against the {confirming.role} account and appears in the audit trail.
          </p>
          <div className="mt-5 flex gap-2">
            <Button variant="primary" onClick={() => enter(confirming.role)} disabled={busy}>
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
                className="group block w-full rounded-control border border-ink-10 bg-paper px-5 py-4 text-left shadow-sm transition hover:border-clay hover:bg-wash"
              >
                <span className="flex items-center gap-2 text-base font-semibold text-ink">
                  <Icon name="person" className="size-4 text-clay" />
                  {role.title}
                </span>
                <span className="mt-1 block text-xs text-granite">{role.can}</span>
                <span className="mt-0.5 block text-xs text-taupe">
                  <span className="font-semibold text-assumed">Cannot: </span>{role.cannot}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {offer?.enabled && (
        <p className="mt-6 max-w-2xl text-[11px] text-taupe">{offer.warning}</p>
      )}
    </div>
  );
}
