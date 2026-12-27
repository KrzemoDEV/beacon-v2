import { useConversations } from "../../chat";
import { useIsMobile } from "../../useIsMobile";
import { ChatIcon } from "../icons";
import { Callout, LinkButton } from "../ui";

/**
 * "Answer ready", on any page: the latest answer that finished while its conversation was not on
 * screen, with a link to it. `ready` is not empty, the latest last.
 *
 * Mount it inside a live region that is already on the page (the layout's `.app-live`): it is
 * announced, and does not take the focus.
 */
export function AnswerReadyNotice({ ready }: { ready: readonly string[] }) {
  const list = useConversations();
  const size = useIsMobile() ? "lg" : "md";
  const latest = ready.at(-1);
  // The frame carries ids only; wait for the title, so the notice is announced once and whole.
  if (latest === undefined || list.isPending) return null;
  const title = list.data?.find((c) => c.conversation_id === latest)?.title ?? "A conversation";
  const others = ready.length - 1;
  return (
    <div className="app-answer-ready">
      <Callout
        tone="done"
        title="Answer ready"
        icon={<ChatIcon />}
        extra={others > 0 && `${others} more ${others === 1 ? "answer is" : "answers are"} ready in Chat.`}
        actions={
          <LinkButton to={`/chat/${encodeURIComponent(latest)}`} size={size}>
            Open
          </LinkButton>
        }
      >
        <strong>{title}</strong>
      </Callout>
    </div>
  );
}
