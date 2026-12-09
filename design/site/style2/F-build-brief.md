# Build brief: style F across Talking Scores

Source boards: design/site/style2/F-home-desktop, F-home-phone, F-score-desktop, F-dark (.dc.html; shots in /tmp/style2/shots/F-*.png). The owner picked F with these changes, which override the boards:

1. Sans-serif only. Atkinson Hyperlegible Next for everything, headings included (weights 400, 700, 800). Remove Source Serif, Bodoni Moda and their font files and @font-face rules.
2. No italics anywhere. Titles, tempo words, composer names, `em`, `i`, `cite`: upright. Add a global `em, i, cite, var, dfn, address { font-style: normal }`. Emphasis, where needed, is weight.
3. An expand-all control: every list of two or more disclosures (details) gets one "Open all" key above it that becomes "Close all" when all are open (aria-expanded on the key reflecting state; announce nothing extra). On the talking score page the same control opens every closed group.
4. Default text much bigger: body 1.375rem (22px at default zoom), line height 1.5; hints never below 1.125rem; headings scale from there. Everything in rem so browser text size and zoom scale it.
5. Reflow first. The site must look its best at 400% zoom = a 320 CSS px wide viewport, and 1280x1024 at 400% is 320x256 CSS px: nothing may be sticky or fixed when the viewport is under 600px tall or under 640px wide (pinned toolbar, Options submit bar). Single column by default; wider layouts are enhancements. No horizontal scroll at 320px; nothing clipped; long words (titles, catalogue numbers, URLs) wrap.
6. No unnecessary spacing. Spacing scale 4/8/16/24/32 (0.25/0.5/1/1.5/2rem). Section gaps 2rem max at desktop, 1.5rem at narrow widths. Padding inside boxes 1rem. No empty bands.

Look (from F):
- Light: paper #F4F1EA, card/field ground #FBF9F4, ink #1C1B19, secondary #4A4740 (hints, ≥7:1), rule #B8B2A6 for hairlines (decorative only) and ink for meaningful rules, one accent slate #2F4A6B (primary key fill, links underline, current-page marker, focus ring).
- Dark (reader-chosen and prefers-color-scheme: dark): ground #14181E, surface #1A1F27, text #ECE7DC, secondary #B7B1A4, accent #A9BEDB (primary key fill with #14181E text), rule #4A5260.
- Contrast theme: keep the existing contrast theme's black/yellow values.
- Header: site name left, nav links right (wrapping below at narrow widths), a 1px ink rule under it. No keyboard strip, no logo drawing beyond the existing small mark if one is needed (drop it if it is a keyboard).
- Keys (buttons): square corners, 2px ink border, a 6px thick right edge like a final barline; white-ish ground for secondary keys, slate fill for the one primary key per view with the thick edge separated by a 3px gap (as on the board). Pressed: inset; no lift animations. Height ≥ 3rem.
- Bars: the homepage example and the talking score page frame each bar with a start barline (2px ink line on the left); a group ends with a final double barline (thin + thick) on the last bar. No boxes or cards round bars.
- "Same rhythm as bar N": a small simile sign (CSS/SVG, aria-hidden) before the text.
- Footer: a double rule (thin + thick) above it, links in one wrapping row.
- Removed entirely: the 88-key header strip, the homepage mini keyboard and its caption, the beat strips (rhythm drawings) above each bar, the "now" triangle, felt red. Playback highlight of the sounding group: slate left barline thickened to 6px plus a light slate tint (#E3E8EF light / #232B38 dark), and the status line names what is playing.
- Focus: 3px slate outline, 2px offset; on dark, #A9BEDB.
- Forced colours and reduced motion rules carried over.

Keep every id, aria attribute, behaviour and test-relied string; update tests together with any markup they check (beat-strip / keys-row assertions go with the drawings). Copy stays as it is now unless a string only described a removed drawing.
