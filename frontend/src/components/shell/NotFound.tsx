import { useLocation, useNavigate } from "react-router";
import { useIsMobile } from "../../useIsMobile";
import { ChevronLeftIcon, PulseIcon, SearchIcon } from "../icons";
import { Button, Card, EmptyState, LinkButton } from "../ui";

/**
 * The page for a path the panel has no route for, inside the shell, with no page lit in the
 * navigation. It names the path and offers the way out: Sessions, and Back when there is a
 * previous page of the panel to go back to (a link opened in a new tab has none).
 */
export function NotFound() {
  const { pathname, key } = useLocation();
  const navigate = useNavigate();
  const mobile = useIsMobile();
  return (
    <Card>
      <EmptyState
        title="This page does not exist"
        icon={<SearchIcon />}
        actions={
          <>
            <LinkButton to="/sessions" variant="primary" size={mobile ? "lg" : "md"} block={mobile} icon={<PulseIcon />}>
              Go to Sessions
            </LinkButton>
            {key !== "default" && (
              <Button variant="ghost" size={mobile ? "lg" : "md"} icon={<ChevronLeftIcon />} onClick={() => navigate(-1)}>
                Back
              </Button>
            )}
          </>
        }
      >
        There is no page at <code>{pathname}</code>. The link may be old or mistyped: pick a page in the{" "}
        {mobile ? "bar below" : "sidebar"}, or go to Sessions.
      </EmptyState>
    </Card>
  );
}
