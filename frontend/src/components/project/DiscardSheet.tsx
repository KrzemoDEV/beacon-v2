import { useCallback, useState, type ReactNode } from "react";
import { Button, BottomSheet } from "../ui";

/**
 * The question a form asks before it throws away what was typed (`FullscreenModal confirmDiscard`):
 * a sheet with "Keep editing" and a destructive "Discard changes". `confirmDiscard` resolves with the
 * answer; render `sheet` next to the modal.
 */
export function useDiscardConfirm(what: string): { confirmDiscard: () => Promise<boolean>; sheet: ReactNode } {
  const [ask, setAsk] = useState<((go: boolean) => void) | null>(null);
  const confirmDiscard = useCallback(
    () =>
      new Promise<boolean>((resolve) => {
        setAsk(() => resolve);
      }),
    [],
  );
  function answer(go: boolean) {
    ask?.(go);
    setAsk(null);
  }
  const sheet = (
    <BottomSheet
      open={ask !== null}
      onClose={() => answer(false)}
      title="Discard your changes?"
      footer={
        <div className="proj-confirm-actions">
          <Button size="lg" onClick={() => answer(false)}>
            Keep editing
          </Button>
          <Button variant="destructive" size="lg" onClick={() => answer(true)}>
            Discard changes
          </Button>
        </div>
      }
    >
      <p className="proj-confirm">{what}</p>
    </BottomSheet>
  );
  return { confirmDiscard, sheet };
}
