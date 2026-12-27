import { useEffect, useId, useRef } from "react";
import { Link, useLocation } from "react-router";
import type { Conversation } from "../../api/chat";
import { groupConversations, listAge, openTurnLine, useConversations } from "../../chat";
import { useNow } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { PlusIcon } from "../icons";
import { EmptyState, LinkButton, Skeleton, StatusPill } from "../ui";
import { PageError } from "../shell";

/**
 * The conversations, newest first in "Today" and "Earlier", each with its title (two lines), the
 * model when it is not the default, its age, and "N waiting" when a proposal waits for you. One that
 * is answering, waits in line, or has finished while you were elsewhere (`ready`) says so.
 * On a desktop it is the left column and has its own New; the phone's New is in its top bar.
 */
export function ConversationList({
  current,
  defaultModel,
  ready,
}: {
  current: string | undefined;
  defaultModel: string | null | undefined;
  /** The conversations whose answer finished and was not opened yet. */
  ready: readonly string[];
}) {
  const list = useConversations();
  const headingId = useId();
  const mobile = useIsMobile();
  const now = new Date(useNow(30_000));
  const heading = useRef<HTMLHeadingElement>(null);
  // Archiving the open conversation lands here (its menu left with it): the focus goes to this
  // heading, so a keyboard or screen reader user starts at the list rather than at the page.
  const archived = (useLocation().state as { archived?: boolean } | null)?.archived === true;
  useEffect(() => {
    if (archived) heading.current?.focus();
  }, [archived]);

  return (
    <aside className="chat-list" aria-labelledby={headingId}>
      {/* The phone's heading is the page's own ("Chat"); the column's title is for the desktop. */}
      <div className="chat-list-head">
        <h2 id={headingId} ref={heading} tabIndex={-1} className={mobile ? "visually-hidden" : undefined}>
          Conversations
        </h2>
        {!mobile && (
          <LinkButton to="/chat/new" size="sm" icon={<PlusIcon />}>
            New
          </LinkButton>
        )}
      </div>
      {list.isPending && <Skeleton kind={mobile ? "card" : "row"} count={4} label="Loading conversations" />}
      {list.error && (
        // A short title: the column is narrow and the primitive's title is one line high.
        <PageError title="List not loaded" error={list.error} onRetry={() => void list.refetch()}>
          The conversations could not be read. Starting a new one still works.
        </PageError>
      )}
      {list.data?.length === 0 && (
        <EmptyState size="sm" title="No conversations yet">
          Ask the orchestrator something to start one.
        </EmptyState>
      )}
      {list.data?.length ? (
        <div className="chat-list-groups">
          {groupConversations(list.data, now).map((group) => (
            <section key={group.label} aria-label={group.label}>
              <h3 className="chat-list-group">{group.label}</h3>
              <ul className="chat-list-items">
                {group.items.map((c) => (
                  <li key={c.conversation_id}>
                    <ConversationItem
                      conversation={c}
                      current={c.conversation_id === current}
                      defaultModel={defaultModel}
                      ready={ready.includes(c.conversation_id)}
                      now={now}
                    />
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      ) : null}
    </aside>
  );
}

function ConversationItem({
  conversation: c,
  current,
  defaultModel,
  ready,
  now,
}: {
  conversation: Conversation;
  current: boolean;
  defaultModel: string | null | undefined;
  ready: boolean;
  now: Date;
}) {
  // The model is only worth a line when it is not the one every conversation gets.
  const model = c.model && c.model !== defaultModel ? c.model : "default model";
  const turn = c.open_turn;
  const meta = turn ? openTurnLine(turn, now.getTime()) : ready ? "finished while you were away" : model;
  return (
    <Link
      to={`/chat/${encodeURIComponent(c.conversation_id)}`}
      className="chat-item"
      aria-current={current ? "page" : undefined}
    >
      <span className="chat-item-text">
        <span className="chat-item-title">{c.title}</span>
        <span className="chat-item-meta">{meta}</span>
      </span>
      <span className="chat-item-end">
        <time className="chat-item-age" dateTime={c.updated_at}>
          {listAge(c.updated_at, now)}
        </time>
        {turn && (
          <StatusPill
            tone={turn.status === "queued" ? "idle" : "working"}
            size="sm"
            label={turn.status === "queued" ? "queued" : "answering"}
          />
        )}
        {!turn && ready && <StatusPill tone="done" size="sm" label="answer ready" />}
        {c.pending_proposals > 0 && <StatusPill tone="accent" size="sm" label={`${c.pending_proposals} waiting`} />}
      </span>
    </Link>
  );
}
