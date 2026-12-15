import type { ReactNode } from "react";
import { BellIcon, ChatIcon, CheckSquareIcon, FileIcon, SearchIcon } from "../icons";
import { EmptyState } from "../ui";

const SUGGESTIONS: { prompt: string; hint: string; icon: ReactNode }[] = [
  {
    prompt: "What needs me right now?",
    hint: "Waiting sessions, pending proposals, tasks in review",
    icon: <BellIcon />,
  },
  {
    prompt: "Which sessions are stuck, and why?",
    hint: "Reads the sessions and their last transcript lines",
    icon: <SearchIcon />,
  },
  {
    prompt: "What did the sessions change this week?",
    hint: "Searches the history and the KB",
    icon: <FileIcon />,
  },
  {
    prompt: "Create a task to fix the failing tests",
    hint: "Proposes a task; nothing is created until you approve it",
    icon: <CheckSquareIcon />,
  },
];

/**
 * The empty chat: what the orchestrator can do, and ready-made questions. Tapping one fills the
 * message box (it does not send), so it can be changed first.
 */
export function EmptyChat({ onPick }: { onPick: (prompt: string) => void }) {
  return (
    <div className="chat-empty">
      <EmptyState tone="chat" icon={<ChatIcon />} title="Ask the orchestrator">
        It reads your sessions, tasks, machines, the history and the KB, and answers. Anything that
        changes something comes as a card you approve or reject: nothing runs until you click.
      </EmptyState>
      <ul className="chat-suggestions" aria-label="Suggested questions">
        {SUGGESTIONS.map(({ prompt, hint, icon }) => (
          <li key={prompt}>
            <button type="button" className="chat-suggestion" onClick={() => onPick(prompt)}>
              <span className="chat-suggestion-icon">{icon}</span>
              <span className="chat-suggestion-text">
                <span className="chat-suggestion-prompt">{prompt}</span>
                <span className="chat-suggestion-hint">{hint}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
