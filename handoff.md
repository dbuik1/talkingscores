Talking Scores (dbuik1/talkingscores, a public Django fork of bentimms/talkingscores, default branch master, hosted on Railway) turns sheet music into talking scores that blind and low-vision musicians can read with a screen reader or speech, bar by bar, with a MIDI player.

Goal: make the reader clearer and more complete for blind musicians, and let people bring any score, including PDFs and photos of printed music, guitar tabs and fingerings, then share it by a memorable short link.

David's standing notes (in his words, from project memory):
- Questions go on decision cards, never as doc comments or inside a reply.
- Never ask David to merge, review or approve pull requests, or to deal with CI. Land your own PRs when green.
- David never reviews test changes: don't ask him to approve them. Threads decide test changes themselves, checked against his standing rules.
- Anything David must run himself is one checked script and one line to paste.

Decided:
- Each voice on its own line; chord symbols on their own line (PR #7). "Create talking score", not "Generate". "Voice" means a line within one part; the speech engine is the "speaking voice".
- Settings and menus redesigned for screen reader and low-vision readers (PR #10). Natural voices (kokoro-js) ship off behind DJANGO_NATURAL_VOICES; David has not yet chosen between allowing the hosts, self-hosting or device voices only.
- Short share links use titles plus music words (PR #9); no short domain yet. Scores start private; listed uploads share the talking score only, with a rights tick.
- Fingering: hand positions and shifts by default, every finger on demand (PRs #13, #14). Guitar tabs: shape and position first, every note on demand; all tab sources, MusicXML first (not built yet).
- MIDI playback fixed for repeats, transposing instruments and grace notes (PR #15). Scores and short links live on a Railway volume (PR #16); David must attach a volume at /data for it to take effect.
- 2026-11-09 audit fixes merged (PRs #23, #24, CI now runs the tests on every PR).
- Reading scores from images: Audiveris is the reader for the site (only one with dynamics and lyrics); Transcoda is the base for our own reader. David chose to start building our own reader now.

Open thread as of 30 Nov:
- dbuik1/talkingscores, "Explore reading scores from images". All its PRs are merged (last #28 Audiveris part-name fix, #29 own-reader step 1). Next: Transcoda training on the Spark (`bash ~/omr/talkingscores/omr_bench/spark_transcoda.sh`) and a bench rerun (`spark_bench.sh run`) to confirm #28 fixed the Audiveris quartet regression. Lia runs these on the Spark now rather than asking David. When either result comes back, read it, fix failures, then plan step 2 (keep dynamics and lyrics).

Also in dbuik1/agent-kit: this project's approval-classifier thread designed Lia's decision router and merged agent-kit PRs #321 and #322; nothing open there.

Re-sent Dec 2 2026: the first move on 30 Nov didn't land in this repo's memory; every note came across this time.

This project works in dbuik1/talkingscores. It moved here from the Claude project "Talking Scores".
