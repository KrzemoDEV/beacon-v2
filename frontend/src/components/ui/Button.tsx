import type { AnchorHTMLAttributes, ButtonHTMLAttributes, MouseEvent, ReactNode, Ref } from "react";
import { Link, type LinkProps } from "react-router";
import { cx } from "./tones";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "link" | "danger" | "destructive";
export type ButtonSize = "xs" | "sm" | "md" | "lg";

/**
 * What each variant is for (guide):
 * - primary: the one recommended action of a card, in the signal yellow (Ack, New task);
 * - secondary: outlined, the ordinary button (the default here);
 * - ghost: quiet (Copy ID, Log out);
 * - link: text in the signal colour with no box, underlined on hover and focus: the "Show the whole
 *   answer" under a clamped text. It is a control that reads as a link, not a recommended action,
 *   so it does not count against the one-yellow-button rule. Pass `size="lg"` on a phone (44 px);
 * - danger: quiet red text for a reversible or minor negative (Reject, Discard);
 * - destructive: a red button that confirms a consequential action inside a popover,
 *   sheet or modal that says what will happen (Revoke, Overwrite). Never yellow.
 *
 * A control sizes itself from `size` and nothing else (`lg` is the 44 px target for a phone):
 * the phone's own min-height rule of styles/mobile.css leaves `ui-` controls out. `xs` is the 24 px
 * icon button for a dense row (the "+" in a diff's gutter); on a phone it keeps a 44 px hit area
 * around it, so a rows' worth of them are still tappable.
 */
type Look = {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** A leading icon (an `aria-hidden` icon component). */
  icon?: ReactNode;
  /**
   * `round`: a circle (the phone composer's Send). For an icon-only button: with a label the
   * pill-shaped end would crowd it, so the shape is only drawn when `iconOnly`.
   */
  shape?: "square" | "round";
  /** Fill the width of the container (a sheet's footer, a phone's card): one button, edge to edge. */
  block?: boolean;
};

/** With `iconOnly` only the icon is drawn, so the name must be given: a button nobody can name is unusable. */
type Naming =
  | { iconOnly: true; "aria-label": string; children?: never }
  | { iconOnly?: false; "aria-label"?: string; children?: ReactNode };

function Content({ icon, children }: { icon?: ReactNode; children?: ReactNode }) {
  return (
    <>
      {icon && <span className="ui-button-icon">{icon}</span>}
      {children}
    </>
  );
}

type ButtonProps = Look &
  Naming &
  Omit<ButtonHTMLAttributes<HTMLButtonElement>, "type" | "children" | "aria-label"> & {
    type?: "button" | "submit";
    ref?: Ref<HTMLButtonElement>;
    /**
     * A request is running: `aria-busy` is set, clicks (and a form's submit) are ignored and a
     * spinner replaces the icon. It is `aria-disabled`, not `disabled`, so focus stays where it
     * was. Keep the label: it says what is happening.
     *
     * A caller's own `aria-disabled` works the same way: the button is unavailable, ignores clicks
     * and stays focusable, so what `aria-describedby` says about *why* can still be reached (a
     * native `disabled` button cannot be focused). Use it when the reason matters.
     */
    loading?: boolean;
  };

/** Every button of the panel. */
export function Button({
  variant = "secondary",
  size = "md",
  icon,
  loading = false,
  iconOnly = false,
  shape = "square",
  block = false,
  type = "button",
  className,
  children,
  onClick,
  "aria-disabled": ariaDisabled,
  ...rest
}: ButtonProps) {
  const unavailable = loading || ariaDisabled === true || ariaDisabled === "true";
  function click(event: MouseEvent<HTMLButtonElement>) {
    if (unavailable) {
      // Also stops the form's submit, which a click on a submit button would start.
      event.preventDefault();
      return;
    }
    onClick?.(event);
  }
  return (
    <button
      {...rest}
      type={type}
      className={cx("ui-button", className)}
      data-variant={variant}
      data-size={size}
      data-icon-only={iconOnly || undefined}
      data-shape={iconOnly && shape === "round" ? "round" : undefined}
      data-block={block || undefined}
      aria-busy={loading || undefined}
      aria-disabled={unavailable || ariaDisabled}
      onClick={click}
    >
      <Content icon={loading ? <span className="ui-spinner" aria-hidden="true" /> : icon}>{children}</Content>
    </button>
  );
}

type LinkButtonProps = Look &
  Naming &
  (
    | ({ to: LinkProps["to"]; href?: never } & Omit<LinkProps, "className" | "children" | "to" | "aria-label">)
    | ({ href: string; to?: never } & Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "className" | "children" | "href" | "aria-label">)
  ) & { className?: string; ref?: Ref<HTMLAnchorElement> };

/**
 * A link that looks like a `Button` (Open session, Open the task): navigation is a link, not a
 * button. `to` is a route of the panel; `href` is an address outside it (a pull request), which
 * opens with `rel="noreferrer"`: the other site learns nothing about this one.
 */
export function LinkButton({
  variant = "secondary",
  size = "md",
  icon,
  iconOnly = false,
  shape = "square",
  block = false,
  className,
  children,
  ...rest
}: LinkButtonProps) {
  const shared = {
    className: cx("ui-button", className),
    "data-variant": variant,
    "data-size": size,
    "data-icon-only": iconOnly || undefined,
    "data-shape": iconOnly && shape === "round" ? "round" : undefined,
    "data-block": block || undefined,
  };
  if (rest.href !== undefined) {
    return (
      <a {...rest} {...shared} rel="noreferrer">
        <Content icon={icon}>{children}</Content>
      </a>
    );
  }
  return (
    <Link {...rest} {...shared}>
      <Content icon={icon}>{children}</Content>
    </Link>
  );
}
