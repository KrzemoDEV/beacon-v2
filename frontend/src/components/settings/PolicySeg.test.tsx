import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { Policy } from "../../api/chat";
import { PolicySeg } from "./PolicySeg";

const ALL: Policy[] = ["auto", "confirm", "deny"];
const FLOORED: Policy[] = ["confirm", "deny"];

function setup(props: Partial<Parameters<typeof PolicySeg>[0]> = {}) {
  const onChange = vi.fn();
  const onLockedPress = vi.fn();
  render(
    <PolicySeg
      action="create_task"
      value="confirm"
      allowed={ALL}
      onChange={onChange}
      onLockedPress={onLockedPress}
      {...props}
    />,
  );
  return { onChange, onLockedPress };
}

const radio = (name: string) => screen.getByRole("radio", { name });

test("it is a radiogroup named after the action, the word of every option always there", () => {
  setup();
  expect(screen.getByRole("radiogroup", { name: "Policy for create_task" })).toBeInTheDocument();
  expect(screen.getAllByRole("radio").map((r) => r.textContent)).toEqual(["Auto", "Confirm", "Deny"]);
  expect(radio("Confirm")).toHaveAttribute("aria-checked", "true");
  expect(radio("Auto")).toHaveAttribute("aria-checked", "false");
});

test("choosing another option reports it; choosing the current one does not", async () => {
  const { onChange } = setup();
  await userEvent.click(radio("Confirm"));
  expect(onChange).not.toHaveBeenCalled();
  await userEvent.click(radio("Deny"));
  expect(onChange).toHaveBeenCalledWith("deny");
});

test("the arrow keys only move the focus; Space or Enter on the focused option chooses it", async () => {
  const { onChange } = setup({ value: "auto" });
  radio("Auto").focus();
  // Auto -> Deny passes Confirm: nothing is saved on the way.
  await userEvent.keyboard("{ArrowRight}{ArrowRight}");
  expect(radio("Deny")).toHaveFocus();
  expect(onChange).not.toHaveBeenCalled();
  // Past the last option the focus wraps to the first.
  await userEvent.keyboard("{ArrowRight}");
  expect(radio("Auto")).toHaveFocus();

  await userEvent.keyboard("{ArrowLeft}");
  expect(radio("Deny")).toHaveFocus();
  await userEvent.keyboard(" ");
  expect(onChange).toHaveBeenCalledTimes(1);
  expect(onChange).toHaveBeenCalledWith("deny");
});

test("Tab enters the group once, at the chosen option", async () => {
  setup({ value: "deny" });
  await userEvent.tab();
  expect(radio("Deny")).toHaveFocus();
  await userEvent.tab();
  expect(radio("Deny")).not.toHaveFocus();
});

test("a locked Auto cannot be chosen, is skipped by the arrows and reports the press", async () => {
  const { onChange, onLockedPress } = setup({ allowed: FLOORED, value: "deny" });
  expect(radio("Auto")).toHaveAttribute("aria-disabled", "true");
  await userEvent.click(radio("Auto"));
  expect(onChange).not.toHaveBeenCalled();
  expect(onLockedPress).toHaveBeenCalledTimes(1);

  radio("Deny").focus();
  await userEvent.keyboard("{ArrowRight}");
  // Wraps to the first option that can be chosen, not to the locked one.
  expect(radio("Confirm")).toHaveFocus();
});

test("a locked Auto points at the sentence that explains the floor", () => {
  setup({ allowed: FLOORED, describedBy: "floor-note" });
  expect(radio("Auto")).toHaveAttribute("aria-describedby", "floor-note");
  expect(radio("Confirm")).not.toHaveAttribute("aria-describedby");
});

test("while saving, the group ignores choices and says it is busy", async () => {
  const { onChange } = setup({ disabled: true });
  expect(screen.getByRole("radiogroup")).toHaveAttribute("aria-busy", "true");
  await userEvent.click(radio("Deny"));
  expect(onChange).not.toHaveBeenCalled();
});
