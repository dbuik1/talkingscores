Repo dbuik1/talkingscores is a public fork of bentimms/talkingscores, so the agent kit is not installed there.

- Run Django tests with `DJANGO_DEBUG=true python3 manage.py test`. Without it, settings.py refuses to start because DJANGO_SECRET_KEY is unset, and SSL redirects cause 301 failures.
- As of 2026-10-29, 4 `ReviewedEngineTests` errors already happen on master: test_scores/split-bar.musicxml, drum-kit.musicxml, triplet-without-brackets.musicxml and two-triplet-groups.musicxml were never committed.
- JS tests: `node --test` in talkingscoresapp/static/js/tests.
- talkingscores.org (the original site) is blocked by the sandbox proxy for curl, but WebFetch can reach it.
- Termbase decision (2026-10-29): the action that makes a talking score is "Create talking score", not "Generate".
