import { useId, useState, type FormEvent } from "react";
import { chatApi, type AiRole, type AiRoles } from "../api/chat";
import { useAiRoleMutation, useAiRoles } from "../chat";
import { SparkleIcon } from "../components/icons";
import { PageError } from "../components/shell";
import {
  Button,
  Callout,
  Card,
  SectionHeader,
  Skeleton,
} from "../components/ui";

/** The value of the "default" option: the role has no model of its own. */
const DEFAULT = "";

/**
 * Settings -> AI: the model of each job the AI does (the roles), and the custom roles. The
 * orchestrator is the role whose model answers in the chat; any role can be made the orchestrator.
 * A role without a choice runs on its default, which the row says.
 */
export function AiRolesPanel() {
  const query = useAiRoles();
  const data = query.data;
  return (
    <div className="settings-stack">
      <Callout
        tone="working"
        icon={<SparkleIcon />}
        title="A model for each job"
      >
        Pick the model each role runs on. Default means the model Beacon is
        configured with for that job. The orchestrator answers in the chat; a
        conversation can still switch model for itself.
      </Callout>
      {data ? (
        <>
          <RoleList data={data} />
          <NewRole models={data.models} />
        </>
      ) : query.isError ? (
        <PageError
          title="Could not load the AI roles"
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      ) : (
        <Card>
          <Skeleton kind="row" count={4} label="Loading the AI roles" />
        </Card>
      )}
    </div>
  );
}

function RoleList({ data }: { data: AiRoles }) {
  const titleId = useId();
  return (
    <Card
      as="section"
      flush
      aria-labelledby={titleId}
      className="settings-group"
    >
      <SectionHeader
        id={titleId}
        title="Roles"
        caption="Which model does which job"
        icon={<SparkleIcon />}
        tone="neutral"
      />
      <ul className="settings-rows">
        {data.roles.map((role) => (
          <RoleRow key={role.role_id} role={role} />
        ))}
      </ul>
    </Card>
  );
}

function RoleRow({ role }: { role: AiRole }) {
  // Only what the role's purpose may be sent to (BEACON_OPENROUTER_PURPOSES).
  const models = role.models;
  const change = useAiRoleMutation(
    (body: Parameters<typeof chatApi.changeAiRole>[1]) =>
      chatApi.changeAiRole(role.role_id, body),
  );
  const remove = useAiRoleMutation(() => chatApi.deleteAiRole(role.role_id));
  const busy = change.isPending || remove.isPending;
  const error = change.error ?? remove.error;
  // The reviewer's model lives on the review endpoint, which Beacon cannot list: free text.
  const free = role.role_id === "reviewer";
  const fixed = role.fixed;
  const shown =
    change.isPending && change.variables.model !== undefined
      ? (change.variables.model ?? DEFAULT)
      : (role.model ?? DEFAULT);
  // A choice that is no longer offered stays visible, so it is not silently replaced.
  const options =
    shown !== DEFAULT && !models.includes(shown) ? [...models, shown] : models;

  return (
    <li className="settings-row" data-layout="desktop">
      <div className="settings-row-text">
        <code className="settings-row-action">{role.role_id}</code>
        <span className="settings-row-description">
          {role.description || role.label}
        </span>
        <span className="settings-row-meta">
          {role.orchestrator ? "orchestrator · " : ""}
          runs on {role.effective_model ?? "nothing (AI is off)"}
          {role.model === null ? " (default)" : ""}
        </span>
      </div>
      <div className="settings-role-control">
        {fixed ? (
          <code className="settings-row-meta">
            {role.effective_model ?? "off"} · set in the environment
          </code>
        ) : free ? (
          <ReviewerModel
            role={role}
            busy={busy}
            onSave={(model) => change.mutate({ model })}
          />
        ) : (
          <select
            className="settings-role-select"
            aria-label={`Model for ${role.role_id}`}
            value={shown}
            disabled={busy}
            onChange={(event) =>
              change.mutate({
                model:
                  event.target.value === DEFAULT ? null : event.target.value,
              })
            }
          >
            <option value={DEFAULT}>Default</option>
            {options.map((model) => (
              <option key={model} value={model}>
                {model}
              </option>
            ))}
          </select>
        )}
        {!role.orchestrator && !fixed && (
          <Button
            size="sm"
            disabled={busy}
            onClick={() => change.mutate({ orchestrator: true })}
          >
            Make orchestrator
          </Button>
        )}
        {!role.builtin && !role.orchestrator && (
          <Button
            size="sm"
            variant="danger"
            disabled={busy}
            onClick={() => remove.mutate(undefined)}
          >
            Delete
          </Button>
        )}
        {busy && (
          <span
            className="ui-spinner settings-row-spinner"
            aria-hidden="true"
          />
        )}
      </div>
      {error && (
        <p role="alert" className="settings-row-error">
          {error.message}
        </p>
      )}
    </li>
  );
}

function ReviewerModel({
  role,
  busy,
  onSave,
}: {
  role: AiRole;
  busy: boolean;
  onSave: (model: string | null) => void;
}) {
  const [text, setText] = useState(role.model ?? "");
  const dirty = text.trim() !== (role.model ?? "");
  return (
    <>
      <input
        className="settings-role-input"
        aria-label={`Model for ${role.role_id}`}
        placeholder="Default"
        value={text}
        disabled={busy}
        onChange={(event) => setText(event.target.value)}
      />
      <Button
        size="sm"
        disabled={busy || !dirty}
        onClick={() => onSave(text.trim() || null)}
      >
        Save
      </Button>
    </>
  );
}

function NewRole({ models }: { models: string[] }) {
  const titleId = useId();
  const [id, setId] = useState("");
  const [label, setLabel] = useState("");
  const [model, setModel] = useState(DEFAULT);
  const create = useAiRoleMutation(chatApi.createAiRole);

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate(
      {
        role_id: id.trim(),
        description: "",
        label: label.trim() || id.trim(),
        model: model === DEFAULT ? null : model,
      },
      {
        onSuccess: () => {
          setId("");
          setLabel("");
          setModel(DEFAULT);
        },
      },
    );
  }

  return (
    <Card
      as="section"
      flush
      aria-labelledby={titleId}
      className="settings-group"
    >
      <SectionHeader
        id={titleId}
        title="New role"
        caption="A custom role: a name and a model"
        icon={<SparkleIcon />}
        tone="neutral"
      />
      <form className="settings-role-new" onSubmit={submit}>
        <label>
          Role id
          <input
            className="settings-role-input"
            value={id}
            placeholder="planner"
            onChange={(event) => setId(event.target.value)}
            required
          />
        </label>
        <label>
          Label
          <input
            className="settings-role-input"
            value={label}
            placeholder="Planner"
            onChange={(event) => setLabel(event.target.value)}
          />
        </label>
        <label>
          Model
          <select
            className="settings-role-select"
            value={model}
            onChange={(event) => setModel(event.target.value)}
          >
            <option value={DEFAULT}>Default</option>
            {models.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <Button type="submit" variant="primary" loading={create.isPending}>
          Add role
        </Button>
        {create.error && (
          <p role="alert" className="settings-row-error">
            {create.error.message}
          </p>
        )}
      </form>
    </Card>
  );
}
