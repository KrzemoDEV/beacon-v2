# components/ui: the panel's primitives

The small, typed building blocks of the "dark signal" design (Button, StatusPill, Callout,
Card, KpiTile, tabs, facts, charts, skeletons, ...). A view assembles them; it does not
redraw them. Import from the folder: `import { Button, StatusPill } from "../components/ui"`.

## Conventions

- **One file per primitive** (`Facts.tsx` holds `FactList`, `FactRow`, `FactStack`, which only
  make sense together), **one test file next to it**. Tests check behaviour and accessibility
  (roles, names, keys, what is announced), not markup or snapshots.
- **Styles live in `src/styles/ui.css`**, one commented section per primitive, imported into the
  `shared` layer by `styles.css`. A component does not import CSS itself.
  - Every class starts with `ui-`, so a primitive never collides with the older vocabulary of
    `styles.css` (`.kicker`, `.meta`, `.mono`) that the views still use.
  - A variant is a `data-*` attribute on the root, set from the props (`data-variant`,
    `data-size`, `data-tone`, `data-fill`), not a modifier class.
  - A component that takes a hue has class `ui-hue` and `data-tone`; one block at the top of
    `ui.css` turns the tone into `--hue`. Tints are `color-mix(in srgb, var(--hue) 14%, transparent)`.
  - Only tokens (`var(--color-*)`, `--text-*`, `--radius-*`); never a hex. `tokens.test.ts` fails
    when a stylesheet reads a custom property nobody declares.
- **Props follow the Doop components** of the same name (Doop's enum props are TypeScript
  unions here, its text props are `children` or a named prop, its slots are `ReactNode` props).
  Where the React version needs more (a `label` for a tablist, `level` for a heading) it is
  documented on the component.
- **Status is a lamp plus a word.** `Lamp` is decoration and `aria-hidden`; the word is always
  in the DOM. Hues come from `tones.ts` (`Tone`, `StatusTone`, `taskTone`).
- **Sizing on a phone.** A control sizes itself from its `size` prop (`lg` is the 44 px target),
  and `styles/mobile.css` leaves `ui-` controls out of its legacy "every button is 44 px" rule.
  The views choose `size="lg"` / `fill` / `phone` with `useIsMobile()`. A few primitives that are
  not controls adapt to the 860 px breakpoint in `ui.css` themselves (the back link's height, the
  filter tabs when `fill`, `EmptyState size="sm"`, `DetailHeader`, the skeleton row); change those
  together with `MOBILE_QUERY`.
- **No legacy rule may restyle a primitive.** The legacy rules on bare elements (`button`, `input`,
  `select`, `textarea`) are written `:where(...)` so they have no specificity, and every `ui-`
  control sets its own background in each state. `legacyRules.test.ts` fails on a bare control
  rule outside `:where()`.
- Icons are passed in (`icon={<CheckIcon />}`): the components do not import them.
- **Import from the folder, except on the login path.** The login and gate screens (`LoginView`, `GateScreen`)
  import the primitives they use from their files: the index reaches every primitive (and `LinkButton`, which
  needs the router), and those screens are shown before the panel's chunk is downloaded.
- **Refs are props** (React 19): `Button`, `LinkButton` and `Card` take `ref`; no `forwardRef`.
- **Counts are written with a thousands separator** ("4,821"), by one helper, `formatCount` (`toLocaleString("en")`):
  `FilterChip`, `SegmentedTabs`, `UnderlineTabs`, `SectionCount` and the shell's navigation badges all use it.
  A new component that shows a count uses it too.

## Overlays and inputs

Small choices follow one rule: **a Popover under the button on a desktop, a BottomSheet on a phone**,
from the same children (`useIsMobile`). A job that needs the whole screen is a `FullscreenModal`.

| Component | Use |
|---|---|
| `Popover` | A panel anchored to its trigger (title, body, footer). Not modal. `trigger={(props) => <Button {...props}>...</Button>}` carries `aria-expanded` / `aria-controls`; `children` may be `({ close }) => ...`. Controlled with `open` / `onOpenChange`, or not. `placement` (`below` / `above`) is a preference: it flips and is kept inside the window. `align="end"` lines it up with the trigger's right edge |
| `BottomSheet` | `{ open, onClose, title, children, footer?, labelledBy? }`: modal dialog, grab handle, Close, Esc, scrim, focus trapped and returned, page scroll locked |
| `ResponsiveOverlay` | The rule above as a component: `trigger`, `title`, `hint`, `footer`, `children={({ close, panelId, sheet }) => ...}`. Use it for "Move to...", a model choice, "Add to project". `haspopup="menu" \| "listbox"` is for the content that is itself the popup (Menu, Select). `footer` may be a function `({ close }) => …` (the same api as `children`): a footer button that ends the overlay calls `close`, with no open state kept just for it |
| `Menu` + `MenuItem` | The ⋯ menu: `aria-haspopup="menu"`, arrow keys, Home / End, type-ahead, Esc; a sheet on a phone. `size="lg"` is the 44 px button for a phone. `destructive` items are red. Choosing an item closes the menu and returns the focus to the button *before* `onSelect` runs, so a dialog that `onSelect` opens returns the focus to the button too. `keepOpen` leaves the menu open under an item that has more to do in it: it opens its own confirmation (pass the trigger props of a `ResponsiveOverlay`: `aria-haspopup` / `aria-expanded` / `aria-controls`, and call its `onClick` from `onSelect`) or runs a request whose refusal it shows in the menu. The item ends the menu when its work is done with `useMenuClose()`, which returns the focus to the menu's button (`components/QuarantineMenuItem.tsx` is the example) |
| `ChoiceRow` + `ChoiceGroup` | A row option (lamp or icon, title, description, a `mark` such as "now"). A radio in a `ChoiceGroup` (a `radiogroup`: roving Tab stop, arrows choose) or `role="menuitem"` for a list of actions |
| `Select` | `{ label, value, onChange, options, searchable?, footer?, block?, disabled?, stacked? }` (`block`: the button fills its container, as a phone's always does; `disabled`: dimmed, not focusable; `stacked`: the label above the button, as a form field's, for a column of fields); options are `SelectItem`s (`value`, `label`, `meta`, `count`, `tone`, `group`, `disabled`). A button (`aria-haspopup="listbox"`) opening a listbox; the focus stays on the list or the search field and `aria-activedescendant` names the highlight. Search appears with more than 8 options. On a phone the list, not the search field, takes the focus (the keyboard would cover it) |
| `SearchField` | Search box; extra `input` attributes pass through (that is how `Select` makes it a combobox). `shortcut="/"` focuses it from anywhere on the page |
| `FullscreenModal` | `{ open, title, subtitle?, onCancel, primary: { label, shortLabel?, onClick, variant?, disabled?, loading? }, hideCancel?, dirty?, confirmDiscard?, shortcutHint?, aside?, children }`. The primary button is `primary` (yellow) unless `variant` says otherwise (a modal that only shows something ends in a `secondary` "Done"); `hideCancel` drops the Cancel button (the X, named "Close", and Esc remain). Esc / Cancel / the X call `onCancel` (after `confirmDiscard()` when `dirty`; it may return a promise). Ctrl/⌘+Enter runs the primary action. The caller owns `open` |
| `MarkdownEditor` + `MarkdownHelp` | A labelled text area with a toolbar of exactly what `parseMarkdown` renders (heading, bold, code, bulleted / numbered list, checklist, code block, table), modes Write / Preview / Split (Split is the desktop default; where the editor itself is narrower than two 280 px columns, and on a phone, only Write and Preview), the preview rendered by `Markdown`, a count against `maxLength`. `MarkdownHelp` is the syntax card for a side column |
| `TextField`, `TextArea`, `TitleInput`, `NumberStepper` | Labelled inputs; `onChange` gets the value, not the event. `TextArea` is `TextField` for several lines (`rows`, drag to resize). `hideLabel` reads the label to a screen reader without drawing it (a reason box beside Accept and Reject): a field always has a label, so never a bare `<input aria-label>`. A caller's own `aria-describedby` joins the hint's. `NumberStepper` is a `spinbutton` (min / max, − / +, typing, Up / Down) |

How the pieces work (all in `overlay/`, one implementation each, tested once in `overlay/overlay.test.tsx`):

- `Portal`: every overlay is drawn into the one `#overlay-root` under `<body>`. Stacking is in `ui.css`
  (modal 60, sheet 70, popover 80, above the phone's bars).
- `useFocusTrap(ref, active, { modal, restore })`: focus moves in (an element with `data-autofocus`, else the
  first item of a menu, else the first control of `data-overlay-body`, else the container). `modal` (the
  default; a popover passes `false`) locks the page with `lockPage` and traps Tab, with the handler on
  `document` so it also holds when the focus is on `<body>`. `restore` returns the focus to the opener when
  the overlay goes, or to `<main>` if the opener is gone.
- `lockPage(layer)` (`pageLock.ts`): body scroll lock and `inert` on the app and on the layers below the
  topmost one, released by the last layer (counted). A popover opened over a modal stays live.
- `useBackDismiss(onBack)`: `FullscreenModal` and `BottomSheet` push a history entry while open and route the
  browser's Back (a phone's Back gesture) to their cancel (so `confirmDiscard` asks); a normal close removes
  the entry. The entry keeps the URL and the router's own state, so react-router sees the same location.
- `useEscapeKey`: a stack ordered by render order, so Esc closes only the innermost overlay.
- `useOverlayScope`: an overlay rendered inside a popover (a Select, a Menu) counts as inside it for the
  outside-press and focus-leaving rules, although it is drawn elsewhere.
- `useOutsideDismiss`, `useOverlayTrigger` (open state, the trigger's props, the anchor = the element that was clicked, so a
  trigger needs no ref), `placePopover` (the pure flip / clamp, tested with rectangles) and `matchTypeahead`.
- A popover closes on Esc, a press outside, the focus leaving and its trigger being removed; only Esc and its own actions return the
  focus to the trigger. Tab off its last control closes it and goes on after the trigger.
- `MarkdownEditor` edits through `document.execCommand("insertText")` so the browser's undo stack and the
  selection keep working; where it is missing it falls back to `setRangeText`, which edits the same way
  but starts a new undo history. The edits themselves are pure functions in `markdownEdit.ts`.
- Motion (the sheet's slide, the popover's fade) is only declared inside `prefers-reduced-motion: no-preference`.
- The internal glyphs of these components (close, check, chevron, search) come from `components/icons.tsx`;
  icons a *caller* chooses are still passed in.

## Notes for the packages that use these

- `SegmentedTabs` is a filter, so it is a `radiogroup` of `radio` buttons, not tabs: it promises no
  panel. Page tabs are `UnderlineTabs`.
- `DetailHeader` draws the page's `h1` by default. The shell must not draw an `h1` of its own on a
  page that has one (or pass `level={2}`).
- `Callout` and `DetailHeader` have no default tone; `StatusPill` needs a `label` for `accent` and `stale`.
- `EmptyState` and `Skeleton` are not live regions unless asked (`live`, `announce`).
- An icon-only `Button` / `LinkButton` must have an `aria-label` (the types require it).
- `Button` / `LinkButton`: `block` fills the width of the container (a sheet's footer). A caller's own
  `aria-disabled` is kept (not overwritten by `loading`'s), and an `aria-disabled` button ignores clicks like a
  loading one. Prefer it to a native `disabled` when the *reason* matters: the button stays focusable and
  `aria-describedby` points at the sentence that says why (Reply when replies are off).
- `CopyField`: `copyLabel="Copy command"` puts the button's own words on it (its name is then exactly that) and
  `prominent` draws it as the full primary button under the value (44 px, full width on a phone) instead of the
  small ghost button beside it. Use it for the one value a page exists to hand over (the install command).
- `StepItem` (`state`: todo / active / done, `number`, `title`, `detail`, `last`, children as the body) goes in an
  `<ol>`; the surface behind the list is the view's (`mach-steps`).
- `FactList labelWidth={96}` narrows the label column of its rows (default 96 for `FactRow`, 110 for
  `FactStack layout="row"`); no CSS override needed in a narrow card.
- `Callout level={2|3|4}` draws the title as a heading; without it the title is plain text.
- `SectionCount` takes a number; `size="sm"` is the quiet mono count beside a phone's heading.
- `DetailHeader`: on a phone the actions stay at the top right beside the status and the title (a 44 px button
  reaches into the card's padding); a page passes `size="lg"` to the controls it puts there (`Menu size="lg"`).
- `BackLink replace`: the link swaps the page's history entry instead of adding one. For a page whose state is in the
  query string (an opened call), so the browser's Back from the list does not return to it.
- `Button variant="link"` is the text link of the frames ("Show the whole answer"): signal colour, no box, underlined on
  hover and focus, `size="lg"` for the 44 px target on a phone. It is not a primary action: it does not count against the
  one-yellow-button rule. Use it for disclosure and "more" toggles; navigation is a `LinkButton` or a real link.
- `Button` / `LinkButton` `shape="round"` (icon-only only) is the circle of the phone composer's Send.
- `StatusPill size="sm"` is the 20 px pill for a crowded row (default 24 px).
- **Text inputs are at least 16 px on a phone** (`ui-field-input`, `ui-title-input-field`, `ui-search-input`, `ui-md-source`,
  `ui-stepper-input`), so iOS Safari does not zoom in on focus; `phoneInputs.test.ts` reads `ui.css` and fails for a
  library input that is smaller. A new text input goes in its list.
- `CopyButton iconOnly` (a check for two seconds after a copy) is the copy icon beside a value in a dense row; it is named
  "Copy" + `what` and is the 44 px target on a phone. `CopyField` is the field with a box around the value.
- `Callout compact`: one row (title, body cut to a line, `extra` as a quiet count, `actions`), for a callout above a long
  list; the icon is dropped and on a phone the body wraps under the title.
- `Button size="xs"` is the 24 px icon button for a dense row (a diff gutter's "+"); on a phone a pseudo-element gives it
  a 44 px hit area.
- `Tag caps dot` is the type tag of the design (small capitals, tracked, a square marker, tinted in the family's hue; use a
  section hue for the family, `neutral` for bookkeeping).
- `SearchField block` fills the room left in its row (default 260 px); `DetailHeader actionsBelow` puts the actions in a
  full-width row under the card on a phone (primary `block`, the ⋯ `Menu` beside it).
- `FactRow` / `FactStack` values are a block, not a flex row: inline children (text, `<code>`, `<time>`, a link) wrap as
  one run of text and need no wrapper `<span>`. Only a fact with a `state` draws its lamp beside the word.
- **Hues.** A view element that takes a hue gets `ui-hue` and `data-tone="<a Tone>"` and reads `var(--hue)`; it does not
  declare `--hue` in its own stylesheet. The tones are the status and section hues, `accent` and `neutral` (`tones.ts`).
- `BanIcon` (a circle with a slash) is the icon of Revoke and the other "stop accepting" actions.

## Shell hooks for pages

- `usePageTitle(title | null)` (`components/shell/`) titles the page for a state its route's `handle` cannot see (Audit
  names an opened call "LLM call" on a phone): the phone's top bar and `document.title` follow, and the route's own
  title returns when the page passes `null` or goes.
- `PageError`'s Retry is the 44 px button on a phone.
