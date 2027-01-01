import { Lamp } from "./Lamp";
import type { StatusTone } from "./tones";

/**
 * A status as a lamp plus its word, for every session status, task status and PR
 * state. The word is the label (for a status tone it defaults to the tone's name: `working`);
 * the lamp is only the colour, so the status never rests on colour alone. `accent` ("needs
 * you") and `stale` (a hollow lamp) are not statuses with a word of their own: they need a label.
 *
 * `size="sm"` is the 20 px pill for a crowded row (the "2 waiting" of a conversation list); the
 * default is the 24 px of the design. `solid` fills the pill with its hue: for the one status of a
 * list that must be seen first ("your turn", until you acknowledge it).
 */
type PillProps = { tone: StatusTone; label?: string } | { tone: "accent" | "stale"; label: string };

export function StatusPill({
  tone,
  label = tone,
  size = "md",
  solid = false,
}: PillProps & { size?: "md" | "sm"; solid?: boolean }) {
  return (
    <span className="ui-pill ui-hue" data-tone={tone} data-size={size} data-solid={solid || undefined}>
      <Lamp tone={tone} halo />
      {label}
    </span>
  );
}
