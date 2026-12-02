2026-11-09 audit of master 2a8c1ea, report only. Doc: https://claude.ai/artifact/S9buFo3vwn8NzHy9g13ZrE

Top fixes in order: (1) hairpins read backwards in multi-voice bars (lib/talkingscoreslib.py _add_dynamic_spanners uses voice-relative offsets; To a Wild Rose bar 3), (2) closed groups display:none so headings/find can't reach other bars (score.css:36), (3) Go to a bar focuses group not bar and shows counted not printed number, (4) no single-bar/range playback, (5) parts as headings + "P1" fallback names, (6) link fetch deadline doesn't hold vs trickling server (models.py:176), (7) no cap on concurrent generation; /download/html rebuilds every GET, (8) no scheduled cleanup, disk grows, (9) no CI + 4 uncommitted test fixtures, (10) three-word share names guessable (1M combos).
Verified clean: axe-core 0 violations on 9 pages, XSS, path traversal, SSRF, XXE, CSRF. Not tested: real screen reader, braille, audio.
Architecture verdict: lib/ engine fine; Django layer hard to change; options defined in 6 places — one options schema module is the biggest refactor win, after CI.

Related: [[talkingscores-project]], [[talkingscores-repo]]

2026-11-09: David chose "All ten, reader fixes first". PR #23 (fix/reader-audit): fixes 1-5. PR #24 (fix/server-audit): fixes 6-10, adds .github/workflows/tests.yml (first CI), commits the 4 missing fixtures (git add -f, test_scores/ stays gitignored), fixes join_split_bars offset bug. Suite on #24: 308 pass. Both add a "November 2026" change-log entry: whichever merges second needs it joined (merge master into the branch, no force-push).
New settings: DJANGO_SCORE_GENERATION_CONCURRENCY (2), DJANGO_CLEANUP_EVERY_HOURS (24, 0 under DEBUG; runs from wsgi.py via talkingscoresapp/housekeeping.py). Upload share names now words + 3-digit number (David had chosen three words on 2026-10-30; fix 10 in the audit he approved changes that).
2026-11-09 23:11Z: David said "Merge them all"; #24 then #23 squash-merged into master (1c0c369), CI green on both. Merging own PRs via `gh api -X PUT .../pulls/N/merge` worked this time once David asked. Change-log entries joined into one November 2026 entry.
