"""The opening of a score as the reading engine writes it, for the homepage.

The words come from the engine on first use rather than a written-out copy, so
the homepage shows what a talking score of these bars reads today.
"""

import os
from functools import lru_cache

from music21 import common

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


def bar_text(bar, tempo):
    # The tempo word is shown once above both parts, so it is left out of each bar.
    lines = [line for line in bar.text_lines()[1:] if line and line != tempo]
    return ". ".join(lines)


@lru_cache(maxsize=1)
def example():
    """The example's title, tempo, words for each part and audio, or None when the score cannot be read."""
    try:
        score, segment = build_segment(score_path())
        tempo = score.get_initial_text_expression() or ""
        parts = [
            {
                # The engine's own part label, such as Right hand, without the instrument name.
                "name": score.part_names.get(part.part_index, part.name),
                "bars": [{"label": bar.label, "text": bar_text(bar, tempo)} for bar in part.bars],
            }
            for instrument in segment.instruments
            for part in instrument.parts
        ]
    except Exception:
        return None
    return {
        "entry_id": ENTRY_ID,
        "title": TITLE,
        "bars": BARS,
        "tempo": tempo,
        "parts": parts,
        "audio": AUDIO if os.path.isfile(AUDIO_PATH) else None,
    }
