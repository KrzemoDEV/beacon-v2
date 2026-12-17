import { useMutation } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { useMachines } from "../../queries";
import { promptRequired, startTargets, TOOL_LABEL, type StartTool } from "../../sessionStart";
import { Button, Callout, ResponsiveOverlay, Select, TextArea, type OverlayTriggerProps } from "../ui";

/**
 * "Start session" on a project: pick a machine whose agent can start one, the tool (Claude Code or
 * OMP) and, optionally, a first prompt. The folder is never asked for: the server uses the one the
 * machine reported for this project. The answer is "queued": the session shows up on the board once
 * the agent has started it, so the dialog says that and stays for a refusal.
 */
export function StartSessionDialog({
  slug,
  trigger,
}: {
  slug: string;
  trigger: (props: OverlayTriggerProps) => ReactNode;
}) {
  return (
    <ResponsiveOverlay title="Start a session" width={420} trigger={trigger}>
      {() => <StartForm slug={slug} />}
    </ResponsiveOverlay>
  );
}

function StartForm({ slug }: { slug: string }) {
  const machines = useMachines().data ?? [];
  const targets = startTargets(machines);
  const [chosen, setChosen] = useState<string | null>(null);
  const [toolChoice, setToolChoice] = useState<StartTool | null>(null);
  const [prompt, setPrompt] = useState("");

  const target = targets.find((t) => t.name === chosen) ?? targets[0];
  const tool = target && toolChoice && target.tools.includes(toolChoice) ? toolChoice : target?.tools[0];
  const machine = machines.find((m) => m.name === target?.name);
  const needsPrompt = tool !== undefined && promptRequired(machine, tool);
  const text = prompt.trim();

  const start = useMutation({
    mutationFn: () =>
      api.startProjectSession(slug, { machine: target!.name, tool: tool!, prompt: text === "" ? null : text }),
  });

  if (!target || !tool) {
    return (
      <Callout tone="waiting" title="No machine can start a session">
        A machine needs a connected agent that is switched on. See Machines.
      </Callout>
    );
  }
  if (start.isSuccess) {
    return (
      <Callout tone="done" title="Queued">
        {TOOL_LABEL[tool]} starts on {target.name} in this project&rsquo;s folder; the session appears on the board when it runs.
      </Callout>
    );
  }
  return (
    <form
      className="proj-start"
      onSubmit={(event) => {
        event.preventDefault();
        if (!start.isPending && (!needsPrompt || text !== "")) start.mutate();
      }}
    >
      <Select
        label="Machine"
        value={target.name}
        onChange={setChosen}
        options={targets.map((t) => ({ value: t.name, label: t.name }))}
        block
        stacked
      />
      <Select
        label="Tool"
        value={tool}
        onChange={(value) => setToolChoice(value as StartTool)}
        options={target.tools.map((t) => ({ value: t, label: TOOL_LABEL[t] }))}
        block
        stacked
      />
      <TextArea
        label="First prompt"
        value={prompt}
        onChange={setPrompt}
        maxLength={10000}
        hint={needsPrompt ? "Required: this agent has no terminal, so Claude Code runs the prompt headless." : "Optional. Without one the session opens and waits."}
      />
      <Button type="submit" loading={start.isPending} disabled={needsPrompt && text === ""}>
        Start {TOOL_LABEL[tool]}
      </Button>
      {start.error && (
        <p role="alert" className="proj-error">
          {start.error.message}
        </p>
      )}
    </form>
  );
}
