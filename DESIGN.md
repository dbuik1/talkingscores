---
name: Talking Scores
description: Keys and beats – the page drawn as a piano keyboard, controls drawn as keys
colors:
  felt: "#a8192e"
  felt-tip: "#6e0c1b"
  felt-ink: "#ffffff"
  lit: "#fbedee"
  key-white: "#fafaf8"
  card-white: "#ffffff"
  ebony: "#17130f"
  key-shadow: "#4d4741"
  rule-grey: "#77726a"
  hairline: "#d8d4cd"
  key-side: "#e4e0d9"
  key-hover: "#f2f0eb"
  panel2: "#ebe7e0"
  board-line: "#c9c3ba"
  board-focus: "#f07583"
  strip-line: "#b9b3aa"
  natural-down: "#ece8e1"
  sharp-lip: "#3a332d"
typography:
  display:
    fontFamily: "Bodoni Moda, Didot, Bodoni 72, serif"
    fontSize: "clamp(3.25rem, 1.4rem + 5.6vw, 5.75rem)"
    fontWeight: 700
    lineHeight: 0.95
    letterSpacing: "-0.03em"
  headline:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, Verdana, system-ui, sans-serif"
    fontSize: "clamp(2.25rem, 1.5rem + 2.2vw, 3.25rem)"
    fontWeight: 700
    lineHeight: 1.1
    letterSpacing: "-0.02em"
  title:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, Verdana, system-ui, sans-serif"
    fontSize: "1.75rem"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.01em"
  body:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, Verdana, system-ui, sans-serif"
    fontSize: "1.1875rem"
    fontWeight: 400
    lineHeight: 1.55
    fontFeature: "lnum, pnum"
  label:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, Verdana, system-ui, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 700
    lineHeight: 1.2
rounded:
  none: "0"
  check: "2px"
  small-key: "0 0 10px 10px"
  key: "0 0 12px 12px"
spacing:
  white-key: "24px"
  step-2: "48px"
  step-4: "96px"
  octave: "168px"
  column: "840px"
components:
  button-primary:
    backgroundColor: "{colors.felt}"
    textColor: "{colors.felt-ink}"
    rounded: "{rounded.key}"
    padding: "0 28px 5px"
    height: "60px"
    width: "288px"
  button-key:
    backgroundColor: "{colors.card-white}"
    textColor: "{colors.ebony}"
    rounded: "{rounded.key}"
    padding: "4px 22px 5px"
    height: "52px"
  button-key-hover:
    backgroundColor: "{colors.key-hover}"
  card-chosen:
    backgroundColor: "{colors.lit}"
    rounded: "{rounded.key}"
    padding: "20px 24px 22px"
  working-card:
    backgroundColor: "{colors.card-white}"
    rounded: "{rounded.none}"
    padding: "{spacing.white-key}"
  input-text:
    backgroundColor: "{colors.card-white}"
    textColor: "{colors.ebony}"
    rounded: "{rounded.none}"
    padding: "0 14px"
    height: "48px"
---

# Design System: Talking Scores

Source of truth: `talkingscoresapp/static/css/site.css` (tokens, shell, every shared control, homepage), `score.css` (the talking score page, also used by `lib/talkingscore.html` and its downloads), `pages.css` (every other page). Design boards and the build brief are in `design/homepage/world/`. Where this file and the CSS differ, the CSS is right and this file is out of date.

## Overview

**Creative North Star: "Keys and beats"**

The site reads music to people who play it, so the page is drawn as a keyboard. Every control is a key the reader presses, and felt – the red cloth a piano's keys rest against – marks where to act. Every talking score sentence names a place on the keyboard and a place in the bar; the page draws both, a keyboard for the grid and beat cells for the bars.

Light theme is the white keyboard; dark is Mozart's keyboard, dark naturals with bone sharps; high contrast is white on black with yellow for everything the reader acts on. Paint comes second to headings, order and labels: every drawing is `aria-hidden`, and the words a screen reader or braille display reads are never split to suit a drawing.

**Key Characteristics:**
- Pressable things are key-shaped: square top, rounded front, ink top edge, a lip, a 3px press.
- Things that hold are square: cards, fields, the bar grid.
- Felt appears on one primary key per view and on chosen, pressed or sounding states, link underlines and the focus ring.
- A 24px white key and 168px octave set the grid; spacing steps 24, 48, 96.
- Playback is the only motion that runs on its own, timed to the score's real notes.

## Colors

One accent, felt red, on warm neutrals. Themes switch on `html[data-theme="light|dark|contrast"]`; with no choice stored, `prefers-color-scheme: dark` applies the dark set. Every value below is a custom property in `site.css`.

| Token | Light | Dark | Contrast | Role |
| --- | --- | --- | --- | --- |
| `--paper` | #fafaf8 | #12100e | #000000 | Page ground |
| `--card` | #ffffff | #1b1815 | #000000 | Working surfaces, white key faces |
| `--ink` | #17130f | #f3f0ea | #ffffff | Text, barlines, heavy rules |
| `--muted` | #4d4741 | #c4bcb1 | #ffffff | Hints, the word "Bar", secondary lines |
| `--rule` | #77726a | #857c72 | #ffffff | Rules a reader needs: 3:1 or more as a graphic |
| `--hairline` | #d8d4cd | #38322c | #ffffff | Separators the page reads without |
| `--edge` | #17130f | #e6e0d4 | #ffffff | Key sides and ink top edge, field borders |
| `--felt` | #a8192e | #c42539 | #ffff00 | Felt fills: primary key, ticked box, selection |
| `--felt-tip` | #6e0c1b | #7a1222 | #ffffff | The felt key's lip |
| `--felt-edge` | #a8192e | #f07583 | #ffff00 | Felt lines: pressed top edge, underlines, focus |
| `--felt-ink` | #ffffff | #ffffff | #000000 | Words on a felt fill |
| `--lit` | #fbedee | #3a1218 | #3d3d00 | Sounding beat, chosen choice |
| `--chosen` | = `--lit` | #4a1620 | = `--lit` | Fill of a chosen option card |
| `--key-side` | #e4e0d9 | #0f0d0b | #000000 | Lip of a white key |
| `--key-hover` | #f2f0eb | #26201c | #1a1a1a | Hovered key or row |
| `--panel` / `--panel2` | #f2f0eb / #ebe7e0 | #221e1a / #26201c | #1a1a1a / #333333 | Callouts, drop zone, disabled keys |
| `--error` | #a8192e | #f07583 | #ffb3b3 | Error borders, icons and words |
| `--link` | = `--ink` | = `--ink` | #75e9fc | Link words |
| `--board` / `--board-ink` | #17130f / #fafaf8 | #0a0908 / #f3f0ea | #000000 / #ffffff | Fallboard header and footer |
| `--board-line` / `--board-focus` | #c9c3ba / #f07583 | #b3aba0 / #f07583 | #ffff00 / #ffff00 | Header links and focus |
| `--natural` / `--natural-down` | #ffffff / #ece8e1 | #26201c / #3a322c | #000000 / #3d3d00 | Drawn white keys, at rest and down |
| `--sharp` / `--sharp-lip` / `--sharp-down` | #17130f / #3a332d / #3a332d | #e6e0d4 / #b3aba0 / #c9c1b4 | #ffffff / #ffffff / #ffff00 | Drawn black keys |
| `--strip-line` / `--bed` | #b9b3aa / #b9b3aa | #4a423b / #0a0908 | #000000 / #ffffff | Key strip lines, mini keybed |

Shadows: `--lift` is `0 2px 6px` at 16% ebony (50% black in dark, none in contrast); `--lift-pressed` is `0 1px 2px`. Print forces white paper, black ink and `--note: 20pt`.

**The Felt Rule.** Felt marks only what the reader can press next or has just chosen: one felt key per view, plus pressed, chosen and sounding states, link underlines and the focus ring. Every other key has an ink top edge.

**The Fill and Line Rule.** In dark, `#c42539` is a fill only; every felt line, underline and ring uses `--felt-edge` (#f07583). Use `--felt` for areas and `--felt-edge` for strokes in every theme.

## Typography

**Display Font:** Bodoni Moda 700, largest optical size, Latin subset (`fonts/bodoni-moda-display-700-latin.woff2`), fallback Didot, Bodoni 72, serif
**Body Font:** Atkinson Hyperlegible Next, variable 200–800 (`fonts/atkinson-hyperlegible-next-latin*.woff2`), fallback Atkinson Hyperlegible, Verdana, system-ui

Only the Atkinson Latin file is preloaded (`base_site.html`). Figures are lining and proportional everywhere; bar numbers and the position key are tabular. The slashed zero belongs to Atkinson Next and has no plain alternate.

### Hierarchy
- **Display** (Bodoni 700, `clamp(3.25rem, 1.4rem + 5.6vw, 5.75rem)`, 0.95, −0.03em; 3.5rem on phones): the homepage H1 "Talking Scores" and nothing else.
- **Page title** (Atkinson 700, `clamp(2.25rem, 1.5rem + 2.2vw, 3.25rem)`, 1.1, −0.02em; 2.25rem on phones): `.page-head h1` on every other page. A score's title on the talking score page uses `clamp(2.25rem, 1.5rem + 2vw, 3.25rem)`, 2rem on phones.
- **Headings** (Atkinson 700): h2 1.75rem/1.2, h3 1.3125rem/1.3, h4 1.1875rem/1.4. Form card heading 1.625rem; example heading 2rem.
- **Bar numbers** (Atkinson 700, tabular): 2.5rem on the talking score page (1.875rem compact, 2rem phone), 1.875rem in the homepage example.
- **Note text** (`--note`: 28px; 40px large; 56px extra large; 1.75rem browser): the beats of every bar, sized on its own.
- **Lead** (400, 1.375rem/1.55; 1.25rem on phones), **body** (1.1875rem/1.55), **key labels** (700, 1.125rem; felt key 1.25rem), **hints** (`--muted`, 1.0625rem).

`data-interface="large|xlarge"` sets the root to 125% or 150%, so keys, labels and hints grow in rem while note text keeps `--note`.

**The One Serif Rule.** Bodoni sets the homepage H1 at 48px and up, where its hairlines hold. Every other heading, bar number and label is Atkinson 700.

## Layout

- **Grid.** A white key is 24px (`--gutter`); seven make an octave, 168px (`--rail`). The column is 840px (`--column`, five octaves): a one-octave rail plus four octaves of content. `.wrap` is the column plus a 24px gutter each side. Leads, hints and the example caption cap at 672px (four octaves).
- **Rhythm.** Blocks step 24, 48 or 96px. `--head-space` (48px, 24px on phones) sits between the key strip and the H1 and between a page's blocks. The homepage example and the closing list start 96px down (48px on phones); the footer sits 96px under the content (48px on phones).
- **Rail.** Change log dates sit in the 168px rail. On the talking score page the column is 52.5rem, with a 6rem bar-number gutter (4.75rem compact) and a 7.5rem part-name gutter.
- **Phone (≤640px).** Gutter 20px, `--head-space` and `.wrap` gap 24px; header links on one unbroken row at 1rem; the felt key fills the column at 440px and below; rails collapse so dates, bar numbers and part names sit above their content; disclosure bodies indent 12px, not 48px.
- **Reflow.** Every row wraps rather than scrolling sideways at 400%; selects are capped at 100%; long names break with `overflow-wrap: anywhere`.

## Elevation & Depth

Mostly flat. Depth belongs to keys: `--lift` under a key at rest, `--lift-pressed` when down, and inset lines for the top edge and lip. Containers carry no shadow. The pinned talking score toolbar adds `0 1px 0 ink, 0 8px 14px -10px rgba(0,0,0,.35)`. A drawn key going down gets a back shadow (`inset 0 10px 10px -8px` at 45% black on naturals). Contrast theme removes every shadow.

**The Pressed-Not-Raised Rule.** Nothing lifts on hover. Hover changes fill only; a press moves the key 3px down.

## Shapes

A piano key is square where it meets the felt and rounded where the finger lands. Pressable things take that shape: `border-radius: 0 0 12px 12px` for full keys and option cards, `0 0 10px 10px` for small keys, hovered rows and summaries, `0 0 8px 8px` for the compact panel names on the talking score page. Containers, fields, the drop zone, callouts and the bar grid are square. Checkboxes are 2px squares, radios circles. Icons are drawn on a 24px grid with a 2px stroke, square caps and mitred joins, always beside a text label.

**The Round Front Rule.** A rounded bottom corner means pressable. Never round a container; never square off a key.

## Components

### Keys (`.btn`, `.file-key`, native file button)
- **White key:** `--card` face, 2px `--edge` sides and bottom, no top border, `inset 0 4px 0 var(--edge)` ink top edge, `inset 0 -5px 0 var(--key-side)` lip, `--lift`. 52px minimum, 700 at 1.125rem.
- **Hover:** fill `--key-hover`. **Pressed** (`:active`, `.sounding`): `translateY(3px)`, top edge turns `--felt-edge`, lip shrinks to 2px, `--lift-pressed`.
- **Felt key** (`.btn.primary`, `.btn.listen`): `--felt` fill, `--felt-ink` words, no border, `inset 0 -5px 0 var(--felt-tip)` lip; hover `brightness(0.92)`; 60px tall, at least 288px (12 white keys) and as wide as its words; full width at 440px and below. Pressed: 3px down, lip 2px.
- **Disabled:** muted words, dashed `--rule` border, `--panel` fill, no shadow, no press. Keys that must stay focusable (Previous at the first group, a score still opening) use `aria-disabled`: dimmed, not removed.
- **Small keys** (Find a score collections): 44px, `0 0 10px 10px`, 3px ink top edge, 4px lip; the open one takes `--chosen`, a 6px felt top edge and 700.
- **Play and Stop** swap labels inside one key (`.when-idle` / `.when-sounding`); the key keeps the width of its longer label.

### File key
A file chooser drawn as a white key; the native input stays inside the label, focusable and pressed from the keyboard, and the ring shows on the key.
```html
<label class="file-key"><input type="file" id="…">Choose a file</label>
<span class="file-name" id="…" aria-hidden="true"></span>
```
On the homepage it sits in `.dropzone`: 2px dashed `--rule`, `--panel` fill; while a file is dragged over, the border turns solid `--felt-edge` and the fill `--lit`. Script writes the file name into `.file-name`.

### Option cards and choices
`.card` (Options), `.choice` (listing) and the text-size keys are key-shaped. Chosen: `--chosen` fill, 8px felt top edge, a 3px inset felt ring, 2px lip and a filled radio; `.choice` uses `--lit` and a 4px felt top edge. The focus ring goes round the whole card, not the radio. Two cards a row from 1024px; an odd last card spans both.

### Containers
`.open-card`, `.search-card`, `.k-card`: `--card`, 1px `--hairline`, a 3px ink top rule, 24px padding, square. From 960px the homepage form card hangs its border and padding outside the column, so its fields share the 840px edge. `.callout`: 1px `--rule`, `--panel`. `.error-callout`: 2px `--error` border with a 6px top, an alert icon and the heading "There is a problem", items in 700; it takes focus on load.

### Fields
`.input`: square, 2px `--edge`, `--card`, 48px tall, 1.125rem. Search field 60px. Labels sit above their field, 700. An invalid field gets a 3px `--error` border and an icon line above it; its focus ring is ink. Checkboxes and radios are drawn: 24px, 2px `--edge`; a ticked box fills felt with a tick; a chosen radio fills with an ink dot.

### Disclosure
One component on every page. Summary: grid of a 24px chevron and the name (12px gap), 56px minimum, padding 6px 12px, Atkinson 700 at 1.1875rem; hover fills `--key-hover` with a `0 0 10px 10px` front. A heading inside a summary takes the summary's type. `.current` adds a muted second line. Body indents 48px (12px on phones).
```html
<div class="disclosures">
  <details>
    <summary><svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"></path></svg>Name</summary>
    <div class="disclosure-body">…</div>
  </details>
</div>
```
`.disclosures` draws a 2px ink rule above, hairlines between and below. `details.plain` drops the rules for a disclosure inside a form ("Use a link instead"). On the talking score page, `.disc-row` sets the four panels as one row of quiet names (44px, 18px chevron, 400); an open name is underlined in felt and its panel spans the row beneath.

### Focus
`outline: 3px solid var(--focus)` with a 3px offset, clear of the key's felt edge. `--focus` is `--felt-edge`: #a8192e light, #f07583 dark, #ffff00 contrast. On the fallboard and footer the ring is `--board-focus`. A felt key and an invalid field are ringed in ink, so a felt ring never sits on felt or error red.

### Header fallboard and footer
The header is the lid over the keys: `--board` ground with the brand mark (three naturals, two sharps, felt on the first key's front) and the three site links, a 4px felt rule, then the 88-key strip. The current page's link is 700 with a 3px `--board-focus` underline. The strip (`.keystrip`, `aria-hidden`) is 30px tall: a 1248px SVG of all 52 white keys at 24px with 18px sharps and a 3px dot on middle C. Its octave pattern continues as a background to both window edges, aligned so a C falls on the content column's left edge (`--edge-x`), and the drawing shifts by whole octaves so middle C lands nearest the centre. A phone shows the octaves around middle C that fit. The footer repeats the board with a 4px felt top rule and keeps the credit to Ben Timms on every page.

### Homepage example
The first two bars of a library score as the engine writes them, drawn over beats and keys. Each part's name (h3) heads its bars; bars run between a 2px ink barline on the left and a closing one on the right, with "Bar" in muted 400 beside the number.
- **One sentence.** A bar's words are one `<p class="bar-words">`, beat labels in `<b>`, so it is read whole.
- **Beat strip** (`.beat-strip`, `aria-hidden`, 44px, above the sentence): a cell per beat with dotted dividers and 12px ticks; a 5px ink duration line per note with a 3px by 14px onset stem; rests dashed; slurs drawn; a bar with the previous bar's rhythm dims its lines to 30% under a repeat mark.
- **Sounding beat:** `--lit` fill, a 3px felt top line and a 12 by 8px "now" triangle, so it reads by shape as well as tint. The sounding note's line fills with felt left to right.
- **Keyboard:** C3 to B5, three octaves (504px) aligned to the header strip's Cs, 112px tall (96px on phones), on a keybed with a 3px felt top, middle C ringed and labelled, octave names low, mid and high underneath. A key down: `--natural-down` fill, back shadow, lip 2px, a felt front line.

### Talking score page
- **Toolbar** (`role="group"`): a 3px ink rule over one row of keys and a hairline under. The status line takes its own row above the keys. Left: Previous, the position key, Next. Right: Read aloud, Play this group (the felt key, so Read aloud steps down to a white key), Play the whole score. The position key is a white key linking to the group's text, tabular, never wrapping; script sets its least width from the longest position in the score. A key held by playback keeps its place: felt top edge, 2px lip, no drop.
- **Pinned row:** with `html.pin-controls` and a window at least 641 by 600px, the toolbar is sticky. While pinned (`.pinned`) the status line leaves the screen but stays the keys' description, an ink line and soft shadow mark the row's foot, and `scroll-padding-top` keeps focus and bar links clear of it.
- **Groups:** hairline between groups; the current group has a 3px ink top rule and a 1.75rem heading; folded groups 1.4375rem with a key-shaped toggle that turns its chevron.
- **Lit group:** while `body[data-playing]`, the current group's heading takes `--lit` (felt mixed 45% into the ground in dark), a 3px felt top line, a 14 by 9px "now" triangle, and a 4px felt edge runs the group's length outside the column.
- **Bars:** number right-aligned in the gutter, a 2px ink barline, a 1px rule where each bar starts; beats on dotted rules at `--note`; part names in a muted 700 gutter, moving above their notes at large note sizes, on phones and in one-note-per-line mode. `.score.dense` tightens the bar padding for Compact.
- **Phone:** Previous and Next become 48px arrow keys either side of the position; play keys fill rows of their own; panel names shorten to their first words (full names stay for screen readers); at the end of a group both keys go full width.

### Motion
- **Press:** 90ms `cubic-bezier(0.16, 1, 0.3, 1)` (`--ease-key`) for transform and shadow; fills 120ms ease-out.
- **Disclosure:** chevron turns 90° in 160ms on the same curve.
- **Playback:** a drawn key goes down in 25ms at the note's real start and is held for 86% of the note; the duration line fills linearly over the note; the lit cell moves one beat at a time. Timing comes from the score's tempo.
- **Waiting pages:** four beat cells, one lit at a time at 60 a minute.
- **Everything else:** none. No entrances, scroll effects or hover motion.
- **Reduced motion:** transitions off; keys do not drop 3px; every key sounding in a beat is marked for that whole beat; duration lines and wait lines show whole; scrolling is instant.

### Forced colours
Keys, cards and containers take `CanvasText` borders, with the top border drawn in place of the inset top edge; the felt key gets a 2px `ButtonText` border. A chosen card takes a 4px `Highlight` border. Focus, the sounding beat, a key down, a sounding line and the lit group's top use `Highlight`. The key strip, mini keyboard, beat strip and brand mark opt out of adjustment and are redrawn in `Canvas` and `CanvasText`. Checkboxes fall back to the system's own; radios redraw with a `Highlight` dot.

## Do's and Don'ts

### Do:
- **Do** use the existing tokens; add a theme value to light, dark, the `prefers-color-scheme` block and contrast together.
- **Do** keep one felt key per view; step any second action down to a white key, a text line or a disclosure.
- **Do** build new pressable things from the key recipe: square top, `0 0 12px 12px` front, ink top edge, 5px lip, 3px press.
- **Do** put new working surfaces in a square card with the 3px ink top rule and 24px padding.
- **Do** use the shared disclosure markup for anything closed by default.
- **Do** mark every state by shape as well as colour: a felt line, a triangle, a filled radio, a thicker border.
- **Do** make every drawing `aria-hidden` and give it forced-colours and reduced-motion rules.
- **Do** keep targets at 44px or more and spacing on 24, 48 and 96.

### Don't:
- **Don't** set anything but the homepage H1 in Bodoni Moda; use Atkinson 700.
- **Don't** use felt for decoration, section accents or a second primary key; use ink or `--rule`.
- **Don't** split a bar's sentence across elements to fit a drawing; draw above it, `aria-hidden`.
- **Don't** use `#c42539` for a line or ring in dark; use `--felt-edge`.
- **Don't** round a container or a field; keep them square.
- **Don't** add hover lifts, entrance animations or scroll effects; only a press and playback move.
- **Don't** mark a state by tint alone; add a line, shape or weight.
