import { useState, type ReactNode } from "react";
// From their files, not the folder index (see LoginView): the gate screens are shown before the
// panel is downloaded.
import { Button } from "../ui/Button";
import { CopyField } from "../ui/CopyField";
import { Lamp } from "../ui/Lamp";
import { StatusPill } from "../ui/StatusPill";
import { BeaconMark, RefreshIcon } from "../icons";
import { useAutoRetry } from "./autoRetry";
import { failureLine } from "./failure";
import { GateCard } from "./GateCard";

/** The request the panel makes before it knows anything: is anyone logged in, is login set up. */
const ME_REQUEST = { method: "GET", path: "/api/auth/me" };

/**
 * A screen outside the shell: centred on the ground, with one card and, when it is known, the
 * server's version under it (`/api/health` is public, so it is known before anyone logs in).
 */
export function GateScreen({ children, version }: { children: ReactNode; version?: string }) {
  return (
    <main className="gate-screen">
      {children}
      {version && <p className="gate-version">Beacon {version}</p>}
    </main>
  );
}

/** Before the first answer: the mark and one line, instead of a bare "Loading…". */
export function CheckingGate() {
  return (
    <GateScreen>
      <div className="gate-checking" role="status">
        <span className="gate-mark">
          <BeaconMark />
        </span>
        <span className="gate-checking-text">
          <b>Beacon</b>
          <span className="gate-checking-line">
            <Lamp tone="working" pulse />
            Checking your login
          </span>
        </span>
      </div>
    </GateScreen>
  );
}

/**
 * Login is not set up (`BEACON_PANEL_PASSWORD_HASH` and `BEACON_SECRET_KEY` are empty): the panel
 * fails closed. The two variables, the command that makes each value, the restart, and Check
 * again, which asks the server once more without reloading the page.
 */
export function NotConfiguredGate({
  onCheckAgain,
  version,
}: {
  onCheckAgain: () => Promise<void>;
  version?: string;
}) {
  const [state, setState] = useState<"idle" | "checking" | "still">("idle");
  async function checkAgain() {
    setState("checking");
    await onCheckAgain();
    // Only reached while the panel is still locked: a configured server replaces this screen.
    setState("still");
  }
  return (
    <GateScreen version={version}>
      <GateCard
        wide
        title="Finish the setup"
        body="The panel stays locked until login is configured. Set these two variables in the server's .env (the command under each makes its value), then restart."
        status={<StatusPill tone="waiting" label="locked" />}
        actions={
          <>
            <Button variant="primary" size="lg" icon={<RefreshIcon />} loading={state === "checking"} onClick={checkAgain}>
              Check again
            </Button>
            {/* Present from the start, so the answer to Check again is announced when it is written. */}
            <p className="gate-note" role="status">
              {state === "still" ? "Still locked: the server has not picked up both values yet." : ""}
            </p>
          </>
        }
        foot={
          <>
            Beacon fails closed: without both values nobody can log in. Every variable is described in{" "}
            <code>.env.example</code>.
          </>
        }
      >
        <CopyField
          label="1 · Password hash"
          value="BEACON_PANEL_PASSWORD_HASH"
          hint="$ docker compose run --rm app beacon-hash-password"
          hintStyle="code"
        />
        <CopyField label="2 · Cookie signing key" value="BEACON_SECRET_KEY" hint="$ openssl rand -hex 32" hintStyle="code" />
        <CopyField label="3 · Restart" value="docker compose up -d" />
      </GateCard>
    </GateScreen>
  );
}

/**
 * The server does not answer: what still works, the raw error to copy into an issue, and the
 * automatic retry (2 s, 4 s, 8 s, 16 s, then every 30 s) with Retry now. `failures` is how many
 * tries have failed in a row and `failedAt` when the last one did.
 */
export function UnreachableGate({
  error,
  failures,
  failedAt,
  onRetry,
  version,
}: {
  error: unknown;
  failures: number;
  failedAt: number;
  onRetry: () => Promise<void>;
  /** The last version the server reported, if it ever did. */
  version?: string;
}) {
  const [retrying, setRetrying] = useState(false);
  async function retry() {
    // One try at a time: the timer and the button must not start two.
    if (retrying) return;
    setRetrying(true);
    try {
      await onRetry();
    } finally {
      setRetrying(false);
    }
  }
  const { secondsLeft, secondsSince } = useAutoRetry(failures, failedAt, retry);

  return (
    <GateScreen version={version}>
      <GateCard
        wide
        title="Can't reach Beacon"
        body="The panel loaded, but the server behind it does not answer. Your sessions keep working on their machines; the panel catches up when the server is back."
        bodyRole="alert"
        status={<StatusPill tone="error" label="unreachable" />}
        actions={
          <Button variant="primary" size="lg" icon={<RefreshIcon />} loading={retrying} onClick={retry}>
            Retry now
          </Button>
        }
        foot={
          <>
            On the server: <code>docker compose ps</code> shows whether <code>app</code> runs,{" "}
            <code>docker compose logs app</code> why it stopped.
          </>
        }
      >
        <CopyField
          label="What the panel saw"
          value={failureLine(error, ME_REQUEST)}
          hint="Copy it into an issue or a chat with the agent that runs the server."
        />
        <p className="gate-retry">
          <RefreshIcon />
          <span>
            {retrying ? (
              "Trying again now…"
            ) : (
              <>
                Trying again by itself in <b>{secondsLeft}&nbsp;s</b>
              </>
            )}{" "}
            · attempt <b>{failures}</b> · last try <b>{secondsSince}&nbsp;s</b> ago
          </span>
        </p>
      </GateCard>
    </GateScreen>
  );
}
