import type { AnchorHTMLAttributes, Ref } from "react";
import { Link, type LinkProps } from "react-router";
import { Content, type Look, type Naming } from "./Button";
import { cx } from "./tones";

// Apart from Button because it needs the router: the login and gate screens use Button and are
// shown before the panel (and its router) is downloaded.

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
