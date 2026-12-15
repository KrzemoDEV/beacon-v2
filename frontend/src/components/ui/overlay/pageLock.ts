// Several modal layers can be open at once (a Select's sheet over a form's modal). The page is
// locked by the first and released by the last, and each layer makes everything below it inert.
const stack: HTMLElement[] = [];
let saved: { overflow: string; paddingRight: string } | null = null;
/** The elements this module made inert (an element that already was is left alone). */
let made: HTMLElement[] = [];

const SKIP = new Set(["SCRIPT", "STYLE", "LINK", "TEMPLATE"]);

function makeInert(element: HTMLElement): void {
  if (SKIP.has(element.tagName) || element.hasAttribute("inert")) return;
  element.setAttribute("inert", "");
  made.push(element);
}

/**
 * Everything the topmost layer must not reach: at the top level of `<body>` all other children (the
 * app); inside the element that holds the layer (the overlay root), the layers that were opened
 * before it. Layers opened after it, such as a popover over a modal, stay live.
 */
function applyInert(): void {
  for (const element of made) element.removeAttribute("inert");
  made = [];
  const top = stack[stack.length - 1];
  if (!top) return;

  const walk = (parent: Element) => {
    for (const child of Array.from(parent.children)) {
      if (!(child instanceof HTMLElement) || child === top) continue;
      if (child.contains(top)) walk(child);
      else if (parent === document.body || top.compareDocumentPosition(child) & Node.DOCUMENT_POSITION_PRECEDING) {
        makeInert(child);
      }
    }
  };
  walk(document.body);
}

/**
 * Locks the page behind the modal layer `container`: the body stops scrolling (the scrollbar's
 * width is added as padding so the page does not jump sideways), and the app and the layers below
 * become `inert`, so neither Tab, a click nor a screen reader's cursor reaches them. Returns the
 * function that releases this layer.
 */
export function lockPage(container: HTMLElement): () => void {
  const body = document.body;
  if (stack.length === 0) {
    saved = { overflow: body.style.overflow, paddingRight: body.style.paddingRight };
    const scrollbar = window.innerWidth - document.documentElement.clientWidth;
    if (scrollbar > 0) {
      const current = Number.parseFloat(getComputedStyle(body).paddingRight) || 0;
      body.style.paddingRight = `${current + scrollbar}px`;
    }
    body.style.overflow = "hidden";
  }
  stack.push(container);
  applyInert();

  let released = false;
  return () => {
    if (released) return;
    released = true;
    stack.splice(stack.indexOf(container), 1);
    applyInert();
    if (stack.length === 0 && saved) {
      body.style.overflow = saved.overflow;
      body.style.paddingRight = saved.paddingRight;
      saved = null;
    }
  };
}

/** True while any modal layer is open. */
export function isPageLocked(): boolean {
  return stack.length > 0;
}

/** True when `container` is the innermost modal layer: the only one whose Tab trap acts. */
export function isTopLayer(container: HTMLElement): boolean {
  return stack[stack.length - 1] === container;
}
