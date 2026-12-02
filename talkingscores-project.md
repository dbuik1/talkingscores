Repo: dbuik1/talkingscores (public fork of bentimms/talkingscores, Django). No agent kit: kit skill skips public forks; CLAUDE.md copy rules + scripts/check_copy.py hook apply instead.

Ownership split set up 2026-10-30 across parallel threads:
- Settings/menus redesign (branch redesign-settings-menus): options.html, reader toolbar + settings panels in lib/talkingscore.html, score.js, player.js status strings, speech.js (speaking voice picker + optional Kokoro natural voice download).
- Read-aloud engine (feat/read-voices-and-chords): bar markup, beats.html, new options chk_separate_voices ("Each voice on its own line"), chk_chord_symbol_line, chord_symbol_reading (name/notes/written/none).
- Site copy (claude/site-copy-clarity): all other templates; renamed "Generate talking score" to "Create talking score".
- Share links / MIDI player / library: adds #share-link, #copy-share-link in the Download disclosure, /midi-player page, default_options() in views.py reading the Options form defaults.

Term clash to avoid: "voice" = a musical voice within a part; the TTS speaker is "speaking voice".

Design canvas (approved state pending): https://claude.ai/artifact/4qd5PCFCZp2cfdqA2ZDECa ; review doc: https://claude.ai/artifact/8DTGfKg9EUjrrbbTduNVGh

Status 2026-10-30: settings/menus redesign is PR #10 (dbuik1/talkingscores). Natural voices (kokoro-js) are gated by env DJANGO_NATURAL_VOICES, off by default; turning on widens the score page CSP only (settings.READER_POLICY_WITH_NATURAL_VOICES). Decision card pending with David: allow hosts / self-host / device voices only. Sandbox network blocks jsdelivr and huggingface, so the voice download was never tested end to end. test_scores/ is gitignored, so 4 ReviewedEngineTests always error in fresh clones (missing fixtures), on master too.

Status 2026-10-31: PRs #6-#13 all squash-merged into master (fingering options now a "Fingering" section in the #10 Options layout; image-upload scores get the owner cookie). The natural voice decision is still unanswered; master ships with it off. The auto-mode classifier blocks force-pushes, so conflicts are resolved by pushing a merge of master into the PR branch, not by rebasing. No CI on the repo: test locally (286 tests, only the 4 missing-fixture errors).

Status 2026-11-02: PRs #14 (fingering for other instruments), #15 (MIDI playback audit) and #16 (persistent media) squash-merged into master after a combined local test run (301 tests, only the 4 fixture errors). Still open: #4 (orchestrator config: plan mode default, hook blocking main-session writes) and #5 (standing rules + test-output filter hook), both from Sept 2026, conflicting with master; master already has Standing rules in CLAUDE.md. David chose to close both; closed 2026-11-02, no open PRs left. David must still attach a Railway volume at /data for #16 to take effect.
