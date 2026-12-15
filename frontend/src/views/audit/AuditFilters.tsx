import type { AuditCounts } from "../../api/audit";
import { SlidersIcon } from "../../components/icons";
import { ACTOR_GROUPS, type ActorGroup } from "../../components/audit/actorKinds";
import { Button, FilterChip, ResponsiveOverlay, SegmentedTabs } from "../../components/ui";
import {
  OUTCOME_TABS,
  actorCounts,
  outcomeCounts,
  type AuditSelection,
  type OutcomeTab,
} from "./auditFilter";

type FilterProps = {
  selection: AuditSelection;
  counts: AuditCounts | undefined;
  onChange: (next: AuditSelection) => void;
};

/** All / Errors / Denied / OK, each with the true total it would show under the chosen actors. */
export function OutcomeTabs({ selection, counts, onChange, fill }: FilterProps & { fill: boolean }) {
  const totals = counts && outcomeCounts(counts);
  return (
    <SegmentedTabs
      label="Outcome"
      fill={fill}
      value={selection.tab}
      onChange={(tab) => onChange({ ...selection, tab: tab as OutcomeTab })}
      items={OUTCOME_TABS.map((tab) => ({
        value: tab.value,
        label: tab.label,
        tone: tab.tone,
        count: totals?.[tab.value],
      }))}
    />
  );
}

/** The chips: "Anyone" (no filter) and one per group of actors, each with its true total. */
function ActorChips({ selection, counts, onChange, size }: FilterProps & { size: "md" | "lg" }) {
  const totals = counts && actorCounts(counts);
  const anyone = Object.values(totals ?? {}).reduce((sum, n) => sum + n, 0);

  function toggle(group: ActorGroup, on: boolean) {
    const groups = on ? [...selection.groups, group] : selection.groups.filter((id) => id !== group);
    onChange({ ...selection, groups });
  }

  return (
    <>
      {/* "Anyone" is what no chip chosen means: pressing it clears the others. */}
      <FilterChip
        size={size}
        label="Anyone"
        count={totals && anyone}
        on={selection.groups.length === 0}
        onChange={(on) => on && onChange({ ...selection, groups: [] })}
      />
      {ACTOR_GROUPS.map((group) => (
        <FilterChip
          key={group.id}
          size={size}
          label={group.label}
          count={totals?.[group.id]}
          on={selection.groups.includes(group.id)}
          onChange={(on) => toggle(group.id, on)}
        />
      ))}
    </>
  );
}

/** Desktop: the chips in a row at the right of the outcome tabs. */
export function ActorFilter(props: FilterProps) {
  return (
    <div className="audit-actors" role="group" aria-label="Actor">
      <span className="audit-actors-label" aria-hidden="true">
        Actor
      </span>
      <ActorChips {...props} size="md" />
    </div>
  );
}

/** What the phone's button says the filter is: "anyone", "Human, AI", "3 kinds". */
function summary(groups: readonly ActorGroup[]): string {
  if (groups.length === 0) return "anyone";
  if (groups.length > 2) return `${groups.length} kinds`;
  return ACTOR_GROUPS.filter((group) => groups.includes(group.id))
    .map((group) => group.label)
    .join(", ");
}

/** Phone: one button that opens the chips in a sheet (a row of seven chips does not fit). */
export function ActorFilterSheet(props: FilterProps) {
  return (
    <ResponsiveOverlay
      title="Actor"
      trigger={(trigger) => (
        <Button {...trigger} size="lg" icon={<SlidersIcon />}>
          Actor: {summary(props.selection.groups)}
        </Button>
      )}
    >
      {() => (
        <div className="audit-sheet-chips" role="group" aria-label="Actor">
          <ActorChips {...props} size="lg" />
        </div>
      )}
    </ResponsiveOverlay>
  );
}
