import { useEffect, useId, useState, type FormEvent } from "react";
import { api, ApiError } from "../api/client";
import { formatCountdown } from "../components/shell/clock";
import { GateCard } from "../components/shell/GateCard";
import { GateScreen } from "../components/shell/GateScreen";
import { ClockIcon } from "../components/icons";
// From their files, not the folder index: the index reaches every primitive (and the router), and
// this screen is shown before the panel is downloaded.
import { Button } from "../components/ui/Button";
import { Callout } from "../components/ui/Callout";
import { useNow } from "../tasks";

/** How long to wait when the server refused too many attempts but did not say for how long. */
const LOCKOUT_FALLBACK_S = 60;

/**
 * The button while logins are paused: it counts down to the moment the server will answer again
 * and tells its parent when that is. The count changes every second but is not a live region:
 * the pause is announced once when it starts (the callout) and once when it ends (the parent).
 */
function LockedButton({ until, onExpired }: { until: number; onExpired: () => void }) {
  const now = useNow();
  const secondsLeft = Math.ceil((until - now) / 1_000);
  const expired = secondsLeft <= 0;
  useEffect(() => {
    if (expired) onExpired();
  }, [expired, onExpired]);
  return (
    <Button type="submit" variant="secondary" size="lg" icon={<ClockIcon />} disabled>
      Try again in {formatCountdown(secondsLeft)}
    </Button>
  );
}

/** The login screen: one password. `onLoggedIn` runs once the server has set the cookie. */
export function LoginView({ onLoggedIn, version }: { onLoggedIn: () => void; version?: string }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  // When the server will accept logins again (a `Date.now()` value), while it refuses them.
  const [lockedUntil, setLockedUntil] = useState<number | null>(null);
  const [lockoutEnded, setLockoutEnded] = useState(false);

  const inputId = useId();
  const errorId = useId();
  const capsId = useId();

  async function submit(event: FormEvent) {
    event.preventDefault();
    // A second Enter while the first request runs must not send a second login.
    if (busy) return;
    setBusy(true);
    setError(null);
    setLockoutEnded(false);
    try {
      await api.login(password);
      onLoggedIn();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setError("Wrong password. Check Caps Lock and try again.");
      } else if (err instanceof ApiError && err.status === 429) {
        setLockedUntil(Date.now() + (err.retryAfter ?? LOCKOUT_FALLBACK_S) * 1_000);
      } else {
        setError(err instanceof Error ? err.message : String(err));
      }
      setBusy(false);
    }
  }

  function unlock() {
    setLockedUntil(null);
    setLockoutEnded(true);
  }

  const describedBy = [error ? errorId : null, capsLock ? capsId : null].filter(Boolean).join(" ");

  return (
    <GateScreen version={version}>
      <GateCard
        as="form"
        onSubmit={submit}
        busy={busy}
        title="Log in"
        body="One password guards this panel."
        actions={
          <>
            {lockedUntil !== null ? (
              <LockedButton until={lockedUntil} onExpired={unlock} />
            ) : (
              <Button type="submit" variant="primary" size="lg" loading={busy} disabled={password === ""}>
                Log in
              </Button>
            )}
            <span className="gate-keyhint">
              <kbd>Enter</kbd> logs in
            </span>
            {/* Present from the start, so the end of the pause is announced when it is written. */}
            <span className="visually-hidden" role="status">
              {lockoutEnded ? "You can try again now." : ""}
            </span>
          </>
        }
        foot={
          <>
            Forgot it? Make a new hash with <code>beacon-hash-password</code>, put it in{" "}
            <code>BEACON_PANEL_PASSWORD_HASH</code> and restart.
          </>
        }
      >
        {lockedUntil !== null && (
          <Callout tone="waiting" title="Too many failed attempts" icon={<ClockIcon />} alert>
            Logins from this address are paused. The button unlocks when the timer runs out.
          </Callout>
        )}
        <div className="gate-field">
          <label htmlFor={inputId} className="gate-label">
            Password
          </label>
          <input
            id={inputId}
            className="gate-input"
            type="password"
            autoComplete="current-password"
            // The password is the only field on the page, so focusing it on mount is what the user expects.
            // eslint-disable-next-line jsx-a11y/no-autofocus
            autoFocus
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            // Caps Lock is a state of the keyboard, read from the key events that pass.
            onKeyDown={(e) => setCapsLock(e.getModifierState("CapsLock"))}
            onKeyUp={(e) => setCapsLock(e.getModifierState("CapsLock"))}
            onBlur={() => setCapsLock(false)}
            aria-invalid={error ? true : undefined}
            aria-describedby={describedBy || undefined}
          />
          {error && (
            <p id={errorId} role="alert" className="gate-error">
              {error}
            </p>
          )}
          {capsLock && (
            <p id={capsId} className="gate-hint">
              Caps Lock is on.
            </p>
          )}
        </div>
      </GateCard>
    </GateScreen>
  );
}
