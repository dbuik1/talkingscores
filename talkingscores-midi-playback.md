Audit of MIDI playback done 2026-10-31, fixes in PR #15, merged 2026-11-02. Audit doc: https://claude.ai/artifact/24nseV85hQwikh9KWaeMQj

- music21's MIDI writer runs expandRepeats itself, so excerpts must have Repeat barlines AND RepeatExpressions (D.C., Fine, Segno) stripped (`remove_repeat_marks`), or groups fail or jump.
- Whole score plays with repeats (`?repeats=1`); groups play as written (David confirmed 2026-11-09: keep groups as written). Order comes from expanding part 0 only and applying it to every part (per-part expansion gave different lengths on Paganini).
- MIDI file names: `{score}p{MIDI_FORMAT}[r]b{start}e{end}.mid`. Bump MIDI_FORMAT in lib/midiHandler.py whenever generated audio changes, so cached files are not served; cleanup_midi derives its regex from it.
- Each file has a trailing marker track ("bar N" meta 0x06); player.js reads it for spoken bar numbers and drops that track before lining tracks up with parts.
- player.js assigns each part its own synth channel (`assignChannels`), percussion on 9.
- MusicXML octave-shift pitches are already sounding pitch in music21 (Ottava.transposing=False) — not a bug.
- Known gaps: tempo words without a number play at 120; parts with no midi-instrument play as piano; grace notes always on the beat; sampled channels and limiter never heard in a real browser (sandbox has no audio).
- Audit harness pattern: write MusicXML → MidiHandler.make_midi_file → node reads it with player.js's `TalkingScoresPlayer.reading` (see tests/read-midi.mjs, `PlaybackFollowsTheScoreTests`).

Related: [[talkingscores-repo]], [[talkingscores-project]]
