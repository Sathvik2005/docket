# Frontend design system

Source of truth: `frontend/src/styles.css`, layer 1 (the `:root` token block). Pages and components
use tokens, not raw values. Class names are unchanged from before the redesign, so existing pages
and tests keep working.

## Audit (before)
- One 236-line stylesheet. Colours and radius were tokens; type size, spacing, elevation and motion
  were hard-coded (13px, 22px, 0.875rem, ad-hoc box-shadows).
- The dark palette was written twice (media query and `data-theme`), so the copies could drift.
- `.small` and `.muted` were used 286 times and acted as the type system.
- Tables had no header treatment or row hover; inputs had no hover/focus-border states.

## Tokens
| Group | Tokens |
| --- | --- |
| Surfaces | `--bg`, `--surface`, `--surface-2`, `--surface-3`, `--border`, `--border-strong` |
| Text | `--text`, `--muted` |
| Brand | `--accent`, `--accent-hover`, `--accent-fg`, `--focus` |
| Status | `--ok/warn/fail/info/neutral-bg|fg`, `--danger`, `--danger-fg` |
| Type | `--font`, `--mono`, `--text-xs` (12) … `--text-2xl` (26) |
| Space | `--s-1` (4) … `--s-7` (48), on a 4px grid |
| Shape | `--radius-sm/--radius/--radius-lg/--radius-pill` |
| Elevation | `--shadow-1/2/3` (card, popover/toast, dialog) |
| Motion | `--ease` (120ms); all transitions are disabled under `prefers-reduced-motion` |
| Layout | `--topbar-h`, `--nav-w`, `--content-max` |

## Theming
Every colour is declared once with `light-dark(light, dark)`. The theme is only `color-scheme`:
Light by default; the top-bar button or Settings switches to dark or to following the OS (`data-theme` unset = system).
No duplicated dark palette.

## Accessibility
All text/background token pairs meet WCAG AA (4.5:1) in both themes (checked by script when the
palette was changed). Focus ring is 3px in `--accent`; inputs also switch border colour on focus.
Status is never colour-only: badges carry text.

## Rules for new UI
1. Use a token; add a token before adding a raw value.
2. Reuse existing components (`card`, `badge-*`, `field`, `inline-form`, `table`) before new classes.
3. Status colours only for status; one primary button per view.

## App shell and navigation
- Groups follow how the product is used: Monitor, Loans, Documents, Knowledge & AI, Integrations,
  Admin (data in `components/nav.ts`; labels and routes are unchanged).
- Planned pages carry `soon: true`: a "Soon" tag beside the link, not inside it.
- Groups collapse (button with `aria-expanded`); the choice is remembered in `localStorage`
  (`intakeflow.nav.collapsed`), and the group holding the current page cannot be collapsed.
- Top bar: brand, a "Synthetic data" pill, a theme cycle (Light/Dark/System), and a user chip
  (initials, name, role). The side nav is sticky and scrolls on its own; on narrow screens it is a
  slide-in menu and the chip/pill collapse.

## List pages
Applies to every page built on `DataTable` / `FilterBar` (cases, documents, review queue, events,
deliveries, failures, audit, partners, schemas, reconciliation, datasets) and the card-style lists.
- A card whose direct children include a table becomes an edge-to-edge surface (CSS `:has`), with a
  tinted filter toolbar on top and a pager footer; other children keep their padding.
- Table: sticky uppercase headers, row hover, tabular figures. Columns can be `primary` (bold,
  no wrap: the row's identifier) or `numeric` (right aligned).
- Filters: applied filters show as removable chips; Clear appears only when something is active.
- Loading shows the status text plus a skeleton; empty states have a mark and an optional `action`.
- Card-style lists (rules, datasets, proposals, proposed actions) use `.record` / `.record-head`.

## Detail pages and the review workbench
- `PageHeader` takes `breadcrumb` (parents only; the h1 is the current page) and `status` (badge
  beside the title). All five detail pages link back to their list this way.
- Definition lists (`.kv`) use muted labels and medium-weight values; timelines get a rail and dots;
  notices/alerts carry a left accent edge so they do not rely on colour alone.
- Review workbench: the task bar sticks under the top bar, the document preview stays pinned beside
  the scrolling field list, a field row highlights when focused, and rows needing review are tinted.
  Below 900px everything unsticks and stacks.

## Forms
- `Field` (components/Field.tsx) wires label, hint and error to the control (`aria-describedby`,
  `aria-invalid`); required is a CSS marker so the accessible name is unchanged. `FormSection` and
  `FormActions` give grouping and a right-aligned action row.
- Every form field with a static label now uses `Field` (about 35 fields across 16 forms), including
  case detail, case intelligence, document, review workbench, schemas and settings. Hints that used
  hand-wired `aria-describedby` moved to `Field`'s `hint` prop.
- Browser `prompt`/`confirm` are gone: new guideline version, add test case and rollback are dialogs
  (`ConfirmDialog`: focus trap, Escape, focus return). JSON inputs validate as you type.
- Five fields with computed labels (review override reason and reason code, schema filter fields,
  settings theme, evidence document) keep hand-written label markup; they share the same CSS.

## Not yet done
- No visual review in a browser or screenshot regression; verified by build, 87 unit tests and the
  contrast check only.
- Only the new rule, add-test and new-version forms show inline validation errors; other forms rely on
  the server's error alert.
- The sticky workbench layout was reasoned from CSS, not seen.
