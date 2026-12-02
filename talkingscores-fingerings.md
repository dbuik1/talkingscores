Doc: https://claude.ai/artifact/B8MVM1GbzFpZ5qTB58k7fH

Verdict: automatic fingering is feasible; no proof it can't work. Piano models agree with one pianist ~67% (ArGNN, open code github.com/PRamoneda/Automatic-Piano-Fingering) vs 71% expert-expert; lenient "any expert" match 85.5% vs 90.8% human. "Chopin" = PIG dataset's Chopin subset (10 pieces x 5 pianists). PIG/ThumbSet/SKY-Piano licences are research/on-request; PDMX and our own read scores are the clean training route.

Plan proposed: (1) speak printed fingerings (MusicXML <fingering>; Audiveris needs its fingering switch on, documented digits 0-4, so test piano finger 5 in the 20-score trial, see [[talkingscores-omr]]); (2) suggested piano fingerings, own model with hand assignment + hand size/level inputs; (3) present as hand positions and shifts, full per-note line per bar/phrase on demand (David's per-group toggle instinct, extended); (4) guitar, wind/brass charts, strings last. Setting: off / printed only / printed plus suggestions. Generated ones always worded "suggested".

Decided 2026-10-30: default read-out is hand positions and shifts, with every finger for a bar or phrase on demand (David picked it on the card). Still open: adding the Audiveris fingering switch to the reader trial.

Built 2026-10-31: PR #13 (branch feature/fingering), merged to master 2026-10-31. lib/fingering.py holds plan() (Parncutt-style cost DP, printed fingers fixed) and describe(); setting RenderSettings.fingering printed|suggested|none (Options "Say fingering", not a wording field). Known gap: broken-chord arpeggios come out 1 2 1 2; first-order costs can't see 3-note context. Next: trained model replacing plan(), hand size/level inputs, guitar.

2026-10-31: PR #14 (branch feature/fingering-instrument, merged 2026-11-02) adds lib/instrument_fingering.py: guitar (string+fret DP), violin first position, B flat trumpet valve chart; Options "Fingering for" (RenderSettings.fingering_instrument: score|piano|guitar|violin|trumpet). Another instrument sets printed fingers aside. Woodwinds, upper violin positions, bass/alt tunings and printed guitar string/fret marks not done.
