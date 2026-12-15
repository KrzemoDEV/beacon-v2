import type { AiStatus } from "../../api/chat";
import { ChevronDownIcon } from "../icons";
import { ChoiceGroup, ChoiceRow, ResponsiveOverlay } from "../ui";
import { ModelIcon } from "./chatIcons";

/** What each offered model is, from what the AI status says about it. */
function describe(model: string, ai: AiStatus): string {
  if (model === ai.default_model) return "Default model";
  if (model === ai.fast_model) return "The fast model";
  return "Also offered by the endpoint";
}

/**
 * The model a conversation talks to, and the way to change it: a button showing the model in
 * mono (and "default" when it is the server's), opening a Popover of `ChoiceRow`s on a desktop and
 * a BottomSheet on a phone. `value` is the conversation's own choice, `null` for the default.
 * It works before the first message too: the choice is then made when the conversation starts.
 * One offered model is no choice, so then there is no button.
 */
export function ModelPicker({
  ai,
  value,
  onChange,
  disabled = false,
  size = "sm",
}: {
  ai: AiStatus;
  value: string | null;
  onChange: (model: string | null) => void;
  disabled?: boolean;
  size?: "sm" | "lg";
}) {
  if (ai.models.length < 2) return null;
  const shown = value ?? ai.default_model ?? "";
  const note = value === null ? "default" : value === ai.fast_model ? "fast" : null;

  return (
    <ResponsiveOverlay
      title="Model for this conversation"
      hint={`${ai.models.length} offered`}
      align="start"
      placement="above"
      footer={
        <p className="chat-picker-note">
          Every answer names the model that wrote it. Changing it applies from the next message;
          earlier answers keep the model that wrote them.
        </p>
      }
      trigger={(props) => (
        // aria-disabled, not disabled: while a change is saved (or a turn runs) the button keeps the
        // focus, so the person is not thrown out of the page; it just does not open.
        <button
          {...props}
          type="button"
          className="chat-picker"
          data-size={size}
          aria-disabled={disabled || undefined}
          onClick={disabled ? undefined : props.onClick}
          onKeyDown={disabled ? undefined : props.onKeyDown}
        >
          <span className="chat-picker-icon">
            <ModelIcon />
          </span>
          <span className="visually-hidden">Model: </span>
          <span className="chat-picker-model" title={shown}>
            {shown}
          </span>
          {note && <span className="chat-picker-note-word">{note}</span>}
          <span className="chat-picker-chevron">
            <ChevronDownIcon />
          </span>
        </button>
      )}
    >
      {({ close }) => (
        <ChoiceGroup
          label="Model"
          value={shown}
          onChange={(model) => {
            // The default model is "no choice": the conversation follows the server's setting.
            onChange(model === ai.default_model ? null : model);
            close();
          }}
        >
          {ai.models.map((model) => (
            <ChoiceRow key={model} value={model} label={model} description={describe(model, ai)} tone="idle" />
          ))}
        </ChoiceGroup>
      )}
    </ResponsiveOverlay>
  );
}
