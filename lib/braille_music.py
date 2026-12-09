"""
Transcribe a score into braille music notation in BRF form.

music21's transcriber writes Unicode braille following the Music Braille Code:
bar over bar for a single line, and bar-over-bar parallels for a keyboard
grand stave. This module adds the repeat signs it leaves out, transcribes part
by part so one part it cannot read does not lose the others, and turns the
result into North American ASCII braille paginated for an embosser.
"""

import copy
import logging
import re

from music21 import bar, duration, expressions, note, stream, tempo
from music21.braille import basic, translate

from lib.braille import (CELLS_PER_LINE, FORM_FEED, LINE_END, LINES_PER_PAGE,
                         encode_word, normalise, wrap_cells)
from lib.vocabulary import GLYPH_DURATIONS, MUSIC_FONT_HINTS

logger = logging.getLogger("TSScore")

# Index n holds the ASCII character for the cell whose dots are the set bits
# of n, dot 1 in the lowest bit: the same order as the Unicode braille block.
# Index 0, the blank cell, is a space. Letters are lower case, as in the
# braille text download.
ASCII_BRAILLE = "\x20A1B'K2L@CIF/MSP\"E3H9O6R^DJG>NTQ,*5<-U8V.%[$+X!&;:4\\0Z7(_?W]#Y)=".lower()

FORWARD_REPEAT = "⠣⠶"   # dots 126, 2356
BACKWARD_REPEAT = "⠣⠆"  # dots 126, 23

_music21_barline = basic.barlineToBraille


def _barline_to_braille(barline):
    """music21 has no braille for repeat barlines, so they are added here."""
    if isinstance(barline, bar.Repeat):
        symbol = FORWARD_REPEAT if barline.direction == "start" else BACKWARD_REPEAT
        barline.editorial.brailleEnglish = [f"Repeat {barline.direction} {symbol}"]
        return symbol
    return _music21_barline(barline)


basic.barlineToBraille = _barline_to_braille


class BrailleMusicError(Exception):
    """No part of the score could be transcribed."""


def unicode_to_ascii_braille(text):
    """Unicode braille cells to ASCII braille; a line break stays a line break."""
    cells = []
    for char in text:
        code = ord(char)
        if 0x2800 <= code <= 0x283F:
            cells.append(ASCII_BRAILLE[code - 0x2800])
        elif char == "\n":
            cells.append("\n")
        else:
            # An eight-dot cell or a stray print character has no six-dot form.
            cells.append(ASCII_BRAILLE[0x3F])
    return "".join(cells)


def _text_lines(text):
    return wrap_cells([encode_word(word) for word in normalise(text).split()])


# "[q = c. 126]" once the words written at one point are joined.
METRONOME_TEXT = re.compile(r"^\[?\s*(?P<glyph>[whqex])(?P<dot>\.?)\s*=\s*(?:c\.?\s*)?(?P<number>\d+)\s*\]?$")


def _glyph(expression):
    """A music-font letter as its letter, or None when it is ordinary text."""
    fonts = " ".join(getattr(expression.style, "fontFamily", None) or []).lower()
    content = (expression.content or "").strip()
    if any(hint in fonts for hint in MUSIC_FONT_HINTS) and content.rstrip(".").lower() in GLYPH_DURATIONS:
        return content.lower()
    return None


def _tidy_directions(score):
    """Join a direction written one word at a time, and turn a written tempo into a metronome mark.

    Without this, "[", a music-font crotchet, "=", "c." and "126]" each become
    a separate word-sign entry, and the note glyph is read as the letter q.
    """
    for measure in score.recurse().getElementsByClass(stream.Measure):
        at_offset = {}
        for expression in measure.getElementsByClass(expressions.TextExpression):
            at_offset.setdefault(measure.elementOffset(expression), []).append(expression)
        for offset, group in at_offset.items():
            words = [_glyph(e) or normalise(e.content or "").strip() for e in group]
            joined = re.sub(r"\s+", " ", " ".join(w for w in words if w)).strip()
            for expression in group:
                measure.remove(expression)
            match = METRONOME_TEXT.match(joined)
            if match:
                referent = duration.Duration(GLYPH_DURATIONS[match.group("glyph")])
                if match.group("dot"):
                    referent.dots = 1
                # music21 drops a metronome mark that falls between notes, so it goes at
                # the start of its bar, where the first bar's mark joins the heading.
                measure.insert(0, tempo.MetronomeMark(number=int(match.group("number")), referent=referent))
            elif re.search(r"[A-Za-z]", joined):
                measure.insert(offset, expressions.TextExpression(joined))


def _is_unpitched(part):
    sounding = list(part.recurse().getElementsByClass(note.GeneralNote))
    if not sounding:
        return False
    return all(isinstance(item, note.Unpitched) or "PercussionChord" in item.classes
               or isinstance(item, note.Rest) for item in sounding) \
        and any(not isinstance(item, note.Rest) for item in sounding)


def _part_name(part, index):
    return (part.partName or "").strip() or f"Part {index}"


def _transcribe(music):
    """Unicode braille for one part, or a score of two keyboard staves.

    music21 tidies the notation first; where that step fails on an unusual
    bar, the music is transcribed as written.
    """
    try:
        return translate.objectToBraille(copy.deepcopy(music), maxLineLength=CELLS_PER_LINE)
    except Exception:
        logger.info("Braille music: transcribing as written after makeNotation failed", exc_info=True)
        return translate.objectToBraille(copy.deepcopy(music), inPlace=True, maxLineLength=CELLS_PER_LINE)


def _parts(score):
    """Parts in score order, with the staves of one keyboard part kept together."""
    groups = []
    seen = set()
    for staff_group in score.getElementsByClass("StaffGroup"):
        members = [p for p in staff_group.getSpannedElements() if isinstance(p, stream.PartStaff)]
        if len(members) == 2 and staff_group.symbol == "brace":
            groups.append(members)
            seen.update(id(p) for p in members)
    result = []
    for part in score.parts:
        if id(part) in seen:
            group = next(g for g in groups if g[0] is part or g[1] is part)
            if group[0] is part:
                result.append(group)
            continue
        result.append([part])
    return result


def score_to_braille_music(score, title="", composer=""):
    """The whole score in braille music, as paginated BRF text.

    Each part is transcribed on its own and headed with its name; a keyboard
    part reads its two staves as bar-over-bar parallels. A part of unpitched
    percussion, or one the transcriber cannot read, is named with a line
    saying it is left out.
    """
    score = copy.deepcopy(score)
    _tidy_directions(score)
    lines = []
    if title:
        lines.extend(_text_lines(title))
    if composer:
        lines.extend(_text_lines(composer))
    if lines:
        lines.append("")

    groups = _parts(score)
    transcribed = 0
    for index, group in enumerate(groups, start=1):
        name = _part_name(group[0], index)
        if len(groups) > 1:
            lines.extend(_text_lines(name))
        if all(_is_unpitched(part) for part in group):
            lines.extend(_text_lines("Percussion part left out: braille music here covers pitched parts only."))
            lines.append("")
            continue
        try:
            if len(group) == 2:
                keyboard = stream.Score()
                for staff in group:
                    keyboard.insert(0, staff)
                unicode_braille = _transcribe(keyboard)
            else:
                unicode_braille = _transcribe(group[0])
        except Exception:
            logger.exception(f"Could not transcribe {name} into braille music")
            lines.extend(_text_lines(f"{name} left out: it could not be transcribed into braille music."))
            lines.append("")
            continue
        transcribed += 1
        body = unicode_to_ascii_braille(unicode_braille)
        lines.extend(line.rstrip() for line in body.split("\n"))
        lines.append("")

    if not transcribed:
        raise BrailleMusicError("No part of the score could be transcribed into braille music.")

    while lines and not lines[-1]:
        lines.pop()
    pages = []
    for start in range(0, len(lines), LINES_PER_PAGE):
        pages.append(LINE_END.join(lines[start:start + LINES_PER_PAGE]) + LINE_END)
    return FORM_FEED.join(pages)

