import type { AiStatus } from "../api/chat";

/** The models that run on OpenRouter, a third party, by the server's `model_endpoints`. */
export function remoteModels(
  endpoints: AiStatus["model_endpoints"] | undefined,
): Set<string> {
  return new Set(
    Object.entries(endpoints ?? {})
      .filter(([, endpoint]) => endpoint === "openrouter")
      .map(([model]) => model),
  );
}

/**
 * A model picker's options: each model by name, one that runs on OpenRouter marked so, because
 * what it is given (a spec's task, a decision, a pull request's code) leaves the network.
 */
export function modelOptions(
  models: string[],
  remote: ReadonlySet<string>,
): { value: string; label: string }[] {
  return models.map((model) => ({
    value: model,
    label: remote.has(model) ? `${model} · OpenRouter` : model,
  }));
}
