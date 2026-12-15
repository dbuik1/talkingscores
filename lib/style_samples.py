"""One bar of the same music, read once in each style, for the options page.

The samples come from the reading engine rather than a written-out table, so
what the options page shows a reader is what the style will produce.
"""

import logging
import os

SAMPLE_PATH = os.path.join(os.path.dirname(__file__), "sample_bar.musicxml")

logger = logging.getLogger("TSScore")

# Filled once every style's sample has been built; a failed build is retried on
# the next call, so one bad start does not blank the samples until a restart.
_samples = None


def _sample_for(style):
    from lib.talkingscoreslib import HTMLTalkingScoreFormatter, Music21TalkingScore

    formatter = HTMLTalkingScoreFormatter(
        Music21TalkingScore(SAMPLE_PATH), options={"style": style, "bars_at_a_time": 1})
    # No web path, so the bar is described without a MIDI file being written for it.
    formatter.build()
    bar = formatter.segments[0].instruments[0].parts[0].bars[0]
    # Without the bar label: the sample is one bar, so naming it says nothing.
    return " ".join(line for line in bar.text_lines()[1:] if line)


def style_samples():
    """{style id: the sample bar as that style reads it}."""
    global _samples
    if _samples is not None:
        return dict(_samples)
    from lib.render_settings import STYLE_IDS

    samples = {}
    complete = True
    for style in STYLE_IDS:
        try:
            samples[style] = _sample_for(style)
        except Exception:
            # A sample is an aid to choosing, so the options page still lists the
            # style when the sample cannot be built.
            logger.exception("Could not build the %s style sample", style)
            samples[style] = ""
            complete = False
    if complete:
        _samples = dict(samples)
    return samples
