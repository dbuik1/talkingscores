---
name: user-facing-copy-guard
description: Rules for every string a reader of Talking Scores sees and every code comment in this repo. Load before writing or editing a label, hint, button, error, status line, screen-reader announcement, reader-facing README section or code comment in lib/talkingscore.html, talkingscoresapp/templates, talkingscoresapp/static/js or the Python modules that hold reader copy. Name it in the skills field of any subagent that writes copy.
---

# Copy and comments for Talking Scores

Two failures share one cause. Interface copy drifts into a stance ("a powerful,
seamless way to read music") where a fact was needed, and code comments cite
where an instruction came from ("as discussed") where a constraint was needed.
Both are text written for the implementer reaching someone who has no use for it.

The terms to use are in the termbase in `CLAUDE.md`. Use one term per concept,
from that table, in copy, comments, tests and the README alike.

## 1. Classify the source before writing

- **Rationale**: why a decision was made, what something does not do,
  background, caveats for the implementer. It goes in a commit message or a
  code comment, never on the page, verbatim or paraphrased.
- **Copy**: the least a reader needs to know what is happening or what to do
  next, written fresh from the reader's side.

If a sentence justifies ("because", "never", "always", "we chose", "note
that", "in order to") instead of describing what the reader sees or does, it
is rationale.

## 2. Register: the mechanism, not the stance

- "Checks for bars already written and skips them", not "powerful
  de-duplication".
- No "we" ("Bars 1 to 8 are playing", not "We're playing bars 1 to 8"), no
  exclamation marks, no metaphors.
- Negative parallelism ("not just X, it's Y"): delete the first clause and
  keep the one checkable fact, or cut the sentence.
- No middle dot, bullet or vertical bar as a separator inside a line: "Bar 3,
  beat 2", or two separate elements.

## 3. Budgets, then a cut pass

Buttons 2 to 4 words; labels up to 4; headings up to 6; a hint or status line
one line, up to 12 words; a sentence on screen up to 20. List each string,
give it its budget, then delete every word whose removal loses no fact:
"Saved", not "Your changes were saved successfully".

## 4. Genre rules

- **Buttons** name the outcome, verb first, and the state the control will
  enter: "Play this group", "Stop playback", "Download as braille".
- **Labels** are sentence case with no colon. **Hints** are one sentence, no
  full stop, no link. Placeholder text is never the label or the hint.
- **Errors** say what to do, in the reader's terms, with an example where a
  format matters: "Enter a bar number between 1 and 32", never "Invalid
  input" or "An error occurred". The site owns its faults: "The score could
  not be opened. Try again in a few minutes."
- **Status lines and announcements** say what is happening now, once:
  "Loading the instruments", "Playing bars 5 to 8".
- **Empty states** say what is missing, what fills it, and the action.
- **Confirmations** name the object and the consequence, and the buttons
  summarise each outcome: "Make private" and "Keep listed", never Yes and No.
- **Finished flows** name the next action, so no page is a dead end.

## 5. Code comments

- A comment states the constraint and its consequence, never its source.
  - Bad: `# As discussed, MIDI files are cached per range.`
  - Good: `# One MIDI file per range of bars; a range played again is served from disk.`
- Delete-the-pointer test: remove "per X", "as requested", "see the plan" and
  ask what still constrains anything. If nothing does, write the constraint or
  delete the comment.
- No plan steps, phases, tracks, review or feedback numbers: plans change and
  the comment becomes false.
- A comment must still be true a year after the merge. An argument for the
  change belongs in the commit message.

## 6. Renames

A changed string is followed by a repo-wide search for the old one across
templates, scripts, tests and the README; every real hit is updated. The
change log page (`talkingscoresapp/templates/change-log.html`) is annotated,
never rewritten.

## 7. The check

`scripts/check_copy.py` scans templates, inline scripts, JavaScript, the Python
modules that hold reader copy, and comments for the tells above and for the
termbase's "Never" words. It runs on every edit through `.claude/settings.json`,
in the Django suite and in CI. Run it alone with `python3 scripts/check_copy.py`.
Fix a hit by rewriting the string; widen the scanner only when a pattern is
plainly wrong for a site about music. A clean run is a cheap net, not proof:
read each string you wrote against sections 2 to 4 before finishing.
