import { Select, formatCount } from "../ui";

export type ProjectChoice = { value: string; label: string; count: number };

/**
 * The project filter of the board. The list of projects can grow, so it is always a Select (never
 * tabs that would change form with the fifth project), with the true count of each in its row.
 * `value` is "" for all projects.
 */
export function ProjectFilter({
  choices,
  value,
  onChange,
  phone,
}: {
  choices: readonly ProjectChoice[];
  value: string;
  onChange: (value: string) => void;
  phone: boolean;
}) {
  return (
    <Select
      label="Project"
      value={value}
      onChange={onChange}
      block={phone}
      options={choices.map((c) => ({ value: c.value, label: c.label, meta: formatCount(c.count) }))}
    />
  );
}
