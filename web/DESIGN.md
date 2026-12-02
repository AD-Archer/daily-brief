# Editor design: paper and ink

The editor is a notebook for one person's e-ink paper. It should feel calm and human, not technical:
soft surfaces, few boxes, generous space, one bold object (the e-reader proof). Tokens live in
`src/theme.ts` (Mantine) and `src/styles.css` (CSS variables); change them there, not per component.

## Principles

1. **One leaf per screen.** Each screen has a single white writing surface (`.leaf`, 20px radius,
   hairline edge and a faint shadow) sitting on an off-white desk. Everything else (folio, proof, page headings) sits
   directly on the desk. No cards inside cards; no grid of identical boxes.
2. **Fields are clearly fields.** Inputs are white with a visible edge (`--edge`) that darkens on
   hover and turns slate on focus. Neutral buttons are a "paper tab" (leaf colour,
   faint `--rule` edge) so they read both on the desk and on the leaf.
3. **Group by space, then by a hairline.** Settings-style screens use `.group`: what it is on the
   left (Literata title + short note), the fields on the right; groups are split by one `--rule`
   hairline. On narrow screens the columns stack.
4. **Colour has jobs.** Slate marks actions and the current place. Highlighter yellow marks only
   what needs the reader's eyes (AI drafts awaiting Keep/Discard, trips to review). Proof red is
   for errors and destructive actions. Everything else is ink, pencil and paper.
5. **Status is a dot and plain words** (`.dot` with `data-tone="ok|bad|look"`), not a coloured pill.
6. **The proof is the bold object.** The e-reader bezel showing the real page is the only heavy,
   dark, shadowed thing in the app. It can be hidden on wide screens (remembered per browser) and
   opens as a drawer on smaller ones.
7. **Copy is plain and sentence case.** No eyebrow labels, no all caps, no emoji or decorative
   unicode. Icons come only from Tabler.

## Colour

| Token | Light | Dark | Use |
|---|---|---|---|
| `--desk` | `#FAFAF7` | `#141414` | page background (also `--mantine-color-body`) |
| `--leaf` | `#FFFFFF` | `#1E1E1E` | the writing surface, overlays, neutral buttons |
| `--well` | `#F4F4F1` | `#262626` | logs, diffs, repeating rows |
| `--well-hover` | `#EBEBE7` | `#303030` | hover on wells |
| `--rule` | `#E2E2DE` | `#2E2E2E` | the one hairline, leaf and overlay edges |
| `--edge` | `#C9C9C4` | `#444444` | input borders, neutral button borders |
| `--ink` | `#161616` | `#ECECEC` | text |
| `--pencil` | `#5E5E5A` | `#A3A3A3` | secondary text, quiet icons |
| `--slate` | `#3B5B7A` | `#9FB7CF` | actions, focus, current place |
| `--slate-soft` / `--slate-ink` | `#E8EEF4` / `#2F4A64` | `#24303C` / `#BFD0E1` | selected tint and its text |
| `--hl` / `--hl-soft` | `#F3DC5C` / `#FBF1C2` | `#E8CF4A` / `#3B3520` | needs your eyes |
| `--proof` | `#B03A2E` | `#E08A7F` | errors, delete |

Mantine palettes in `theme.ts`: `slate` (primary, shade 7 in both schemes so filled buttons keep
white text at 7.1:1), `pencil` (neutral greys), `highlighter`, `proof`, and a neutral `dark` scale (no brown tint).
`cssVariablesResolver` points Mantine's neutral variables (body, dimmed, placeholder, default) at
this palette. Placeholder and dimmed text are at least 4.5:1 on their wells.

## Type

- **Figtree** (400/500/600/700) for all UI: labels, buttons, body, data.
- **Literata** for headings, the section title typed onto the leaf, group titles, the folio's page
  names, the reporter's brief textarea and Ask replies: anything that is reading, not operating.
- Monospace only for real code and identifiers: model IDs, tool names, URLs, logs, diffs.
- Scale (rem): xs 0.78, sm 0.875, md 0.95, lg 1.05; h1 1.75, h2 1.375, h3 1.125. Prose measure 58ch.
  `text-wrap: pretty` on paragraphs, `balance` on headings; tabular numerals (`.tnum`) on times and dates.

## Shape, space, depth

- Radius: inputs and rows 10px, choices 14px, leaf 20px (16px on phones), buttons and nav pills fully
  round. Spacing steps 8 / 12 / 16 / 24 / 32; leaf padding 32x36 (22x18 on phones).
- Shadows are neutral, faint and soft (`--lift`); only the leaf, the composer and the proof cast one.

## Layout

- Header on the desk, no border: wordmark, plain-word nav where the current place is a slate-soft
  pill, then Build paper (the one filled button), open-paper and theme toggle.
- Below 75em (`lg`) the nav collapses behind a burger into the navbar; on Paper the folio's top holds
  it instead (and below 62em, `md`, the folio itself becomes that drawer). Below 75em the proof column
  becomes a right-hand drawer.
- Places under one nav item (Operations: Jobs, Section health, Backups, Alerts, Remote access) share
  a heading and a row of the same pills (`.subnav`) below it; each is its own route (`#jobs`, `#health`…).
- Lists on the leaf (snapshots, tokens, clippings) are `.rows` of `.row` wells; tables (section health)
  are `.hrow` grids that restack below 56em. A secret shown once (a new job token) sits in `.reveal`,
  highlighter-soft, because it needs the reader's eyes until copied.
- The phone control page (`#control`, also `/control?token=…`) has no shell: the paper's name on the
  desk, one leaf, big full-width buttons (Build is the one filled button). It must work at 390px.
- Paper: folio (264px) | leaf (max 880px) | proof (420px). Other screens: one centred column
  (960px, Travel 1080px) with the heading on the desk and the leaf below.
- Folio rows are single lines (title, muted "AI" / "No AI" on the right); their menu appears on hover
  or focus (always visible on touch). Active row is a slate tint, never a side bar.

## Motion and access

- 120 to 160ms ease-out on hover and focus colour only; no entrance animations.
  `prefers-reduced-motion` turns all transitions off.
- Focus: 2px slate outline with 2px offset on every interactive element; inputs show focus by their
  slate edge. Theme the browser surfaces too: selection uses highlighter-soft, caret is slate,
  scrollbars are thin and neutral grey.
- No horizontal page scroll at 390px; wide tables (Travel) restack into rows.
