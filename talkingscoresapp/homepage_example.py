"""The opening of a score as the reading engine writes it, for the homepage.

The words come from the engine on first use rather than a written-out copy, so
the homepage shows what a talking score of these bars reads today.
"""

import os
import re
from functools import lru_cache

from music21 import common, converter, spanner

from talkingscores.settings import BASE_DIR
from talkingscoresapp import library

ENTRY_ID = "mozart-k545-movement1-exposition"
TITLE = "Mozart, Piano Sonata in C major, K. 545"
BARS = "Bars 1 and 2"
BARS_AT_A_TIME = 2
AUDIO = "sound/examples/mozart-k545-bars-1-2.mp3"
AUDIO_PATH = os.path.join(BASE_DIR, "talkingscoresapp", "static", AUDIO)


def score_path():
    """Where the score sits in music21's corpus folder; FileNotFoundError when it is not there."""
    entry = library.get(ENTRY_ID)
    if entry is None:
        raise FileNotFoundError(ENTRY_ID)
    path = os.path.join(str(common.getCorpusFilePath()), entry["path"])
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    return path


def build_segment(path):
    """The first group of the score, as the engine writes it."""
    from lib.talkingscoreslib import HTMLTalkingScoreFormatter, Music21TalkingScore

    score = Music21TalkingScore(path)
    formatter = HTMLTalkingScoreFormatter(
        score, options={"style": "standard", "bars_at_a_time": BARS_AT_A_TIME})
    # No web path, so the bars are described without a MIDI file being written.
    formatter.build()
    return score, formatter.segments[0]


# The mini keyboard under the example runs C3 to B5: the low, mid and high
# octaves the words name.
KEYBOARD_LOW = 48
KEYBOARD_OCTAVES = 3
MIDDLE_C = 60
WHITE_STEPS = (0, 2, 4, 5, 7, 9, 11)
# Left edge of each black key in an octave of seven 24px white keys, in px.
BLACK_LEFT = {1: 15.3, 3: 42.7, 6: 87.0, 8: 113.0, 10: 139.0}
OCTAVE_NAMES = ("low", "mid", "high")


def percent(value):
    return round(value * 100, 3)


def keyboard():
    """White and black keys with their left edges and widths as percentages of the keyboard."""
    width = 168.0 * KEYBOARD_OCTAVES
    whites, blacks = [], []
    for octave in range(KEYBOARD_OCTAVES):
        base = KEYBOARD_LOW + 12 * octave
        for index, step in enumerate(WHITE_STEPS):
            whites.append({
                "midi": base + step,
                "left": percent((octave * 168 + index * 24) / width),
                "middle_c": base + step == MIDDLE_C,
            })
        for step, left in BLACK_LEFT.items():
            blacks.append({"midi": base + step, "left": percent((octave * 168 + left) / width)})
    return {
        "white_width": percent(24 / width),
        "black_width": percent(14 / width),
        "whites": whites,
        "blacks": blacks,
        "octaves": [{"name": name, "left": percent(i / KEYBOARD_OCTAVES)} for i, name in enumerate(OCTAVE_NAMES)],
        "middle_c_left": percent(((MIDDLE_C - KEYBOARD_LOW) // 12 * 168 + 12) / width),
    }


def read_notes(path, bar_numbers):
    """Each part's notes and rests in the given bars, timed in crotchet beats from the start of the first.

    Also returns each part's slurs that begin and end inside one of the bars, and the tempo in
    crotchets a minute that music21 reads for the opening.
    """
    score = converter.parse(path)
    marks = score.metronomeMarkBoundaries()
    bpm = float(marks[0][2].getQuarterBPM()) if marks else 120.0
    parts = []
    for part in score.parts:
        start = part.measure(bar_numbers[0]).offset
        notes, bars = [], []
        for number in bar_numbers:
            measure = part.measure(number)
            origin = measure.offset - start
            first = len(notes)
            for element in measure.flatten().notesAndRests:
                onset = origin + float(element.offset)
                duration = float(element.quarterLength)
                pitches = [None] if element.isRest else list(element.pitches)
                for pitch in pitches:
                    notes.append({
                        "name": "rest" if pitch is None else pitch.nameWithOctave,
                        "midi": None if pitch is None else pitch.midi,
                        "onset": onset,
                        "duration": duration,
                        "rest": pitch is None,
                        "bar": number,
                    })
            bars.append({
                "number": number,
                "start": origin,
                "length": float(measure.barDuration.quarterLength),
                "notes": list(range(first, len(notes))),
                "elements": list(measure.flatten().notesAndRests),
            })
        slurs = []
        for slur in part.flatten().getElementsByClass(spanner.Slur):
            ends = [slur.getFirst(), slur.getLast()]
            for bar in bars:
                if all(any(end is element for element in bar["elements"]) for end in ends):
                    first_onset = bar["start"] + float(ends[0].offset)
                    last_end = bar["start"] + float(ends[1].offset) + float(ends[1].quarterLength)
                    slurs.append({"bar": bar["number"], "onset": first_onset, "end": last_end})
        for bar in bars:
            del bar["elements"]
        parts.append({"notes": notes, "bars": bars, "slurs": slurs})
    return parts, bpm


def strip(notes, bar, slurs):
    """Where each note's duration line sits in a bar's beat strip, as percentages of the bar."""
    lines = []
    for index in bar["notes"]:
        note = notes[index]
        lines.append({
            "index": index,
            "left": percent((note["onset"] - bar["start"]) / bar["length"]),
            "width": percent(note["duration"] / bar["length"]),
            "rest": note["rest"],
            "onset": note["onset"],
            "duration": note["duration"],
            "midi": note["midi"],
        })
    beats = int(round(bar["length"]))
    return {
        "lines": lines,
        "beats": [{"beat": bar["start"] + i, "left": percent(i / beats)} for i in range(beats)],
        "beat_width": percent(1 / beats),
        "slurs": [
            {"left": percent((slur["onset"] - bar["start"]) / bar["length"]),
             "width": percent((slur["end"] - slur["onset"]) / bar["length"])}
            for slur in slurs if slur["bar"] == bar["number"]
        ],
    }


def beat_runs(text):
    """The sentence cut into runs, each "Beat n" marked so it can be set bold inside the one sentence."""
    runs = []
    for index, piece in enumerate(re.split(r"(Beat \d+)", text)):
        if piece:
            runs.append({"beat": index % 2 == 1, "text": piece})
    return runs


def label_parts(label):
    match = re.match(r"^(.*?)\s*(\d+)$", label)
    return {"word": match.group(1), "number": match.group(2)} if match else {"word": label, "number": ""}


def bar_text(bar, tempo):
    # The tempo word is shown once above both parts, so it is left out of each bar.
    lines = [line for line in bar.text_lines()[1:] if line and line != tempo]
    return ". ".join(lines)


@lru_cache(maxsize=1)
def example():
    """The example's title, tempo, words and notes for each part, and audio, or None when the score cannot be read."""
    try:
        path = score_path()
        score, segment = build_segment(path)
        tempo = score.get_initial_text_expression() or ""
        written = [part for instrument in segment.instruments for part in instrument.parts]
        timed, bpm = read_notes(path, list(range(1, BARS_AT_A_TIME + 1)))
        parts = []
        for part, notes in zip(written, timed):
            parts.append({
                # The engine's own part label, such as Right hand, without the instrument name.
                "name": score.part_names.get(part.part_index, part.name),
                "notes": notes["notes"],
                "bars": [
                    {
                        "label": bar.label,
                        # "Bar 1" split so the number can be set larger than the word.
                        "label_parts": label_parts(bar.label),
                        "text": bar_text(bar, tempo),
                        "runs": beat_runs(bar_text(bar, tempo)),
                        "strip": strip(notes["notes"], timed_bar, notes["slurs"]),
                    }
                    for bar, timed_bar in zip(part.bars, notes["bars"])
                ],
            })
    except Exception:
        return None
    return {
        "entry_id": ENTRY_ID,
        "title": TITLE,
        "bars": BARS,
        "tempo": tempo,
        "tempo_bpm": bpm,
        "parts": parts,
        "keyboard": keyboard(),
        "audio": AUDIO if os.path.isfile(AUDIO_PATH) else None,
    }
