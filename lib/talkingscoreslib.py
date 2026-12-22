"""
Talking Scores library: reads a MusicXML file and builds the talking score.

Music21TalkingScore extracts musical facts from the file. HTMLTalkingScoreFormatter
turns those facts into the score page, the text download and the braille download,
using the reading settings stored beside the score.
"""

import copy
import json
import logging
import math
import os
import re
from abc import ABCMeta, abstractmethod
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader
from music21 import articulations, converter, duration, environment, harmony, key, meter, stream
from music21 import instrument as instrument_module
from music21 import pitch as pitch_module
from music21.stream import makeNotation
from music21.stream.enums import ShowNumber
from xml.etree import ElementTree
from django.conf import settings as django_settings

from lib.braille import text_to_brf
from lib.description import (
    DescriptionBuilder, Fact, InstrumentDescription, ScoreFacts, SegmentDescription,
    clean_colour_map, segments_to_text,
)
from lib import fingering, instrument_fingering
from lib.events import TSChord, TSChordSymbol, TSDynamic, TSNote, TSPitch, TSRest, TSUnpitched
from lib.musicAnalyser import MusicAnalyser
from lib.render_settings import RenderSettings, STYLE_IDS, STYLE_NAMES, STYLE_SUMMARIES
from lib.vocabulary import (AMERICAN_DURATIONS, BRITISH_DURATIONS, DOT_WORDS, GLYPH_DURATIONS,
                             MUSIC_FONT_HINTS, Vocabulary)

# Set for this process only. UserSettings writes each value to ~/.music21rc, and a
# web worker that starts while another is writing reads half a file and stops the
# whole server.
music21_settings = environment.Environment()
music21_settings['warnings'] = 0
# music21 caches every parsed score as a pickle and reads those pickles back. In
# a world-writable temporary directory that cache is a way into this process, so
# it is kept beside the scores instead.
_scratch = os.path.join(django_settings.MEDIA_ROOT, "music21")
os.makedirs(_scratch, exist_ok=True)
music21_settings['directoryScratch'] = _scratch
logger = logging.getLogger("TSScore")

UNTITLED = "Untitled work"
UNKNOWN_COMPOSER = "Unknown composer"

# music21 stamps its own name into a file it writes, so a file that has been
# through it carries these in place of the title and composer it never had.
WRITER_STAMPS = ("music21", "music21 fragment")


def written_by_hand(value):
    """The text as written, or nothing where it is only the writing tool's own stamp."""
    text = (value or "").strip()
    return "" if text.lower() in WRITER_STAMPS else text
NOT_GIVEN = "not given"


class ScoreHasNoBars(ValueError):
    """The file parses as MusicXML but holds no part, or its first part holds no bar.

    Every reading is numbered and grouped from the first part's bars, so a score
    without them has nothing to read; callers turn this into a message for the
    reader instead of a failed generation.
    """

def part_label(instrument, line):
    """One line of an instrument, for example "Piano, right hand"."""
    return f"{instrument}, {line[:1].lower()}{line[1:]}"


CLEF_NAMES = {
    "TrebleClef": "Treble clef", "BassClef": "Bass clef", "AltoClef": "Alto clef",
    "TenorClef": "Tenor clef", "SopranoClef": "Soprano clef",
    "MezzoSopranoClef": "Mezzo-soprano clef", "BaritoneClef": "Baritone clef",
    "PercussionClef": "Percussion clef", "Treble8vbClef": "Treble clef, an octave lower",
    "Treble8vaClef": "Treble clef, an octave higher", "Bass8vbClef": "Bass clef, an octave lower",
}

ORDINALS = {1: "1st", 2: "2nd", 3: "3rd"}

# A printed number that lands on more than one bar has to name which of them is
# being read. Beyond the second the ordinal is built from the number itself.
CONTINUATION_WORDS = {3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh",
                      8: "eighth", 9: "ninth", 10: "tenth"}


def continuation_word(count):
    """The word for the nth bar printing one number, counting from the third."""
    if count in CONTINUATION_WORDS:
        return CONTINUATION_WORDS[count]
    if 11 <= count % 100 <= 13:
        return f"{count}th"
    return f"{count}{ORDINAL_ENDINGS.get(count % 10, 'th')}"


ORDINAL_ENDINGS = {1: "st", 2: "nd", 3: "rd"}


def prints_its_own_number(measure):
    """Whether the page prints a number on this bar, rather than carrying one on."""
    return measure.showNumber is not ShowNumber.NEVER and not measure.numberSuffix


def join_split_bars(score):
    """Put a bar the page breaks in two back together, where the break is only a break.

    A bar can be printed as two: the page runs out of room, or a barline falls part
    way through it. Read as written, half a bar is read as a whole one and the beats
    do not add up. The halves are joined where nothing but the page break separates
    them; where a repeat or another barline divides them, they are left apart,
    because the halves are not played one after the other.
    """
    for part in score.parts:
        first = None
        for measure in list(part.getElementsByClass('Measure')):
            previous, first = first, measure
            if prints_its_own_number(measure) or not measure.paddingLeft:
                continue
            if previous is None or not previous.paddingRight or _barline_divides(previous, measure):
                continue
            first = previous
            # An element's offset is read before it leaves the bar: once removed it
            # has no place in the bar, and every note would land on the first beat.
            for offset, element in [(element.offset, element) for element in measure]:
                measure.remove(element)
                first.insert(measure.paddingLeft + offset, element)
            first.paddingRight = 0.0
            part.remove(measure)
    return score


def _barline_divides(first, second):
    """Whether a barline between the two halves means they are not played together."""
    for barline in (first.rightBarline, second.leftBarline):
        if barline is None:
            continue
        if type(barline).__name__ == 'Repeat' or barline.type not in ('regular', 'none'):
            return True
    return False


def number_bars_in_order(score):
    """Number every bar by its place in the score, and say what each one prints.

    A file can print one number on more than one bar: an engraver can repeat a
    number, and a bar a barline divides is printed as two, the second carrying no
    number of its own. Addressing a bar by its printed number then reaches one of
    those bars or none, so the rest are never read and never played. Bars are counted
    in the order they are written instead, and what the page prints becomes the label
    the reading and the page show.

    The bars are counted from the first part, which is the numbering the page uses
    throughout; the other parts are counted alongside it so a bar is the same bar in
    every part.

    Returns {bar number: the label to read} for every bar whose label is not its
    counted number.
    """
    counted = getattr(score, "bar_labels_in_order", None)
    if counted is not None:
        # Counting a score that has already been counted would find the counted
        # numbers on the page and record no labels at all, so the first count is
        # kept: audio is cut from a score a caller may have handed over counted.
        return counted
    labels = {}
    for part_index, part in enumerate(score.parts):
        measures = list(part.getElementsByClass('Measure'))
        if not measures:
            continue
        assigned = measures[0].number
        seen = {}
        for index, measure in enumerate(measures):
            printed = measure.number
            if index:
                assigned += 1
                measure.number = assigned
            if part_index:
                # One numbering for the whole score, taken from the first part.
                continue
            seen[printed] = seen.get(printed, 0) + 1
            if seen[printed] == 2:
                label = f"{printed}, continued"
            elif seen[printed] > 2:
                label = f"{printed}, {continuation_word(seen[printed])} continuation"
            else:
                label = str(printed)
            if label != str(assigned):
                labels[assigned] = label
    score.bar_labels_in_order = labels
    return labels

def clef_name(clef_change):
    """What a clef is called, or its sign and line where it has no common name."""
    name = CLEF_NAMES.get(type(clef_change).__name__)
    if name:
        return name
    sign = getattr(clef_change, "sign", None)
    line = getattr(clef_change, "line", None)
    if sign and line:
        return f"{sign} clef on line {line}"
    return "Clef change"


def ending_label(number):
    """"1st time" or "1st and 2nd time", from the numbers written over the bracket."""
    parts = [part.strip() for part in str(number or "").replace(",", " ").split() if part.strip()]
    words = []
    for part in parts:
        try:
            value = int(part)
        except ValueError:
            words.append(part)
            continue
        words.append(ORDINALS.get(value, f"{value}th"))
    if not words:
        return "Time ending"
    if len(words) == 1:
        return f"{words[0]} time"
    return f"{' and '.join(words)} time"


def chord_kind_degrees(kind):
    """The degrees music21 builds a MusicXML chord kind from, such as {1, 3, 5, 7} for dominant.

    None when music21 does not know the kind.
    """
    name = harmony.CHORD_ALIASES.get(kind, kind)
    entry = harmony.CHORD_TYPES.get(name)
    if entry is None:
        return None
    return {int(re.sub(r"\D", "", degree)) for degree in entry[0].split(",")}


def add_degrees_missing_from_chord(root):
    """Turn each altered degree the chord does not contain into an added one.

    Notation programs write C7♯9 either as a C7 that adds a sharpened 9th or as
    one that alters its 9th. A dominant seventh has no 9th, and music21 refuses
    the second form, which would reject the whole score for one chord symbol.
    Read as an added degree, the chord sounds and is named the same.
    """
    for mx_harmony in root.iter("harmony"):
        degrees = chord_kind_degrees((mx_harmony.findtext("kind") or "").strip())
        if degrees is None:
            continue
        for mx_degree in mx_harmony.findall("degree"):
            degree_type = mx_degree.find("degree-type")
            if degree_type is None or (degree_type.text or "").strip() != "alter":
                continue
            try:
                value = int((mx_degree.findtext("degree-value") or "").strip())
            except ValueError:
                continue
            if value not in degrees:
                degree_type.text = "add"


def parse_score(musicxml_filepath):
    """Read a MusicXML file into a music21 score.

    A file whose chord symbols alter a degree the chord lacks is read again with
    those degrees added; files music21 reads as written are never rewritten.
    """
    try:
        return converter.parse(musicxml_filepath)
    except harmony.ChordStepModificationException:
        root = ElementTree.parse(musicxml_filepath).getroot()
    add_degrees_missing_from_chord(root)
    return converter.parseData(ElementTree.tostring(root, encoding="unicode"), format="musicxml")


def _step_and_alter(pitch):
    if pitch is None:
        return None
    return (pitch.step, int(pitch.alter or 0))


def chord_symbol_event(symbol):
    """The facts of a music21 chord symbol, enough to name it or spell out its notes."""
    if type(symbol).__name__ == 'NoChord':
        return TSChordSymbol(symbol.figure or "N.C.", no_chord=True)
    root = _step_and_alter(symbol.root())
    bass = _step_and_alter(symbol.bass())
    modifications = []
    for modification in symbol.chordStepModifications:
        semitones = modification.interval.semitones if modification.interval is not None else 0
        modifications.append((modification.modType, modification.degree, int(semitones)))
    notes = [_step_and_alter(pitch) for pitch in symbol.pitches]
    return TSChordSymbol(symbol.figure, root=root, bass=bass if bass != root else None,
                         chord_kind=symbol.chordKind or "", modifications=modifications, notes=notes)


def _home(element):
    """The bar or voice that holds a note. A note's active site is whichever stream
    last reached it, which can be a flattened copy of the part, so it is not used."""
    for site in element.sites.get():
        if isinstance(site, (stream.Measure, stream.Voice)):
            return site
    return element.activeSite


def slur_key(element):
    """Bar, offset and pitches: two voices start notes at the same moment, so
    the offset alone would hang one voice's slur on the other voice's note too."""
    pitches = tuple(pitch.nameWithOctave for pitch in getattr(element, 'pitches', ()))
    home = _home(element)
    offset = element.getOffsetBySite(home) if home is not None else element.offset
    bar = home.activeSite if isinstance(home, stream.Voice) else home
    # measureNumber searches the whole part; the bar holding the note answers the same.
    number = bar.number if isinstance(bar, stream.Measure) else element.measureNumber
    return (number, offset, pitches)


def take_chord_symbols(events_by_bar, chord_symbols):
    """Move the chord symbols out of one part's events into chord_symbols.

    Both take the {bar: [time point, ...]} shape. An instrument's chord symbols
    can be attached to any of its staves; gathered here, they read once for the
    instrument, and a symbol two staves both carry is read once.
    """
    for bar, time_points in events_by_bar.items():
        for time_point in time_points:
            for voice, events in time_point["voices"].items():
                symbols = [event for event in events if event.kind == "chord_symbol"]
                if not symbols:
                    continue
                time_point["voices"][voice] = [event for event in events if event.kind != "chord_symbol"]
                points = chord_symbols.setdefault(bar, [])
                point = next((p for p in points if abs(p["offset"] - time_point["offset"]) < 1e-6), None)
                if point is None:
                    point = {"offset": time_point["offset"], "beat": time_point["beat"], "voices": {1: []}}
                    points.append(point)
                    points.sort(key=lambda p: p["offset"])
                for symbol in symbols:
                    if all(held.figure != symbol.figure for held in point["voices"][1]):
                        point["voices"][1].append(symbol)


def repeat_expression_text(expression):
    """The words a repeat mark is written with, such as Segno or Da Capo al fine."""
    try:
        text = expression.getText()
    except Exception:
        text = None
    return (text or type(expression).__name__).strip()


def mark_tuplet_brackets(measure_stream):
    """Work out where each tuplet begins and ends, for bars that do not say.

    A tuplet is written with a bracket or number over it, but the file need only
    carry the time modification on each note; without a start and a stop nothing
    in the bar is read as a tuplet at all.

    Where the bar does say, the file is left alone: the working out groups from
    the first note's length, so two triplets a bar apart in length would be run
    together as one group the file never wrote. The bar is also worked on in
    place, and music21 shares its measures between the score and every copy
    taken of it, so a rewrite here would outlast this reading.
    """
    tuplets = [tuplet for element in measure_stream.recurse().notesAndRests
               for tuplet in element.duration.tuplets]
    if not tuplets or any(tuplet.type for tuplet in tuplets):
        return
    try:
        makeNotation.makeTupletBrackets(measure_stream, inPlace=True)
    except Exception:
        pass


def printed_fingers(element):
    """The fingers the score prints on a note or chord, as text such as "3" or "3-1".

    A substitution changes finger on the held note, so it joins the finger
    before it; an alternative fingering is left out.
    """
    fingers = []
    for articulation in getattr(element, 'articulations', ()):
        if not isinstance(articulation, articulations.Fingering) or articulation.alternate:
            continue
        number = articulation.fingerNumber
        if number is None or str(number).strip() == "":
            continue
        if articulation.substitution and fingers:
            fingers[-1] = f"{fingers[-1]}-{number}"
        else:
            fingers.append(str(number))
    return fingers


KEYBOARD_NAMES = re.compile(r"piano|keyboard|organ|harpsichord|clavi|celest|harmonium|cembalo|klavier|pianoforte",
                            re.IGNORECASE)


def is_keyboard(part, staves=1):
    """Whether the part is played on a keyboard, from its instrument or its name."""
    instrument = part.getInstrument(recurse=True)
    if isinstance(instrument, instrument_module.KeyboardInstrument):
        return True
    names = " ".join(filter(None, (instrument.partName, instrument.instrumentName, part.partName)))
    if KEYBOARD_NAMES.search(names):
        return True
    return staves == 2 and not names.strip()


def bar_range_label(first, last):
    """"Bars 3 to 4", or "Bar 13 to bar 13, continued" where a printed label
    holds a comma of its own and "Bars 13 to 13, continued" would misread."""
    if "," in first or "," in last:
        return f"Bar {first}{',' if ',' in first else ''} to bar {last}"
    return f"Bars {first} to {last}"


def alter_name(alter):
    """The accidental name for a written alteration, or None if there is not one."""
    try:
        return pitch_module.Accidental(alter or 0).name
    except Exception:
        return None


def get_accidental_steps(num_accidentals, symbols=True):
    """Pitch names that a key signature alters. -2 gives ['B♭', 'E♭'], or
    ['B flat', 'E flat'] without symbols."""
    sharp_order = ['F', 'C', 'G', 'D', 'A', 'E', 'B']
    flat_order = ['B', 'E', 'A', 'D', 'G', 'C', 'F']
    sharp, flat = ('♯', '♭') if symbols else (' sharp', ' flat')
    if num_accidentals > 0:
        return [s + sharp for s in sharp_order[:num_accidentals]]
    if num_accidentals < 0:
        return [f + flat for f in flat_order[:abs(num_accidentals)]]
    return []


def _offset_in_bar(element):
    """Offset from the start of the bar, for a note inside a voice or directly in the bar."""
    site = _home(element)
    if site is None:
        return element.offset
    offset = element.getOffsetBySite(site)
    if isinstance(site, stream.Voice):
        return site.offset + offset
    return offset


def _readable_part_name(instrument, part_id):
    """The part's own name, else its instrument's name, skipping the placeholders
    notation programs write on parts nobody named: "(Inst3)", or the part id such as "P1"."""
    for candidate in (instrument.partName, instrument.instrumentName):
        name = (candidate or "").strip()
        if not name or re.fullmatch(r"\(Inst\d+\)", name) or name == part_id or re.fullmatch(r"P\d+", name):
            continue
        # "Piano (2)" numbers a second copy of an instrument in the score's sound set.
        return re.sub(r"\s*\(\d+\)$", "", name)
    return ""



# A word that names a number, such as "bar" or a catalogue's letters, is joined to
# that number by a no-break space, so a narrow window never strands the number
# at the start of the next line.
_NUMBER_WORD = re.compile(r"\b(bar|BWV|BuxWV|HWV|RV|Hob\.|Op\.|op\.|No\.|no\.|K\.|D\.) (?=[0-9IVXL])")


def keep_number(text):
    return _NUMBER_WORD.sub("\\1\u00a0", str(text))


def reader_environment(autoescape=True):
    """The template environment for the talking score page, with its filters."""
    env = Environment(loader=FileSystemLoader(os.path.dirname(__file__)), autoescape=autoescape)
    env.filters['keep_number'] = keep_number
    return env


class TalkingScoreBase(object, metaclass=ABCMeta):
    @abstractmethod
    def get_title(self):
        pass

    @abstractmethod
    def get_composer(self):
        pass


class Music21TalkingScore(TalkingScoreBase):
    """Facts about a MusicXML score, read through music21."""

    def __init__(self, musicxml_filepath, settings=None):
        self.filepath = os.path.realpath(musicxml_filepath)
        self.score = parse_score(musicxml_filepath)
        if not len(self.score.parts) or not len(self.score.parts[0].getElementsByClass('Measure')):
            raise ScoreHasNoBars(f"{os.path.basename(musicxml_filepath)} has no bars of music")
        self.timeSigs = {}
        self.part_instruments = {}
        self.part_names = {}
        self.selected_instruments = []
        self.unselected_instruments = []
        self.selected_part_names = []
        self.slur_edges = {}
        # Finding where a spanner starts and ends walks the whole part, so it is
        # done once per part rather than once for every group of bars.
        self._slur_edges_by_part = {}
        self._hairpins_by_part = {}
        self._bars_by_part = {}
        self._signatures_in_force = {}
        self._parts = None
        self.unpitched_names = self._read_unpitched_names()
        self.current_part_index = None
        self.suggested_fingers = {}
        self.bar_labels = self._renumber_bars()
        self.use_settings(settings or RenderSettings())
        super().__init__()

    def use_settings(self, settings):
        self.settings = settings
        self.vocabulary = Vocabulary(settings)
        self.suggested_fingers = {}

    # Title and composer

    def get_title(self):
        title = written_by_hand(self.score.metadata.title)
        if title:
            return title
        # A file that names only the movement has that as its title on the page.
        # music21 puts the file's own name there when the file names neither.
        movement = written_by_hand(self.score.metadata.movementName)
        file_name = os.path.basename(self.filepath)
        if movement and movement not in (file_name, os.path.splitext(file_name)[0]):
            return movement
        for tb in self.score.flatten().getElementsByClass('TextBox'):
            if (getattr(tb, 'justify', None) == 'center' and
                    getattr(tb, 'alignVertical', None) == 'top' and
                    (getattr(tb, 'size', 0) or 0) > 18):
                return tb.content
        return UNTITLED

    def get_composer(self):
        composer = written_by_hand(self.score.metadata.composer)
        if composer:
            return composer
        for tb in self.score.getElementsByClass('TextBox'):
            if tb.style.justify == 'right':
                return tb.content
        return UNKNOWN_COMPOSER

    # Time, key and tempo

    def get_initial_time_signature(self):
        return self.describe_time_signature(self._get_initial_time_signature_object())

    def describe_time_signature(self, ts):
        if ts is None:
            return NOT_GIVEN
        return " ".join(ts.ratioString.split("/"))

    def _first_measure(self):
        """The first bar of the first part, whatever number the file gives it."""
        return self.score.parts[0].getElementsByClass('Measure')[0]
    def get_initial_time_signature_as_written(self):
        """The opening time signature as printed, for example "4/4 time"; empty when the file gives none."""
        ts = self._get_initial_time_signature_object()
        return f"{ts.ratioString} time" if ts is not None else ""

    def get_initial_key_signature(self):
        key_signatures = self._first_measure().flatten().getElementsByClass('KeySignature')
        ks = key_signatures[0] if key_signatures else key.KeySignature(0)
        return self.describe_key_signature(ks)

    def describe_key_signature(self, ks):
        """For example "B flat major (2 flats: B flat, E flat)", or "B♭ major (2 flats: B♭, E♭)"
        when the reader chose accidental symbols.

        Screen readers and braille displays show ♯ and ♭ as a Unicode name or a
        placeholder cell, so the symbols are used only where the reader asked for them.
        """
        symbols = self.settings.accidental_style == 'symbols'
        m21key = ks.asKey() if isinstance(ks, key.KeySignature) and not isinstance(ks, key.Key) else ks
        sharp, flat = ('♯', '♭') if symbols else (' sharp', ' flat')
        name = m21key.tonic.name
        tonic = name[0].upper() + name[1:].replace('-', flat).replace('#', sharp)
        mode = m21key.mode
        count = ks.sharps
        if count == 0:
            return f"{tonic} {mode} (no sharps or flats)"
        word = "sharp" if count > 0 else "flat"
        if abs(count) > 1:
            word += "s"
        return f"{tonic} {mode} ({abs(count)} {word}: {', '.join(get_accidental_steps(count, symbols))})"

    def get_initial_text_expression(self):
        for te in self._first_measure().flatten().getElementsByClass('TextExpression'):
            return te.content
        return None

    def get_initial_tempo(self):
        """The tempo mark at the start of the piece, or nothing when the file gives none."""
        marks = self.score.flatten().getElementsByClass('MetronomeMark')
        if not marks:
            return ""
        first_bar = self.score.parts[0].getElementsByClass('Measure')[0].number
        mark = marks[0]
        if mark.measureNumber is not None and mark.measureNumber > first_bar:
            return ""
        return self.describe_tempo(mark)

    @staticmethod
    def fix_tempo_number(tempo):
        """A tempo mark with no number plays at 120, or at its sounding number when given."""
        if tempo.number is None:
            tempo.number = tempo.numberSounding if tempo.numberSounding is not None else 120
        return tempo

    def describe_tempo(self, tempo):
        # Giving music21 a number for a playback-only mark makes it invent a tempo
        # word, such as andante for 72, that is not in the score; only a written word is read.
        tempo = self.fix_tempo_number(tempo)
        written = None if tempo.textImplicit else tempo.text
        beats = f"{math.floor(tempo.number)} {self.describe_tempo_referent(tempo)} beats a minute"
        if written:
            return f"{written} ({beats})"
        return beats

    def describe_tempo_referent(self, tempo):
        """The beat a metronome mark counts, always as a note name."""
        referent = tempo.referent
        table = AMERICAN_DURATIONS if self.settings.duration_names == 'american' else BRITISH_DURATIONS
        base = table.get(referent.type, referent.type)
        return f"{DOT_WORDS.get(referent.dots, '')} {base}".strip()

    def get_beat_division_options(self):
        """Ways of grouping a bar's events, from the first time signature."""
        ts = self._get_initial_time_signature_object()
        if not ts:
            return []
        options = []
        seen = set()

        def add_option(display, value):
            if value not in seen:
                options.append({'display': display, 'value': value})
                seen.add(value)

        add_option('Whole bar without beat numbers', 'bar')
        default_name = self._british_name(ts.beatDuration)
        add_option(f"{ts.beatCount} {default_name} beats (usual for this time signature)",
                   f"{ts.beatCount}/{ts.beatDuration.quarterLength}")
        face_value = duration.Duration(4.0 / ts.denominator)
        add_option(f"{ts.numerator} {self._british_name(face_value)} beats",
                   f"{ts.numerator}/{ts.denominator}")
        if ts.numerator % 3 == 0 and ts.numerator > 3:
            compound_count = ts.numerator // 3
            compound_ql = (4.0 / ts.denominator) * 3
            add_option(f"{compound_count} dotted {self._british_name(face_value)} beats",
                       f"{compound_count}/{compound_ql}")
        return options

    @staticmethod
    def _british_name(dur):
        return BRITISH_DURATIONS.get(dur.type, dur.type)

    def _get_initial_time_signature_object(self):
        try:
            first_measure = self.score.parts[0].getElementsByClass('Measure')[0]
            for item in first_measure:
                if isinstance(item, meter.TimeSignature):
                    return item
            time_signatures = self.score.getTimeSignatures()
            return time_signatures[0] if time_signatures else None
        except Exception as exc:
            logger.error(f"Could not find a time signature: {exc}")
            return None

    def beat_quarter_length(self, bar_number):
        """Length of one counted beat in the given bar, in quarter notes."""
        if self.settings.beat_unit:
            return float(self.settings.beat_unit)
        ts = self.timeSigs.get(bar_number) or self._get_initial_time_signature_object()
        if ts is None:
            return 1.0
        return float(ts.beatDuration.quarterLength)

    def get_number_of_bars(self):
        """Counted by bar number, the same way the bars are described.

        A pickup bar is short of a full bar and carries no number of its own, so
        it is not counted here either; the player counts the bars the same way.
        """
        measures = self.score.parts[0].getElementsByClass('Measure')
        if not measures:
            return 0
        first = measures[0]
        total = measures[-1].number - first.number + 1
        signature = first.timeSignature or self.timeSigs.get(first.number) or self._get_initial_time_signature_object()
        if signature is not None and first.duration.quarterLength < signature.barDuration.quarterLength:
            total -= 1
        return max(total, 0)

    # Instruments and parts

    def get_instruments(self):
        """Group the score's parts by instrument. Returns the instrument names in order."""
        self.part_instruments = {}
        self.part_names = {}
        instrument_names = []
        ins_count = 1
        # One entry per part, taken from the part itself: an instrument change part
        # way through a part would otherwise count as another part, and the numbers
        # here are read as positions in the score's parts.
        for c, part in enumerate(self.score.parts):
            # A notation program can leave the instrument inside the first bar rather
            # than on the part, and an unnamed part still has to be told from the next.
            instrument = part.getInstrument(recurse=True)
            part_id = instrument.partId or part.id
            if (len(self.part_instruments) == 0 or
                    self.part_instruments[ins_count - 1][3] != part_id):
                part_name = _readable_part_name(instrument, part_id) or f"Instrument {ins_count} (unnamed)"
                self.part_instruments[ins_count] = [part_name, c, 1, part_id]
                instrument_names.append(part_name)
                ins_count += 1
            else:
                self.part_instruments[ins_count - 1][2] += 1
                self._assign_part_names(c, ins_count - 1)
        logger.debug(f"part instruments = {self.part_instruments}")
        return instrument_names

    def _assign_part_names(self, current_index, instrument_index):
        part_count = self.part_instruments[instrument_index][2]
        if part_count == 2:
            self.part_names[current_index - 1] = "Right hand"
            self.part_names[current_index] = "Left hand"
        elif part_count == 3:
            self.part_names[current_index - 2] = "Part 1"
            self.part_names[current_index - 1] = "Part 2"
            self.part_names[current_index] = "Part 3"
        else:
            self.part_names[current_index] = f"Part {part_count}"

    def part_name(self, ins, part_index):
        """Name of one part of an instrument; the instrument name when it has one part."""
        ins_name = self.part_instruments[ins][0]
        if self.part_instruments[ins][2] == 1:
            return ins_name
        return part_label(ins_name, self.part_names.get(part_index, f'Part {part_index + 1}'))

    def compare_parts_with_selected_instruments(self):
        """Work out which instruments are read and which playback options apply."""
        chosen = list(self.settings.instruments or [])
        chosen = [int(i) for i in chosen if str(i).isdigit()]
        if not any(ins in chosen for ins in self.part_instruments):
            chosen = list(self.part_instruments)

        self.selected_instruments = []
        self.unselected_instruments = []
        self.selected_part_names = []

        for ins in self.part_instruments:
            if ins in chosen:
                self.selected_instruments.append(ins)
            else:
                self.unselected_instruments.append(ins)

        for ins in self.selected_instruments:
            first_part_index = self.part_instruments[ins][1]
            part_count = self.part_instruments[ins][2]
            for part_index in range(first_part_index, first_part_index + part_count):
                self.selected_part_names.append(self.part_name(ins, part_index))

        self._configure_playback_options()

    def _configure_playback_options(self):
        settings = self.settings

        if len(self.part_instruments) == 1:
            settings.play_all = False
            settings.play_selected = False
        if len(self.unselected_instruments) == 0:
            settings.play_unselected = False
        if len(self.selected_instruments) == len(self.part_instruments) and settings.play_all:
            settings.play_selected = False
        if len(self.selected_instruments) == 1:
            settings.play_selected = False

    def get_number_of_parts(self):
        self.get_instruments()
        return len(self.part_instruments)

    # Events

    def part(self, part_index):
        """The part at this index. score.parts gathers the parts afresh on every call."""
        if self._parts is None:
            self._parts = list(self.score.parts)
        return self._parts[part_index]

    def bar(self, part_index, number):
        """The part's bar with this number, or None. Asking music21 for one bar walks
        the whole part, so each part's bars are listed by number once."""
        bars = self._bars_by_part.get(part_index)
        if bars is None:
            bars = {}
            for measure in self.part(part_index).getElementsByClass('Measure'):
                bars.setdefault(measure.number, measure)
            self._bars_by_part[part_index] = bars
        return bars.get(number)

    def _pickup_measure_stream(self, part_index):
        """A copy of the first measure numbered 0, when it is shorter than the bar."""
        part = self.score.parts[part_index]
        all_measures = part.getElementsByClass('Measure')
        measures = stream.Stream()
        if not all_measures:
            return measures
        first_measure = all_measures[0]
        pickup = copy.deepcopy(first_measure)
        pickup.number = 0
        if not pickup.getElementsByClass(meter.TimeSignature):
            ts = self.timeSigs.get(first_measure.number) or self.timeSigs.get(first_measure.number + 1)
            if ts is not None:
                pickup.insert(0, ts)
        measures.append(pickup)
        return measures

    def _renumber_bars(self):
        """Number the bars by their place in the score, and keep what the page prints."""
        return number_bars_in_order(join_split_bars(self.score))

    def bar_label(self, bar_number):
        """The bar's number as the page prints it."""
        return self.bar_labels.get(bar_number, str(bar_number))

    def printed_bar_number(self, bar_number):
        """The number the page prints on the bar, for a box a reader types into."""
        digits = re.match(r"-?\d+", self.bar_label(bar_number))
        return int(digits.group()) if digits else bar_number

    def _read_unpitched_names(self):
        """{(part number in the file, stave step, stave octave): the drum on that line}.

        music21 keeps only the first instrument a percussion part lists and drops
        the link from each note to the drum it names, so the file is read again
        for it. A drum's identity in the file is its line on the stave.
        """
        names = {}
        try:
            root = ElementTree.parse(self.filepath).getroot()
        except Exception:
            return names
        written = {element.get("id"): (element.findtext("instrument-name") or "").strip()
                   for element in root.iter("score-instrument")}
        for part_index, part in enumerate(root.iter("part")):
            for note_element in part.iter("note"):
                unpitched = note_element.find("unpitched")
                instrument = note_element.find("instrument")
                if unpitched is None or instrument is None:
                    continue
                name = written.get(instrument.get("id"), "")
                if name:
                    names.setdefault((part_index,
                                      (unpitched.findtext("display-step") or "").strip(),
                                      (unpitched.findtext("display-octave") or "").strip()), name)
        return names

    def _unpitched_name(self, element):
        """The drum this note is written for, where the file says which."""
        if not self.unpitched_names:
            return None
        return self.unpitched_names.get(
            (self.current_part_index, element.displayStep, str(element.displayOctave)))

    def get_events_for_bar_range(self, start_bar, end_bar, part_index, is_pickup=False):
        """Events for each bar in the range: {bar: [time point, ...]}.

        is_pickup reads the range as the single short bar before the first full
        one. A full-length first bar numbered 0 is an ordinary bar: read as the
        pickup, it would stand in for every bar of its group.
        """
        intermediate_events = {}
        self.current_part_index = part_index
        if is_pickup:
            measures = self._pickup_measure_stream(part_index)
        else:
            first = self.bar(part_index, start_bar)
            if (first is not None and not first.getElementsByClass(meter.TimeSignature)
                    and start_bar in self.timeSigs and self.timeSigs[start_bar] is not None):
                first.insert(0, self.timeSigs[start_bar])

        self.slur_edges = self._slur_edges(part_index) if self.settings.slurs else {}

        for bar_index in range(start_bar, end_bar + 1):
            if is_pickup:
                found = measures.getElementsByClass('Measure')
                measure = found[0] if found else None
            else:
                measure = self.bar(part_index, bar_index)
            if measure is None:
                logger.warning(f'No measure found for bar {bar_index} in part {part_index}')
                continue
            original_number = measure.number
            measure.number = bar_index
            # Accidentals last until the bar line, so each bar starts from the key signature alone.
            state = self._key_signature_alters(measure)
            state["measure_offset"] = self._measure_offset(measure, part_index, is_pickup)
            self.update_events_for_measure(measure, intermediate_events, state=state)
            measure.number = original_number

        if self.settings.dynamics:
            self._add_dynamic_spanners(part_index, start_bar, end_bar, intermediate_events)

        return self._organize_events_by_time_point(intermediate_events, start_bar, end_bar)

    def bar_lengths(self, start_bar, end_bar, part_index, is_pickup=False):
        """{bar: (written bar length, actual length)} in quarter notes."""
        lengths = {}
        part = self.part(part_index)
        for bar_index in range(start_bar, end_bar + 1):
            if is_pickup:
                found = part.getElementsByClass('Measure')
                measure = found[0] if found else None
            else:
                measure = self.bar(part_index, bar_index)
            if measure is None:
                continue
            ts = self.timeSigs.get(bar_index) or measure.timeSignature
            written = float(ts.barDuration.quarterLength) if ts is not None else float(measure.duration.quarterLength)
            lengths[bar_index] = (written, float(measure.duration.quarterLength))
        return lengths

    def _slur_edges(self, part_index):
        """{(bar, offset): start, stop or both} for the notes a slur begins or ends on."""
        if part_index not in self._slur_edges_by_part:
            self._slur_edges_by_part[part_index] = self._find_slur_edges(part_index)
        return self._slur_edges_by_part[part_index]

    def _find_slur_edges(self, part_index):
        edges = {}
        for spanner in self.score.parts[part_index].spanners.stream():
            if type(spanner).__name__ != 'Slur':
                continue
            for element, edge in ((spanner.getFirst(), 'start'), (spanner.getLast(), 'stop')):
                if element is None:
                    continue
                key = slur_key(element)
                if key[0] is None:
                    continue
                # One note can close one slur and open the next.
                edges[key] = edge if edges.get(key, edge) == edge else 'both'
        return edges

    HAIRPIN_NAMES = {'Crescendo': ('Crescendo starts', 'Crescendo ends'),
                     'Diminuendo': ('Diminuendo starts', 'Diminuendo ends')}

    def _hairpins(self, part_index):
        """[(kind, first, last)] for the part's hairpins, each end as (bar, offset in bar, beat)."""
        if part_index in self._hairpins_by_part:
            return self._hairpins_by_part[part_index]
        hairpins = []
        for spanner in self.score.parts[part_index].spanners.stream():
            spanner_type = type(spanner).__name__
            if spanner_type not in self.HAIRPIN_NAMES:
                continue
            elements = spanner.getSpannedElements()
            for element in elements:
                # The beat is counted from the active site, so it is set to the note's own bar or voice.
                home = _home(element)
                if home is not None and home is not element.activeSite:
                    element.activeSite = home
            # A hairpin across voices lists its notes in file order, not time order.
            spanned = [(element.measureNumber, _offset_in_bar(element), element) for element in elements]
            spanned = [entry for entry in spanned if entry[0] is not None]
            if not spanned:
                continue
            spanned.sort(key=lambda entry: entry[:2])
            first = spanned[0]
            last = spanned[-1]
            hairpins.append((spanner_type,
                             (first[0], first[1], self._beat(first[2])),
                             None if last[2] is first[2] else (last[0], last[1], self._beat(last[2]))))
        self._hairpins_by_part[part_index] = hairpins
        return hairpins

    def _add_dynamic_spanners(self, part_index, start_bar, end_bar, intermediate_events):
        for spanner_type, first, last in self._hairpins(part_index):
            last_bar = first[0] if last is None else last[0]
            if first[0] > end_bar or last_bar < start_bar:
                continue
            start_name, end_name = self.HAIRPIN_NAMES[spanner_type]
            if first[0] >= start_bar:
                event = TSDynamic(long_name=start_name)
                event.start_offset = first[1]
                event.beat = first[2]
                intermediate_events.setdefault(first[0], {}).setdefault(
                    event.start_offset, {}).setdefault(1, []).append(event)
            if last is not None and last[0] <= end_bar:
                # The hairpin closes on its last note, so the ending is read with that note.
                # A wedge the file never closes has nothing to end.
                event = TSDynamic(long_name=end_name)
                event.trailing = True
                event.start_offset = last[1]
                event.beat = last[2]
                intermediate_events.setdefault(last[0], {}).setdefault(
                    event.start_offset, {}).setdefault(1, []).append(event)

    def _organize_events_by_time_point(self, intermediate_events, start_bar, end_bar):
        final_events_by_bar = {}
        for bar_num in range(start_bar, end_bar + 1):
            if bar_num not in intermediate_events:
                continue
            sorted_time_points = []
            for offset, voices in sorted(intermediate_events[bar_num].items()):
                first_event = next(iter(next(iter(voices.values()))))
                sorted_time_points.append({'offset': offset, 'beat': first_event.beat, 'voices': voices})
            final_events_by_bar[bar_num] = sorted_time_points
        return final_events_by_bar

    def update_events_for_measure(self, measure_stream, events, voice=1, state=None, bar_number=None):
        if state is None:
            state = {}
        if bar_number is None:
            # A voice finds its bar's number by a search of the whole part, so the
            # bar's own number is handed down to its voices.
            bar_number = (measure_stream.number if isinstance(measure_stream, stream.Measure)
                          else measure_stream.measureNumber)
        mark_tuplet_brackets(measure_stream)
        for element in measure_stream.elements:
            event = self._create_event_from_element(element, state)
            if event is None:
                if type(element).__name__ == 'Voice':
                    try:
                        voice_number = int(element.id)
                    except (TypeError, ValueError):
                        voice_number = voice + 1
                    self.update_events_for_measure(element, events, voice_number, state=state,
                                                   bar_number=bar_number)
                continue
            self._set_event_timing_and_duration(event, element)
            events.setdefault(bar_number, {}) \
                  .setdefault(element.offset, {}) \
                  .setdefault(voice, []) \
                  .append(event)

    def _measure_offset(self, measure, part_index, is_pickup):
        """Where the bar starts in its part, in quarter notes; suggested fingers are kept by it."""
        if is_pickup:
            return 0.0
        try:
            return float(measure.getOffsetBySite(self.part(part_index)))
        except Exception:
            return None

    def _signatures_before(self, measure):
        """(time signature, key signature) in force where the bar starts, from the bars
        before it in its part, or None for a bar outside the score's parts.

        music21 finds a signature by building a search tree of the whole part, and
        any change to a bar throws that tree away, so each part is walked once here.
        """
        found = self._signatures_in_force.get(id(measure))
        if found is None:
            for part in self.score.parts:
                time_signature = key_signature = None
                for bar in part.getElementsByClass(stream.Measure):
                    self._signatures_in_force[id(bar)] = (bar, time_signature, key_signature)
                    for element in bar.recurse().getElementsByClass((meter.TimeSignature, key.KeySignature)):
                        if isinstance(element, meter.TimeSignature):
                            time_signature = element
                        else:
                            key_signature = element
            found = self._signatures_in_force.get(id(measure))
        if found is None or found[0] is not measure:
            return None
        return found[1:]

    def _key_signature_alters(self, measure):
        """{step: alter} for the key signature in force, plus the key itself under "key"."""
        ks = measure.keySignature
        if ks is None:
            before = None
            if not measure.recurse().getElementsByClass(key.KeySignature):
                before = self._signatures_before(measure)
            ks = before[1] if before and before[1] is not None else measure.getContextByClass(key.KeySignature)
        alters = {}
        if ks is not None:
            alters = {p.step: p.alter for p in ks.alteredPitches}
        state = dict(alters)
        state["key"] = alters
        return state

    def _make_pitch(self, pitch, state):
        accidental = pitch.accidental
        name = accidental.name if accidental is not None else None
        displayed = bool(accidental.displayStatus) if accidental is not None else False
        last_alter = state.get(pitch.step)
        changed = last_alter is None or pitch.alter != last_alter
        state[pitch.step] = pitch.alter
        differs_from_key = (pitch.alter or 0) != state.get("key", {}).get(pitch.step, 0)
        if self.settings.key_signature_accidentals == "sounding":
            # The note is named by the pitch it sounds, so nothing has to be
            # carried in the reader's head: not the key signature, not an
            # accidental earlier in the bar. A spelling that has a plainer name
            # for the same sound takes it: C flat is read as B, F double sharp
            # as G.
            sounding = pitch.simplifyEnharmonic()
            return TSPitch(sounding.step, sounding.octave, sounding.alter, sounding.ps,
                           accidental_name=alter_name(sounding.alter) if sounding.alter else None,
                           accidental_displayed=displayed, accidental_changed=changed,
                           differs_from_key=differs_from_key)
        if name is None and differs_from_key:
            # A note carrying an alteration set earlier in the same bar is written
            # without an accidental of its own, so the letter alone would be read
            # as the key signature's version of it.
            name = alter_name(pitch.alter)
        return TSPitch(pitch.step, pitch.octave, pitch.alter, pitch.ps,
                       accidental_name=name, accidental_displayed=displayed,
                       accidental_changed=changed, differs_from_key=differs_from_key)

    def _create_event_from_element(self, element, state):
        element_type = type(element).__name__
        if element_type == 'Note':
            event = TSNote()
            event.pitch = self._make_pitch(element.pitch, state)
            if element.tie:
                event.tie = element.tie.type
            printed = printed_fingers(element)
            self._set_finger(event.pitch, printed[0] if printed else None, element, state)
            event.expressions = [exp.name for exp in element.expressions if getattr(exp, 'name', None)]
            return event
        if element_type == 'Rest':
            return TSRest(hidden=bool(element.style.hideObjectOnPrint))
        if element_type == 'Unpitched':
            return TSUnpitched(names=[self._unpitched_name(element)])
        if element_type == 'PercussionChord':
            return TSUnpitched(count=len(element.notes),
                               names=[self._unpitched_name(drum) for drum in element.notes])
        if element_type in ('ChordSymbol', 'NoChord'):
            if not self.settings.chord_symbols:
                return None
            return chord_symbol_event(element)
        if element_type == 'Chord':
            event = TSChord()
            event.pitches = []
            printed = printed_fingers(element)
            if len(printed) != len(element.notes):
                # Fingers belong to the chord's notes in the order the file lists
                # them; a count that does not match cannot be paired up.
                printed = [None] * len(element.notes)
            for chord_note, printed_finger in zip(element.notes, printed):
                pitch = self._make_pitch(chord_note.pitch, state)
                pitch.tie = chord_note.tie.type if chord_note.tie else None
                self._set_finger(pitch, printed_finger, element, state)
                event.pitches.append(pitch)
            ties = {pitch.tie for pitch in event.pitches}
            if len(ties) == 1:
                # Every note of the chord is tied the same way, so the tie is read
                # once for the chord rather than after each note.
                event.tie = ties.pop()
                for pitch in event.pitches:
                    pitch.tie = None
            event.expressions = [exp.name for exp in element.expressions if getattr(exp, 'name', None)]
            return event
        if element_type == 'Dynamic':
            if not self.settings.dynamics:
                return None
            return TSDynamic(long_name=element.longName, short_name=element.value)
        return None

    def _beat(self, element):
        """element.beat, with the time signature found without a search of the whole part."""
        home = _home(element)
        measure = home
        if isinstance(home, stream.Voice):
            measure = home.activeSite
        if not isinstance(measure, stream.Measure):
            return element.beat
        written = measure.recurse().getElementsByClass(meter.TimeSignature)
        if written:
            # A signature part way through the bar governs only what follows it.
            if any(measure.elementOffset(ts) != 0 for ts in written if ts.activeSite is measure) \
                    or any(ts.activeSite is not measure for ts in written):
                return element.beat
            ts = written[0]
        else:
            before = self._signatures_before(measure)
            ts = before[0] if before else None
            if ts is None:
                return element.beat
        # The same sums music21 makes in beat: a note in a voice is counted from the
        # start of its voice, and only a note directly in the bar gets the bar's padding.
        try:
            if home is measure:
                bar_offset = measure.elementOffset(element) + measure.paddingLeft
            else:
                bar_offset = home.elementOffset(element)
            ts_offset = ts._getMeasureOffset(includeMeasurePadding=False)
            bar_length = ts.barDuration.quarterLength
            if bar_offset + ts_offset >= bar_length:
                bar_offset = (bar_offset - ts_offset) % bar_length
            return ts.getBeatProportion(bar_offset)
        except Exception:
            return element.beat

    def _set_event_timing_and_duration(self, event, element):
        event.start_offset = element.offset
        event.beat = self._beat(element)
        event.quarter_length = float(element.duration.quarterLength)
        event.duration_type = element.duration.type
        event.dots = element.duration.dots
        event.grace = bool(element.duration.isGrace)
        if element.duration.tuplets:
            tuplet = element.duration.tuplets[0]
            if tuplet.type in ("start", "startStop"):
                event.tuplet_start = (tuplet.fullName, tuplet.tupletActual[0], tuplet.tupletNormal[0])
            if tuplet.type in ("stop", "startStop"):
                event.tuplet_stop = True
        if self.settings.articulations:
            # Fingers are read on a line of their own, never as an articulation word.
            event.articulations = [
                articulation.name for articulation in getattr(element, 'articulations', ())
                if getattr(articulation, 'name', None)
                and not isinstance(articulation, articulations.Fingering)]
        event.slur = self.slur_edges.get(slur_key(element))
        beams = getattr(element, 'beams', None)
        if beams is not None and beams.beamsList:
            beam_type = beams.beamsList[0].type
            if beam_type in ('start', 'stop'):
                event.beam = beam_type

    # Fingering

    def _set_finger(self, pitch, printed, element, state):
        mode = self.settings.fingering
        if mode == "none":
            return
        # Fingers printed for the score's own instrument mean nothing on another one.
        other_instrument = self.settings.fingering_instrument != "score"
        if printed and not other_instrument:
            pitch.finger, pitch.finger_printed = printed, True
            return
        if (mode != "suggested" and not other_instrument) or state.get("measure_offset") is None:
            return
        plan = self._suggested_fingers_for(self.current_part_index)
        offset = state["measure_offset"] + float(element.offset)
        found = plan.get((round(offset, 4), round(pitch.pitch_number, 2), bool(element.duration.isGrace)))
        if found is None:
            return
        if isinstance(found, dict):
            pitch.finger, pitch.finger_info = found["text"], found
        else:
            pitch.finger = str(found)

    def fingering_instrument(self, part_index):
        """The instrument fingering is suggested for in this part, or None for none."""
        chosen = self.settings.fingering_instrument
        if chosen in instrument_fingering.INSTRUMENTS:
            return chosen
        part = self.score.parts[part_index]
        if is_keyboard(part, self._staves_in_instrument(part_index)):
            return "piano"
        instrument = part.getInstrument(recurse=True)
        names = " ".join(filter(None, (instrument.partName, instrument.instrumentName, part.partName)))
        return instrument_fingering.detect(instrument, names)

    def hand(self, part_index):
        """right, left, or None for a part not fingered for the piano."""
        if self.fingering_instrument(part_index) != "piano":
            return None
        part = self.score.parts[part_index]
        name = self.part_names.get(part_index)
        if name == "Right hand":
            return "right"
        if name == "Left hand":
            return "left"
        pitches = sorted(n.pitch.ps for n in part.flatten().notes if hasattr(n, 'pitch'))
        if not pitches:
            pitches = sorted(p.ps for c in part.flatten().notes for p in getattr(c, 'pitches', ()))
        if not pitches:
            return "right"
        return "right" if pitches[len(pitches) // 2] >= 60 else "left"

    def _staves_in_instrument(self, part_index):
        for _, first, count, _ in self.part_instruments.values():
            if first <= part_index < first + count:
                return count
        return 1

    def _sounding_shift(self, part_index):
        """Semitones from the part's written pitch to its sounding pitch."""
        part = self.score.parts[part_index]
        transposition = getattr(part.getInstrument(recurse=True), 'transposition', None)
        if transposition is None or part.atSoundingPitch is True:
            return 0
        return transposition.semitones

    def _suggested_fingers_for(self, part_index):
        """{(offset in the part, written pitch number, grace): fingering} for every note the plan fingers.

        A piano fingering is a finger number; every other instrument's is a dict
        holding its words and the facts its read-out needs.
        """
        if part_index in self.suggested_fingers:
            return self.suggested_fingers[part_index]
        found = {}
        self.suggested_fingers[part_index] = found
        instrument = self.fingering_instrument(part_index)
        if instrument is None:
            return found
        keep_printed = self.settings.fingering_instrument == "score"
        by_moment = {}
        graces = 0
        for element in self.score.parts[part_index].flatten().notes:
            kind = type(element).__name__
            notes = list(element.notes) if kind == 'Chord' else ([element] if kind == 'Note' else [])
            printed = printed_fingers(element) if keep_printed and instrument == "piano" else []
            if len(printed) != len(notes):
                printed = [None] * len(notes)
            offset = round(float(element.offset), 4)
            grace = bool(element.duration.isGrace)
            if grace:
                # A grace note shares its offset with the note it decorates, so it
                # sorts just before that note as a moment of its own.
                graces += 1
                order = (offset, 0, graces)
            else:
                order = (offset, 1, 0)
            for note_element, printed_finger in zip(notes, printed):
                if note_element.tie is not None and note_element.tie.type in ('stop', 'continue'):
                    continue
                by_moment.setdefault(order, []).append(
                    (note_element.pitch.ps, fingering.first_finger(printed_finger)))
        orders = sorted(by_moment)
        moments = [sorted(by_moment[order]) for order in orders]
        shift = self._sounding_shift(part_index)
        sounding = [[ps + shift for ps, _ in notes] for notes in moments]

        if instrument == "piano":
            if shift:
                moments = [[(ps + shift, fixed) for ps, fixed in notes] for notes in moments]
            plans = fingering.plan(moments, self.hand(part_index))
        elif instrument == "guitar":
            plans = [None if shape is None else tuple(
                {"instrument": "guitar", "string": string, "fret": fret,
                 "text": instrument_fingering.guitar_text(string, fret)} for string, fret in shape)
                for shape in instrument_fingering.plan_guitar(sounding)]
        elif instrument == "violin":
            plans = []
            for pitches in sounding:
                places = [instrument_fingering.violin_place(p) for p in pitches]
                plans.append(tuple(None if place is None else {
                    "instrument": "violin", "string": place[0], "finger": place[1],
                    "text": instrument_fingering.violin_text(*place)} for place in places))
        else:
            plans = []
            for pitches in sounding:
                valves = [instrument_fingering.trumpet_valves(p) for p in pitches]
                plans.append(tuple(None if v is None else {
                    "instrument": "trumpet", "text": instrument_fingering.trumpet_text(v)} for v in valves))

        for order, notes, fingers in zip(orders, moments, plans):
            if fingers is None:
                continue
            for (ps, _), finger in zip(notes, fingers):
                if finger is not None:
                    found[(order[0], round(ps - (shift if instrument == "piano" else 0), 2), order[1] == 0)] = finger
        return found

    # Ranges

    def get_rhythm_range(self):
        found = set()
        for note in self.score.flatten().notesAndRests:
            if note.duration.type in BRITISH_DURATIONS:
                found.add(BRITISH_DURATIONS[note.duration.type])
        order = list(BRITISH_DURATIONS.values())
        return sorted(found, key=order.index)

    def get_octave_range(self):
        all_octaves = []
        for element in self.score.flatten().notes:
            all_octaves.extend(p.octave for p in getattr(element, 'pitches', ()) if p.octave is not None)
        if not all_octaves:
            return {'min': 0, 'max': 0}
        return {'min': min(all_octaves), 'max': max(all_octaves)}

    def pitch_range(self, part_index):
        """(lowest, highest) music21 pitches in a part, or (None, None) when it has no notes."""
        lowest = highest = None
        for element in self.score.parts[part_index].flatten().notes:
            # Unpitched percussion has no pitches and takes no part in the range.
            for p in getattr(element, 'pitches', ()):
                if p.ps is None:
                    continue
                if lowest is None or p.ps < lowest.ps:
                    lowest = p
                if highest is None or p.ps > highest.ps:
                    highest = p
        return lowest, highest


# The only colour-map keys that become CSS class names.
PITCH_COLOUR_KEYS = frozenset("abcdefg")
OCTAVE_COLOUR_KEYS = frozenset(("high", "mid", "low"))
RHYTHM_COLOUR_KEYS = frozenset(name.lower().replace(' ', '-') for name in BRITISH_DURATIONS.values())


class HTMLTalkingScoreFormatter:
    """Builds the score page, text and braille from a Music21TalkingScore."""

    def __init__(self, talking_score, options=None):
        self.score = talking_score
        if options is None:
            options = {}
            options_path = self.score.filepath + '.opts'
            try:
                with open(options_path, "r") as options_fh:
                    options = json.load(options_fh)
            except FileNotFoundError:
                logger.warning(f"Options file not found: {options_path}. Using the default settings.")
        self.options = options
        self.settings = RenderSettings.from_options(options)
        self.settings.pitch_colours = clean_colour_map(self.settings.pitch_colours, PITCH_COLOUR_KEYS)
        self.settings.rhythm_colours = clean_colour_map(self.settings.rhythm_colours, RHYTHM_COLOUR_KEYS)
        self.settings.octave_colours = clean_colour_map(self.settings.octave_colours, OCTAVE_COLOUR_KEYS)
        self.score.use_settings(self.settings)
        self.built = False
        self.segments = []
        self.facts = None
        self.time_and_keys = {}
        self.bar_endings = {}
        self.signature_changes = []
        self.music_analyser = None
        self.builder = None

    # Building

    def build(self, output_path="", web_path=""):
        """Read the score once; later renders reuse the result."""
        if self.built:
            return
        self.score.get_instruments()
        self.score.compare_parts_with_selected_instruments()
        self.music_analyser = MusicAnalyser()
        self.music_analyser.setScore(self.score)
        self._process_time_and_key_changes()
        self._setup_measure_time_signatures()
        self.builder = DescriptionBuilder(
            self.settings,
            time_and_keys=self.time_and_keys,
            bar_endings=self.bar_endings,
            immediate_repetitions=self.music_analyser.immediate_repetition_contexts,
            detailed_repetitions=self.music_analyser.repetition_in_contexts,
            bar_labels=self.score.bar_labels,
        )
        self.segments = []
        start_bar_for_loop = self._handle_pickup_bar(self.segments)
        self._generate_main_segments(start_bar_for_loop, self.segments)
        self.facts = self._build_facts()
        if web_path and self.segments:
            # The bars the page opens on.
            self._trigger_midi_generation(self.segments[0].start_bar, self.segments[0].end_bar)
        self.built = True

    def generateHTML(self, output_path="", web_path="", download_html_url="", export_theme=None,
                     export_mode=False, download_text_url="", download_braille_url="", options_url="",
                     share_path="", share_kept=False, read_from_image=False):
        template = self._setup_template_environment(export_mode=export_mode)
        self.build(output_path, web_path)
        palette = self.builder.palette
        # A downloaded page has no server behind it, so it carries no links back and no player.
        if export_mode:
            download_html_url = download_text_url = download_braille_url = options_url = share_path = ""
        return template.render({
            'settings': self.settings,
            'style_name': self.settings.style_name,
            'style_id': self.settings.style,
            'style_customised': isinstance(self.options, dict) and self.options.get('customised') is True,
            'style_choices': [{'id': style_id, 'name': STYLE_NAMES[style_id], 'summary': STYLE_SUMMARIES[style_id]}
                              for style_id in STYLE_IDS],
            'basic_information': self._get_basic_information(),
            'facts': self.facts,
            'meta_line': self._meta_line(),
            'score_data': self._score_data(web_path, export_mode),
            'music_segments': self.segments,
            'download_html_url': download_html_url,
            'download_text_url': download_text_url,
            'download_braille_url': download_braille_url,
            # Braille music sits beside the braille text download, at the same score's address.
            # A score of unpitched percussion alone has nothing to write in braille music.
            'download_braille_music_url': download_braille_url.replace("/download/braille/", "/download/braille-music/", 1)
            if self.score.score.recurse().getElementsByClass(['Note', 'Chord']).first() else "",
            'options_url': options_url,
            'share_path': share_path,
            'share_kept': share_kept,
            'read_from_image': read_from_image,
            'export_theme': export_theme,
            'export_mode': export_mode,
            'inline_css': (self._read_static("css", "site.css") + self._read_static("css", "score.css")
                           if export_mode else ""),
            'inline_js': (self._read_static("js", "speech.js") + self._read_static("js", "score.js")
                          if export_mode else ""),
            'static_icon_url': f"{django_settings.STATIC_URL}img/icon.svg",
            'static_font_url': f"{django_settings.STATIC_URL}fonts/atkinson-hyperlegible-next-latin.woff2",
            'static_site_css_url': f"{django_settings.STATIC_URL}css/site.css",
            'static_css_url': f"{django_settings.STATIC_URL}css/score.css",
            'static_js_url': f"{django_settings.STATIC_URL}js/score.js",
            'static_player_url': f"{django_settings.STATIC_URL}js/player.js",
            'static_speech_url': f"{django_settings.STATIC_URL}js/speech.js",
            'static_synth_url': f"{django_settings.STATIC_URL}js/vendor/spessasynth.js",
            'palette_css': palette.css(),
            'colour_root_class': palette.root_class,
        })

    META_LINE_INSTRUMENTS = 4

    def _meta_line(self):
        """Key, time, tempo, the instruments being read and the length, shown under the title."""
        preamble = self._get_preamble()
        items = [preamble['key_signature'], self.score.get_initial_time_signature_as_written()]
        if preamble['tempo']:
            items.append(preamble['tempo'])
        names = []
        for ins in self.score.selected_instruments:
            name = self.score.part_instruments[ins][0]
            if name not in names:
                names.append(name)
        shown = names[:self.META_LINE_INSTRUMENTS]
        if len(names) > len(shown):
            shown.append(f"and {len(names) - len(shown)} more")
        items.extend(shown)
        bars = preamble['number_of_bars']
        items.append("1 bar" if bars == 1 else f"{bars} bars")
        return [item for item in items if item]

    def _playback_parts(self):
        """Every part in the score, named as the reading page names it."""
        parts = []
        for ins, (name, first_part, part_count, part_id) in self.score.part_instruments.items():
            for part_index in range(first_part, first_part + part_count):
                parts.append({
                    'index': part_index,
                    'label': self.score.part_name(ins, part_index),
                    'read': ins in self.score.selected_instruments,
                })
        return parts

    def _playback_voices(self, parts):
        """What the player can be asked for, in the order the choice is offered."""
        settings = self.settings
        every = [part['index'] for part in parts]
        read = [part['index'] for part in parts if part['read']]
        others = [part['index'] for part in parts if not part['read']]
        voices = []
        if settings.play_all:
            voices.append({'parts': every, 'label': "Every part"})
        if settings.play_selected and read:
            voices.append({'parts': read, 'label': "The parts being read"})
        if settings.play_unselected and others:
            voices.append({'parts': others, 'label': "The other parts"})
        for ins in self.score.selected_instruments:
            name, first_part, part_count, part_id = self.score.part_instruments[ins]
            instrument_parts = list(range(first_part, first_part + part_count))
            voices.append({'parts': instrument_parts, 'label': name})
            if part_count > 1:
                for part_index in instrument_parts:
                    voices.append({'parts': [part_index],
                                   'label': self.score.part_name(ins, part_index)})
        if not voices:
            voices.append({'parts': every, 'label': "Every part"})
        return voices

    def _bar_starts(self):
        """{bar number: its start in crotchets from the top of the score}.

        A range's audio begins at its first bar, so the player measures every bar
        of the range from that one; a pickup bar or a bar of another length moves
        the bars after it, which counting beats from the time signature would miss.
        """
        parts = self.score.score.parts
        if not parts:
            return {}
        starts = {}
        for measure in parts[0].getElementsByClass('Measure'):
            if measure.number is not None and measure.number not in starts:
                starts[measure.number] = float(measure.offset)
        return starts

    def _score_data(self, web_path, export_mode):
        """What the reader script needs: the bar range, the grouping and where the audio lives."""
        pickup = next((segment.start_bar for segment in self.segments if segment.is_pickup), None)
        first_bar = self.segments[0].start_bar if self.segments else 1
        last_bar = self.segments[-1].end_bar if self.segments else first_bar
        bars_per_group = max(1, int(self.settings.bars_at_a_time))
        midi = None
        if web_path and not export_mode:
            parts = self._playback_parts()
            midi = {
                'base': web_path,
                'parts': parts,
                'voices': self._playback_voices(parts),
                # The sampled instruments: the synthesizer's audio worklet and the
                # General MIDI sound bank it plays, both served from this site.
                'sounds': {
                    'processor': f"{django_settings.STATIC_URL}js/vendor/spessasynth_processor.min.js",
                    'bank': f"{django_settings.STATIC_URL}sound/GeneralUserGS.sf3",
                },
                'barStarts': self._bar_starts(),
            }
        # A score that is only a pickup bar keeps the go-to range inside the bars that exist.
        first_numbered = min(first_bar + 1, last_bar) if pickup == first_bar else first_bar
        return {
            'key': web_path or self.score.get_title(),
            'firstBar': first_bar,
            'firstNumberedBar': first_numbered,
            'lastBar': last_bar,
            # What a reader sees on the page and types into the go-to box; a repeat
            # ending prints one number on two bars, so these are not the counts above.
            'firstPrintedBar': self.score.printed_bar_number(first_numbered),
            'lastPrintedBar': self.score.printed_bar_number(last_bar),
            # Every bar that is read, which is more than the highest number the page
            # prints when one number lands on two bars.
            'totalBars': max(0, last_bar - first_numbered + 1) if self.segments else 0,
            'pickupBar': pickup,
            'barsPerGroup': bars_per_group,
            'groupSizes': sorted({1, 2, 4, 8, bars_per_group}),
            'midi': midi,
        }

    def render_text(self, output_path="", web_path=""):
        self.build(output_path, web_path)
        return segments_to_text(self.segments, self.facts, title=self.score.get_title(),
                                one_beat_per_line=(self.settings.style == "reference"))

    def render_braille(self, output_path="", web_path=""):
        return text_to_brf(self.render_text(output_path, web_path))

    # Template

    def _setup_template_environment(self, export_mode=False):
        # Titles, composers and part names come from the uploaded file, so every
        # value is escaped unless the template marks it safe.
        return reader_environment().get_template('talkingscore.html')

    @staticmethod
    def _read_static(kind, name):
        """A static file's text, so a downloaded page can carry its own stylesheet and script."""
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                            "talkingscoresapp", "static", kind, name)
        try:
            with open(path, "r", encoding="utf-8") as static_file:
                return static_file.read()
        except OSError:
            logger.warning(f"Could not inline {path} into the downloaded page.")
            return ""

    def _get_basic_information(self):
        return {'title': self.score.get_title(), 'composer': self.score.get_composer()}

    def _get_preamble(self):
        return {
            'time_signature': self.score.get_initial_time_signature(),
            'key_signature': self.score.get_initial_key_signature(),
            'tempo': self.score.get_initial_tempo(),
            'number_of_bars': self.score.get_number_of_bars(),
            'number_of_parts': len(self.score.part_instruments),
        }

    # Score structure

    def _process_time_and_key_changes(self):
        """What is announced at a bar: the marks that steer playing, signatures and tempo."""
        self.time_and_keys = {}
        self.bar_endings = {}
        self.signature_changes = []
        part = self.score.score.parts[0]
        first_bar = part.getElementsByClass('Measure')[0].number

        # Repeat marks and clef changes come before the signatures, because they
        # decide where the reader is before they decide what the notes mean.
        self._add_structure_notes(part, first_bar)

        def note(bar, text, listed=None):
            if bar is None or bar <= first_bar:
                return
            self.time_and_keys.setdefault(bar, []).append(text)
            self.signature_changes.append(f"{listed or text} from {self._bar_phrase(bar)}")

        for ts in part.flatten().getElementsByClass('TimeSignature'):
            note(ts.measureNumber, f"Time signature {self.score.describe_time_signature(ts)}",
                 f"Time signature {ts.ratioString}")
        for ks in part.flatten().getElementsByClass('KeySignature'):
            note(ks.measureNumber, f"Key signature {self.score.describe_key_signature(ks)}")
        for bar, mark in self._tempo_per_bar().items():
            note(bar, f"Tempo {self.score.describe_tempo(mark)}")

        if self.settings.directions:
            self._add_written_directions(part)

    def _tempo_per_bar(self):
        """One tempo mark for each bar that has any: the first written one, else the first.

        A slowing written as words carries a playback-only mark at each word, and
        the parts of one instrument can each repeat the same mark; one per bar
        keeps the list of changes to what a player reads there.
        """
        chosen = {}
        for mark in self.score.score.flatten().getElementsByClass('MetronomeMark'):
            bar = mark.measureNumber
            if bar is None:
                continue
            written = (mark.text and not mark.textImplicit) or mark.numberSounding is None
            if bar not in chosen or (written and not chosen[bar][1]):
                chosen[bar] = (mark, bool(written))
        return {bar: mark for bar, (mark, _) in sorted(chosen.items())}

    def _direction_word(self, expression):
        """A written word, or the note it names where a music font draws it as a symbol."""
        content = (expression.content or "").strip()
        fonts = " ".join(getattr(expression.style, "fontFamily", None) or []).lower()
        if not any(hint in fonts for hint in MUSIC_FONT_HINTS):
            return content
        duration_type = GLYPH_DURATIONS.get(content.rstrip(".").lower())
        if duration_type is None:
            return content
        table = AMERICAN_DURATIONS if self.settings.duration_names == "american" else BRITISH_DURATIONS
        name = table.get(duration_type, duration_type)
        return f"dotted {name}" if content.endswith(".") else name

    def _add_structure_notes(self, part, first_bar):
        """Repeat marks, time endings and clef changes, read where they are written."""
        brackets = {}
        for spanner in part.spanners.stream():
            if type(spanner).__name__ != 'RepeatBracket':
                continue
            measures = [m for m in spanner.getSpannedElements() if getattr(m, "number", None) is not None]
            if not measures:
                continue
            brackets[measures[0].number] = ending_label(spanner.number)

        for measure in part.getElementsByClass('Measure'):
            bar = measure.number
            before = self.time_and_keys.setdefault(bar, [])
            after = self.bar_endings.setdefault(bar, [])
            left, right = measure.leftBarline, measure.rightBarline
            if type(left).__name__ == 'Repeat' and left.direction == 'start':
                before.append("Repeat starts")
            if bar in brackets:
                before.append(brackets[bar])
            for clef_change in measure.getElementsByClass('Clef'):
                if bar > first_bar or measure.elementOffset(clef_change) > 0:
                    before.append(clef_name(clef_change))
            for expression in measure.getElementsByClass('RepeatExpression'):
                text = repeat_expression_text(expression)
                if not text:
                    continue
                if type(expression).__name__ in ('Segno', 'Coda'):
                    before.append(text)
                else:
                    after.append(text)
            if type(right).__name__ == 'Repeat' and right.direction == 'end':
                times = getattr(right, "times", None)
                after.append("Repeat ends" if not times or times == 2 else f"Repeat ends, play {times} times")
            if not before:
                del self.time_and_keys[bar]
            if not after:
                del self.bar_endings[bar]

    def _add_written_directions(self, part):
        """Words written over the stave, such as dolce or a tempo."""
        for measure in part.getElementsByClass('Measure'):
            at_offset = {}
            for expression in measure.getElementsByClass('TextExpression'):
                content = self._direction_word(expression)
                if content:
                    # A tempo mark reaches music21 as one word each, so the words
                    # written at the same point are read as the one direction.
                    at_offset.setdefault(measure.elementOffset(expression), []).append(content)
            for offset in sorted(at_offset):
                self.time_and_keys.setdefault(measure.number, []).append(" ".join(at_offset[offset]))

    def _setup_measure_time_signatures(self):
        self.score.timeSigs = {}
        part = self.score.score.parts[0]
        measures = part.getElementsByClass('Measure')
        first_measure = measures[0]
        initial = first_measure.getTimeSignatures()
        previous_ts = initial[0] if initial else self.score._get_initial_time_signature_object()
        for measure_num in range(first_measure.number, measures[-1].number + 1):
            measure = self.score.bar(0, measure_num)
            if measure is not None and measure.getElementsByClass(meter.TimeSignature):
                previous_ts = measure.getElementsByClass(meter.TimeSignature)[0]
            self.score.timeSigs[measure_num] = previous_ts

    def _trigger_midi_generation(self, start_bar, end_bar):
        """Write the audio for one range of bars, so the first press of play waits for nothing."""
        from lib.midiHandler import MidiHandler

        id_hash = os.path.basename(os.path.dirname(self.score.filepath))
        xml_filename = os.path.basename(self.score.filepath)
        try:
            midi_handler = MidiHandler(SimpleNamespace(GET={}), id_hash, xml_filename)
            midi_handler.score = self.score.score
            midi_handler.make_midi_file(start_bar, end_bar)
        except Exception as exc:
            logger.error(f"Failed to write MIDI for bars {start_bar}-{end_bar}: {exc}", exc_info=True)

    def _create_music_segment(self, start_bar, end_bar, is_pickup=False):
        if is_pickup:
            label, anchor = "Pickup bar", "segment-pickup"
        elif start_bar == end_bar:
            label, anchor = f"Bar {self.score.bar_label(start_bar)}", f"segment-{start_bar}"
        else:
            label = bar_range_label(self.score.bar_label(start_bar), self.score.bar_label(end_bar))
            anchor = f"segment-{start_bar}"
        segment = SegmentDescription(
            start_bar=start_bar, end_bar=end_bar, label=label, anchor=anchor, is_pickup=is_pickup,
            bar_labels=self.score.bar_labels)
        pickup_bar = start_bar if is_pickup else None
        for ins in self.score.selected_instruments:
            instrument = InstrumentDescription(number=ins, name=self.score.part_instruments[ins][0])
            first_part_index = self.score.part_instruments[ins][1]
            part_count = self.score.part_instruments[ins][2]
            beat_lengths = {bar: self.score.beat_quarter_length(bar) for bar in range(start_bar, end_bar + 1)}
            chord_symbols = {}
            chord_lengths = {}
            for part_index in range(first_part_index, first_part_index + part_count):
                events = self.score.get_events_for_bar_range(start_bar, end_bar, part_index, is_pickup)
                lengths = self.score.bar_lengths(start_bar, end_bar, part_index, is_pickup)
                if self.settings.chord_symbols and self.settings.chord_symbols_on_own_line:
                    take_chord_symbols(events, chord_symbols)
                    for bar, length in lengths.items():
                        chord_lengths.setdefault(bar, length)
                instrument.parts.append(self.builder.build_part(
                    part_index, self.score.part_name(ins, part_index), events, lengths,
                    beat_lengths, pickup_bar=pickup_bar, hand=self._hand(part_index)))
            if chord_symbols:
                name = part_label(self.score.part_instruments[ins][0], self.builder.vocabulary.chord_symbol_line_label())
                chord_part = self.builder.build_chord_symbol_part(
                    name, chord_symbols, chord_lengths, beat_lengths, pickup_bar=pickup_bar)
                if chord_part.bars:
                    instrument.parts.insert(0, chord_part)
            segment.instruments.append(instrument)
        return segment

    def _hand(self, part_index):
        hands = self.__dict__.setdefault("_hands", {})
        if part_index not in hands:
            hands[part_index] = self.score.hand(part_index)
        return hands[part_index]

    def _handle_pickup_bar(self, music_segments):
        first_measure = self.score.score.parts[0].getElementsByClass('Measure')[0]
        start_bar_for_loop = first_measure.number
        active_ts = first_measure.timeSignature or self.score.timeSigs.get(first_measure.number)
        if active_ts and first_measure.duration.quarterLength < active_ts.barDuration.quarterLength:
            pickup_bar_num = first_measure.number
            self.score.timeSigs[pickup_bar_num] = active_ts
            music_segments.append(self._create_music_segment(
                start_bar=pickup_bar_num, end_bar=pickup_bar_num, is_pickup=True))
            start_bar_for_loop = pickup_bar_num + 1
        return start_bar_for_loop

    def _generate_main_segments(self, start_bar_for_loop, music_segments):
        part = self.score.score.parts[0]
        # Grouped from the bar numbers the file actually uses: numbering can skip a
        # number or repeat one, and counting up from the first would then stop early
        # or ask for a bar that is not there.
        numbers = list(dict.fromkeys(
            measure.number for measure in part.getElementsByClass('Measure')
            if measure.number is not None and measure.number >= start_bar_for_loop))
        step = max(1, int(self.settings.bars_at_a_time))
        for index in range(0, len(numbers), step):
            group = numbers[index:index + step]
            music_segments.append(self._create_music_segment(
                start_bar=group[0], end_bar=group[-1]))

    # Facts

    def _build_facts(self):
        facts = ScoreFacts()
        preamble = self._get_preamble()
        facts.piece = [
            Fact("Title", self.score.get_title()),
            Fact("Composer", self.score.get_composer()),
            Fact("Key", preamble['key_signature']),
            Fact("Time signature", self.score.get_initial_time_signature_as_written().removesuffix(" time")
                 or preamble['time_signature']),
        ]
        if preamble['tempo']:
            facts.piece.append(Fact("Tempo", preamble['tempo']))
        facts.piece.append(Fact("Bars", str(preamble['number_of_bars'])))
        facts.piece.append(Fact("Instruments", ", ".join(
            self.score.part_instruments[ins][0] for ins in self.score.part_instruments)))
        facts.changes = list(self.signature_changes)
        facts.octave_reference = self.builder.vocabulary.octave_reference_line()

        pickup_bar = next((segment.start_bar for segment in self.segments if segment.is_pickup), None)
        analyse_index = 0
        for ins in self.score.selected_instruments:
            first_part_index = self.score.part_instruments[ins][1]
            part_count = self.score.part_instruments[ins][2]
            for part_index in range(first_part_index, first_part_index + part_count):
                part_facts = []
                lowest, highest = self.score.pitch_range(part_index)
                if lowest is not None:
                    part_facts.append(Fact("Lowest note", self._describe_pitch(lowest)))
                    part_facts.append(Fact("Highest note", self._describe_pitch(highest)))
                analysis = self.music_analyser.analyse_parts[analyse_index] \
                    if analyse_index < len(self.music_analyser.analyse_parts) else None
                analyse_index += 1
                repeats = self._describe_repeats(analysis, pickup_bar)
                if repeats:
                    part_facts.append(Fact("Repeated bars", repeats))
                facts.parts.append({'name': self.score.part_name(ins, part_index), 'facts': part_facts})
        return facts

    def _describe_pitch(self, pitch):
        ts_pitch = TSPitch(pitch.step, pitch.octave, pitch.alter, pitch.ps,
                           accidental_name=pitch.accidental.name if pitch.accidental else None)
        vocabulary = self.score.vocabulary
        name = vocabulary.pitch(ts_pitch, bool(ts_pitch.accidental_name))
        octave = vocabulary.octave(ts_pitch)
        if not octave:
            return name
        if self.settings.octave_before_pitch:
            return f"{octave} {name}"
        return f"{name} {octave}"

    def _bar_phrase(self, bar, pickup_bar=None):
        """"bar 3", "bar 8, continued" or "the pickup bar", as the page heads that bar."""
        if pickup_bar is not None and bar == pickup_bar:
            return "the pickup bar"
        return f"bar {self.score.bar_label(bar)}"

    def _describe_repeats(self, analysis, pickup_bar=None):
        """The bars that match, named by the labels the page prints on them.

        The analyser counts bars in order, so a repeated or split bar number in
        the file would otherwise name a bar the reader cannot find on the page.
        """
        if analysis is None:
            return ""
        label = self.score.bar_label

        def run(start, end):
            if start == end:
                return self._bar_phrase(start, pickup_bar)
            if start == pickup_bar:
                return f"the pickup bar to bar {label(end)}"
            return f"bars {label(start)} to {label(end)}"

        def listed(items):
            return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]

        phrases = []
        for group in getattr(analysis, 'measure_groups_list', []) or []:
            ranges = [run(start, end) for start, end in group]
            if len(ranges) > 1:
                phrases.append(listed(ranges) + " match")
        singles = getattr(analysis, 'repeated_measures_not_in_groups_dictionary', {}) or {}
        for bar, matches in sorted(singles.items()):
            if matches:
                phrases.append(self._bar_phrase(bar, pickup_bar) + " matches "
                               + listed([self._bar_phrase(match, pickup_bar) for match in matches]))
        return "; ".join(phrases)
