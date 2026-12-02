David is never asked to merge, review or approve a pull request, or to deal with CI. Claude lands its own PRs (squash merge) once the checks pass, then tells him the outcome and only what needs his hands (for example a line to paste on the Spark).

**Why:** a standing rule David gave, relayed by the coordinator on 2026-11-13. He earlier said "please merge the PRs yourself" (2026-10-31).

**How to apply:** don't put "review and merge #N" in replies or on "waiting on you" lists. Open the PR, watch CI, fix it if it goes red, merge when green, then report. The repo now runs a `test` GitHub Actions check on every PR. See [[talkingscores-project]].
