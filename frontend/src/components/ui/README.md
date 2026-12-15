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
    `styles.css` (`.btn`, `.pill`, `.card`) that the views still use.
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

## Not here

Overlays and inputs (Popover, BottomSheet, FullscreenModal, ChoiceRow, Select, SearchField,
MarkdownEditor, Menu) are the next package; the shell, navigation and login are another.

## The `components/StatusPill.tsx` adapter

`components/StatusPill.tsx` (`<StatusPill status={session.status} />`) is a thin adapter over the
`ui` pill so the views keep working while they move over. Each view package replaces its callers
with `StatusPill` from `components/ui` (`tone`, plus `taskTone()` for a task status) and, when the
last is gone, deletes the adapter and its test.

| Caller | Removed by |
|---|---|
| `components/sessions/SessionMonitor.tsx`, `NeedsYouCard.tsx`, `MobileSessions.tsx`, `views/SessionDetailView.tsx` | 2.1 (sessions board and detail) |
| `components/AssignDialog.tsx`, `components/tasks/LeaseBox.tsx`, `views/TaskDetailView.tsx` | 2.6 (tasks) |
| `components/chat/ProposalFacts.tsx` | 2.5 (chat) |
| `views/ProjectDetailView.tsx` | 2.9a (project detail) |

## Notes for the packages that use these

- `SegmentedTabs` is a filter, so it is a `radiogroup` of `radio` buttons, not tabs: it promises no
  panel. Page tabs are `UnderlineTabs`.
- `DetailHeader` draws the page's `h1` by default. The shell must not draw an `h1` of its own on a
  page that has one (or pass `level={2}`).
- `Callout` and `DetailHeader` have no default tone; `StatusPill` needs a `label` for `accent` and `stale`.
- `EmptyState` and `Skeleton` are not live regions unless asked (`live`, `announce`).
- An icon-only `Button` / `LinkButton` must have an `aria-label` (the types require it).
