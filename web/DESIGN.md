# Editor design: paper and ink, ruled

The editor is a quiet document tool for one person's e-ink paper: a header bar, side panels and a white
writing pane, each with a real edge. Think of a well-made writing app or IDE, not a consumer app full of
bubbles. Structure comes from regions, rules and alignment; colour only marks actions, the current place,
what needs a look and what went wrong. Tokens live in `src/theme.ts` (Mantine) and `src/styles.css` (CSS
variables); change them there, not per component.

## Principles

1. **Regions have edges.** Every region (header, folio, editor, proof, sheet) is bounded by a `--line`
   border, never by space alone. Inside a region, groups are split by the lighter `--rule` hairline.
2. **Nothing is a pill.** Radii are 2px (tags), 4px (buttons, inputs, sheets, lists, chips, switches) and
   6px (menus, modals, notifications). The only round things are status dots and the e-reader bezel,
   which depicts a real device.
3. **Lists are ruled.** Repeating things (folio sections, job runs, health rows, stays, snapshots, tokens,
   clippings, history, Ask starters) sit in one bordered box with rows split by hairlines. A table-like
   list has a `--well` head row. Never a stack of separately rounded, tinted rows.
4. **Selection is a full-width tint.** The current folio row and the current drawer-nav item fill the
   panel's width in `--slate-soft` with `--slate-ink` text. No side bars on boxes, no inset rounded tints.
5. **Navigation is underlined.** The top nav and the Operations tabs are plain words; the current one is
   ink, semibold, with a 2px slate underline sitting on the bar's rule.
6. **Colour has jobs.** Slate: primary actions, focus, the current place. Highlighter yellow: only what
   needs the reader's eyes (AI drafts awaiting Keep or Discard, trips to review, a secret shown once).
   Proof red: errors and destructive actions. Everything else is ink, pencil and paper.
7. **Status is a dot and plain words** (`.dot` with `data-tone="ok|bad|look"`), not a coloured badge.
8. **The proof is the one object.** The e-reader bezel is the only heavy, dark, shadowed thing.
9. **Copy is plain and sentence case.** No eyebrow labels, no all caps, no emoji or decorative unicode.
   Icons come only from Tabler.

## Colour

| Token | Light | Dark | Use |
|---|---|---|---|
| `--desk` | `#FAFAF7` | `#141414` | background of single-column screens (`--mantine-color-body`) |
| `--leaf` | `#FFFFFF` | `#1E1E1E` | writing surfaces: editor pane, sheets, header, overlays, neutral buttons |
| `--panel` | `#F4F4F0` | `#181818` | side panels: the folio and the proof |
| `--well` | `#F1F1ED` | `#242424` | logs, diffs, table heads, segmented tracks, user turns in Ask |
| `--well-hover` | `#E9E9E4` | `#2C2C2C` | hover on panel rows |
| `--rule` | `#E4E4DF` | `#2C2C2C` | hairlines inside a region, list row splits |
| `--line` | `#D6D6D0` | `#363636` | edges between regions and around sheets (`--app-shell-border-color`) |
| `--edge` | `#C4C4BE` | `#4A4A4A` | input and neutral-button borders |
| `--ink` | `#161616` | `#ECECEC` | text |
| `--pencil` | `#5E5E5A` | `#A3A3A3` | secondary text, quiet icons |
| `--slate` | `#3B5B7A` | `#9FB7CF` | actions, focus, current place |
| `--slate-soft` / `--slate-ink` | `#E6EDF4` / `#2F4A64` | `#24303C` / `#BFD0E1` | selected tint and its text |
| `--hl` / `--hl-soft` / `--hl-edge` | `#F3DC5C` / `#FBF1C2` / `#E3C94C` | `#E8CF4A` / `#3B3520` / `#5C5126` | needs your eyes |
| `--proof` | `#B03A2E` | `#E08A7F` | errors, delete |

Mantine palettes in `theme.ts`: `slate` (primary, shade 7 in both schemes so filled buttons keep white
text at 7.1:1), `pencil` (neutral greys), `highlighter`, `proof`, and a neutral `dark` scale (no brown
tint, no green anywhere). `cssVariablesResolver` points Mantine's neutral variables at this palette.

## Type

- **Figtree** (400/500/600/700) for all UI: labels, buttons, body, data.
- **Literata** for headings, the section title typed onto the editor, group titles, folio page names,
  pane titles, the reporter's brief and Ask replies: anything that is reading, not operating.
- Monospace only for real code and identifiers: model IDs, tool names, URLs, logs, diffs.
- Scale (rem): xs 0.78, sm 0.875, md 0.95, lg 1.05; h1 1.5, h2 1.25, h3 1.0625; section title 1.6.
  Prose measure 62ch. `text-wrap: pretty` on paragraphs, `balance` on headings; tabular numerals (`.tnum`)
  on times, dates and counts.

## Components

- **Buttons:** 4px radius, never round. Filled slate only for the primary action of the app or of a form
  (Build paper in the header, Send in Ask, Keep on an AI draft, a dialog's submit). Neutral buttons are `default`: leaf fill, `--edge` border. Tertiary actions are
  `subtle` in pencil; disabled subtle buttons stay transparent. A run button with options is a `.split`:
  the button and a chevron joined, square where they meet.
- **Fields:** leaf fill, `--edge` border that darkens on hover and turns slate on focus. Labels 500.
- **Segmented controls:** a `--well` track with a `--rule` edge; the chosen option is a leaf with an
  `--edge` border. Day chips are bordered toggle buttons that turn slate-soft when on.
- **Switches:** 2px radius track and thumb, so they match the rest.
- **Accordions:** ruled rows (`default`), or a bordered box (`contained`) for a single block of settings.
- **Overlays:** modals and drawers have a ruled header; menus, popovers and comboboxes a `--line` edge and
  the `md` shadow. Notifications carry a border and the same shadow.
- **Highlighter notes** (`.draft-note`, `.reveal`): `--hl-soft` fill with an `--hl-edge` border.

## Layout

- **Header bar** (52px): leaf, `--line` bottom rule. Wordmark (Literata) with a hairline after it, the
  underlined nav, then build status, Build paper, open-paper and the theme toggle. Below 75em (`lg`) the
  nav moves behind a burger into the side panel; on Paper, into the top of the folio.
- **Paper: folio | editor | proof.**
  - Folio (264px, `--panel`, right edge): a tools block (Design a section with AI, Start blank) ruled off
    below; then one group per page (Literata page name, section count on the right, page menu on hover),
    groups split by hairlines; rows are 32px, full-bleed, title left and a muted "AI" / "No AI" right,
    their menu on hover or focus (always visible on touch); "Add a page" sits in a ruled footer.
    Below 62em (`md`) the folio is the burger drawer.
  - Editor (`.editor-pane`, leaf, fills the space between panels): a sticky 48px `.pane-bar` with the page
    name and save state on the left and the section's actions on the right (edit with AI, history, proof
    toggle, Run section split button), ruled off below. Then `.doc` (max 800px, 28x40 padding): the title
    typed in Literata, then `.doc-block`s split by hairlines (placement; the brief; sources; model and
    limits; schedule and the conditions accordion).
  - Proof (420px, `--panel`, left edge): a 48px `.pane-head` (Proof, the edition date, E-reader/Web,
    hide) ruled off below, then the device. Below 75em it opens as a right-hand drawer.
- **Other screens:** one centred column (960px, Travel 1080px, Preview 1180px, Ask 760px) on the desk: the
  `h1` and a short note, then one **sheet** (`.leaf`: leaf, `--line` border, 4px radius, no shadow).
  Settings-style sheets are split into `.group`s by hairlines: title and note on the left (210px), fields
  on the right; the columns stack below 56em. Sheets that hold a single list or table use `.leaf-pad`.
- **Operations** (Jobs, Section health, Backups, Alerts, Remote access) share a heading and `.subnav`
  underlined tabs on a rule; each is its own route (`#jobs`, `#health`…).
- **Ask:** a transcript in the column (each turn labelled You or Editor; your turns in a ruled well,
  replies in Literata on the page), starters as a ruled list, and a composer docked to the bottom of the
  window in a leaf bar with a rule above it.
- **Preview:** the headline and actions, then a ruled `.toolbar` (mode, size, build log), then the device.
- **Phone control page** (`#control`, also `/control?token=…`): no shell. The paper's name and date over a
  rule, then one sheet of ruled sections: the latest edition with Read/EPUB/PDF, then one 56px full-width
  button per job (Build is the one filled button) with its last run below. It must work at 390px.
- **Unlock screen:** one centred sheet.

## Motion and access

- 120 to 150ms ease-out on hover and focus colour only; no entrance animations.
  `prefers-reduced-motion` turns all transitions off.
- Focus: 2px slate outline with 2px offset on every interactive element (inset on full-bleed rows and
  tabs); inputs show focus by their slate edge. Selection uses highlighter-soft, the caret is slate,
  scrollbars are thin and use `--edge`.
- No horizontal page scroll at 390px; wide tables (Travel, Section health, job runs) restack into rows,
  and the Operations tabs scroll sideways inside their own rule.
