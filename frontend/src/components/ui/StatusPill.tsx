import { Lamp } from "./Lamp";
import type { StatusTone } from "./tones";

/**
 * A status as a lamp plus its word, for every session status, task status and PR
 * state. The word is the label (for a status tone it defaults to the tone's name: `working`);
 * the lamp is only the colour, so the status never rests on colour alone. `accent` ("needs
 * you") and `stale` (a hollow lamp) are not statuses with a word of their own: they need a label.
 */
type PillProps = { tone: StatusTone; label?: string } | { tone: "accent" | "stale"; label: string };

export function StatusPill({ tone, label = tone }: PillProps) {
  return (
    <span className="ui-pill ui-hue" data-tone={tone}>
      <Lamp tone={tone} halo />
      {label}
    </span>
  );
}
