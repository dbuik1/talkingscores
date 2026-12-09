---
name: Talking Scores
description: Urtext with barlines – the page set like a printed part, its rules drawn as barlines
colors:
  paper: "#f4f1ea"
  card: "#fbf9f4"
  ink: "#1c1b19"
  muted: "#4a4740"
  rule: "#736e64"
  hairline: "#b8b2a6"
  accent: "#2f4a6b"
  accent-hover: "#233a56"
  accent-edge: "#142235"
  accent-ink: "#ffffff"
  sounding: "#e3e8ef"
  key-hover: "#ece8df"
  panel2: "#e5e0d5"
  error: "#9e2a1e"
typography:
  headline:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, Verdana, system-ui, sans-serif"
    fontSize: "clamp(2.25rem, 1.6rem + 2.4vw, 3.25rem)"
    fontWeight: 800
    lineHeight: 1.1
    letterSpacing: "-0.015em"
  title:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, Verdana, system-ui, sans-serif"
    fontSize: "1.75rem"
    fontWeight: 700
    lineHeight: 1.2
  body:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, Verdana, system-ui, sans-serif"
    fontSize: "1.375rem"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "lnum, pnum"
  label:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, Verdana, system-ui, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 700
    lineHeight: 1.2
  hint:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, Verdana, system-ui, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 400
    lineHeight: 1.45
rounded:
  none: "0"
spacing:
  space-1: "0.25rem"
  space-2: "0.5rem"
  space-3: "1rem"
  space-4: "1.5rem"
  space-5: "2rem"
  column: "52.5rem"
components:
  button-key:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    rounded: "{rounded.none}"
    padding: "0.5rem 1rem"
    height: "3rem"
  button-key-hover:
    backgroundColor: "{colors.key-hover}"
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.accent-ink}"
    rounded: "{rounded.none}"
    padding: "0.5rem 1.5rem"
    height: "3.25rem"
  button-primary-hover:
    backgroundColor: "{colors.accent-hover}"
  input-text:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    rounded: "{rounded.none}"
    padding: "0 1rem"
    height: "3rem"
---

# Design System: Talking Scores

Source of truth: `talkingscoresapp/static/css/site.css` (tokens, shell, shared controls, homepage, Options, Find a score, change log), `score.css` (the talking score page, also used by `lib/talkingscore.html` and its downloads) and `pages.css` (every other page). The build brief is `design/site/style2/F-build-brief.md`. Where this file and the CSS differ, the CSS is right.

## Overview

**Creative North Star: "Urtext with barlines"**

The page is set like a printed part: words in one sans-serif face on warm paper, with rules drawn as barlines. Each mark has one meaning, so a thick line, a double line or a tint tells the reader something. Every view has one primary task in slate; everything else is a line of words, a plain key or a disclosure.

**Key Characteristics:**
- One face, upright: Atkinson Hyperlegible Next at 400, 700 and 800.
- Square corners everywhere; no shadows.
- One accent, slate, for the primary key, link underlines, the current-page marker and the focus ring.
- Rem throughout, so browser text size and zoom scale the whole page; 320 CSS px wide is the reference layout.

## Colors

Themes switch on `html[data-theme="light|dark|contrast"]`; with no stored choice, `prefers-color-scheme: dark` applies the dark set. Every value is a custom property in `site.css`. Add a theme value to light, dark, the `prefers-color-scheme` block and contrast together.

| Token | Light | Dark (warm) | Contrast | Role |
| --- | --- | --- | --- | --- |
| `--paper` | #f4f1ea | #1a1815 | #000000 | Page ground |
| `--card` | #fbf9f4 | #221f1b | #000000 | Field and key ground, boxes |
| `--ink` | #1c1b19 | #eee8dc | #ffffff | Text, barlines, meaningful rules |
| `--muted` | #4a4740 | #c9c2b4 | #ffffff | Hints, secondary lines |
| `--rule` | #736e64 | #8f887c | #ffffff | Rules a reader needs, disabled key outline |
| `--hairline` | #b8b2a6 | #4a453e | #ffffff | Decorative separators only |
| `--accent` | #2f4a6b | #a9bedb | #ffff00 | Link underlines, ticked box, focus, current page |
| `--accent-ink` | #ffffff | #1a1815 | #000000 | Words on an accent fill |
| `--accent-hover` | #233a56 | #c2d2e8 | #ffff66 | Accent under the pointer |
| `--primary` | = `--accent` | #3b5878 | = `--accent` | Primary key fill |
| `--primary-ink` | #ffffff | #eee8dc | #000000 | Primary key words |
| `--primary-hover` | #233a56 | #46668a | #ffff66 | Primary key under the pointer |
| `--primary-edge` | #142235 | #eee8dc | #ffffff | Primary key's 6px right edge |
| `--primary-border` | #142235 | #3b5878 | #ffffff | Primary key's thin sides |
| `--sounding` | #e3e8ef | #2c3440 | #3d3d00 | Playing tint, chosen card |
| `--key-hover` | #ece8df | #2a2622 | #1a1a1a | Hovered key, row or summary |
| `--panel` / `--panel2` | #ece8df / #e5e0d5 | #26231f / #332f29 | #1a1a1a / #333333 | Pressed key fill |
| `--error` | #9e2a1e | #f2a49b | #ffb3b3 | Error borders, icons and words |
| `--link` | = `--ink` | = `--ink` | #75e9fc | Link words |
| `--focus` | = `--accent` | = `--accent` | = `--accent` | Focus ring |

Stated ratios (from the `site.css` comments):
- **Light, on `--paper`:** ink 15.6:1, muted 8.3:1, accent 8.4:1, rule 4.1:1 as a graphic.
- **Dark, on `--paper`:** text 14.5:1, muted 10.0:1, accent 9.3:1, rule 5.1:1, error 8.9:1. On `--sounding`: text 10.3:1, muted 7.1:1. Primary key words on its fill: 6.0:1.
- **Contrast:** white on black, yellow for everything the reader acts on.

`--select-chev` holds the select chevron as a data URL in each theme's ink. Print forces white paper, black ink, `--note: 20pt` and hides controls. Older token names (`--felt`, `--lit`, `--chosen`, `--board*`, `--lift*`) remain as aliases for `pages.css` and `score.css`; new rules use the current names.

## Typography

**Font:** Atkinson Hyperlegible Next, variable 200–800, Latin and Latin Extended files (`fonts/atkinson-hyperlegible-next-latin*.woff2`); only the Latin file is preloaded in `base_site.html`. Fallback Atkinson Hyperlegible, Verdana, system-ui, sans-serif. No other face. The Options sample for a monospaced style is the one exception, set in Atkinson Hyperlegible Mono with system fallbacks.

Weights 400, 700 and 800. No italics anywhere: `em, i, cite, var, dfn, address { font-style: normal }`, and `em`, `i` are 700. Figures are lining and proportional; bar numbers and the position are tabular. The slashed zero is the face's own and has no plain alternate.

### Hierarchy
- **Page title** (800, `clamp(2.25rem, 1.6rem + 2.4vw, 3.25rem)`, 1.1, −0.015em). A score's title is `clamp(1.75rem, 1.25rem + 2.5vw, 3rem)`, 800. At max-height 420px: 1.625rem (1.5rem for a score's title).
- **Headings** (700): h2 1.75rem/1.2, h3 1.5rem/1.25, h4 1.375rem/1.3. Group heading 1.5rem (1.375rem on phones); bar number 2rem from 641px, 1.75rem below, 1.5rem on phones.
- **Lead** 1.5rem/1.45 (1.375rem on phones). **Body** 1.375rem/1.5. **Key labels** 700 at 1.25rem (1.125rem in the score toolbar). **Hints and meta** 1.125rem, never smaller; `--muted`.
- **Note text** `--note`: body size by default; 40px Large, 56px Extra large; sized on its own.

`data-interface="large|xlarge"` sets the root to 125% or 150%, so keys, labels and hints grow while note text keeps `--note`.

## Layout

- **Column.** 52.5rem (`--column`), with a 1.5rem gutter each side (1rem at 640px and under). Single column by default; wider layouts are additions.
- **Spacing.** `--space-1` to `--space-5`: 0.25, 0.5, 1, 1.5, 2rem. Blocks sit `--head-space` apart: 2rem, 1.5rem at 640px and under, 1rem at max-height 420px. Padding inside a box is 1rem.
- **Reference width.** The site looks its best at 320 CSS px (400% zoom): one column, no sideways scroll, nothing clipped, long titles and URLs wrap with `overflow-wrap: anywhere`.
- **Pinning.** Nothing is sticky or fixed under 641px wide or 600px tall. At 641×600 and up the score toolbar (`html.pin-controls`), the Options submit row and the change log dates stick. The one exception is the score page's `.stop-bar`, fixed at the foot of the window during playback while the toolbar is off screen.
- **Short windows** (`max-height: 420px`, such as 1280×1024 at 400%): headings, leads and gaps close up so the page's first control is on the first screen; on the score page the facts move below the toolbar.
- **Narrow rows** (`max-width: 30rem`): a list heading takes the whole line and Open all drops beneath it.

## Elevation & Depth

Flat. No shadows on keys, boxes or the pinned toolbar; depth is drawn with rules. A pinned toolbar has ink rules above and below and an 8px strip of paper under its foot. A pressed key takes an inset ink line along its top.

## Shapes

Every corner is square (`border-radius: 0`); radios are the only circles. Icons are drawn on a 24px grid with a 2px or 2.25px stroke, square caps and mitred joins, always beside words.

**Border weights.** 2px ink for things the reader types into, picks from or ticks: text fields, selects, checkboxes, radios, keys, the text size boxes on the reading page. 1px `--rule` for boxes that hold choices or controls: option cards, the drop box, the search panel, callouts, panels.

### Barline vocabulary
- **Start barline:** 2px ink (`--barline`) down the left of each bar.
- **Double barline:** two 2px lines 3px apart; the end of a group or of an excerpt that stops before the end of the score.
- **Final barline:** a thin line 3px clear of a 6px thick one (`--final`); the last bar of a score, and above the page footer.
- **Thick 6px right edge:** marks an action key. Nothing else takes it.
- **Disabled key:** outline only, 2px `--rule`, no thick edge, no fill, muted words.
- **Playing:** a tint (`--sounding`) behind the bars, and each playing bar's start barline drawn 3px in the accent (`--playing-line`), 8:1 against the paper in light and 9.3:1 in dark. Never 6px: a thick line means the end.
- **Simile sign** (`.simile::before`, a slash between two dots, drawn as a mask) leads "Same rhythm as bar N".

## Components

### Keys (`.btn`, `.file-key`, native file button)
- **Key:** square, 2px `--edge` border with a 6px right edge, `--card` ground, 700 at 1.25rem, at least 3rem tall. Hover fills `--key-hover`. Pressed (`:active`, `.sounding`, `aria-pressed="true"`): `--panel2` fill and `inset 0 3px 0` ink. Nothing lifts or moves.
- **Primary** (`.btn.primary`, `.btn.listen`): one per view. `--primary` fill, `--primary-border` sides, `--primary-edge` thick edge, at least 3.25rem tall and `min(10em, 100%)` wide. Pressed: `inset 0 4px 0` in the edge colour.
- **Disabled** (`:disabled`, `aria-disabled="true"`): outline only, as above; the padding takes back the thick edge's width so the key keeps its size. `aria-disabled` keeps focus.
- **Label swap:** `.when-idle` / `.when-sounding` inside one key; play keys hold the width of their longer label.
- **File key:** `<label class="file-key"><input type="file">Choose a file</label>` with `.file-name` after it; the ring shows on the key.

### Text button (`.text-btn`)
A button drawn as a link: 700 at 1.125rem, underlined 2px in `--accent`, 3px on hover, 2.75rem target, no box.

### Open all (`.list-head`, `.list-block`, `expand-all.js`)
Every list of two or more disclosures has one Open all control above it.
```html
<div class="list-head"><h2>…</h2><button class="text-btn" type="button" data-expand-all="#list-id" hidden>Open all</button></div>
```
`expand-all.js` opens or closes every `details` inside the element `data-expand-all` selects, unhides the button, sets its text to "Close all" only while all are open, and mirrors that in `aria-expanded`. The row sits 0.25rem above the list's top rule; a row with only a hidden button is not shown. `.list-block` stacks an intro line with its list 0.5rem apart. On the talking score page `.score-tools` places the same control at the right of the first group heading, opening every closed group.

### Disclosures
```html
<div class="disclosures">
  <details>
    <summary><svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"></path></svg>Name</summary>
    <div class="disclosure-body">…</div>
  </details>
</div>
```
`.disclosures`: 1px ink rule above, hairlines between and below. Summary: 700 at 1.375rem, at least 3rem, hover fills `--key-hover`; `.current` adds a muted second line. Body indents 2rem (0.25rem at 640px and under). `details.plain` drops the rules. `.chev` is the one chevron on the site: 1.1em, current colour, centred on the first line, turned 90° when open (160ms).

### Fields and selects
`.input`: square, 2px ink, `--card`, 3rem tall, 1.25rem. `select`: same border, `appearance: none`, the drawn `--select-chev` at the right, 400 weight, full line up to 36rem. Labels above their field, 700. Invalid: `--error` border and an icon line (`.field-status.error`); focus ring in ink. Checkboxes: 1.5rem, 2px ink, ticked fills `--accent` with a tick. Radios: 2px ink ring, an ink dot when chosen.

### Option cards (`.card`)
1px `--rule`, `--card`, 1rem padding, radio and name in a grid; sample in its own column from 64rem. Chosen: `--sounding` fill, ink border with a 1px inset ink ring, filled radio. No thick right edge. The focus ring goes round the card.

### Bars
- **Homepage example:** `.example-bars` holds `.bar-frame` items; the last takes `.double-end`. `.bar-frame.final` is for the last bar of a whole score. Under 641px the double barline runs down the right of the whole stack.
- **Talking score page:** each `.bar` has the start barline; the group's `.bars` wrapper draws the closing double barline full height, with the thick final line on the score's last group (`--end-line`). The bar number stands on a 1px ink rule. While `body[data-playing]`, the current group's `.bars` takes `--sounding` and each bar's start barline turns 3px accent. `.score.dense` tightens the bar padding.

### Talking score toolbar
1px ink rules above and below; the status line heads it. Previous, the position link (tabular, width set by script) and Next; then Read aloud, Play this group (primary) and Play the whole score. Under 641px, Previous and Next become 3rem arrow keys either side of the position and the play keys take rows of their own. `.disc-row` sets the four panel names as one row of 700 names; an open name is underlined in `--accent`.

### Error callout (`.error-callout`)
2px `--error` border, `--card`, 1rem padding, an alert icon beside the heading, items in 700 linking to their controls. Takes focus on load; ringed in ink.

### Waiting pages (`.wait-bars`)
Four empty bars from a start barline to a final barline, on a 1px `--rule` stave line; one bar at a time takes `--sounding` with an accent band across its lower third, moving each second. Every inner barline stays thin. Reduced motion holds the band still in the first bar.

### Header and footer
Header: the site name (800, 1.5rem) left, links right, wrapping under the name when the row is full; a 1px ink rule under both. The current page's link keeps its weight and takes a 4px underline, so links never shift between pages. Footer: the final barline above it, the credit and links in one wrapping row at 1.125rem.

### Focus
`outline: 3px solid var(--focus)` with a 2px offset: slate in light, #a9bedb in dark, yellow in contrast. An invalid field and the error callout are ringed in ink.

### Motion
Fills change in 120ms ease-out; the chevron turns in 160ms on `--ease-key`. The waiting bars move once a second. Nothing else animates. Reduced motion turns transitions off, stops the waiting bars and makes scrolling instant.

### Forced colours
Keys, fields, cards, panels and boxes take `CanvasText` borders; the primary key `ButtonText`. Focus, a playing bar's start barline and a chosen card's 4px border use `Highlight`. Checkboxes fall back to the system's own; radios redraw with a `Highlight` dot. The simile sign and error icon are redrawn in `CanvasText`; barlines and rules take `CanvasText`.

## Do's and Don'ts

### Do:
- **Do** use the tokens above; add a theme value to all four theme blocks at once.
- **Do** keep one primary key per view; step a second action down to a plain key, a `.text-btn` or a disclosure.
- **Do** give every action key the 6px right edge, and nothing else.
- **Do** use 2px ink borders for things the reader types into, picks or ticks, and 1px `--rule` for boxes that hold choices.
- **Do** put Open all above every list of two or more disclosures, using `data-expand-all`.
- **Do** mark state by shape or weight as well as colour: a tint with a border, a filled radio, a bold link with a 4px underline.
- **Do** check every new layout at 320 CSS px wide and at 320×256.
- **Do** make drawings `aria-hidden` and give them forced-colours and reduced-motion rules.

### Don't:
- **Don't** pin anything under 641px wide or 600px tall; only the stop bar during playback is fixed.
- **Don't** use a thick barline for anything but an action key's edge, a final barline or the footer.
- **Don't** mark state with a thick coloured left stripe; use the `--sounding` tint and the 3px playing barline.
- **Don't** set any word in italics or in a face other than Atkinson Hyperlegible Next; emphasis is weight.
- **Don't** round a corner or add a shadow.
- **Don't** bring back the 88-key header strip, the homepage mini keyboard, the beat strips above bars, the "now" triangle, felt red, the keyboard logo, or the serif and display faces (Bodoni Moda, Source Serif).
