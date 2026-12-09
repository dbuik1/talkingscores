"""The talking score page's controls, shortcuts and focus, and the find page's results."""

import os
import re

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from jinja2 import Environment, FileSystemLoader

from talkingscoresapp.tests import reader_context
from talkingscoresapp.testing import use_isolated_media

use_isolated_media(globals())

APP = os.path.join(settings.BASE_DIR, "talkingscoresapp")


def render_reader(**overrides):
    overrides.setdefault("music_segments", [{"start_bar": 1, "label": "Bars 1 to 2", "bars": []}])
    env = Environment(loader=FileSystemLoader(os.path.join(settings.BASE_DIR, "lib")))
    return env.get_template("talkingscore.html").render(reader_context(**overrides))


class ReaderMarkupTests(SimpleTestCase):
    def test_shortcut_list_names_escape(self):
        html = render_reader()

        self.assertIn("<dt>Esc</dt><dd>Stop playback or reading aloud</dd>", html)

    def test_shortcut_list_without_playback_names_reading_only(self):
        context = reader_context()
        context["score_data"]["midi"] = None
        html = render_reader(score_data=context["score_data"])

        self.assertIn("<dt>Esc</dt><dd>Stop reading aloud</dd>", html)

    def test_text_size_names_leave_out_the_demo_text(self):
        html = render_reader()

        for demo in re.findall(r'<span class="demo"[^>]*>', html):
            self.assertIn('aria-hidden="true"', demo)
        self.assertIn('value="browser" aria-labelledby="size-browser-name" aria-describedby="size-browser-hint"', html)
        self.assertIn('id="size-browser-name"', html)
        self.assertIn('id="size-browser-hint"', html)

    def test_own_style_is_named_once_and_described_by_its_changes(self):
        with open(os.path.join(APP, "templates", "options.html"), encoding="utf-8") as handle:
            options = handle.read()

        self.assertIn('id="style-own" aria-labelledby="own-name" aria-describedby="own-changes"', options)

    def test_focused_group_heading_keeps_a_focus_ring(self):
        with open(os.path.join(APP, "static", "css", "score.css"), encoding="utf-8") as handle:
            css = handle.read()

        self.assertNotRegex(css, r"focus-visible\s*\{[^}]*outline:\s*none")
        self.assertRegex(css, r"\.group h2:focus-visible[^{]*\{[^}]*outline: 3px solid var\(--focus\)")


class FindAScoreResultsHeadingTests(TestCase):
    def test_search_results_have_a_heading_naming_the_count(self):
        response = self.client.get(reverse("find-a-score"), {"q": "schubert gute nacht"})

        self.assertRegex(response.content.decode(), r'<h2 id="search-status" tabindex="-1">\s*\d+ scores? match')

    def test_collection_results_have_a_heading(self):
        page = self.client.get(reverse("find-a-score")).content.decode()
        collection = re.search(r'\?collection=([^"]+)"', page).group(1)
        response = self.client.get(reverse("find-a-score") + "?collection=" + collection)

        self.assertContains(response, '<h2 id="search-status" tabindex="-1">')

    def test_no_match_stays_a_paragraph(self):
        response = self.client.get(reverse("find-a-score"), {"q": "zzznosuchscoreexists"})

        self.assertContains(response, '<p id="search-status" tabindex="-1">')
