import type { ReactNode } from "react";
import { cx, type Tone } from "./tones";

/** A tinted square holding one icon: marks a section or a kind in its hue. Decorative (`aria-hidden`). */
export function IconChip({
  tone = "sessions",
  size = "md",
  children,
}: {
  tone?: Tone;
  size?: "sm" | "md" | "lg";
  children: ReactNode;
}) {
  return (
    <span className={cx("ui-iconchip", "ui-hue")} data-tone={tone} data-size={size} aria-hidden="true">
      {children}
    </span>
  );
}
