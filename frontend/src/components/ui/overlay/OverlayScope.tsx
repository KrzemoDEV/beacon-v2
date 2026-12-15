import { createContext, useCallback, useContext, useEffect, useRef, type RefObject } from "react";

type Register = (element: HTMLElement) => () => void;

// An overlay opened from inside another one (a Select in a popover) is drawn elsewhere in the page,
// but belongs to it: pressing or focusing in the child is not "outside" the parent. The DOM cannot
// say so; the React tree can, so each overlay tells the one it was rendered in.
const ParentScope = createContext<Register | null>(null);

/**
 * For an overlay's panel: says which elements count as inside it (its own and its children's), and
 * the `scope` element to wrap the panel in so children can register themselves.
 */
export function useOverlayScope(panel: RefObject<HTMLElement | null>) {
  const parent = useContext(ParentScope);
  const children = useRef(new Set<HTMLElement>());

  const register = useCallback<Register>(
    (element) => {
      children.current.add(element);
      const forget = parent?.(element);
      return () => {
        children.current.delete(element);
        forget?.();
      };
    },
    [parent],
  );

  // This panel is a child of the overlay it was rendered in.
  useEffect(() => {
    const element = panel.current;
    return element ? parent?.(element) : undefined;
  }, [parent, panel]);

  const contains = useCallback(
    (node: Node) => !!panel.current?.contains(node) || [...children.current].some((child) => child.contains(node)),
    [panel],
  );

  return { contains, Scope: ParentScope, register };
}
