import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, type MachineSummary } from "../../api/client";
import { agentLine } from "../../machines";
import { machinesKey } from "../../queries";
import { useIsMobile } from "../../useIsMobile";
import { Button, Lamp, ResponsiveOverlay, Switch } from "../ui";

/**
 * A machine's Beacon agent inside its card: a lamp and the state in words (connected, offline,
 * never connected), one line of detail, and the switch "Beacon may start sessions". The switch takes
 * effect at once (`PATCH /api/machines/{id}/agent`), except that allowing an agent which has never
 * connected asks first. The agent's own sessions keep running when it goes off, Beacon just starts
 * no more. Revoked machines have no card, so they have no switch.
 */
export function AgentRow({ machine, now }: { machine: MachineSummary; now: number }) {
  const queryClient = useQueryClient();
  const phone = useIsMobile();
  const line = agentLine(machine.agent, now);

  const toggle = useMutation({
    mutationFn: (enabled: boolean) => api.setAgentEnabled(machine.machine_id, enabled),
    // The list is re-read; the `agent` frame on the stream does the same for other tabs.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: machinesKey }),
  });
  // While the request runs the switch already shows what was asked for.
  const enabled = toggle.isPending ? toggle.variables : machine.agent.enabled;
  // Never connected and not yet allowed: the first time, say what an allowed agent may do.
  const asksFirst = machine.agent.state === "not_installed" && !enabled;
  const label = asksFirst ? "Allow an agent on this machine" : "Beacon may start sessions";

  return (
    <div className="mach-agent" data-tone={line.tone}>
      <Lamp tone={line.tone} halo hollow={line.tone === "idle"} />
      <div className="mach-agent-text">
        <span className="mach-agent-label">{line.label}</span>
        <span className="mach-agent-detail">{line.detail}</span>
      </div>
      {line.switchable && (
        <div className="mach-agent-end">
          {/* Always mounted, so the switch keeps its place (and focus) once it stops asking. */}
          <ResponsiveOverlay
            title={`Allow an agent on ${machine.name}?`}
            width={380}
            trigger={(props) => (
              <Switch
                checked={enabled}
                disabled={toggle.isPending}
                size={phone ? "lg" : "md"}
                aria-label={asksFirst ? `Allow an agent on ${machine.name}` : `Beacon may start sessions on ${machine.name}`}
                {...(asksFirst && {
                  "aria-haspopup": props["aria-haspopup"],
                  "aria-expanded": props["aria-expanded"],
                  "aria-controls": props["aria-controls"],
                })}
                onChange={(next, event) => (asksFirst ? props.onClick(event) : toggle.mutate(next))}
              >
                {label}
              </Switch>
            )}
          >
            {({ close }) => (
              <div className="mach-revoke">
                <p className="mach-revoke-text">
                  Beacon may then ask the agent on <b>{machine.name}</b> to list, start, type into and stop
                  sessions, and to end a session you archive. The agent checks each request itself: it starts
                  sessions only under its <code>allowed_roots</code> and accepts only the tool rules in its{" "}
                  <code>allowed_tools</code>. Switching this off later stops new starts; running sessions go on.
                </p>
                <p className="mach-revoke-text">
                  A waiting agent retries every 5 minutes. To connect now, run <code>beacon-agent reconnect</code>{" "}
                  on the machine.
                </p>
                <div className="mach-revoke-actions">
                  <Button
                    size={phone ? "lg" : "md"}
                    onClick={() => {
                      close();
                      toggle.mutate(true);
                    }}
                  >
                    Allow the agent
                  </Button>
                  <Button variant="ghost" size={phone ? "lg" : "md"} onClick={close}>
                    Cancel
                  </Button>
                </div>
              </div>
            )}
          </ResponsiveOverlay>
        </div>
      )}
      {toggle.error && (
        <p role="alert" className="mach-agent-error">
          {toggle.error.message}
        </p>
      )}
    </div>
  );
}
