import { useIsMobile } from "../../useIsMobile";

/** "1 proposal waits for you · Let a session use a tool · Jump to it": on top of a long conversation. */
export function PendingBar({
  count,
  title,
  onJump,
}: {
  count: number;
  /** What the first of them would do. */
  title: string | null;
  onJump: () => void;
}) {
  const mobile = useIsMobile();
  return (
    <div className="chat-pending-bar">
      <p>
        <strong>
          {count} {count === 1 ? "proposal waits" : "proposals wait"} for you
        </strong>
        {/* The phone's bar has room for the count and the button only (as in the frame). */}
        {title && !mobile && <span className="chat-pending-title"> · {title}</span>}
      </p>
      <button type="button" className="chat-pending-jump" onClick={onJump}>
        Jump to it
      </button>
    </div>
  );
}
