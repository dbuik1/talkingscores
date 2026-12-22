import hashlib
import json
import os
import re
import secrets
import shutil
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from talkingscores import settings as score_settings
from talkingscoresapp import models as score_models
from talkingscoresapp import sharing
from talkingscoresapp.testing import MediaRootMixin, use_isolated_media
from talkingscoresapp import views as views_module
from talkingscoresapp.models import TSScore, TSScoreState

NOTE = '<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>'
ATTRIBUTES = ('<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats>'
              '<beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>')


def score_xml(bars, first_number=1, pickup=False):
    """A one-part score; each run gets its own bytes, so its own score id."""
    measures = []
    for index in range(bars):
        notes = 1 if pickup and index == 0 else 4
        number = first_number + index
        implicit = ' implicit="yes"' if pickup and index == 0 else ""
        measures.append(f'<measure number="{number}"{implicit}>{ATTRIBUTES if index == 0 else ""}'
                        + NOTE.format(step="CDEFGAB"[index % 7]) * notes + '</measure>')
    return ('<?xml version="1.0"?>\n<score-partwise version="3.1"><part-list><score-part id="P1">'
            '<part-name>Piano</part-name></score-part></part-list><part id="P1">'
            + "".join(measures) + f'</part></score-partwise>\n<?run {secrets.token_hex(8)}?>\n').encode("utf-8")


class StoredScoreMixin(MediaRootMixin):
    """Each class gets its own media folder, and every folder and link record a test makes is removed after it."""

    def setUp(self):
        self.made = []

    def tearDown(self):
        for score_id in self.made:
            shutil.rmtree(os.path.join(score_settings.MEDIA_ROOT, score_id), ignore_errors=True)
            code = sharing.short_code(score_id)
            links = os.path.join(score_settings.MEDIA_ROOT, "links")
            name = sharing._read_text(os.path.join(links, f"{code}.name"))
            for path in (os.path.join(links, f"{code}.json"), os.path.join(links, f"{code}.name"),
                         os.path.join(links, "names", name or "-")):
                score_models.remove_file_quietly(path)

    def track(self, score_id):
        self.made.append(score_id)
        return score_id

    def upload(self, client, content, name="song.musicxml"):
        response = client.post(reverse("index"), {"filename": SimpleUploadedFile(name, content)})
        match = re.search(r"/score/([0-9a-f]{64})/([^/]+)$", response["Location"])
        self.assertIsNotNone(match, response["Location"])
        self.track(match.group(1))
        return TSScore(id=match.group(1), filename=match.group(2))

    def with_options(self, score, **changes):
        options = views_module.default_options(score.info())
        options.update(changes)
        views_module.write_options(score, options)
        return options

    def stored_options(self, score):
        with open(score.get_data_file_path() + ".opts") as options_file:
            return json.load(options_file)

    def copy_from(self, response):
        match = re.search(r"/process/([0-9a-f]{64})/([^/]+)$", response["Location"])
        self.assertIsNotNone(match, response["Location"])
        return TSScore(id=self.track(match.group(1)), filename=match.group(2))


class RewriteOwnershipTests(StoredScoreMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = Client()
        self.score = self.upload(self.owner, score_xml(4))
        self.options = self.with_options(self.score, bars_at_a_time=2, style="standard")
        self.url = reverse("options", args=[self.score.id, self.score.filename])
        self.form = {"bars_at_a_time": "8", "instruments": "1", "style": "plain"}

    def test_another_browser_saving_options_gets_its_own_copy(self):
        other = Client()

        response = other.post(self.url, self.form)

        copy = self.copy_from(response)
        self.assertNotEqual(copy.id, self.score.id)
        self.assertEqual(self.stored_options(self.score)["bars_at_a_time"], 2)
        self.assertEqual(sharing.read_record(sharing.short_code(self.score.id))["options"]["bars_at_a_time"], 2)
        self.assertEqual(self.stored_options(copy)["bars_at_a_time"], 8)
        self.assertEqual(copy.state(), TSScoreState.PROCESSED)
        self.assertIn(sharing.short_code(copy.id), views_module.owned_codes(other.get(self.url).wsgi_request))

    def test_another_browser_restyling_gets_its_own_copy(self):
        other = Client()

        response = other.post(self.url, {"restyle": "1", "style": "plain"})

        copy = self.copy_from(response)
        self.assertNotEqual(copy.id, self.score.id)
        self.assertEqual(self.stored_options(self.score)["style"], "standard")
        self.assertEqual(self.stored_options(copy)["style"], "plain")

    def test_the_owner_rewrites_the_talking_score_and_its_link_record(self):
        response = self.owner.post(self.url, {"restyle": "1", "style": "plain"})

        self.assertRedirects(response, reverse("process", args=[self.score.id, self.score.filename]),
                             fetch_redirect_response=False)
        self.assertEqual(self.stored_options(self.score)["style"], "plain")
        self.assertEqual(sharing.read_record(sharing.short_code(self.score.id))["options"]["style"], "plain")

        response = self.owner.post(self.url, self.form)
        self.assertRedirects(response, reverse("process", args=[self.score.id, self.score.filename]),
                             fetch_redirect_response=False)
        self.assertEqual(self.stored_options(self.score)["bars_at_a_time"], 8)

    def test_options_say_who_the_change_reaches(self):
        own = self.owner.get(self.url)
        self.assertContains(own, "Rewrites this talking score for everyone with its link")
        self.assertContains(own, ">Make talking score</button>")
        self.assertContains(own, f'href="{reverse("score", args=[self.score.id, self.score.filename])}">Back to the talking score</a>')

        theirs = Client().get(self.url)
        self.assertContains(theirs, ">Make a copy</button>")
        self.assertContains(theirs, "Gives the copy its own link and leaves this talking score unchanged")
        self.assertContains(theirs, "Back to the talking score")

    def test_the_talking_score_page_learns_whether_it_can_be_rewritten(self):
        name = sharing.share_name(self.score, "")
        status_url = reverse("score-listing-status", args=[name])
        self.assertTrue(self.owner.get(status_url).json()["can_rewrite"])
        self.assertFalse(Client().get(status_url).json()["can_rewrite"])

    def test_a_score_with_no_options_yet_shows_no_way_back(self):
        fresh = self.upload(Client(), score_xml(2))
        page = Client().get(reverse("options", args=[fresh.id, fresh.filename]))
        self.assertContains(page, ">Make talking score</button>")
        self.assertNotContains(page, "Back to the talking score")


class ReuploadTests(StoredScoreMixin, TestCase):
    def test_uploading_a_file_again_keeps_its_talking_score(self):
        content = score_xml(3)
        score = self.upload(Client(), content)
        self.with_options(score, bars_at_a_time=4)
        link = reverse("score", args=[score.id, score.filename])

        again = self.upload(Client(), content)

        self.assertEqual(again.id, score.id)
        self.assertEqual(score.state(), TSScoreState.PROCESSED)
        self.assertEqual(self.stored_options(score)["bars_at_a_time"], 4)
        with patch("talkingscoresapp.views.TSScore.html", return_value="<html>page</html>"):
            self.assertEqual(Client().get(link).status_code, 200)


class UnreadableUploadTests(StoredScoreMixin, TestCase):
    def test_a_corrupt_archive_is_named_in_the_readers_terms(self):
        response = self.client.post(reverse("index"), {"filename": SimpleUploadedFile("score.mxl", b"not a zip")},
                                    follow=True)
        self.assertContains(response, views_module.UNREADABLE_SCORE_MESSAGE)
        self.assertNotContains(response, "zip")

    def test_a_score_with_no_parts_is_turned_away(self):
        empty = ('<?xml version="1.0"?><score-partwise version="3.1"><part-list></part-list>'
                 f'</score-partwise><?run {secrets.token_hex(8)}?>').encode("utf-8")
        self.assert_turned_away(empty)

    def test_a_score_with_no_bars_is_turned_away(self):
        no_bars = ('<?xml version="1.0"?><score-partwise version="3.1"><part-list><score-part id="P1">'
                   '<part-name>Piano</part-name></score-part></part-list><part id="P1"></part>'
                   f'</score-partwise><?run {secrets.token_hex(8)}?>').encode("utf-8")
        self.assert_turned_away(no_bars)

    def assert_turned_away(self, content):
        response = self.client.post(reverse("index"), {"filename": SimpleUploadedFile("empty.musicxml", content)},
                                    follow=True)
        self.assertContains(response, score_models.NO_MUSIC_MESSAGE)
        self.assertFalse(os.path.exists(os.path.join(score_settings.MEDIA_ROOT, hashlib.sha256(content).hexdigest())))

    def test_a_fetched_file_that_is_not_a_score_is_not_kept(self):
        content = f"<html>not a score {secrets.token_hex(8)}</html>".encode("utf-8")
        for _ in range(2):
            with self.assertRaises(Exception):
                TSScore.from_bytes(content, "page.musicxml")
        self.assertFalse(os.path.exists(os.path.join(score_settings.MEDIA_ROOT, hashlib.sha256(content).hexdigest())))


class PageFormatTests(StoredScoreMixin, TestCase):
    def test_a_page_written_under_an_older_format_is_written_again(self):
        score = self.upload(Client(), score_xml(2))
        self.with_options(score)
        with patch.object(score_models, "PAGE_FORMAT", 1):
            score.html(raise_errors=True)
            old_page = score.get_html_cache_file_path()
            self.assertTrue(score._is_html_cache_fresh(old_page, score.get_data_file_path()))

        with patch.object(score_models, "PAGE_FORMAT", 2):
            self.assertFalse(score._is_html_cache_fresh(score.get_html_cache_file_path(), score.get_data_file_path()))
            score.html(raise_errors=True)
            self.assertTrue(os.path.exists(score.get_html_cache_file_path()))
            self.assertTrue(os.path.exists(score.get_braille_cache_file_path()))
        self.assertFalse(os.path.exists(old_page))

    def test_the_examples_are_written_afresh(self):
        with patch("talkingscoresapp.models.TSScore.html") as html:
            call_command("generate_examples", stdout=open(os.devnull, "w"))
        self.assertTrue(html.call_args_list)
        for call in html.call_args_list:
            self.assertTrue(call.kwargs.get("force_refresh"))


class PickupBarNameTests(StoredScoreMixin, TestCase):
    def saved_name(self, content, start, end=None):
        score = self.upload(Client(), content)
        self.with_options(score)
        score.html(raise_errors=True)
        response = self.client.get(reverse("midi", args=[score.id, score.filename]), {"start": start, "end": end or start})
        response.close()
        return response["Content-Disposition"]

    def test_a_pickup_bar_numbered_one_is_saved_as_the_pickup_bar(self):
        self.assertIn("song-pickup-bar.mid", self.saved_name(score_xml(3, first_number=1, pickup=True), 1))

    def test_a_full_bar_numbered_zero_is_saved_as_bar_zero(self):
        self.assertIn("song-bar-0.mid", self.saved_name(score_xml(3, first_number=0), 0))

    def test_a_range_from_the_pickup_bar_names_it(self):
        content = score_xml(3, first_number=0, pickup=True)
        self.assertIn("song-pickup-bar-to-bar-2.mid", self.saved_name(content, 0, 2))

    def test_bars_are_named_by_the_numbers_on_the_page(self):
        # Two bars printed 2, as a repeat's two endings are, put the count one ahead.
        content = score_xml(4).replace(b'<measure number="3"', b'<measure number="2"').replace(
            b'<measure number="4"', b'<measure number="3"')
        self.assertIn("song-bar-3.mid", self.saved_name(content, 4))
        self.assertIn("song-bars-1-to-2-continued.mid", self.saved_name(content, 1, 3))


@override_settings(DEBUG=False, SECURE_SSL_REDIRECT=False)
class ErrorPageTests(TestCase):
    def test_a_missing_page_names_the_next_step(self):
        response = self.client.get("/no-such-page")
        self.assertContains(response, "Page not found", status_code=404)
        self.assertContains(response, 'href="/find-a-score"', status_code=404)
        self.assertContains(response, 'href="/"', status_code=404)

    def test_a_server_error_names_the_next_step(self):
        client = Client(raise_request_exception=False)
        with patch("talkingscoresapp.views.library.suggestions", side_effect=RuntimeError("broken")):
            response = client.get(reverse("find-a-score"))
        self.assertContains(response, "This page could not be shown", status_code=500)
        self.assertContains(response, 'href="/find-a-score"', status_code=500)

    def test_there_is_no_admin_site(self):
        self.assertEqual(self.client.get("/admin/").status_code, 404)


class ListingSavedTests(StoredScoreMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = Client()
        score = self.upload(self.owner, score_xml(2))
        self.with_options(score)
        self.name = sharing.share_name(score, "")

    def test_saving_the_listing_returns_to_the_talking_score_with_a_confirmation(self):
        response = self.owner.post(reverse("score-listing", args=[self.name]), {"listing": "private"})
        self.assertRedirects(response, f"/s/{self.name}#{views_module.LISTING_SAVED_FRAGMENT}",
                             fetch_redirect_response=False)

    def test_another_browser_is_not_asked_to_choose(self):
        self.assertContains(self.owner.get(reverse("score-listing", args=[self.name])),
                            "Choose who can find this talking score")
        self.assertNotContains(Client().get(reverse("score-listing", args=[self.name])),
                               "Choose who can find this talking score")
