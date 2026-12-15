import { useEffect, useState } from "react";
import type { EnrollmentCreated } from "../../api/client";
import { enrollmentPhase, useEnrollment } from "../../machines";
import { useIsMobile } from "../../useIsMobile";
import { formatCountdown } from "../shell/clock";
import { PageError } from "../shell/PageError";
import { Button, CopyField, FullscreenModal, Skeleton, StatusPill, StepItem, TextField } from "../ui";
import { RefreshIcon } from "../icons";

/** The current time, re-read every second while the window is open (for the countdown). */
function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

const OPTIONS: { flag: string; text: string }[] = [
  { flag: "--machine NAME", text: "Report under another name than the hostname" },
  { flag: "--omp", text: "Report omp sessions as well (Claude Code is always set up)" },
  {
    flag: "BEACON_TLS_ALLOW_LEGACY_CA=1",
    text: "Put before sh when the machine runs Python 3.13+ and Beacon uses a private CA",
  },
];

function Aside() {
  const phone = useIsMobile();
  const cards = (
    <>
      <section className="mach-side-card">
        <h2>What the new machine can do</h2>
        <ul>
          <li>
            <b>Report</b> its sessions through Claude Code hooks (and omp with <code>--omp</code>)
          </li>
          <li>
            <b>Run the agent</b>, so Beacon can start and stop sessions there; turn that off per machine with its
            switch
          </li>
          <li>
            <b>Stop at once</b> when you revoke it: its token is no longer accepted
          </li>
        </ul>
      </section>
      <section className="mach-side-card">
        <h2>Lost the command?</h2>
        <p>
          Close this window and add the machine again: the unused token simply expires. A machine you no longer
          trust: Revoke it on its card.
        </p>
      </section>
    </>
  );
  // On a phone the two cards fold into one row, so the command stays above the fold.
  return phone ? (
    <details className="mach-more">
      <summary>What the new machine can do</summary>
      <div className="mach-more-body">{cards}</div>
    </details>
  ) : (
    cards
  );
}

type Props = {
  /** The command that was made, once it has been. */
  enrollment: EnrollmentCreated | undefined;
  /** The address it was made for ("" is the default one). */
  requestedFor: string | undefined;
  pending: boolean;
  error: Error | null;
  /** Make a command (again) for this address; "" means Beacon's own. */
  onRequest: (address: string) => void;
  onClose: () => void;
};

/**
 * Add machine, in two steps: run a one-time command on the machine, then wait for its first report.
 * The address the machine reaches Beacon at is folded into step 1; changing it makes a new command
 * (the old token simply expires). The window polls the enrollment, so step 2 completes by itself.
 * The caller makes the first command when it opens the window and drops it when it closes.
 */
export function AddMachineModal({ enrollment, requestedFor, pending, error, onRequest, onClose }: Props) {
  const phone = useIsMobile();
  const now = useNow();
  const status = useEnrollment(enrollment?.enrollment_id);
  // The address field shows what the command was made for until the person types.
  const [draft, setDraft] = useState<string | null>(null);

  const phase = enrollment ? enrollmentPhase(status.data, enrollment.expires_at, now) : "waiting";
  const machineName = status.data?.machine?.name;
  const until = enrollment ? clock(enrollment.expires_at) : "";
  // A typed address the server turned down: said under the field, where it can be fixed.
  const refused = error !== null && !pending && !enrollment && !!requestedFor;
  const wanted = (draft ?? enrollment?.base_url ?? "").trim();

  // A new command when the person has finished editing the address and it is not what the current
  // command was made for. Never per keystroke: every command is a token on the server.
  function commit() {
    if (draft !== null && wanted !== requestedFor) onRequest(wanted);
  }

  const subtitle = {
    waiting: phone ? `Step 1 of 2 · until ${until}` : `Step 1 of 2 · the install command works once, until ${until}`,
    registered: `Step 2 of 2 · ${machineName ?? "the machine"} ran the command`,
    reported: `${machineName ?? "The machine"} is reporting`,
    expired: "The install command has expired",
  }[phase];

  const step1 = phase === "waiting" || phase === "expired" ? "active" : "done";
  const step2 = phase === "reported" ? "done" : phase === "registered" ? "active" : "todo";

  return (
    <FullscreenModal
      open
      title="Add machine"
      subtitle={enrollment ? subtitle : "Making the install command"}
      onCancel={onClose}
      primary={{ label: "Done", variant: "secondary", onClick: onClose }}
      hideCancel
      aside={<Aside />}
    >
      <ol className="mach-steps">
        <StepItem
          number={1}
          state={step1}
          title="Run this command"
          detail="On the new machine, as the user who runs your agents. Needs curl and python3. The machine appears in the list as “no report yet” as soon as the command runs."
        >
          <form
            className="mach-address"
            onSubmit={(event) => {
              event.preventDefault();
              commit();
            }}
          >
            <TextField
              label="Address the machine reaches Beacon at (optional)"
              value={draft ?? enrollment?.base_url ?? ""}
              onChange={setDraft}
              onBlur={commit}
              hint="Empty: the address Beacon is configured with. Set it when the machine cannot resolve or trust that name; changing it makes a new command."
              error={refused ? error.message : undefined}
              placeholder="https://beacon.example"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
            />
          </form>
          {pending && <Skeleton kind="row" announce label="Making a new install command" />}
          {error && !pending && !enrollment && !requestedFor && (
            <PageError title="Could not make an install command" error={error} onRetry={() => onRequest(wanted)} />
          )}
          {enrollment && !pending && (
            <>
              <CopyField
                label="Install command · one-time"
                value={enrollment.command}
                copyLabel="Copy command"
                prominent
                hint={`Works once, until ${until}. It is shown only now: copy it before you close this window.`}
              />
              <p className="mach-kicker">Options · append to the command</p>
              <dl className="mach-options">
                {OPTIONS.map((option) => (
                  <div key={option.flag} className="mach-option">
                    <dt>
                      <code>{option.flag}</code>
                    </dt>
                    <dd>{option.text}</dd>
                  </div>
                ))}
              </dl>
            </>
          )}
        </StepItem>
        <StepItem
          number={2}
          state={step2}
          last
          title="Wait for the first report"
          detail={
            phase === "registered"
              ? `${machineName ?? "The machine"} ran the command. This step completes with its first report.`
              : "This step completes with the machine's first report. You can close this window; the command keeps working until it expires."
          }
        >
          {enrollment && (
            <div className="mach-wait">
              {/* Polite: the step's outcome is announced when it changes; the countdown is not. */}
              <span role="status" className="mach-wait-status">
                {phase === "reported" ? (
                  <StatusPill tone="done" label={`${machineName ?? "machine"} reported`} />
                ) : phase === "expired" ? (
                  <StatusPill tone="idle" label="command expired" />
                ) : (
                  <StatusPill tone="working" label="waiting for the first report" />
                )}
              </span>
              {(phase === "waiting" || phase === "registered") && (
                <span>expires in {formatCountdown((Date.parse(enrollment.expires_at) - now) / 1000)}</span>
              )}
              {phase === "expired" && (
                <Button size={phone ? "lg" : "sm"} icon={<RefreshIcon />} onClick={() => onRequest(wanted)}>
                  Make a new command
                </Button>
              )}
            </div>
          )}
        </StepItem>
      </ol>
    </FullscreenModal>
  );
}
