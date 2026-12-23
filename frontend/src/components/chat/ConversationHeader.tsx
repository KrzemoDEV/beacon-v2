import { type FormEvent, type ReactNode, useState } from "react";
import { useNavigate } from "react-router";
import type { AiStatus, ConversationDetail } from "../../api/chat";
import { shortId, useArchiveConversation, useRenameConversation } from "../../chat";
import { ago } from "../../sessions";
import { useNow } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { MoreIcon, PencilIcon } from "../icons";
import { BackLink, Button, ResponsiveOverlay, StatusPill, TextField } from "../ui";

/**
 * The top of the conversation: its title, when it started, Rename and the ⋯ menu (Archive).
 * A phone has the way back to the list above the title, and the model picker and whether the
 * endpoint answers in a row under it (`picker`; on a desktop the picker is in the composer). While a
 * turn is open the line under the title says that it does not need this page.
 */
export function ConversationHeader({
  id,
  conversation,
  ai,
  picker,
  working,
}: {
  id: string | undefined;
  conversation: ConversationDetail | undefined;
  ai: AiStatus | undefined;
  picker: ReactNode;
  /** A turn is open. */
  working: boolean;
}) {
  const mobile = useIsMobile();
  const now = useNow(30_000);
  const title = conversation?.title ?? (id ? "…" : "New conversation");
  const actions = id && conversation && <ConversationActions conversation={conversation} mobile={mobile} />;

  return (
    <header className="chat-head">
      {mobile && (
        <BackLink to="/chat">Conversations</BackLink>
      )}
      <div className="chat-head-main">
        <div className="chat-head-title">
          <h2>{title}</h2>
          <p className="chat-head-meta">
            {working ? (
              `Runs on the server: you can close this ${mobile ? "page" : "tab"}`
            ) : (
              <>
                {conversation ? (
                  <>
                    Started <time dateTime={conversation.created_at}>{ago(conversation.created_at, now)} ago</time>
                    {" · "}
                    <span className="chat-head-id" title={conversation.conversation_id}>
                      {shortId(conversation.conversation_id)}
                    </span>
                    {" · "}
                  </>
                ) : null}
                It proposes, you decide
                {!id && " · the first message names the conversation"}
              </>
            )}
          </p>
        </div>
        {!mobile && actions}
      </div>
      {mobile && (
        <div className="chat-head-row">
          {picker}
          {ai?.configured && ai.reachable === true && <StatusPill tone="done" label="reachable" />}
          {ai?.configured && ai.reachable === false && <StatusPill tone="error" label="offline" />}
          <span className="chat-head-spacer" />
          {actions}
        </div>
      )}
    </header>
  );
}

/** Rename (its own button on a desktop, in the ⋯ sheet on a phone) and Archive, confirmed. */
function ConversationActions({
  conversation,
  mobile,
}: {
  conversation: ConversationDetail;
  mobile: boolean;
}) {
  return (
    <div className="chat-head-actions">
      {!mobile && (
        <ResponsiveOverlay
          title="Rename conversation"
          align="end"
          trigger={(props) => (
            <Button {...props} variant="ghost" icon={<PencilIcon />}>
              Rename
            </Button>
          )}
        >
          {({ close }) => <RenameForm conversation={conversation} onDone={close} />}
        </ResponsiveOverlay>
      )}
      <ResponsiveOverlay
        title="Conversation"
        align="end"
        trigger={(props) => (
          <Button
            {...props}
            variant="ghost"
            size={mobile ? "lg" : "md"}
            iconOnly
            aria-label="More actions"
            icon={<MoreIcon />}
          />
        )}
      >
        {({ close }) => (
          <div className="chat-menu">
            {mobile && <RenameForm conversation={conversation} onDone={close} />}
            <ArchivePanel conversation={conversation} onCancel={close} />
          </div>
        )}
      </ResponsiveOverlay>
    </div>
  );
}

function RenameForm({ conversation, onDone }: { conversation: ConversationDetail; onDone: () => void }) {
  const mobile = useIsMobile();
  const rename = useRenameConversation(conversation.conversation_id);
  const [title, setTitle] = useState(conversation.title);
  const changed = title.trim() !== "" && title.trim() !== conversation.title;

  function save(event: FormEvent) {
    event.preventDefault();
    if (!changed) return;
    rename.mutate(title.trim(), { onSuccess: onDone });
  }

  return (
    <form className="chat-rename" onSubmit={save}>
      <TextField
        label="Title"
        value={title}
        onChange={setTitle}
        maxLength={200}
        error={rename.error?.message}
        data-autofocus
      />
      <Button
        type="submit"
        variant="primary"
        size={mobile ? "lg" : "md"}
        loading={rename.isPending}
        disabled={!changed}
      >
        Save title
      </Button>
    </form>
  );
}

/** Archiving leaves the list; it changes nothing that already ran, so the confirmation says what stays. */
function ArchivePanel({ conversation, onCancel }: { conversation: ConversationDetail; onCancel: () => void }) {
  const size = useIsMobile() ? "lg" : "md";
  const navigate = useNavigate();
  const archive = useArchiveConversation(conversation.conversation_id);
  return (
    <div className="chat-archive">
      <p>
        Archive this conversation? It leaves the list. The proposals it made, and what they did,
        stay in the audit log.
      </p>
      {archive.error && <p role="alert">{archive.error.message}</p>}
      <div className="chat-archive-actions">
        <Button
          variant="destructive"
          size={size}
          loading={archive.isPending}
          onClick={() => archive.mutate(undefined, { onSuccess: () => void navigate("/chat", { state: { archived: true } }) })}
        >
          Archive conversation
        </Button>
        <Button variant="ghost" size={size} onClick={onCancel}>
          Keep it
        </Button>
      </div>
    </div>
  );
}
