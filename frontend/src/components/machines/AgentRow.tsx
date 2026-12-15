import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, type MachineSummary } from "../../api/client";
import { agentLine } from "../../machines";
import { machinesKey } from "../../queries";
import { useIsMobile } from "../../useIsMobile";
import { Lamp, Switch } from "../ui";

/**
 * A machine's Beacon agent inside its card: a lamp and the state in words (connected, offline,
 * not installed), one line of detail, and the switch "Beacon may start sessions". The switch takes
 * effect at once (`PATCH /api/machines/{id}/agent`); the agent's own sessions keep running when it
 * goes off, Beacon just starts no more.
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

  return (
    <div className="mach-agent" data-tone={line.tone}>
      <Lamp tone={line.tone} halo hollow={line.tone === "idle"} />
      <div className="mach-agent-text">
        <span className="mach-agent-label">{line.label}</span>
        <span className="mach-agent-detail">{line.detail}</span>
      </div>
      {line.switchable && (
        <div className="mach-agent-end">
          <Switch
            checked={enabled}
            disabled={toggle.isPending}
            size={phone ? "lg" : "md"}
            aria-label={`Beacon may start sessions on ${machine.name}`}
            onChange={(next) => toggle.mutate(next)}
          >
            Beacon may start sessions
          </Switch>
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
