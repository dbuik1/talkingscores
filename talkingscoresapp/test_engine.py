import os
from unittest.mock import patch

from django.test import SimpleTestCase

from lib import style_samples as style_samples_module
from lib.talkingscoreslib import HTMLTalkingScoreFormatter, Music21TalkingScore, ScoreHasNoBars

from talkingscoresapp.testing import use_isolated_media

use_isolated_media(globals())

FIXTURES = os.path.join(os.path.dirname(__file__), "test_fixtures", "engine")
FLUTE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "test_scores", "G1A1-flute-part.xml")


def fixture(name):
    return os.path.join(FIXTURES, name)


def built(path, options=None):
    formatter = HTMLTalkingScoreFormatter(Music21TalkingScore(path), options=options or {})
    with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
        formatter.build()
    return formatter


def part_fact(formatter, label):
    for part in formatter.facts.parts:
        for fact in part["facts"]:
            if fact.label == label:
                return fact.value
    return None


class FirstBarTests(SimpleTestCase):
    def test_full_length_bar_zero_is_read_as_an_ordinary_bar(self):
        # Bars 0, 1 and 2 hold four Cs, four Ds and four Es.
        text = HTMLTalkingScoreFormatter(Music21TalkingScore(fixture("bar0full.musicxml")),
                                         options={}).render_text()
        self.assertNotIn("Pickup bar", text)
        self.assertIn("Beat 1 crotchet mid D", text)
        self.assertEqual(text.count("mid C"), 1)
        self.assertNotIn("together with", text)

    def test_key_signature_comes_from_the_first_bar_whatever_its_number(self):
        score = Music21TalkingScore(fixture("start5.musicxml"))
        self.assertEqual(score.get_initial_key_signature(), "D major (2 sharps: F sharp, C sharp)")


class PrintedBarNumberTests(SimpleTestCase):
    def test_changes_along_the_way_name_the_printed_bar(self):
        # Printed 1, 2, 2, 3: the key change is in the fourth bar, printed 3.
        formatter = built(fixture("dup.musicxml"))
        self.assertEqual(formatter.facts.changes, ["Key signature D major (2 sharps: F sharp, C sharp) from bar 3"])

    def test_repeated_bars_name_the_printed_bars(self):
        repeats = part_fact(built(FLUTE), "Repeated bars")
        self.assertIn("bars 4 to 6 and bars 20 to 22 match", repeats)
        self.assertIn("bar 8 matches bar 24", repeats)
        self.assertNotIn("21 to 23", repeats)

    def test_repeated_bars_name_the_pickup_bar_and_a_continued_bar(self):
        repeats = part_fact(built(fixture("pickup_split.musicxml")), "Repeated bars")
        self.assertEqual(repeats, "the pickup bar matches bar 3, continued")


class ScoreWithoutBarsTests(SimpleTestCase):
    def test_a_score_with_no_parts_raises_score_has_no_bars(self):
        with self.assertRaises(ScoreHasNoBars):
            Music21TalkingScore(fixture("empty.musicxml"))

    def test_a_part_with_no_bars_raises_score_has_no_bars(self):
        with self.assertRaises(ScoreHasNoBars):
            Music21TalkingScore(fixture("nomeasures.musicxml"))


class StyleSampleTests(SimpleTestCase):
    def test_a_failed_sample_is_logged_and_built_again_on_the_next_call(self):
        real = style_samples_module._sample_for
        with patch.object(style_samples_module, "_samples", None):
            with patch.object(style_samples_module, "_sample_for", side_effect=RuntimeError("broken")), \
                    self.assertLogs("TSScore", level="ERROR") as logs:
                failed = style_samples_module.style_samples()
            self.assertTrue(all(sample == "" for sample in failed.values()))
            self.assertIn("Could not build the", logs.output[0])
            with patch.object(style_samples_module, "_sample_for", side_effect=real):
                samples = style_samples_module.style_samples()
            self.assertTrue(all(samples.values()))
