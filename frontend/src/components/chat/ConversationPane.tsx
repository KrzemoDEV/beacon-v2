import { useRef, useState } from "react";
import { proposalState, useAiStatus, useConversation, useSetConversationModel } from "../../chat";
import { useNow } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { actionTitle } from "../ProposalCard";
import { PageError } from "../shell";
import { AlertIcon } from "../icons";
import { Callout, Skeleton } from "../ui";
import { ChatLog } from "./ChatLog";
import { Composer, type ComposerOff } from "./Composer";
import { ConversationHeader } from "./ConversationHeader";
import { EmptyChat } from "./EmptyChat";
import { ModelPicker } from "./ModelPicker";
import { OfflineCallout } from "./OfflineCallout";
import { PendingBar } from "./PendingBar";
import { useTurn } from "./useTurn";

/**
 * The right column of the chat (the whole screen on a phone): the header, what is wrong, the log,
 * the composer. `id` is `undefined` for a conversation that does not exist yet: the first message
 * creates it (with the model chosen so far) and the route moves to it, without remounting this, so
 * the first answer keeps streaming.
 */
export function ConversationPane({ id }: { id: string | undefined }) {
  const mobile = useIsMobile();
  const now = useNow(30_000);
  const ai = useAiStatus().data;
  const query = useConversation(id);
  const conversation = query.data;
  const setModel = useSetConversationModel(id ?? "");
  // The model chosen before the conversation exists; afterwards it is the conversation's own.
  const [startModel, setStartModel] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const scroll = useRef<HTMLDivElement>(null);

  const turn = useTurn({ id, conversation, model: startModel });
  const working = turn.phase !== null;

  // Another conversation starts with an empty box and the default model: a draft written for one
  // must not be sent to another. (State reset while rendering, guarded by a comparison, is React's
  // way to do it without an effect. The first message's own move to its new id is harmless: the
  // box was emptied when it was sent.)
  const [seenId, setSeenId] = useState(id);
  // The log is a new one for each conversation (its "show earlier" state starts over), but not at
  // the first message's move from "new" to its own id: that would remount the log in the middle of
  // the answer streaming into it.
  const [logKey, setLogKey] = useState(id ?? "new");
  if (seenId !== id) {
    setSeenId(id);
    if (seenId !== undefined) setLogKey(id ?? "new");
    setDraft("");
    setStartModel(null);
  }

  const shown = turn.messages;
  const proposals = conversation?.proposals ?? [];
  const modelValue = id ? (conversation?.model ?? null) : startModel;
  const modelName = modelValue ?? ai?.default_model ?? null;
  const loading = id !== undefined && query.isPending && !working;
  const offline = ai?.configured === true && ai.reachable === false;

  const off: ComposerOff | null = offline
    ? {
        placeholder: mobile
          ? "Sending is off: orchestrator offline"
          : "Sending is off while the orchestrator is offline",
        hint: "Check again, or wait: the box turns on once the endpoint answers",
      }
    : null;

  // A card past its time is shown as expired, so it is not one that waits.
  const waiting = proposals.filter((p) => proposalState(p, now) === "pending");
  function jumpToWaiting() {
    const card = scroll.current?.querySelector<HTMLElement>("[data-pending]");
    card?.focus();
    card?.scrollIntoView?.({ block: "center" });
  }

  function pick(model: string | null) {
    if (id) setModel.mutate(model);
    else setStartModel(model);
  }
  const picker = ai?.configured && (
    <ModelPicker
      ai={ai}
      value={modelValue}
      onChange={pick}
      disabled={working || setModel.isPending}
      size={mobile ? "lg" : "sm"}
    />
  );

  function suggest(prompt: string) {
    setDraft(prompt);
    input.current?.focus();
  }

  const empty =
    !loading &&
    !query.error &&
    shown.length === 0 &&
    proposals.length === 0 &&
    !turn.pendingText &&
    !working;
  return (
    <>
      <ConversationHeader id={id} conversation={conversation} ai={ai} picker={picker} working={working} />
      {(offline || turn.error || turn.stopError || setModel.error || (query.error && conversation)) && (
        <div className="chat-notices">
          {offline && ai && <OfflineCallout ai={ai} />}
          {/* A failed re-read does not blank what is already here: it says the screen may be old. */}
          {query.error && conversation && (
            <PageError
              tone="waiting"
              title="Could not refresh the conversation"
              error={query.error}
              onRetry={() => void query.refetch()}
            >
              What is shown may be out of date.
            </PageError>
          )}
          {turn.error && (
            <Callout tone="error" title="The orchestrator could not answer" icon={<AlertIcon />} alert>
              {turn.error}
            </Callout>
          )}
          {turn.stopError && (
            <Callout tone="error" title="The answer was not stopped" icon={<AlertIcon />} alert>
              {turn.stopError}
            </Callout>
          )}
          {setModel.error && (
            <Callout tone="error" title="The model was not changed" icon={<AlertIcon />} alert>
              {setModel.error.message}
            </Callout>
          )}
        </div>
      )}
      {waiting.length > 0 && (
        <PendingBar
          count={waiting.length}
          title={waiting[0] ? actionTitle(waiting[0].action) : null}
          onJump={jumpToWaiting}
        />
      )}
      <div className="chat-scroll" ref={scroll}>
        {loading && <Skeleton kind="card" count={3} label="Loading the conversation" />}
        {query.error && !conversation && (
          <PageError
            title="Could not load the conversation"
            error={query.error}
            onRetry={() => void query.refetch()}
          />
        )}
        {empty && <EmptyChat onPick={suggest} />}
        {!loading && !(query.error && !conversation) && !empty && (
          <ChatLog
            key={logKey}
            messages={shown}
            proposals={proposals}
            live={turn.live}
            phase={turn.phase}
            turn={turn.open ?? (working ? null : (conversation?.turn ?? null))}
            pendingText={turn.pendingText}
            modelName={modelName}
          />
        )}
      </div>
      <Composer
        value={draft}
        onChange={setDraft}
        onSend={(text) => void turn.send(text)}
        onStop={turn.stop}
        phase={turn.phase}
        off={off}
        blocked={!ai?.configured}
        tools={picker}
        inputRef={input}
      />
    </>
  );
}
