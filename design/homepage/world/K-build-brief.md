# Build brief: the "Keys and beats" world across Talking Scores

Repo /home/user/talkingscores, branch claude/project-thread-9qqcyr. Read CLAUDE.md and follow it. Load skill `anthropic-skills:impeccable`: read reference/copy-guard.md before any string or comment, reference/craft-floor.md before UI edits. Do NOT commit. Use Edit for targeted changes in files other agents may touch; never git checkout/stash/reset.

SOURCE OF TRUTH (read the files and look at the shots):
- Boards: design/homepage/world/K-desktop.dc.html, K-phone, K-dark, K-playing, K-system (screenshots /tmp/canvas/shots/K-*.png). The system sheet K-system defines palette roles, type, corners, spacing (24px white key, 168px octave), motion grammar.
- The current built site (S3 style) in talkingscoresapp/static/css/site.css, score.css, templates and lib/talkingscore.html. Keep all its behaviour, accessibility work, theme machinery (html[data-theme] light/dark/contrast, prefers-color-scheme, data-size, data-interface), error handling and tests; replace the look.

COUNCIL FIXES TO APPLY ON TOP OF THE BOARDS (all three judges picked K, 7.5-8; these take it to 9):
1. Bodoni Moda only for the H1 (48px and up, opsz max, weight 600-700). Every other heading, bar number and label in Atkinson Hyperlegible Next 700. Self-host Bodoni Moda as a woff2 subset (latin) in talkingscoresapp/static/fonts/ like the Atkinson files already there (OFL text alongside); preload nothing but Atkinson regular.
2. A bar's words stay ONE unbroken sentence in one text element (screen readers and braille displays read it whole). The beat cells / duration lines are a visual strip drawn ABOVE the sentence, aria-hidden, not a text container.
3. Phone: no empty cells or stray rules; strip simplified to the duration lines with beat ticks; sentence beneath.
4. The form wins the first viewport: label above the field, primary key full width of the field column, 56px+, heavier top rule on the form card.
5. Dark theme: felt edges and focus ring #F07583; #C42539 only as fills.
6. Rule grey darkened to about #77726A (3:1+ as a non-text graphic on key white).
7. The sounding beat cell gets a non-colour marker too (felt top line plus a small "now" triangle), not tint alone.
8. Forced-colours rules for keys, cards, focus and the strip.
9. From the Talking book world: the primary key carries a raised home dot (like the bump on F and J), aria-hidden.
10. The slashed zero is a property of Atkinson Hyperlegible Next with no plain alternate; leave it.
11. The 88-key fallboard header strip is aria-hidden decoration with middle C marked; keep it light on phones (one octave each side of middle C is enough there).
12. prefers-reduced-motion: keys marked one beat at a time with no movement; no other motion.

COPY: use the homepage strings exactly as on the K boards (H1 "Talking Scores", "Make a talking score", "Make talking score", "Use a link instead", "Example scores", "Limits" and so on; the full list is the COPY section of /tmp/canvas/world-brief.md). Keep the reads_images variants and every error/status string the current templates have. The owner is choosing between text versions; to make swapping cheap, keep every homepage string in the template (no strings in CSS or JS beyond status lines).
