import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type ComponentType } from "react";
import { api } from "../api/client";
import { CheckIcon, ClockIcon, PlusIcon, RingIcon, XIcon } from "../components/icons";
import { QuarantineButton } from "../components/QuarantineButton";
import { type MachineState, machineState } from "../machines";
import { machinesKey, useHealth, useMachines } from "../queries";
import { ago } from "../sessions";
import { DEFAULT_STALE_AFTER_S } from "../systemStatus";

// One pill per state, icon + word, so the state never rests on colour alone.
const STATE_PILLS: Record<MachineState, { tone: string; Icon: ComponentType }> = {
  reporting: { tone: "pill-done", Icon: CheckIcon },
  stale: { tone: "pill-waiting", Icon: ClockIcon },
  "no report yet": { tone: "pill-idle", Icon: RingIcon },
  revoked: { tone: "pill-error", Icon: XIcon },
};

function MachineStatePill({ state }: { state: MachineState }) {
  const { tone, Icon } = STATE_PILLS[state];
  return (
    <span className={`pill ${tone}`}>
      <Icon />
      {state}
    </span>
  );
}

export function MachinesView() {
  const queryClient = useQueryClient();
  const query = useMachines();
  const machines = query.data ?? [];
  const staleAfter = useHealth().data?.stale_after_seconds ?? DEFAULT_STALE_AFTER_S;
  const now = Date.now();
  const [confirming, setConfirming] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [baseUrl, setBaseUrl] = useState("");

  const enroll = useMutation({
    mutationFn: (baseUrl: string) => api.enroll(baseUrl),
    onMutate: () => setCopied(false),
  });
  const revokeMachine = useMutation({
    mutationFn: api.revoke,
    // The machine list changed on the server: mark it stale and re-read it.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: machinesKey }),
  });
  const enrollment = enroll.data;
  const error = query.error ?? enroll.error ?? revokeMachine.error;

  function copy(text: string) {
    // The Clipboard API needs a secure context (HTTPS or localhost); on plain
    // http the command is still there to select by hand.
    navigator.clipboard?.writeText(text).then(
      () => setCopied(true),
      () => undefined,
    );
  }

  function revoke(machineId: string) {
    setConfirming(null);
    revokeMachine.mutate(machineId);
  }

  return (
    <section className="page">
      {error && <p role="alert">{error.message}</p>}

      <div className="card form-last">
        <div className="card-header">
          <h2 className="card-title">Add a machine</h2>
        </div>
        <label>
          Address the machine reaches Beacon at (optional)
          <input
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="http://192.0.2.10:8000"
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
          />
        </label>
        <p className="hint">
          Empty: the address Beacon is configured with, or this panel's. Set it when the machine
          cannot resolve or trust that name, for example an IP address.
        </p>
        <div className="card-footer">
          <button
            type="button"
            className="btn-primary"
            disabled={enroll.isPending}
            onClick={() => enroll.mutate(baseUrl.trim())}
          >
            <PlusIcon />
            Add machine
          </button>
        </div>
      </div>

      {enrollment && (
        <div className="card enrollment">
          <div className="card-header">
            <h2 className="card-title">Install command</h2>
            <span className="kicker">One-time</span>
          </div>
          <p>
            Run this on the new machine (needs <code>curl</code> and <code>python3</code>). It works
            once, until {new Date(enrollment.expires_at).toLocaleTimeString()}.
          </p>
          <pre>
            <code>{enrollment.command}</code>
          </pre>
          <div className="actions">
            <button type="button" className="btn-sm" onClick={() => copy(enrollment.command)}>
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
          <p className="hint">
            To report under another name than the hostname, append{" "}
            <code>--machine NAME</code>. To report omp sessions as well (Claude Code is always
            set up), append <code>--omp</code>. If the machine's Python is 3.13 or newer and Beacon uses a
            private CA, put <code>BEACON_TLS_ALLOW_LEGACY_CA=1</code> before <code>sh</code>.
          </p>
        </div>
      )}

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Machines</h2>
          {machines.length > 0 && <span className="kicker">{machines.length} enrolled</span>}
        </div>
        {query.isPending ? (
          <p className="empty">Loading…</p>
        ) : query.error ? null : machines.length === 0 ? (
          <p className="empty">
            No enrolled machines. Machines set up with the shared ingest secret report without
            enrolling and are not listed here.
          </p>
        ) : (
          <div className="table-wrap">
            <table className="stack">
              <thead>
                <tr>
                  <th>Machine</th>
                  <th>State</th>
                  <th>Enrolled</th>
                  <th>Last report</th>
                  <th>
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {machines.map((m) => (
                  <tr key={m.machine_id} className={m.revoked_at ? "stale" : undefined}>
                    <td className="head">
                      <div className="cell-title">{m.name}</div>
                      <div className="meta mono">{m.hostname ?? "—"}</div>
                    </td>
                    <td className="corner">
                      <MachineStatePill state={machineState(m, staleAfter, now)} />
                    </td>
                    <td className="minor" data-label="Enrolled">
                      <time dateTime={m.enrolled_at}>{ago(m.enrolled_at)} ago</time>
                    </td>
                    <td className="inline" data-label="Last report">
                      {m.last_seen_at ? (
                        <time dateTime={m.last_seen_at}>{ago(m.last_seen_at)} ago</time>
                      ) : (
                        "never"
                      )}
                    </td>
                    <td className="full">
                      <div className="actions row-actions">
                        <QuarantineButton kind="machine" id={m.machine_id} label={m.name} />
                        {m.revoked_at ? null : confirming === m.machine_id ? (
                          <>
                            <button
                              type="button"
                              className="btn-danger btn-sm confirm"
                              onClick={() => revoke(m.machine_id)}
                            >
                              Revoke {m.name}
                            </button>
                            <button
                              type="button"
                              className="btn-ghost btn-sm"
                              onClick={() => setConfirming(null)}
                            >
                              Cancel
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            className="btn-danger btn-sm"
                            onClick={() => setConfirming(m.machine_id)}
                          >
                            Revoke
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
