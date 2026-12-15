import { actorGroup } from "./actorKinds";

/**
 * Who did it: the kind of actor as a word in its category's hue, and the actor's id in mono.
 * The word is always there (a hue alone would not say it): human, ai, session, machine, kb or
 * system. A stored kind the panel does not know reads under its own word, in grey; the stored
 * word is in the tooltip when the chip groups several (orchestrator and policy are both "ai").
 */
export function ActorTag({ kind, id }: { kind: string; id: string }) {
  const group = actorGroup(kind);
  const word = group === "other" ? kind : group;
  return (
    <span className="audit-actor" data-group={group} title={word === kind ? undefined : kind}>
      <span className="audit-actor-kind">{word}</span>
      <span className="audit-actor-id">{id}</span>
    </span>
  );
}
