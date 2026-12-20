import { useState } from "react";
import { FunnelIcon } from "../knowledge/icons";
import { Button, ResponsiveOverlay, Select, TextField } from "../ui";
import { RANGE_PRESETS, TASK_SORTS, presetOf, dayString, type DateRange, type TaskSort } from "../../tasks";

const ANY = "any";
const CUSTOM = "custom";

/**
 * How the board is ordered and which tasks it takes: the Sort select (Created, Priority, Project) and
 * the Created select (any time, a preset, or custom with two date inputs). `range` and `sort` come
 * from the address and `onSort` / `onRange` write it back. A phone gets one Filters button that opens
 * a sheet with the same controls.
 */
export function TaskFilters({
  sort,
  range,
  onSort,
  onRange,
  phone,
}: {
  sort: TaskSort;
  range: DateRange;
  onSort: (sort: TaskSort) => void;
  onRange: (range: DateRange) => void;
  phone: boolean;
}) {
  const now = new Date();
  // "Custom" with no days chosen yet is not in the address, so it is remembered here.
  const [custom, setCustom] = useState(() => (range.from !== "" || range.to !== "") && presetOf(range, now) === null);
  const preset = presetOf(range, now);
  const created = custom ? CUSTOM : (preset ?? ANY);
  const on = (sort !== "created" ? 1 : 0) + (range.from || range.to || custom ? 1 : 0);

  function pickCreated(value: string) {
    if (value === CUSTOM) {
      setCustom(true);
      return;
    }
    setCustom(false);
    const days = RANGE_PRESETS.find((p) => p.value === value)?.days;
    onRange(days === undefined ? { from: "", to: "" } : { from: dayString(now, days), to: "" });
  }

  const sortSelect = (
    <Select
      label="Sort"
      block={phone}
      value={sort}
      options={TASK_SORTS.map((s) => ({ value: s.value, label: s.label }))}
      onChange={(value) => onSort(value as TaskSort)}
    />
  );
  const createdSelect = (
    <Select
      label="Created"
      block={phone}
      value={created}
      options={[
        { value: ANY, label: "Any time" },
        ...RANGE_PRESETS.map((p) => ({ value: p.value, label: p.label })),
        { value: CUSTOM, label: "Custom range" },
      ]}
      onChange={pickCreated}
    />
  );
  const dates = created === CUSTOM && (
    <div className="tk-dates">
      <TextField label="From" type="date" value={range.from} max={range.to || undefined} onChange={(from) => onRange({ ...range, from })} />
      <TextField label="To" type="date" value={range.to} min={range.from || undefined} onChange={(to) => onRange({ ...range, to })} />
    </div>
  );
  const clear = on > 0 && (
    <Button
      variant="ghost"
      size={phone ? "lg" : "sm"}
      onClick={() => {
        setCustom(false);
        onSort("created");
        onRange({ from: "", to: "" });
      }}
    >
      Clear
    </Button>
  );

  if (phone) {
    return (
      <ResponsiveOverlay
        title="Filters"
        trigger={(props) => (
          <Button {...props} size="lg" icon={<FunnelIcon />} aria-label={on > 0 ? `Filters (${on} on)` : "Filters"}>
            Filters
          </Button>
        )}
      >
        {({ close }) => (
          <div className="tk-filter-sheet">
            {sortSelect}
            {createdSelect}
            {dates}
            <div className="tk-filter-sheet-actions">
              {clear}
              <Button variant="primary" size="lg" onClick={close}>
                Done
              </Button>
            </div>
          </div>
        )}
      </ResponsiveOverlay>
    );
  }
  return (
    <>
      {sortSelect}
      {createdSelect}
      {dates}
      {clear}
    </>
  );
}
