2026-11-02: designed a decision router for David's agents (doc: https://claude.ai/artifact/6aTdhwKxrcFTvG2sW5r5rR).
Four lanes: Decide, Tell (acts, shows under "Handled by your agent" with undo), Ask (decision card), Stop (never).
Checks in order: Stop rule -> needs David's say (money, outbound, irreversible, new goal) -> test change (always decided; a test-integrity guard sends weakened tests back to the agent, never to David) -> model confidence (unsure = Ask).
Build path: rules file + agent-kit hook first, then decision log, then a Spark model in shadow mode, then model in charge lane by lane, then rule miner + trust report.

The "interface mockups" = Lia layouts (https://claude.ai/artifact/3Vx7xcciJDzrVyh2dJjH19) and Lia styles (https://claude.ai/artifact/HQmgsj1uDZo39BYGuBQRXH). Test-approval card replaced everywhere with "Turn on natural voices?" and the talkingscores row reads "approved its test change".

Related: [[talkingscores-project]]. David chose (2026-11-02) to build the first version as an agent-kit hook + rules file.

2026-11-02 build: agent-kit already had most of the router (honest.py test-weakening guard, approve-tests + independent review, `bin/check ask` assistant-first, runner/decide_server.py classifier). Added `approve-tests --decided` (agent-kit PR #322, kit v79) so sessions decide test changes; PR #321 made Lia assistant page Talk/Private/Agent toggle buttons. The auto-mode classifier blocked merging own PRs until David said "merge yourself" (2026-11-09); both merged that day (#322 as kit v115, #321).
