"""Tests for Talking Scores."""

from django.conf import settings
from django.test import TestCase, Client, RequestFactory, override_settings
from django.urls import reverse
from django.core.management import call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from talkingscores import settings as score_settings
from talkingscoresapp.models import TSScore
from talkingscoresapp import models as score_models
from talkingscoresapp import views as views_module
import requests
from talkingscoresapp.management.commands import cleanup_media
from talkingscoresapp.testing import MediaRootMixin, use_isolated_media
from lib.talkingscoreslib import reader_environment
from unittest.mock import patch, Mock
from io import StringIO
import tempfile
import shutil
import subprocess
import sys
import glob
import os
import time
import json
import re
import runpy
import socket
import threading
import types
import zipfile

# Score ids are the SHA-256 of the file, so tests use a well-formed 64-digit id.
VALID_ID = "a" * 64
OTHER_ID = "b" * 64
REAL_THREAD = threading.Thread
PUBLIC_ADDRINFO = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

use_isolated_media(globals())


class FakeRawBody:
    """A streamed response body: the given chunks, then the end; None sends a byte forever."""

    def __init__(self, chunks):
        self.chunks = chunks

    def read1(self, amount, decode_content=True):
        if isinstance(self.chunks, Exception):
            raise self.chunks
        if self.chunks is None:
            return b"x"
        return self.chunks.pop(0) if self.chunks else b""



def reader_context(**overrides):
    """The context the score template needs, with nothing to show."""
    context = {
        "export_mode": False,
        "export_theme": None,
        "inline_css": "",
        "inline_js": "",
        "static_icon_url": "/static/img/icon.svg",
        "static_site_css_url": "/static/css/site.css",
        "static_css_url": "/static/css/score.css",
        "static_js_url": "/static/js/score.js",
        "static_player_url": "/static/js/player.js",
        "static_speech_url": "/static/js/speech.js",
        "static_synth_url": "/static/js/vendor/spessasynth.js",
        "download_html_url": "/download/html/abc123/score.musicxml",
        "download_text_url": "/download/text/abc123/score.musicxml",
        "download_braille_url": "/download/braille/abc123/score.musicxml",
        "options_url": "/score_options/abc123/score.musicxml",
        "basic_information": {"title": "Score", "composer": "Composer"},
        "meta_line": ["C major", "4 4", "Piano", "8 bars"],
        "score_data": {"key": "/midis/abc123/score.musicxml", "firstBar": 1, "firstNumberedBar": 1, "lastBar": 8, "totalBars": 8,
                       "pickupBar": None, "barsPerGroup": 2, "groupSizes": [1, 2, 4, 8],
                       "midi": {"base": "/midis/abc123/score.musicxml",
                                "parts": [{"index": 0, "label": "Piano", "read": True}],
                                "voices": [{"parts": [0], "label": "Piano"}]}},
        "music_segments": [],
        "settings": {},
        "style_name": "Musical terms",
        "facts": None,
        "palette_css": "",
        "colour_root_class": "",
    }
    context.update(overrides)
    return context


class SecurityTests(TestCase):
    """Score ids and filenames from the URL never reach the filesystem unchecked."""

    def test_score_id_must_be_sha256_hex(self):
        for bad_id in ("test123", "../../etc", "A" * 64, "a" * 63, "a" * 65, "z" * 64):
            with self.assertRaises(ValueError):
                TSScore(id=bad_id, filename="score.musicxml").get_data_file_path()

    def test_score_urls_reject_malformed_ids(self):
        client = Client()
        for path in ("/score/abc123/score.musicxml", "/midis/../score.musicxml", "/process_status/%s/x.musicxml" % ("A" * 64)):
            self.assertEqual(client.get(path).status_code, 404, path)

    def test_filename_path_components_are_stripped(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            for malicious_name in ("../../../etc/passwd", "test/../../../secret.txt", "/etc/passwd"):
                path = TSScore(id=VALID_ID, filename=malicious_name).get_data_file_path(root=temp_dir)
                self.assertEqual(os.path.dirname(path), os.path.join(temp_dir, VALID_ID))
                self.assertNotIn("..", os.path.basename(path))

    def test_secret_key_is_required_outside_debug(self):
        settings_path = os.path.join(score_settings.BASE_DIR, "talkingscores", "settings.py")
        with patch.dict(os.environ, {"DJANGO_DEBUG": "false", "DJANGO_SECRET_KEY": ""}):
            with self.assertRaises(RuntimeError):
                runpy.run_path(settings_path)
        with patch.dict(os.environ, {"DJANGO_DEBUG": "true", "DJANGO_SECRET_KEY": ""}):
            self.assertTrue(runpy.run_path(settings_path)["SECRET_KEY"])
        with patch.dict(os.environ, {"DJANGO_DEBUG": "false", "DJANGO_SECRET_KEY": "x" * 50}):
            self.assertFalse(runpy.run_path(settings_path)["DEBUG"])


class BasicFunctionalityTests(TestCase):
    """Tests for basic page loads."""
    
    def setUp(self):
        self.client = Client()
        
    def test_homepage_loads(self):
        response = self.client.get(reverse('index'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Talking Scores')

    def test_the_home_page_heading_names_the_task_and_labels_the_form(self):
        content = self.client.get(reverse('index')).content.decode("utf-8")
        self.assertIn('<h1 id="open-title">Make a talking score</h1>', content)
        self.assertIn('aria-labelledby="open-title"', content)
        self.assertEqual(content.count("Make a talking score</h"), 1)

    def test_railway_hosts_are_allowed(self):
        self.assertIn(".up.railway.app", score_settings.ALLOWED_HOSTS)
        self.assertIn(".railway.app", score_settings.ALLOWED_HOSTS)
        self.assertIn("talkingscores.davidbuik.com", score_settings.ALLOWED_HOSTS)

    def test_railway_origins_are_trusted_for_csrf(self):
        self.assertIn("https://talkingscores.davidbuik.com", score_settings.CSRF_TRUSTED_ORIGINS)
        self.assertIn("https://talkingscores-production.up.railway.app", score_settings.CSRF_TRUSTED_ORIGINS)
        self.assertIn("https://*.up.railway.app", score_settings.CSRF_TRUSTED_ORIGINS)
        self.assertEqual(score_settings.SECURE_PROXY_SSL_HEADER, ("HTTP_X_FORWARDED_PROTO", "https"))

    def test_https_security_defaults_are_configured(self):
        self.assertTrue(score_settings.SECURE_CONTENT_TYPE_NOSNIFF)
        self.assertEqual(score_settings.SECURE_REFERRER_POLICY, "same-origin")
        self.assertFalse(score_settings.SECURE_HSTS_PRELOAD)

    def test_static_files_are_configured_for_production(self):
        self.assertIn("whitenoise.middleware.WhiteNoiseMiddleware", score_settings.MIDDLEWARE)
        self.assertIn("talkingscores.middleware.ProductionSecurityHeadersMiddleware", score_settings.MIDDLEWARE)
        self.assertEqual(
            score_settings.STORAGES["staticfiles"]["BACKEND"],
            "talkingscores.storage.StaticFilesStorage",
        )
        self.assertTrue(score_settings.STATIC_ROOT.endswith("staticfiles"))

    @override_settings(DEBUG=False)
    def test_production_security_header_upgrades_insecure_requests(self):
        response = self.client.get(reverse('index'))

        self.assertEqual(response.status_code, 200)
        # Read as whole directives: "script-src 'self'" is also a substring of a
        # policy that has since been widened to allow another host.
        directives = {}
        for directive in response["Content-Security-Policy"].split(";"):
            parts = directive.split()
            if parts:
                directives[parts[0]] = parts[1:]

        # The sampled instruments decode their sound bank with WebAssembly.
        self.assertEqual(directives["script-src"], ["'self'", "'unsafe-inline'", "'wasm-unsafe-eval'"])
        self.assertEqual(directives["frame-ancestors"], ["'none'"])
        self.assertIn("upgrade-insecure-requests", directives)
        # The page sounds its own MIDI, so it needs no other host, no worker and no media element.
        self.assertEqual(directives["connect-src"], ["'self'"])
        self.assertEqual(directives["worker-src"], ["'none'"])
        self.assertEqual(directives["media-src"], ["'none'"])
        self.assertEqual(directives["object-src"], ["'none'"])

    def test_home_page_names_the_file_it_takes_and_where_it_goes(self):
        response = self.client.get(reverse("index"))
        content = response.content.decode("utf-8")

        # The file rules sit inside the drop zone, under the line beside the key.
        zone = content[content.index('class="dropzone"'):content.index('id="file-drop-status"')]
        self.assertLess(zone.index('id="file-drop-hint"'), zone.index("up to 10&nbsp;MB"))
        # The rules are attached to the control, so they are read out with it.
        self.assertIn('aria-describedby="file-rules"', content)
        # Dragging a file needs a mouse, so its hint is kept from screen readers.
        self.assertIn('id="file-drop-hint" aria-hidden="true"', content)
        self.assertIn('id="file-rules"', content)
        self.assertIn('accept=".xml,.musicxml,.mxl"', content)
        self.assertIn("Make talking score", content)

    def test_site_shell_reads_the_stored_colours_before_the_page_paints(self):
        response = self.client.get(reverse("index"))
        content = response.content.decode("utf-8")

        # The settings are read in the head, so the page never repaints under the reader.
        self.assertLess(content.index("talkingscores.reader"), content.index("<body>"))
        self.assertIn('href="/static/css/site.css"', content)
        self.assertIn("Skip to the main content", content)

    def test_site_shell_carries_no_bootstrap(self):
        for name in ("index", "change-log", "contact-us", "privacy-policy"):
            content = self.client.get(reverse(name)).content.decode("utf-8")
            self.assertNotIn("bootstrap", content.lower(), name)
            self.assertNotIn("navbar", content, name)

    def test_site_shell_does_not_load_external_active_scripts(self):
        response = self.client.get(reverse('index'))
        content = response.content.decode("utf-8")

        self.assertNotIn("googletagmanager.com", content)
        self.assertNotIn("bootstrap.bundle.min.js", content)
        self.assertNotIn('script src="https://', content)

    def test_home_page_leads_with_where_to_find_a_musicxml_file(self):
        response = self.client.get(reverse('index'))

        self.assertContains(response, 'Getting a MusicXML file')
        # The homepage and Find a score print the same count, grouped by thousands.
        from talkingscoresapp import library
        size = f"{library.size():,}"
        self.assertContains(response, f'Find a score: {size} free scores')
        self.assertContains(self.client.get(reverse('find-a-score')), f'{size} free scores')

    def test_header_marks_the_page_the_reader_is_on(self):
        content = self.client.get(reverse('change-log')).content.decode("utf-8")
        self.assertIn('href="/change-log" aria-current="page"', content)
        self.assertNotIn('href="/find-a-score" aria-current', content)
        self.assertNotIn('aria-current', self.client.get(reverse('index')).content.decode("utf-8"))

    def test_change_log_opens_on_the_newest_month_only(self):
        content = self.client.get(reverse('change-log')).content.decode("utf-8")
        import re
        rows = re.findall(r'<details class="year[^"]*" id="[^"]+"( open)?>\s*<summary>.*?<h2>([^<]+)</h2>', content)
        self.assertEqual(rows[0], (' open', 'December 2026'))
        self.assertTrue(all(not opened for opened, _ in rows[1:]))
        self.assertIn('October 2026', content[content.index('id="changes-2026"'):])
        self.assertLess(content.index('What it handles today'), content.index('December 2026'))
        # The intro line sits under the page heading; Open all has the row above
        # the list to itself and opens every row of the one list.
        self.assertLess(content.index('class="lead"'), content.index('class="list-head"'))
        head = content[content.index('class="list-head"'):content.index('id="changelog-list"')]
        self.assertNotIn('class="lead"', head)
        self.assertIn('data-expand-all="#changelog-list" hidden>Open all</button>', head)
        self.assertLess(content.index('id="changelog-list"'), content.index('What it handles today'))

    def test_change_log_loads(self):
        response = self.client.get(reverse('change-log'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Change log')

    def test_midi_play_key_draws_the_score_page_glyphs_and_keeps_its_words_in_a_label(self):
        content = self.client.get("/midi-player").content.decode("utf-8")
        key = content[content.index('id="midi-play"'):]
        key = key[:key.index("</button>")]
        self.assertIn('<svg class="when-idle"', key)
        self.assertIn('<svg class="when-sounding"', key)
        self.assertEqual(key.count('aria-hidden="true"'), 2)
        self.assertIn('<span class="label">Play</span>', key)

    def test_contact_us_loads(self):
        response = self.client.get(reverse('contact-us'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'contact@davidbuik.com')

    def test_contact_hint_sits_above_the_key_it_describes(self):
        content = self.client.get(reverse('contact-us')).content.decode("utf-8")

        self.assertLess(content.index('id="contact-hint"'), content.index('aria-describedby="contact-hint"'))

    def test_privacy_page_describes_what_the_site_actually_stores(self):
        """The page names the cookies that are set, so it has to track the code."""
        response = self.client.get(reverse('privacy-policy'))
        content = response.content.decode("utf-8")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Privacy policy", content)
        for cookie in ("csrftoken", "messages"):
            self.assertIn(cookie, content)
        self.assertNotIn("Google Analytics", content)
        # Five sections fold away, so one key opens or closes them all.
        self.assertIn('data-expand-all="#privacy-sections"', content)
        self.assertIn('id="privacy-sections"', content)
        self.assertIn("js/expand-all.js", content)

    def test_no_page_claims_an_analytics_cookie_that_is_never_set(self):
        """Nothing on the site loads analytics, so no cookie of that name exists."""
        for name in ("index", "privacy-policy", "contact-us"):
            content = self.client.get(reverse(name)).content.decode("utf-8")
            for cookie in ("_ga", "_gid", "_gat_gtag_"):
                self.assertNotIn(cookie, content, name)

    @patch("talkingscoresapp.views.TSScore.start_background_processing", return_value=True)
    @patch("talkingscoresapp.views.TSScore.state", return_value="processed")
    def test_processing_page_shows_live_status_region(self, mock_state, mock_start):
        response = self.client.get(
            reverse("process", kwargs={"id": VALID_ID, "filename": "score.musicxml"})
        )

        self.assertEqual(response.status_code, 200)
        # role="status" is a polite live region in its own right.
        self.assertContains(response, 'role="status"')
        self.assertContains(response, "Opening the file")
        mock_start.assert_called_once()

    @patch("talkingscoresapp.views.TSScore.state", return_value="fetching")
    def test_processing_page_sends_a_missing_score_home(self, mock_state):
        response = self.client.get(
            reverse("process", kwargs={"id": VALID_ID, "filename": "score.musicxml"}), follow=True
        )

        self.assertRedirects(response, reverse("index"))
        self.assertContains(response, "Open the file again")

    @patch("talkingscoresapp.views.TSScore.state", return_value="fetching")
    def test_process_status_reports_a_missing_score(self, mock_state):
        response = self.client.get(
            reverse("process-status", kwargs={"id": VALID_ID, "filename": "score.musicxml"})
        )

        self.assertEqual(response.json()["status"], "missing")
        self.assertEqual(response.json()["next_url"], reverse("index"))

    @patch("talkingscoresapp.views.TSScore.generation_is_live", return_value=False)
    @patch("talkingscoresapp.views.TSScore.start_background_processing", return_value=True)
    @patch("talkingscoresapp.views.TSScore.processing_status")
    @patch("talkingscoresapp.views.TSScore.state", return_value="processed")
    def test_process_status_restarts_a_dead_run(self, mock_state, mock_status, mock_start, mock_live):
        mock_status.side_effect = [
            {"status": "processing", "message": "Writing out the bars."},
            {"status": "processing", "message": "Writing out the bars."},
        ]

        self.client.get(reverse("process-status", kwargs={"id": VALID_ID, "filename": "score.musicxml"}))

        mock_start.assert_called_once()

    @patch("talkingscoresapp.views.TSScore.generation_is_live", return_value=True)
    @patch("talkingscoresapp.views.TSScore.start_background_processing", return_value=True)
    @patch("talkingscoresapp.views.TSScore.processing_status", return_value={"status": "processing", "message": "Writing out the bars."})
    @patch("talkingscoresapp.views.TSScore.state", return_value="processed")
    def test_process_status_leaves_a_live_run_alone(self, mock_state, mock_status, mock_start, mock_live):
        self.client.get(reverse("process-status", kwargs={"id": VALID_ID, "filename": "score.musicxml"}))

        mock_start.assert_not_called()


class ErrorPageTests(TestCase):
    def test_error_page_names_the_next_step(self):
        response = Client().get(reverse("error", kwargs={"id": VALID_ID, "filename": "score.musicxml"}))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Open the new file")
        self.assertNotContains(response, "<form")


class WaitingPageTests(TestCase):
    """The waiting pages draw moving bars that screen readers skip and the script reveals."""

    def test_each_waiting_page_has_a_hidden_activity_figure(self):
        from django.template.loader import render_to_string
        pages = (
            ("processing.html", {"id": VALID_ID, "filename": "score.musicxml"}, "processing"),
            ("reading.html", {"id": VALID_ID, "name": "page.png"}, "reading"),
        )
        for template, context, prefix in pages:
            html = render_to_string(template, context)
            self.assertIn(f'<div class="wait-bars" id="{prefix}-bars" aria-hidden="true" hidden>', html)
            self.assertEqual(html.count("<span></span>"), 4)
            self.assertIn(f"getElementById('{prefix}-bars').hidden = false", html)
            self.assertIn(f"getElementById('{prefix}-bars').hidden = true", html)


class SubmissionFormTests(TestCase):
    def test_submission_form_accepts_small_musicxml_upload(self):
        from talkingscoresapp.views import MusicXMLSubmissionForm

        upload = SimpleUploadedFile("score.musicxml", b"<score-partwise></score-partwise>")
        form = MusicXMLSubmissionForm(files={"filename": upload})

        self.assertTrue(form.is_valid(), form.errors)

    @patch("talkingscoresapp.views.MAX_UPLOADED_SCORE_BYTES", 5)
    def test_submission_form_rejects_large_musicxml_upload(self):
        from talkingscoresapp.views import MusicXMLSubmissionForm

        upload = SimpleUploadedFile("score.musicxml", b"123456")
        form = MusicXMLSubmissionForm(files={"filename": upload})

        self.assertFalse(form.is_valid())
        self.assertIn("filename", form.errors)
        self.assertIn("too large", form.errors["filename"][0])

    def test_a_rejected_file_is_named_once(self):
        from talkingscoresapp.views import MusicXMLSubmissionForm

        upload = SimpleUploadedFile("score.pdf", b"%PDF-1.4")
        form = MusicXMLSubmissionForm(files={"filename": upload})

        self.assertFalse(form.is_valid())
        # Saying the file is the wrong type and that no file was given at all
        # would leave the reader with two contradictory things to fix.
        self.assertEqual(form.errors, {"filename": [
            "Choose a MusicXML file. The name has to end in .musicxml, .xml or .mxl."]})

    def test_submission_form_accepts_musicxml_url_with_query_string(self):
        from talkingscoresapp.views import MusicXMLSubmissionForm

        form = MusicXMLSubmissionForm(data={"url": "https://example.com/score.musicxml?download=1"})

        self.assertTrue(form.is_valid(), form.errors)

    def test_submission_form_rejects_non_musicxml_url(self):
        from talkingscoresapp.views import MusicXMLSubmissionForm

        form = MusicXMLSubmissionForm(data={"url": "https://example.com/score.pdf"})

        self.assertFalse(form.is_valid())
        self.assertIn("url", form.errors)
        self.assertIn(".xml", form.errors["url"][0])

    def test_submission_form_accepts_a_github_page_for_the_file(self):
        from talkingscoresapp.views import MusicXMLSubmissionForm

        form = MusicXMLSubmissionForm(data={
            "url": "https://github.com/OpenScore/Lieder/blob/main/scores/Schubert,_Franz/Winterreise,_D.911/01_Gute_Nacht/lc5015378.mxl"
        })

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.cleaned_data["url"],
            "https://raw.githubusercontent.com/OpenScore/Lieder/main/scores/Schubert,_Franz/Winterreise,_D.911/01_Gute_Nacht/lc5015378.mxl",
        )


class GitHubUrlRewriteTests(TestCase):
    def test_blob_url_is_rewritten_to_a_raw_url(self):
        from talkingscoresapp.views import rewrite_github_file_page_url

        self.assertEqual(
            rewrite_github_file_page_url("https://github.com/owner/repo/blob/main/path/to/score.musicxml"),
            "https://raw.githubusercontent.com/owner/repo/main/path/to/score.musicxml",
        )

    def test_raw_url_form_is_rewritten_too(self):
        from talkingscoresapp.views import rewrite_github_file_page_url

        self.assertEqual(
            rewrite_github_file_page_url("https://github.com/owner/repo/raw/main/score.mxl"),
            "https://raw.githubusercontent.com/owner/repo/main/score.mxl",
        )

    def test_non_github_url_is_unchanged(self):
        from talkingscoresapp.views import rewrite_github_file_page_url

        url = "https://example.com/scores/piece.musicxml"
        self.assertEqual(rewrite_github_file_page_url(url), url)

    def test_already_raw_github_url_is_unchanged(self):
        from talkingscoresapp.views import rewrite_github_file_page_url

        url = "https://raw.githubusercontent.com/owner/repo/main/score.musicxml"
        self.assertEqual(rewrite_github_file_page_url(url), url)


class FileWriteTests(TestCase):
    def test_write_json_file_atomic_creates_readable_file(self):
        from talkingscoresapp.views import write_json_file_atomic

        with tempfile.TemporaryDirectory() as temp_dir:
            json_path = os.path.join(temp_dir, "nested", "score.opts")

            write_json_file_atomic(json_path, {"bars_at_a_time": 2})

            with open(json_path, "r", encoding="utf-8") as json_file:
                self.assertEqual(json.load(json_file), {"bars_at_a_time": 2})

    @patch("talkingscoresapp.views.os.replace", side_effect=OSError("replace failed"))
    def test_write_json_file_atomic_removes_temp_file_on_replace_failure(self, mock_replace):
        from talkingscoresapp.views import write_json_file_atomic

        with tempfile.TemporaryDirectory() as temp_dir:
            json_path = os.path.join(temp_dir, "nested", "score.opts")

            with self.assertRaises(OSError):
                write_json_file_atomic(json_path, {"bars_at_a_time": 2})

            temp_path = mock_replace.call_args.args[0]
            self.assertFalse(os.path.exists(temp_path))


class DownloadTests(TestCase):
    """Tests for local save and MIDI download behavior."""

    def setUp(self):
        self.client = Client()

    @patch("talkingscoresapp.views.MidiHandler.get_or_make_midi_file")
    def test_midi_response_headers(self, mock_get_midi):
        # The saved name is read off the file that was written, so the stand-in is
        # named the way the handler names one.
        midi_dir = tempfile.mkdtemp()
        midi_path = os.path.join(midi_dir, "score.musicxmlb3e7.mid")
        with open(midi_path, "wb") as midi_file:
            midi_file.write(b"MThd")

        mock_get_midi.return_value = midi_path

        try:
            response = self.client.get(
                reverse("midi", kwargs={"id": VALID_ID, "filename": "score.musicxml"}) + "?start=3&end=7"
            )
        finally:
            if "response" in locals():
                response.close()
            shutil.rmtree(midi_dir, ignore_errors=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("audio/midi", response["Content-Type"])
        self.assertIn("score-bars-3-to-7.mid", response["Content-Disposition"])
        self.assertNotIn("Access-Control-Allow-Origin", response)

    def test_saved_midi_files_are_named_for_the_bars_they_hold(self):
        self.assertEqual(views_module.saved_midi_name("bach.musicxml", "/m/bach.musicxmlb1e2.mid"),
                         "bach-bars-1-to-2.mid")
        self.assertEqual(views_module.saved_midi_name("bach.musicxml", "/m/bach.musicxmlb4e4.mid"),
                         "bach-bar-4.mid")
        self.assertEqual(views_module.saved_midi_name("bach.musicxml", "/m/bach.musicxmlb0e0.mid", pickup_bar=0),
                         "bach-pickup-bar.mid")

    def test_a_saved_midi_file_is_named_for_the_bars_written_not_the_bars_asked_for(self):
        # A request reaching past the score is written as the bars that exist, and the
        # name follows the file so it never claims bars it does not hold.
        self.assertEqual(views_module.saved_midi_name("bach.musicxml", "/m/bach.musicxmlb5e9.mid"),
                         "bach-bars-5-to-9.mid")
        self.assertEqual(views_module.saved_midi_name("bach.musicxml", "/m/unreadable"),
                         "bach.mid")

    @patch("talkingscoresapp.views.MidiHandler.get_or_make_midi_file")
    def test_midi_rejects_missing_required_query_params(self, mock_get_midi):
        response = self.client.get(
            reverse("midi", kwargs={"id": VALID_ID, "filename": "score.musicxml"})
        )

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Add a first and last bar to the link", status_code=400)
        mock_get_midi.assert_not_called()

    @patch("talkingscoresapp.views.MidiHandler.get_or_make_midi_file")
    def test_midi_rejects_invalid_query_params(self, mock_get_midi):
        invalid_urls = [
            "?start=x&end=7",
            "?start=8&end=4",
            "?start=-1&end=7",
            "?start=3&end=",
            "?end=7",                    # start is missing
            "?start=3",                  # end is missing
            "?start=1&end=999999999",    # past the largest bar number a score can hold
        ]

        for query_string in invalid_urls:
            response = self.client.get(
                reverse("midi", kwargs={"id": VALID_ID, "filename": "score.musicxml"}) + query_string
            )
            self.assertEqual(response.status_code, 400)

        mock_get_midi.assert_not_called()

    @patch("talkingscoresapp.views.TSScore.state")
    @patch("talkingscoresapp.views.TSScore.html")
    def test_html_download(self, mock_html, mock_state):
        mock_state.return_value = "processed"
        mock_html.return_value = "<html><body>Score</body></html>"

        response = self.client.get(
            reverse("download-html", kwargs={"id": VALID_ID, "filename": "score.musicxml"})
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response["Content-Type"])
        self.assertIn("score-talking-score.html", response["Content-Disposition"])
        self.assertContains(response, "Score")
        mock_html.assert_called_once_with(export_theme=None, export_mode=True, raise_errors=True)

    @patch("talkingscoresapp.views.TSScore.state")
    @patch("talkingscoresapp.views.TSScore.html")
    def test_html_download_passes_valid_theme(self, mock_html, mock_state):
        mock_state.return_value = "processed"
        mock_html.return_value = "<html><body>Score</body></html>"

        response = self.client.get(
            reverse("download-html", kwargs={"id": VALID_ID, "filename": "score.musicxml"}) + "?theme=dark"
        )

        self.assertEqual(response.status_code, 200)
        mock_html.assert_called_once_with(export_theme="dark", export_mode=True, raise_errors=True)

    @patch("talkingscoresapp.views.TSScore.state")
    @patch("talkingscoresapp.views.TSScore.html")
    def test_html_download_discards_invalid_theme(self, mock_html, mock_state):
        mock_state.return_value = "processed"
        mock_html.return_value = "<html><body>Score</body></html>"

        response = self.client.get(
            reverse("download-html", kwargs={"id": VALID_ID, "filename": "score.musicxml"}) + "?theme=bad"
        )

        self.assertEqual(response.status_code, 200)
        mock_html.assert_called_once_with(export_theme=None, export_mode=True, raise_errors=True)

    @patch("talkingscoresapp.views.MidiHandler.get_or_make_midi_file")
    def test_midi_accepts_a_range_covering_a_whole_score(self, mock_get_midi):
        # Playing the whole score asks for every bar at once, however long the score is.
        midi_dir = tempfile.mkdtemp()
        midi_path = os.path.join(midi_dir, "score.musicxmlb1e1000.mid")
        with open(midi_path, "wb") as midi_file:
            midi_file.write(b"MThd")
        mock_get_midi.return_value = midi_path

        try:
            response = self.client.get(
                reverse("midi", kwargs={"id": VALID_ID, "filename": "score.musicxml"}) + "?start=1&end=1000"
            )
        finally:
            if "response" in locals():
                response.close()
            shutil.rmtree(midi_dir, ignore_errors=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("score-bars-1-to-1000.mid", response["Content-Disposition"])

    def test_export_template_omits_download_and_midi_controls(self):
        env = reader_environment(autoescape=False)
        template = env.get_template("talkingscore.html")

        html = template.render(reader_context(
            export_mode=True, export_theme="dark", inline_js="/* reader */",
            download_html_url="", download_text_url="", download_braille_url="", options_url="",
            score_data={"key": "Score", "firstBar": 1, "firstNumberedBar": 1, "lastBar": 8, "totalBars": 8, "pickupBar": None,
                        "barsPerGroup": 2, "groupSizes": [1, 2, 4, 8], "midi": None},
        ))

        self.assertNotIn("midijs.net", html)
        self.assertNotIn("<script src=", html)
        self.assertNotIn("<link ", html)
        self.assertNotIn("/download/", html)
        self.assertNotIn("/score_options/", html)
        self.assertNotIn('id="play-group"', html)
        self.assertNotIn('id="play-whole-score"', html)
        self.assertNotIn('id="download-whole-midi"', html)
        self.assertIn('<html lang="en-GB" data-theme="dark">', html)
        self.assertIn("/* reader */", html)
        self.assertIn("Print every bar", html)
    def test_export_template_can_inline_css(self):
        env = reader_environment(autoescape=False)
        template = env.get_template("talkingscore.html")

        html = template.render(reader_context(
            export_mode=True, export_theme="light", inline_css="body { color: red; }",
        ))

        self.assertIn("body { color: red; }", html)
        self.assertNotIn("static/css/score.css", html)
    def test_live_template_uses_static_css_path(self):
        env = reader_environment(autoescape=False)
        template = env.get_template("talkingscore.html")

        html = template.render(reader_context())

        self.assertIn('href="/static/css/site.css"', html)
        self.assertIn('href="/static/img/icon.svg"', html)
        self.assertIn('href="/static/css/score.css"', html)
        self.assertIn('src="/static/js/score.js"', html)
        self.assertIn('src="/static/js/player.js"', html)
        self.assertNotIn("127.0.0.1", html)
    @patch("talkingscoresapp.views.TSScore.state")
    @patch("talkingscoresapp.views.TSScore.start_background_processing")
    @patch("talkingscoresapp.views.TSScore.processing_status")
    def test_process_status_starts_pending_processed_score(self, mock_status, mock_start, mock_state):
        mock_status.side_effect = [
            {"status": "pending", "message": ""},
            {"status": "processing", "message": "Writing out the bars."},
        ]
        mock_state.return_value = "processed"

        response = self.client.get(
            reverse("process-status", kwargs={"id": VALID_ID, "filename": "score.musicxml"})
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "processing")
        mock_start.assert_called_once()

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.TSScore.clear_generated_html_state")
    @patch("talkingscoresapp.views.logger.info")
    def test_options_post_clears_generated_html_state(self, mock_logger_info, mock_clear, mock_data_path, mock_info):
        with tempfile.TemporaryDirectory() as temp_dir:
            mock_data_path.return_value = os.path.join(temp_dir, "score.musicxml")
            mock_info.return_value = {
                "title": "Score",
                "composer": "Composer",
                "instruments": ["Piano"],
                "rhythm_range": [],
                "beat_division_options": [],
            }

            response = self.client.post(
                reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"}),
                {
                    "instruments": ["1"],
                    "bars_at_a_time": "2",
                    "beat_division": "",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("process", kwargs={"id": VALID_ID, "filename": "score.musicxml"}))
        mock_clear.assert_called_once()

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.TSScore.clear_generated_html_state")
    @patch("talkingscoresapp.views.logger.info")
    def test_every_control_the_set_up_page_offers_reaches_the_stored_options(
            self, mock_logger_info, mock_clear, mock_data_path, mock_info):
        """The page is the only description of the form, so submitting what it
        renders has to produce a complete set of options. A control dropped from
        the template would otherwise go unnoticed until a reading came out wrong."""
        info = {
            "title": "Score",
            "composer": "Composer",
            "instruments": ["Flute", "Cello"],
            "rhythm_range": ["crotchet", "quaver"],
            "beat_division_options": ["1", "2", "4"],
            "octave_range": ["4", "5"],
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            data_path = os.path.join(temp_dir, "score.musicxml")
            mock_data_path.return_value = data_path
            mock_info.return_value = info

            url = reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"})
            content = self.client.get(url).content.decode("utf-8")
            posted = self._submitted_defaults(content)

            # Nothing is typed in: the page's own defaults are what a reader sends.
            response = self.client.post(url, posted)
            self.assertEqual(response.status_code, 302)

            with open(data_path + ".opts") as options_file:
                stored = json.load(options_file)

        self.assertEqual(stored["style"], "standard")
        self.assertEqual(stored["instruments"], [1, 2])
        for key in ("bars_at_a_time", "beat_division", "pitch_description", "rhythm_description",
                    "octave_description", "octave_position", "dot_position", "accidental_style",
                    "repetition_mode", "colour_position", "key_signature_accidentals",
                    "figureNoteColours"):
            self.assertIn(key, stored)
        self.assertEqual(len(stored["figureNoteColours"]), 7)
        # Voices and chord symbols are read on lines of their own unless the reader turns that off.
        self.assertIs(stored["separate_voices"], True)
        self.assertIs(stored["chord_symbols_on_own_line"], True)
        self.assertEqual(stored["chord_symbol_reading"], "name")

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.TSScore.clear_generated_html_state")
    @patch("talkingscoresapp.views.logger.info")
    def test_a_style_posted_as_its_own_details_reads_the_same_as_the_style(
            self, mock_logger_info, mock_clear, mock_data_path, mock_info):
        """Picking a style fills the details with that style's values. Saving them
        as customised, with nothing changed, has to read exactly as the style does,
        or a reader who opens the details once gets different words."""
        from lib.render_settings import RenderSettings, STYLE_IDS, WORDING_FIELDS
        from talkingscoresapp.views import form_values_for_style
        info = {"title": "Score", "composer": "Composer", "instruments": ["Flute"],
                "rhythm_range": [], "beat_division_options": [], "octave_range": {}}
        url = reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"})
        with tempfile.TemporaryDirectory() as temp_dir:
            data_path = os.path.join(temp_dir, "score.musicxml")
            mock_data_path.return_value = data_path
            mock_info.return_value = info
            defaults = self._submitted_defaults(self.client.get(url).content.decode("utf-8"))
            for style in STYLE_IDS:
                posted = {key: value for key, value in defaults.items() if not key.startswith("chk_include")
                          and key != "chk_describe_chords"}
                for name, value in form_values_for_style(style).items():
                    if name.startswith("chk_"):
                        if value:
                            posted[name] = "checked"
                    else:
                        posted[name] = value
                posted.update({"style": style, "customised": "true"})
                self.client.post(url, posted)
                with open(data_path + ".opts") as options_file:
                    stored = json.load(options_file)
                own = RenderSettings.from_options(stored)
                preset = RenderSettings.for_style(style)
                # "auto" and the side it resolves to place the octave the same way.
                self.assertEqual(own.octave_before_pitch, preset.octave_before_pitch, style)
                for name in sorted(WORDING_FIELDS - {"chord_symbols", "octave_position"}):
                    self.assertEqual(getattr(own, name), getattr(preset, name), f"{style}: {name}")

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.TSScore.clear_generated_html_state")
    @patch("talkingscoresapp.views.logger.info")
    def test_options_reopen_on_the_choices_the_score_was_made_with(
            self, mock_logger_info, mock_clear, mock_data_path, mock_info):
        from talkingscoresapp.views import form_state_from_options
        info = {"title": "Score", "composer": "Composer", "instruments": ["Flute", "Cello"],
                "rhythm_range": [], "beat_division_options": [], "octave_range": {}}
        url = reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"})
        with tempfile.TemporaryDirectory() as temp_dir:
            data_path = os.path.join(temp_dir, "score.musicxml")
            mock_data_path.return_value = data_path
            mock_info.return_value = info
            fresh = self.client.get(url).content.decode("utf-8")
            self.assertNotIn('id="current-settings"', fresh)
            posted = self._submitted_defaults(fresh)
            posted.update({"style": "compact", "customised": "true", "rests": "none",
                           "octave_description": "number", "instruments": ["2"]})
            posted.pop("chk_include_slurs", None)
            self.client.post(url, posted)
            with open(data_path + ".opts") as options_file:
                stored = json.load(options_file)
            reopened = self.client.get(url).content.decode("utf-8")

        state = json.loads(re.search(r'id="current-settings" type="application/json">(.*?)</script>',
                                     reopened, re.S).group(1))
        self.assertEqual(state, form_state_from_options(stored))
        for name in ("style", "customised", "rests", "octave_description", "rhythm_description",
                     "bars_at_a_time", "accidental_style"):
            self.assertEqual(state[name], posted[name], name)
        self.assertEqual(state["instruments"], ["2"])
        self.assertFalse(state["chk_include_slurs"])
        self.assertTrue(state["chk_include_ties"])
        self.assertIn('value="compact" id="style-compact"\n                       aria-describedby="sample-compact" checked', reopened)

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.TSScore.clear_generated_html_state")
    @patch("talkingscoresapp.views.logger.info")
    def test_the_score_page_rewrites_in_a_new_style_keeping_every_other_choice(
            self, mock_logger_info, mock_clear, mock_data_path, mock_info):
        mock_info.return_value = {"title": "Score", "instruments": ["Flute"]}
        url = reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"})
        with tempfile.TemporaryDirectory() as temp_dir:
            data_path = os.path.join(temp_dir, "score.musicxml")
            mock_data_path.return_value = data_path
            # Nothing stored yet: the reader is sent to the full options page.
            response = self.client.post(url, {"restyle": "1", "style": "plain"})
            self.assertRedirects(response, url, fetch_redirect_response=False)
            with open(data_path + ".opts", "w") as options_file:
                json.dump({"style": "standard", "customised": True, "rests": "none", "bars_at_a_time": 4}, options_file)
            response = self.client.post(url, {"restyle": "1", "style": "plain"})
            with open(data_path + ".opts") as options_file:
                stored = json.load(options_file)
        self.assertRedirects(response, reverse("process", kwargs={"id": VALID_ID, "filename": "score.musicxml"}),
                             fetch_redirect_response=False)
        self.assertEqual(stored, {"style": "plain", "customised": False, "rests": "none", "bars_at_a_time": 4})
        mock_clear.assert_called_once()

    def test_a_form_token_is_handed_to_pages_that_cannot_carry_one(self):
        client = Client(enforce_csrf_checks=True)
        token = client.get(reverse("form-token")).json()["token"]
        self.assertTrue(token)
        self.assertIn("csrftoken", client.cookies)

    @staticmethod
    def _submitted_defaults(html):
        """What a browser would send from the rendered page with nothing changed."""
        posted = {}
        for tag in re.findall(r"<(?:input|select|option)\b[^>]*>", html):
            name = re.search(r'name="([^"]+)"', tag)
            value = re.search(r'value="([^"]*)"', tag)
            if tag.startswith("<select"):
                current_select = name.group(1) if name else None
                posted.setdefault(current_select, None)
                continue
            if not name:
                continue
            kind = re.search(r'type="([^"]+)"', tag)
            kind = kind.group(1) if kind else "text"
            if kind in ("checkbox", "radio") and "checked" not in tag:
                continue
            if kind == "checkbox" and name.group(1) == "instruments":
                posted.setdefault(name.group(1), []).append(value.group(1))
                continue
            posted[name.group(1)] = value.group(1) if value else "on"

        # A select posts its selected option, or its first when none is marked.
        for block in re.findall(r"<select\b[^>]*>.*?</select>", html, re.S):
            name = re.search(r'name="([^"]+)"', block)
            if not name:
                continue
            options = re.findall(r'<option value="([^"]*)"([^>]*)>', block)
            if not options:
                posted.pop(name.group(1), None)
                continue
            chosen = next((v for v, rest in options if "selected" in rest), options[0][0])
            posted[name.group(1)] = chosen
        return {key: value for key, value in posted.items() if value is not None}

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.TSScore.clear_generated_html_state")
    @patch("talkingscoresapp.views.logger.info")
    def test_options_post_rejects_invalid_instrument_selection(self, mock_logger_info, mock_clear, mock_data_path, mock_info):
        with tempfile.TemporaryDirectory() as temp_dir:
            mock_data_path.return_value = os.path.join(temp_dir, "score.musicxml")
            mock_info.return_value = {
                "title": "Score",
                "composer": "Composer",
                "instruments": ["Piano"],
                "rhythm_range": [],
                "beat_division_options": [],
            }

            response = self.client.post(
                reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"}),
                {
                    "instruments": ["99"],
                    "bars_at_a_time": "2",
                    "beat_division": "",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Choose only parts listed for this score.")
        mock_clear.assert_not_called()

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.TSScore.clear_generated_html_state")
    @patch("talkingscoresapp.views.logger.info")
    def test_options_post_rejects_non_numeric_instrument_selection(self, mock_logger_info, mock_clear, mock_data_path, mock_info):
        with tempfile.TemporaryDirectory() as temp_dir:
            mock_data_path.return_value = os.path.join(temp_dir, "score.musicxml")
            mock_info.return_value = {
                "title": "Score",
                "composer": "Composer",
                "instruments": ["Piano"],
                "rhythm_range": [],
                "beat_division_options": [],
            }

            response = self.client.post(
                reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"}),
                {
                    "instruments": ["not-a-number"],
                    "bars_at_a_time": "2",
                    "beat_division": "",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Choose only parts listed for this score.")
        mock_clear.assert_not_called()

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.TSScore.clear_generated_html_state")
    @patch("talkingscoresapp.views.logger.info")
    def test_options_post_rejects_invalid_bars_at_a_time(self, mock_logger_info, mock_clear, mock_data_path, mock_info):
        with tempfile.TemporaryDirectory() as temp_dir:
            mock_data_path.return_value = os.path.join(temp_dir, "score.musicxml")
            mock_info.return_value = {
                "title": "Score",
                "composer": "Composer",
                "instruments": ["Piano"],
                "rhythm_range": [],
                "beat_division_options": [],
            }

            response = self.client.post(
                reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"}),
                {
                    "instruments": ["1"],
                    "bars_at_a_time": "999",
                    "beat_division": "",
                },
            )

        self.assertEqual(response.status_code, 200)
        # The error names the action, and links to the control it is about.
        self.assertContains(response, "Choose how many bars go in each group")
        self.assertContains(response, 'href="#bars_at_a_time"')
        mock_clear.assert_not_called()


class CacheAndMaintenanceTests(TestCase):
    def test_score_logger_configuration_is_idempotent(self):
        handler_count = len(score_models.logger.handlers)

        score_models.configure_score_logger()

        self.assertEqual(len(score_models.logger.handlers), handler_count)

    def test_html_cache_is_reused_when_fresh(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score = TSScore(id=VALID_ID, filename="score.musicxml")
            data_path = score.get_data_file_path(root=temp_dir)
            os.makedirs(os.path.dirname(data_path), exist_ok=True)
            with open(data_path, "w", encoding="utf-8") as data_file:
                data_file.write("<score-partwise></score-partwise>")
            with open(data_path + ".opts", "w", encoding="utf-8") as opts_file:
                opts_file.write("{}")
            with patch.object(score, "get_data_file_path", return_value=data_path):
                html_path = score.get_html_cache_file_path()
                with open(html_path, "w", encoding="utf-8") as html_file:
                    html_file.write("<html>cached</html>")
                now = time.time()
                os.utime(data_path, (now - 10, now - 10))
                os.utime(data_path + ".opts", (now - 10, now - 10))
                os.utime(html_path, (now, now))

                self.assertEqual(score.html(), "<html>cached</html>")

    def test_clear_generated_html_state_removes_cache_and_status(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score = TSScore(id=VALID_ID, filename="score.musicxml")
            data_path = os.path.join(temp_dir, VALID_ID, "score.musicxml")
            os.makedirs(os.path.dirname(data_path), exist_ok=True)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                html_path = score.get_html_cache_file_path()
                status_path = score.get_processing_status_file_path()
                with open(html_path, "w", encoding="utf-8") as html_file:
                    html_file.write("<html>stale</html>")
                with open(status_path, "w", encoding="utf-8") as status_file:
                    status_file.write('{"status": "complete"}')

                score.clear_generated_html_state()

                self.assertFalse(os.path.exists(html_path))
                self.assertFalse(os.path.exists(status_path))

    def test_processing_status_write_is_readable_json(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score = TSScore(id=VALID_ID, filename="score.musicxml")
            data_path = os.path.join(temp_dir, VALID_ID, "score.musicxml")
            os.makedirs(os.path.dirname(data_path), exist_ok=True)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                score._write_processing_status("processing", "Writing out the bars.")

                status = score.processing_status()
                self.assertEqual(status["status"], "processing")
                self.assertEqual(status["message"], "Writing out the bars.")
                self.assertIn("updated", status)

    @patch("talkingscoresapp.models.os.replace", side_effect=OSError("replace failed"))
    def test_processing_status_write_removes_temp_file_on_replace_failure(self, mock_replace):
        with tempfile.TemporaryDirectory() as temp_dir:
            score = TSScore(id=VALID_ID, filename="score.musicxml")
            data_path = os.path.join(temp_dir, VALID_ID, "score.musicxml")
            os.makedirs(os.path.dirname(data_path), exist_ok=True)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                with self.assertRaises(OSError):
                    score._write_processing_status("processing", "Writing out the bars.")

                temp_path = mock_replace.call_args.args[0]
                self.assertFalse(os.path.exists(temp_path))

    def test_write_text_file_atomic_creates_readable_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            html_path = os.path.join(temp_dir, "nested", "score.html")

            score_models.write_text_file_atomic(html_path, "<html>cached</html>")

            with open(html_path, "r", encoding="utf-8") as html_file:
                self.assertEqual(html_file.read(), "<html>cached</html>")

    @patch("talkingscoresapp.models.os.replace", side_effect=OSError("replace failed"))
    def test_write_text_file_atomic_removes_temp_file_on_replace_failure(self, mock_replace):
        with tempfile.TemporaryDirectory() as temp_dir:
            html_path = os.path.join(temp_dir, "nested", "score.html")

            with self.assertRaises(OSError):
                score_models.write_text_file_atomic(html_path, "<html>cached</html>")

            temp_path = mock_replace.call_args.args[0]
            self.assertFalse(os.path.exists(temp_path))

    def test_html_can_raise_generation_errors_for_background_status(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score = TSScore(id=VALID_ID, filename="score.musicxml")
            data_path = os.path.join(temp_dir, VALID_ID, "score.musicxml")
            os.makedirs(os.path.dirname(data_path), exist_ok=True)
            with open(data_path, "w", encoding="utf-8") as data_file:
                data_file.write("<score-partwise></score-partwise>")

            with patch.object(score, "get_data_file_path", return_value=data_path):
                with patch("talkingscoresapp.models.Music21TalkingScore", side_effect=ValueError("bad score")):
                    with patch.object(score.logger, "info"), patch.object(score.logger, "exception"):
                        with self.assertRaises(ValueError):
                            score.html(force_refresh=True, raise_errors=True)

                        self.assertIn("The talking score could not be made", score.html(force_refresh=True))

    @patch("talkingscoresapp.models.socket.getaddrinfo", return_value=PUBLIC_ADDRINFO)
    @patch("talkingscoresapp.models.Music21TalkingScore")
    @patch("talkingscoresapp.models.requests.Session.get")
    def test_from_url_streams_remote_file_with_timeout(self, mock_get, mock_music21, mock_dns):
        class FakeResponse:
            status_code = 200
            headers = {}

            def raise_for_status(self):
                pass

            raw = FakeRawBody([b"<score-partwise>", b"</score-partwise>"])

        mock_get.return_value = FakeResponse()

        with tempfile.TemporaryDirectory() as temp_dir:
            destination_path = os.path.join(temp_dir, "score.musicxml")
            with patch.object(TSScore, "get_data_file_path", return_value=destination_path):
                score = TSScore.from_url("https://example.com/score.musicxml")

        # The request goes to the address that was checked, and still names the
        # host it was asked for, so the certificate is checked against that name.
        mock_get.assert_called_once_with(
            "https://93.184.216.34/score.musicxml",
            headers={"Host": "example.com"},
            timeout=score_models.REMOTE_FETCH_TIMEOUT,
            stream=True,
            allow_redirects=False,
            proxies=score_models.NO_PROXIES,
        )
        self.assertEqual(score.filename, "score.musicxml")
        mock_music21.assert_called()

    @patch("talkingscoresapp.models.socket.getaddrinfo", return_value=PUBLIC_ADDRINFO)
    @patch("talkingscoresapp.models.requests.Session.get")
    def test_from_url_rejects_oversized_remote_file(self, mock_get, mock_dns):
        class FakeResponse:
            status_code = 200
            headers = {}

            def raise_for_status(self):
                pass

            raw = FakeRawBody([b"123456"])

        mock_get.return_value = FakeResponse()

        with patch.object(score_models, "MAX_REMOTE_SCORE_BYTES", 5):
            with self.assertRaises(ValueError):
                TSScore.from_url("https://example.com/score.musicxml")

    @patch("talkingscoresapp.models.socket.getaddrinfo", return_value=PUBLIC_ADDRINFO)
    @patch("talkingscoresapp.models.requests.Session.get")
    def test_from_url_gives_up_on_a_server_that_trickles(self, mock_get, mock_dns):
        class FakeResponse:
            status_code = 200
            headers = {}

            def raise_for_status(self):
                pass

            raw = FakeRawBody(None)

        mock_get.return_value = FakeResponse()

        with patch.object(score_models, "REMOTE_FETCH_DEADLINE_SECONDS", 0):
            with self.assertRaises(score_models.RemoteFetchRefused):
                TSScore.from_url("https://example.com/score.musicxml")

    def test_a_byte_at_a_time_from_a_real_socket_still_meets_the_deadline(self):
        import threading
        import requests

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)

        def trickle():
            connection, _ = listener.accept()
            connection.recv(4096)
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000000\r\n\r\n")
            try:
                for _ in range(40):
                    connection.sendall(b"x")
                    time.sleep(0.1)
            except OSError:
                pass
            connection.close()

        threading.Thread(target=trickle, daemon=True).start()
        response = requests.get(f"http://127.0.0.1:{listener.getsockname()[1]}/score.musicxml",
                                stream=True, timeout=2, proxies={"http": None, "https": None})
        # The clock moves on one tick per deadline check, so the outcome does not
        # depend on how busy the machine is. A read that waited for a full chunk
        # would get the whole body back before the clock passed the deadline.
        ticks = iter(range(1000))
        clock = types.SimpleNamespace(monotonic=lambda: next(ticks))
        with patch.object(score_models, "time", clock), self.assertRaises(score_models.RemoteFetchRefused):
            score_models.read_within_deadline(response.raw, 5)
        response.close()
        listener.close()

    @patch("talkingscoresapp.models.socket.getaddrinfo", return_value=PUBLIC_ADDRINFO)
    @patch("talkingscoresapp.models.requests.Session.get")
    def test_from_url_refuses_a_declared_size_over_the_limit(self, mock_get, mock_dns):
        class FakeResponse:
            status_code = 200
            headers = {"Content-Length": str(11 * 1024 * 1024)}

            def raise_for_status(self):
                pass

            raw = FakeRawBody(AssertionError("The body should not be read."))

        mock_get.return_value = FakeResponse()

        with self.assertRaises(score_models.RemoteFetchRefused):
            TSScore.from_url("https://example.com/score.musicxml")

    def test_info_refuses_a_score_that_was_never_uploaded(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(score_settings, "MEDIA_ROOT", temp_dir):
                with self.assertRaises(FileNotFoundError):
                    TSScore(id=VALID_ID, filename="score.musicxml").info()
            self.assertEqual(os.listdir(temp_dir), [])

    def test_from_url_rejects_unsupported_scheme(self):
        with self.assertRaises(ValueError):
            TSScore.from_url("file:///C:/temp/score.musicxml")

    @patch("talkingscoresapp.models.requests.Session.get")
    def test_from_url_rejects_hosts_on_private_networks(self, mock_get):
        private_addresses = [
            "127.0.0.1", "10.1.2.3", "192.168.0.5", "169.254.169.254", "::1", "::ffff:10.0.0.1", "0.0.0.0",
            "100.64.1.1", "64:ff9b::7f00:1", "64:ff9b:1::a00:1",
        ]
        for address in private_addresses:
            addrinfo = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 80))]
            with patch("talkingscoresapp.models.socket.getaddrinfo", return_value=addrinfo):
                with self.assertRaises(score_models.RemoteAddressNotAllowed, msg=address):
                    TSScore.from_url("http://scores.example/score.musicxml")
        mock_get.assert_not_called()

    @patch("talkingscoresapp.models.requests.Session.get")
    def test_from_url_checks_every_redirect_hop(self, mock_get):
        class Redirect:
            status_code = 302
            headers = {"Location": "http://internal.example/score.musicxml"}

            def close(self):
                pass

        mock_get.return_value = Redirect()

        def resolve(host, *args, **kwargs):
            address = "10.0.0.9" if host == "internal.example" else "93.184.216.34"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 80))]

        with patch("talkingscoresapp.models.socket.getaddrinfo", side_effect=resolve):
            with self.assertRaises(score_models.RemoteAddressNotAllowed):
                TSScore.from_url("http://scores.example/score.musicxml")
        mock_get.assert_called_once()

    @patch("talkingscoresapp.models.socket.getaddrinfo", return_value=PUBLIC_ADDRINFO)
    @patch("talkingscoresapp.models.requests.Session.get")
    def test_from_url_rejects_a_redirect_without_a_location(self, mock_get, mock_dns):
        class Redirect:
            status_code = 302
            headers = {}

            def close(self):
                pass

        mock_get.return_value = Redirect()

        with self.assertRaises(ValueError):
            TSScore.from_url("https://example.com/score.musicxml")
        self.assertIsNone(mock_get.call_args.kwargs["proxies"]["https"])

    @patch("talkingscoresapp.models.socket.getaddrinfo", side_effect=socket.gaierror)
    def test_homepage_explains_a_private_address_link(self, mock_dns):
        with patch("talkingscoresapp.views.TSScore.from_url", side_effect=score_models.RemoteAddressNotAllowed("private")):
            with patch.object(score_settings, "DEBUG", True):
                response = self.client.post(reverse("index"), {"url": "http://10.0.0.1/score.musicxml"}, follow=True)

        self.assertContains(response, "private or local network address")

    def test_mxl_extraction_refuses_a_manifest_with_entities(self):
        container = (
            '<?xml version="1.0"?><!DOCTYPE c [<!ENTITY a "aaaa">]>'
            '<container><rootfiles><rootfile full-path="real/score.xml"/></rootfiles></container>'
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            mxl_path = os.path.join(temp_dir, "score.mxl")
            with zipfile.ZipFile(mxl_path, "w") as archive:
                archive.writestr("META-INF/container.xml", container)
                archive.writestr("first.xml", "<fallback/>")
                archive.writestr("real/score.xml", "<score-partwise/>")
            output_path = os.path.join(temp_dir, "score.musicxml")

            with patch.object(score_models.logger, "info"):
                score_models.extract_musicxml_from_mxl(mxl_path, output_path)

            with open(output_path, encoding="utf-8") as output:
                self.assertEqual(output.read(), "<fallback/>")

    def test_mxl_extraction_caps_the_extracted_size(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            mxl_path = os.path.join(temp_dir, "score.mxl")
            with zipfile.ZipFile(mxl_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("score.xml", "<a>" + "x" * 200 + "</a>")
            output_path = os.path.join(temp_dir, "score.musicxml")

            with patch.object(score_models, "MAX_EXTRACTED_SCORE_BYTES", 100):
                with patch.object(score_models.logger, "info"), patch.object(score_models.logger, "error"):
                    with self.assertRaises(Exception):
                        score_models.extract_musicxml_from_mxl(mxl_path, output_path)
            self.assertFalse(os.path.exists(output_path))

    def test_data_file_path_does_not_create_directories(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score = TSScore(id=VALID_ID, filename="score.musicxml")
            score.get_data_file_path(root=temp_dir)
            self.assertEqual(os.listdir(temp_dir), [])

    def test_data_file_path_rejects_dot_only_filenames(self):
        with self.assertRaises(ValueError):
            TSScore(id=VALID_ID, filename="...").get_data_file_path(root="/tmp")

    def test_generated_html_escapes_the_title(self):
        from lib.talkingscoreslib import HTMLTalkingScoreFormatter
        template = HTMLTalkingScoreFormatter._setup_template_environment(Mock(), export_mode=False)

        html = template.render(reader_context(
            basic_information={"title": "<script>alert(1)</script>", "composer": "Composer"},
        ))

        self.assertNotIn("<script>alert(1)</script>", html)
    def test_mxl_extraction_follows_the_container_manifest(self):
        container = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<container><rootfiles><rootfile full-path="real/score.xml" media-type="application/vnd.recordare.musicxml+xml"/></rootfiles></container>'
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            mxl_path = os.path.join(temp_dir, "score.mxl")
            with zipfile.ZipFile(mxl_path, "w") as archive:
                archive.writestr("aaa-first.xml", "<not-the-score/>")
                archive.writestr("META-INF/container.xml", container)
                archive.writestr("real/score.xml", "<score-partwise/>")
            output_path = os.path.join(temp_dir, "score.musicxml")

            with patch.object(score_models.logger, "info"):
                score_models.extract_musicxml_from_mxl(mxl_path, output_path)

            with open(output_path, encoding="utf-8") as output:
                self.assertEqual(output.read(), "<score-partwise/>")

    def test_cleanup_media_keeps_a_listed_upload_however_old(self):
        from talkingscoresapp import sharing

        class Upload:
            id = "c" * 64
            filename = "score.musicxml"

            def source(self):
                return None

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = os.path.join(temp_dir, Upload.id)
            os.makedirs(folder)
            score_file = os.path.join(folder, Upload.filename)
            with open(score_file, "w", encoding="utf-8") as file:
                file.write("<score-partwise/>")
            old_time = time.time() - (400 * 24 * 60 * 60)
            os.utime(score_file, (old_time, old_time))
            sharing.write_record(Upload(), {}, temp_dir)
            sharing.set_listed("c" * 10, True, "Night Song", "", temp_dir)

            with patch.object(cleanup_media, "MEDIA_ROOT", temp_dir):
                call_command("cleanup_media", "--older-than-days", "30", stdout=StringIO())

            self.assertTrue(os.path.isfile(score_file))

    def test_media_root_follows_the_volume_it_is_given(self):
        settings_file = os.path.join(score_settings.BASE_DIR, "talkingscores", "settings.py")

        def media_root(environment):
            base = {key: value for key, value in os.environ.items()
                    if key not in ("DJANGO_MEDIA_ROOT", "RAILWAY_VOLUME_MOUNT_PATH")}
            with patch.dict(os.environ, dict(base, **environment), clear=True):
                return runpy.run_path(settings_file)["MEDIA_ROOT"]

        self.assertEqual(media_root({}), os.path.join(score_settings.BASE_DIR, "media"))
        self.assertEqual(media_root({"RAILWAY_VOLUME_MOUNT_PATH": "/data"}), "/data")
        self.assertEqual(media_root({"RAILWAY_VOLUME_MOUNT_PATH": "/data", "DJANGO_MEDIA_ROOT": "/srv/media"}), "/srv/media")

    def test_cleanup_media_dry_run_and_delete(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            old_dir = os.path.join(temp_dir, "a" * 64)
            new_dir = os.path.join(temp_dir, "b" * 64)
            # Named as neither a score is, so the command has to leave it alone.
            other_dir = os.path.join(temp_dir, "notes")
            os.makedirs(old_dir)
            os.makedirs(new_dir)
            os.makedirs(other_dir)
            old_file = os.path.join(old_dir, "score.musicxml")
            new_file = os.path.join(new_dir, "score.musicxml")
            other_file = os.path.join(other_dir, "cache.p")
            with open(old_file, "w", encoding="utf-8") as file:
                file.write("old")
            with open(new_file, "w", encoding="utf-8") as file:
                file.write("new")
            with open(other_file, "w", encoding="utf-8") as file:
                file.write("cache")
            old_time = time.time() - (40 * 24 * 60 * 60)
            os.utime(old_file, (old_time, old_time))
            os.utime(other_file, (old_time, old_time))

            out = StringIO()
            with patch.object(cleanup_media, "MEDIA_ROOT", temp_dir):
                call_command("cleanup_media", "--older-than-days", "30", "--dry-run", stdout=out)
                self.assertTrue(os.path.isdir(old_dir))
                self.assertIn("Would remove", out.getvalue())

                call_command("cleanup_media", "--older-than-days", "30", stdout=StringIO())

            self.assertFalse(os.path.exists(old_dir))
            self.assertTrue(os.path.exists(new_dir))
            self.assertTrue(os.path.exists(other_file))


class GenerationLockTests(TestCase):
    """One generation run per score at a time, and a dead run never blocks the next one."""

    def _score_in(self, temp_dir):
        score = TSScore(id=VALID_ID, filename="score.musicxml")
        data_path = os.path.join(temp_dir, VALID_ID, "score.musicxml")
        os.makedirs(os.path.dirname(data_path), exist_ok=True)
        with open(data_path, "w", encoding="utf-8") as data_file:
            data_file.write("<score-partwise></score-partwise>")
        with open(data_path + ".opts", "w", encoding="utf-8") as opts_file:
            opts_file.write("{}")
        return score, data_path

    @staticmethod
    def _run_generate_inline(target, daemon):
        """Run the generate thread on the calling thread; the heartbeat stays a real thread."""
        if target.__name__ == "generate":
            return Mock(start=target)
        return REAL_THREAD(target=target, daemon=daemon)

    def _fake_formatter(self, html="<html>fresh</html>"):
        fake_formatter = Mock()
        fake_formatter.generateHTML.return_value = html
        fake_formatter.render_text.return_value = "text"
        fake_formatter.render_braille.return_value = "brf"
        return fake_formatter

    def test_lock_is_exclusive_while_a_run_is_live(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            other = TSScore(id=VALID_ID, filename="score.musicxml")
            with patch.object(score, "get_data_file_path", return_value=data_path), \
                    patch.object(other, "get_data_file_path", return_value=data_path):
                self.assertTrue(score.acquire_generation_lock())
                self.assertTrue(score.generation_is_live())

                self.assertFalse(other.acquire_generation_lock())
                with self.assertRaises(score_models.ScoreGenerationInProgress):
                    other.html(force_refresh=True)
                self.assertFalse(other.start_background_processing())

                score.release_generation_lock()
                self.assertTrue(other.acquire_generation_lock())
                other.release_generation_lock()

    def test_sync_generation_holds_the_lock_without_a_status_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            other = TSScore(id=VALID_ID, filename="score.musicxml")
            seen = {}

            def generate_and_probe(*args, **kwargs):
                seen["locked"] = other.acquire_generation_lock()
                return "<html>slow</html>"

            with patch.object(score, "get_data_file_path", return_value=data_path), \
                    patch.object(other, "get_data_file_path", return_value=data_path):
                with patch.object(score, "_generate_html", side_effect=generate_and_probe):
                    score.html(force_refresh=True)
            self.assertFalse(seen["locked"])
            self.assertFalse(os.path.exists(data_path + ".status"))

    def test_stale_lock_is_taken_over(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            other = TSScore(id=VALID_ID, filename="score.musicxml")
            with patch.object(score, "get_data_file_path", return_value=data_path), \
                    patch.object(other, "get_data_file_path", return_value=data_path):
                self.assertTrue(score.acquire_generation_lock())
                with patch("talkingscoresapp.models.time.time", return_value=time.time() + score_models.GENERATION_LOCK_STALE_SECONDS + 1):
                    self.assertFalse(score.generation_is_live())
                    with patch.object(score.logger, "warning"):
                        self.assertTrue(other.acquire_generation_lock())
                other.release_generation_lock()

    def test_refreshing_the_lock_keeps_it_live(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                self.assertTrue(score.acquire_generation_lock())
                stale_age = time.time() - score_models.GENERATION_LOCK_STALE_SECONDS - 1
                os.utime(data_path + ".lock", (stale_age, stale_age))
                self.assertFalse(score.generation_is_live())
                self.assertTrue(score.refresh_generation_lock())
                self.assertTrue(score.generation_is_live())
                score.release_generation_lock()

    def test_release_leaves_another_runs_lock_alone(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            other = TSScore(id=VALID_ID, filename="score.musicxml")
            with patch.object(score, "get_data_file_path", return_value=data_path), \
                    patch.object(other, "get_data_file_path", return_value=data_path):
                self.assertTrue(score.acquire_generation_lock())
                other.release_generation_lock()
                self.assertTrue(os.path.exists(data_path + ".lock"))

                # A run whose lock was taken over must not refresh, report or release it.
                with patch("talkingscoresapp.models.time.time", return_value=time.time() + score_models.GENERATION_LOCK_STALE_SECONDS + 1):
                    with patch.object(other.logger, "warning"):
                        self.assertTrue(other.acquire_generation_lock())
                self.assertFalse(score.refresh_generation_lock())
                score.release_generation_lock()
                self.assertTrue(os.path.exists(data_path + ".lock"))
                other.release_generation_lock()
                self.assertFalse(os.path.exists(data_path + ".lock"))

    def test_status_and_cache_writes_are_skipped_after_options_change(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                epoch = score.options_epoch()
                with open(data_path + ".opts", "w", encoding="utf-8") as opts_file:
                    opts_file.write('{"bars_at_a_time": 8}')

                score._write_processing_status("complete", "Talking score ready.", epoch=epoch)
                self.assertFalse(os.path.exists(score.get_processing_status_file_path()))

                with patch("talkingscoresapp.models.Music21TalkingScore"), \
                        patch("talkingscoresapp.models.HTMLTalkingScoreFormatter", return_value=self._fake_formatter()), \
                        patch.object(score.logger, "info"):
                    score._generate_html(export_theme=None, export_mode=False, epoch=epoch)
                self.assertFalse(os.path.exists(score.get_html_cache_file_path()))

    def test_lock_is_released_after_generation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                with patch("talkingscoresapp.models.Music21TalkingScore"), \
                        patch("talkingscoresapp.models.HTMLTalkingScoreFormatter", return_value=self._fake_formatter()), \
                        patch.object(score.logger, "info"):
                    self.assertEqual(score.html(force_refresh=True), "<html>fresh</html>")
                self.assertFalse(os.path.exists(score.get_generation_lock_file_path()))
                self.assertTrue(os.path.exists(score.get_html_cache_file_path()))

    def test_background_run_reports_completion_and_releases_the_lock(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                with patch("talkingscoresapp.models.Music21TalkingScore"), \
                        patch("talkingscoresapp.models.HTMLTalkingScoreFormatter", return_value=self._fake_formatter()), \
                        patch.object(score.logger, "info"), \
                        patch("talkingscoresapp.models.threading.Thread", side_effect=self._run_generate_inline):
                    self.assertTrue(score.start_background_processing())
                self.assertEqual(score.processing_status()["status"], "complete")
                self.assertFalse(os.path.exists(score.get_generation_lock_file_path()))

    def test_background_failure_stores_a_fixed_message(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                with patch("talkingscoresapp.models.Music21TalkingScore", side_effect=ValueError("secret path /srv/x")), \
                        patch.object(score.logger, "info"), patch.object(score.logger, "exception"), \
                        patch("talkingscoresapp.models.threading.Thread", side_effect=self._run_generate_inline):
                    self.assertTrue(score.start_background_processing())
                status = score.processing_status()
                self.assertEqual(status["status"], "failed")
                self.assertNotIn("secret", status["message"])
                self.assertFalse(os.path.exists(score.get_generation_lock_file_path()))

    def test_background_start_skips_a_fresh_cache(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                score_models.write_text_file_atomic(score.get_html_cache_file_path(), "<html>cached</html>")
                with patch.object(score, "_generate_html") as mock_generate, \
                        patch("talkingscoresapp.models.threading.Thread", side_effect=self._run_generate_inline):
                    self.assertTrue(score.start_background_processing())
                mock_generate.assert_not_called()
                self.assertEqual(score.processing_status()["status"], "complete")
                self.assertFalse(os.path.exists(score.get_generation_lock_file_path()))

    def test_background_start_releases_the_lock_when_setup_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._score_in(temp_dir)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                with patch.object(score, "_write_processing_status", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        score.start_background_processing()
                self.assertFalse(os.path.exists(score.get_generation_lock_file_path()))

    @patch("talkingscoresapp.views.TSScore.state", return_value="processed")
    @patch("talkingscoresapp.views.TSScore.html", side_effect=score_models.ScoreGenerationInProgress("busy"))
    def test_score_page_waits_on_processing_page_while_locked(self, mock_html, mock_state):
        response = Client().get(reverse("score", kwargs={"id": VALID_ID, "filename": "score.musicxml"}))

        self.assertRedirects(response, reverse("process", kwargs={"id": VALID_ID, "filename": "score.musicxml"}), fetch_redirect_response=False)


class ReadingStyleTests(TestCase):
    """The description engine words the same facts differently for each reading style."""

    FIXTURE = os.path.join(settings.BASE_DIR, "test_scores", "G1A1-flute-part.xml")
    GOLDEN_DIR = os.path.join(settings.BASE_DIR, "talkingscoresapp", "golden")

    def _formatter(self, options):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        return HTMLTalkingScoreFormatter(Music21TalkingScore(self.FIXTURE), options=options)

    def test_each_style_matches_its_golden_text(self):
        from talkingscoreslib import HTMLTalkingScoreFormatter
        from lib.render_settings import STYLE_IDS
        for style in STYLE_IDS:
            with self.subTest(style=style):
                formatter = self._formatter({"style": style, "bars_at_a_time": 4})
                with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
                    text = formatter.render_text()
                with open(os.path.join(self.GOLDEN_DIR, f"{style}.txt"), encoding="utf-8") as golden:
                    self.assertEqual(text, golden.read())

    def test_the_set_up_page_samples_come_from_the_engine(self):
        from lib.render_settings import STYLE_IDS
        from lib.style_samples import style_samples
        samples = style_samples()
        for style in STYLE_IDS:
            with self.subTest(style=style):
                self.assertIn("D", samples[style])
        # Each style words the same bar differently, so no two samples read alike.
        self.assertEqual(len(set(samples.values())), len(STYLE_IDS))
        self.assertNotIn("Bar 1", samples["standard"])

    def test_page_uses_colour_classes_not_inline_styles(self):
        from talkingscoreslib import HTMLTalkingScoreFormatter
        formatter = self._formatter({
            "style": "standard", "colour_position": "words", "colour_pitch": True,
            "pitch_colours": {"C": "#ff0000", "D": "javascript:alert(1)"},
        })
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            html = formatter.generateHTML(web_path="/midis/x/y")
        self.assertIn('<body class="reader colour-words">', html)
        # The palette colour goes behind the word, with an ink that reads on it.
        self.assertIn(".colour-words .colour-pitch-c { background-color: #ff0000; color: black;", html)
        self.assertNotIn("javascript:", html)
        self.assertNotIn("style='color", html)
        self.assertIn('<span class="colour-pitch-c">C</span>', html)

    def test_braille_download_is_ascii_braille(self):
        from lib.braille import text_to_brf
        brf = text_to_brf("Bar 12\nSame as bar 3")
        self.assertEqual(brf.split("\r\n")[0], ",bar #ab")
        self.assertEqual(brf.split("\r\n")[1], ",same as bar #c")
        self.assertTrue(all(ord(char) < 128 for char in brf))

    def test_legacy_beat_division_sets_the_beat_unit(self):
        from lib.render_settings import RenderSettings
        settings = RenderSettings.from_options({"beat_division": "2/1.0", "rhythm_description": "american"})
        self.assertEqual(settings.beat_division, "beat")
        self.assertEqual(settings.beat_unit, 1.0)
        self.assertEqual(settings.duration_names, "american")
        self.assertEqual(RenderSettings.from_options({"beat_division": "bar"}).beat_division, "bar")

    def test_beats_are_numbered_from_the_offset(self):
        from lib.description import DescriptionBuilder
        self.assertEqual(DescriptionBuilder._beat_number(0.0, 1.0), 1)
        self.assertEqual(DescriptionBuilder._beat_number(1.75, 1.0), 2)
        self.assertEqual(DescriptionBuilder._beat_number(3.0, 1.5), 3)

    def test_plain_style_reads_lengths_in_beats(self):
        from lib.vocabulary import beats_phrase
        self.assertEqual(beats_phrase(1.0, 1.0), "1 beat")
        self.assertEqual(beats_phrase(0.5, 1.0), "half a beat")
        self.assertEqual(beats_phrase(3.0, 1.0), "3 beats")
        self.assertEqual(beats_phrase(1.5, 1.0), "1 and a half beats")

    def test_structural_rests_keep_only_rests_that_shape_the_bar(self):
        from lib.description import DescriptionBuilder
        from lib.events import TSRest
        from lib.render_settings import RenderSettings
        builder = DescriptionBuilder(RenderSettings.from_options({"style": "compact"}))
        short_rest = TSRest()
        short_rest.quarter_length = 0.5
        short_rest.start_offset = 1.5
        self.assertFalse(builder._rest_is_read(short_rest, 1.0, only_event_on_beat=False))
        self.assertTrue(builder._rest_is_read(short_rest, 1.0, only_event_on_beat=True))
        long_rest = TSRest()
        long_rest.quarter_length = 2.0
        long_rest.start_offset = 2.0
        self.assertTrue(builder._rest_is_read(long_rest, 1.0, only_event_on_beat=False))


class EngineRuleTests(TestCase):
    """Musical rules the description engine must keep: accidentals, graces, beats, percussion, colours, braille."""

    def _score_path(self, score_stream):
        temp_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, temp_dir, ignore_errors=True)
        path = os.path.join(temp_dir, "score.musicxml")
        score_stream.write("musicxml", fp=path)
        return path

    @staticmethod
    def _score_of_bars(bars, time_signatures=None):
        """A one-part score; bars is a list of lists of music21 notes."""
        from music21 import stream, meter
        part = stream.Part()
        for index, items in enumerate(bars, start=1):
            measure = stream.Measure(number=index)
            signature = (time_signatures or {}).get(index, "4/4" if index == 1 else None)
            if signature:
                measure.append(meter.TimeSignature(signature))
            for item in items:
                measure.append(item)
            part.append(measure)
        score = stream.Score()
        score.append(part)
        return score

    def _text(self, score_stream, options):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        formatter = HTMLTalkingScoreFormatter(Music21TalkingScore(self._score_path(score_stream)), options=options)
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            return formatter.render_text()

    def test_a_named_style_keeps_its_wording_over_stored_form_choices(self):
        from lib.render_settings import RenderSettings
        stored = {
            "style": "plain", "rhythm_description": "british", "include_rests": True,
            "repetition_mode": "none", "octave_description": "name",
            "figureNoteColours": {"C": "#ff0000"}, "bars_at_a_time": 4,
        }
        plain = RenderSettings.from_options(stored)
        self.assertEqual(plain.duration_names, "plain")
        self.assertEqual(plain.rests, "structural")
        self.assertEqual(plain.repetition_mode, "learning")
        self.assertEqual(plain.octave_naming, "plain")
        self.assertEqual(plain.pitch_colours, {"C": "#ff0000"})
        self.assertEqual(plain.bars_at_a_time, 4)
        standard = RenderSettings.from_options({**stored, "style": "standard", "rhythm_description": "american"})
        self.assertEqual(standard.duration_names, "american")
        self.assertEqual(standard.repetition_mode, "none")

    def test_a_customised_style_takes_the_stored_wording(self):
        from lib.render_settings import RenderSettings
        stored = {"style": "plain", "customised": True, "rests": "none",
                  "rhythm_description": "plain", "octave_description": "plain"}
        own = RenderSettings.from_options(stored)
        self.assertEqual(own.rests, "none")
        self.assertEqual(own.duration_names, "plain")
        self.assertEqual(own.word_order, "pitch_first")    # not on the form, so the style's own
        # Saved before customising existed, or not customised: the style wins.
        self.assertEqual(RenderSettings.from_options({**stored, "customised": False}).rests, "structural")
        self.assertEqual(RenderSettings.from_options({**stored, "customised": "true"}).rests, "structural")

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.logger.info")
    def test_options_page_offers_every_reading_style(self, mock_logger_info, mock_data_path, mock_info):
        mock_data_path.return_value = "/tmp/score.musicxml"
        mock_info.return_value = {"title": "Score", "composer": "Composer", "instruments": ["Piano"],
                                  "rhythm_range": [], "beat_division_options": []}
        response = self.client.get(reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"}))
        self.assertContains(response, 'name="style"')
        for name in ("Everyday words", "Musical terms", "Short", "Braille display", "Every detail"):
            self.assertContains(response, f">{name}<")

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.logger.info")
    def test_options_page_puts_the_style_first_and_folds_the_details(self, mock_logger_info, mock_data_path, mock_info):
        mock_data_path.return_value = "/tmp/score.musicxml"
        mock_info.return_value = {"title": "Score", "composer": "Composer", "instruments": ["Piano"],
                                  "rhythm_range": [], "beat_division_options": []}
        response = self.client.get(reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"}))
        content = response.content.decode("utf-8")

        # The style choice is the page; the wording details are folded away after it.
        first_disclosure = content.index("<details")
        self.assertLess(content.index('name="style"'), first_disclosure)
        self.assertIn("Make talking score", content)

        # Before the details the options form posts only the style and whether it
        # was customised; the text size controls belong to a form of their own.
        form = content[content.index('<form class="form options"'):]
        before = form[:form.index("<details")]
        posted = [name for tag, name in re.findall(r'(<(?:input|select)\b[^>]*name="([^"]+)"[^>]*>)', before)
                  if 'form="appearance"' not in tag]
        self.assertEqual(sorted(set(posted)), ["csrfmiddlewaretoken", "customised", "style"])
        # A summary is the control itself, so it holds no heading.
        self.assertNotRegex(content, r"<summary>[^<]*(<svg.*?</svg>)?\s*<h2")

    def test_unpitched_parts_are_described_instead_of_failing(self):
        from music21 import note
        drums = self._score_of_bars([[note.Unpitched(quarterLength=1.0) for _ in range(4)]])
        text = self._text(drums, {"style": "standard"})
        self.assertIn("Beat 1 crotchet unpitched", text)
        self.assertNotIn("Rests for the whole bar", text)

    def test_colour_map_keys_never_reach_the_stylesheet_unchecked(self):
        from lib.description import clean_colour_map
        from talkingscoreslib import PITCH_COLOUR_KEYS, Music21TalkingScore, HTMLTalkingScoreFormatter
        cleaned = clean_colour_map({"C</style><script>alert(1)</script>": "#ff0000", "D": "#00ff00", "x": "#0000ff"}, PITCH_COLOUR_KEYS)
        self.assertEqual(cleaned, {"d": "#00ff00"})
        formatter = HTMLTalkingScoreFormatter(
            Music21TalkingScore(os.path.join(settings.BASE_DIR, "test_scores", "G1A1-flute-part.xml")),
            options={"style": "standard", "colour_position": "words", "colour_pitch": True,
                     "octave_colour_mode": "custom",
                     "pitch_colours": {"C</style><script>alert(1)</script>": "#ff0000"},
                     "octave_colours": {"high{}body{display:none}": "#ff0000"}})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            html = formatter.generateHTML(web_path="/midis/x/y")
        self.assertNotIn("<script>alert(1)", html)
        self.assertNotIn("body{display:none}", html)

    def test_accidentals_are_forgotten_at_the_bar_line(self):
        from music21 import note
        score = self._score_of_bars([
            [note.Note("F#4"), note.Note("F#4"), note.Note("G4"), note.Note("A4")],
            [note.Note("F#4"), note.Note("F4"), note.Note("G4"), note.Note("A4")],
        ])
        text = self._text(score, {"style": "standard", "key_signature_accidentals": "on_change", "bars_at_a_time": 2})
        bar_two = text.split("Bar 2")[1]
        self.assertIn("F sharp", bar_two)

    def test_a_note_is_named_by_the_pitch_it_sounds(self):
        from music21 import note, key
        first, cancelled = note.Note("F#4"), note.Note("F4")
        cancelled.pitch.accidental = "natural"
        # D major, so the key sharpens F. The third note is written as a bare F:
        # the natural before it still applies, so it sounds F natural too.
        score = self._score_of_bars([[key.KeySignature(2), first, cancelled, note.Note("F4"), note.Note("F#4")]])
        text = self._text(score, {"style": "standard"})
        beats = [line for line in text.splitlines() if line.startswith("Beat")][0]
        self.assertEqual(beats, "Beat 1 crotchet mid F sharp, Beat 2 F, Beat 3 F, Beat 4 F sharp")
        # Nothing is read as natural: a letter on its own is the note it names.
        self.assertNotIn("natural", text)

    def test_an_unusual_spelling_is_read_as_the_plainer_note(self):
        from music21 import note
        score = self._score_of_bars([[note.Note("C-4"), note.Note("E#4"), note.Note("F##4"), note.Note("G#4")]])
        beats = [line for line in self._text(score, {"style": "standard"}).splitlines()
                 if line.startswith("Beat")][0]
        # C flat sounds a B, and an octave lower than the letter suggests.
        self.assertEqual(beats, "Beat 1 crotchet low B, Beat 2 mid F, Beat 3 G, Beat 4 G sharp")

    def test_the_printed_mode_reads_every_accidental_the_music_prints(self):
        from music21 import note
        sharp, natural = note.Note("F#4"), note.Note("F4")
        natural.pitch.accidental = "natural"
        score = self._score_of_bars([[sharp, natural, note.Note("G4"), note.Note("A4")]])
        text = self._text(score, {"style": "standard", "key_signature_accidentals": "printed"})
        # The natural cancels the sharp earlier in the bar, and the page prints it.
        self.assertIn("F sharp", text)
        self.assertIn("F natural", text)

    def test_an_older_options_file_still_names_an_accidental_mode(self):
        from lib.render_settings import RenderSettings
        self.assertEqual(RenderSettings.from_options(
            {"key_signature_accidentals": "applied"}).key_signature_accidentals, "sounding")
        self.assertEqual(RenderSettings.from_options(
            {"key_signature_accidentals": "standard"}).key_signature_accidentals, "printed")

    def test_a_tuplet_is_read_when_the_file_leaves_the_bracket_out(self):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        # The fixture carries the time modification on each note and no bracket,
        # which is all a file has to write.
        formatter = HTMLTalkingScoreFormatter(
            Music21TalkingScore(os.path.join(settings.BASE_DIR, "test_scores", "triplet-without-brackets.musicxml")),
            options={"style": "standard"})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            text = formatter.render_text()
        self.assertIn("triplets quaver", text)
        self.assertEqual(text.count("end tuplet"), 1)

    def test_two_bracketed_tuplets_in_a_bar_stay_two_groups(self):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        # The fixture brackets a triplet crotchet plus quaver, then three triplet
        # quavers. Working the groups out from the notes would run them together.
        formatter = HTMLTalkingScoreFormatter(
            Music21TalkingScore(os.path.join(settings.BASE_DIR, "test_scores", "two-triplet-groups.musicxml")),
            options={"style": "standard"})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            text = formatter.render_text()
        self.assertEqual(text.count("triplets"), 2)
        self.assertEqual(text.count("end tuplet"), 2)

    def test_a_bar_a_hairpin_runs_through_is_not_collapsed_into_the_one_before(self):
        from music21 import dynamics, note
        bars = [[note.Note("C4") for _ in range(4)] for _ in range(3)]
        score = self._score_of_bars(bars)
        part = score.parts[0]
        measures = list(part.getElementsByClass("Measure"))
        part.insert(0, dynamics.Crescendo(measures[1].notes[0], measures[1].notes[-1]))
        text = self._text(score, {"style": "standard", "repetition_mode": "learning", "bars_at_a_time": 3})
        # The crescendo is the only thing telling bar 2 from bar 1, and it is held
        # by the part rather than written inside the bar.
        self.assertIn("crescendo", text)
        self.assertNotIn("Bar 2\nSame as bar 1", text)

    def test_a_bar_spelt_differently_is_not_collapsed_into_the_one_before(self):
        from music21 import note
        sharps = [note.Note("F#4") for _ in range(4)]
        flats = [note.Note("G-4") for _ in range(4)]
        score = self._score_of_bars([sharps, flats])
        text = self._text(score, {"style": "standard", "repetition_mode": "learning", "bars_at_a_time": 2})
        self.assertNotIn("Same as bar", text)
        self.assertIn("G flat", text)
        repeated = self._score_of_bars([sharps, [note.Note("F#4") for _ in range(4)]])
        self.assertIn("Same as bar 1", self._text(repeated, {"style": "standard", "repetition_mode": "learning", "bars_at_a_time": 2}))

    def test_the_tied_notes_of_a_chord_are_named_after_the_chord(self):
        from music21 import chord, note, tie
        held = chord.Chord(["C4", "E4", "G4"])
        held.notes[0].tie = tie.Tie("start")
        two = chord.Chord(["C4", "E4", "G4"])
        two.notes[0].tie = tie.Tie("start")
        two.notes[2].tie = tie.Tie("start")
        whole = chord.Chord(["C4", "E4", "G4"])
        whole.tie = tie.Tie("start")
        score = self._score_of_bars([
            [held, note.Rest(quarterLength=3)],
            [two, note.Rest(quarterLength=3)],
            [whole, note.Rest(quarterLength=3)],
        ])
        text = self._text(score, {"style": "standard", "bars_at_a_time": 3, "repetition_mode": "none"})
        one, two_text, three = text.split("\nBar ")[1:4]
        # The chord is heard whole first, then the notes that are held, named
        # again with their octaves so the tie cannot attach to the wrong one.
        self.assertIn("mid C E G with mid C tied to next", one)
        self.assertIn("mid C E G with mid C and mid G tied to next", two_text)
        # A tie over the whole chord is still read once for the chord.
        self.assertIn("mid C E G tied to next", three)
        self.assertNotIn("with", three)

    def test_a_hairpin_ends_after_the_note_it_closes_on(self):
        from music21 import dynamics, note
        notes = [note.Note("C4"), note.Note("D4"), note.Note("E4"), note.Note("F4")]
        score = self._score_of_bars([notes])
        score.parts[0].insert(0, dynamics.Crescendo(notes[0], notes[2]))
        text = self._text(score, {"style": "standard"})
        self.assertIn("crescendo starts, crotchet mid C", text)
        self.assertIn("E, crescendo ends", text)

    def test_a_gap_in_the_bar_numbers_does_not_end_the_reading(self):
        from music21 import note, stream, meter
        part = stream.Part()
        for number in (1, 2, 7, 8):
            measure = stream.Measure(number=number)
            if number == 1:
                measure.append(meter.TimeSignature("4/4"))
            for _ in range(4):
                measure.append(note.Note("C4"))
            part.append(measure)
        score = stream.Score()
        score.append(part)
        text = self._text(score, {"style": "standard", "bars_at_a_time": 2})
        self.assertIn("Bar 7", text)
        self.assertIn("Bar 8", text)

    def test_drums_struck_together_are_read_and_do_not_stop_the_reading(self):
        from music21 import note, percussion
        struck = percussion.PercussionChord([note.Unpitched(), note.Unpitched()])
        struck.quarterLength = 1.0
        score = self._score_of_bars([[struck, note.Unpitched(quarterLength=3)]])
        text = self._text(score, {"style": "standard"})
        # The file names no drum for either line, so the count is what is left to read.
        self.assertIn("crotchet 2 unpitched together", text)
        self.assertIn("dotted minim unpitched", text)

    def test_a_drum_is_read_by_name_where_the_file_names_it(self):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        formatter = HTMLTalkingScoreFormatter(
            Music21TalkingScore(os.path.join(settings.BASE_DIR, "test_scores", "drum-kit.musicxml")),
            options={"style": "standard"})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            text = formatter.render_text()
        self.assertIn("crotchet Acoustic Snare and Closed Hi-Hat", text)
        self.assertIn("crotchet Closed Hi-Hat", text)
        self.assertNotIn("unpitched", text)

    def test_a_bar_sharing_a_printed_number_is_read_and_played_as_its_own_bar(self):
        import shutil
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        from lib.midiHandler import MidiHandler
        from music21 import converter
        from types import SimpleNamespace
        fixture = os.path.join(settings.BASE_DIR, "test_scores", "G1A1-flute-part.xml")
        score = Music21TalkingScore(fixture)
        formatter = HTMLTalkingScoreFormatter(score, options={"style": "standard", "bars_at_a_time": 4})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            text = formatter.render_text()
        # The file prints 13 on two bars. Each is counted as a bar of its own, so the
        # second is read rather than dropped, and neither claims to be a repeat ending.
        self.assertEqual(score.bar_label(13), "13")
        self.assertEqual(score.bar_label(14), "13, continued")
        self.assertEqual(score.bar_label(25), "24")
        self.assertIn("Bar 13\nBeat 1 minim high F slur starts, Beat 3 crotchet E slur ends", text)
        self.assertIn("Bar 13, continued\nSame rhythm as bar 13\nBeat 1 minim high G", text)

        # The audio for a bar holds the notes that bar is read as, so the page and the
        # player never name different music.
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = os.path.join(temp_dir, VALID_ID)
            os.makedirs(folder)
            shutil.copy(fixture, os.path.join(folder, "score.musicxml"))
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                handler = MidiHandler(SimpleNamespace(GET={}), VALID_ID, "score.musicxml")
                played = {}
                for bar in (13, 14, 25):
                    written = converter.parse(handler.make_midi_file(bar, bar))
                    played[bar] = [note.pitch.nameWithOctave for note in written.flatten().notes]
        self.assertEqual(played, {13: ["F5", "E5"], 14: ["G5", "B4"], 25: ["C5"]})

    def test_a_bar_printed_in_two_halves_is_read_as_one_bar(self):
        import shutil
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        from lib.midiHandler import MidiHandler
        from music21 import converter
        from types import SimpleNamespace
        fixture = os.path.join(settings.BASE_DIR, "test_scores", "split-bar.musicxml")
        score = Music21TalkingScore(fixture)
        formatter = HTMLTalkingScoreFormatter(score, options={"style": "standard", "bars_at_a_time": 4})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            text = formatter.render_text()
        # The page runs out of room part way through the bar and prints the rest of it
        # as a second bar carrying no number. The beats only add up when it is read whole.
        self.assertEqual(len(score.score.parts[0].getElementsByClass("Measure")), 3)
        self.assertEqual(score.bar_labels, {})
        self.assertIn("Bar 2\nBeat 1 crotchet high D, Beat 2 E, Beat 3 F, Beat 4 G", text)

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = os.path.join(temp_dir, VALID_ID)
            os.makedirs(folder)
            shutil.copy(fixture, os.path.join(folder, "score.musicxml"))
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                handler = MidiHandler(SimpleNamespace(GET={}), VALID_ID, "score.musicxml")
                written = converter.parse(handler.make_midi_file(2, 2))
        self.assertEqual([note.pitch.nameWithOctave for note in written.flatten().notes],
                         ["D5", "E5", "F5", "G5"])

    def test_halves_a_repeat_divides_are_left_as_they_are_played(self):
        from talkingscoreslib import Music21TalkingScore
        score = Music21TalkingScore(
            os.path.join(settings.BASE_DIR, "test_scores", "Paganini - Le Streghe mvt 2.xml"))
        # A repeat barline falls part way through bar 8. The halves are never played one
        # after the other, so joining them would read music nobody plays.
        self.assertEqual(score.bar_label(8), "8")
        self.assertEqual(score.bar_label(9), "8, continued")
        self.assertEqual(score.bar_label(10), "9")

    def test_counting_the_bars_again_leaves_them_where_they_are(self):
        from talkingscoreslib import Music21TalkingScore, number_bars_in_order
        score = Music21TalkingScore(os.path.join(settings.BASE_DIR, "test_scores", "G1A1-flute-part.xml"))
        # Audio is cut from a score a caller may already have counted, so counting a
        # second time has to reach the same bars as the first.
        self.assertEqual(number_bars_in_order(score.score), score.bar_labels)

    def test_slurs_and_articulations_are_read_with_the_notes_they_mark(self):
        from music21 import articulations, note, spanner
        notes = [note.Note("C4"), note.Note("D4"), note.Note("E4"), note.Note("F4")]
        notes[0].articulations.append(articulations.Staccato())
        notes[1].articulations.append(articulations.Accent())
        score = self._score_of_bars([notes])
        score.parts[0].insert(0, spanner.Slur(notes[0], notes[2]))
        text = self._text(score, {"style": "standard"})
        self.assertIn("mid C staccato slur starts", text)
        self.assertIn("D accent", text)
        self.assertIn("E slur ends", text)
        without = self._text(score, {"style": "standard", "slurs": False, "articulations": False})
        self.assertNotIn("slur", without)
        self.assertNotIn("staccato", without)

    def test_repeats_endings_clefs_and_directions_are_read_where_they_are_written(self):
        from music21 import bar, clef, expressions, note, repeat, spanner, stream, meter
        first = stream.Measure(number=1)
        first.append(meter.TimeSignature("4/4"))
        for pitch in ("C4", "D4", "E4", "F4"):
            first.append(note.Note(pitch))
        first.leftBarline = bar.Repeat(direction="start")
        first.rightBarline = bar.Repeat(direction="end", times=3)
        first.insert(0, expressions.TextExpression("dolce"))
        second = stream.Measure(number=2)
        second.append(clef.BassClef())
        for pitch in ("G3", "A3", "B3", "C4"):
            second.append(note.Note(pitch))
        second.insert(0, repeat.Segno())
        second.insert(0, repeat.DaCapoAlFine())
        part = stream.Part()
        part.append(first)
        part.append(second)
        bracket = spanner.RepeatBracket(number=1)
        bracket.addSpannedElements(first)
        part.insert(0, bracket)
        score = stream.Score()
        score.append(part)
        text = self._text(score, {"style": "standard", "bars_at_a_time": 2})
        for line in ("Repeat starts", "1st time", "dolce", "Repeat ends, play 3 times",
                     "Bass clef", "Segno", "Da Capo al fine"):
            self.assertIn(line, text)
        self.assertLess(text.index("Repeat starts"), text.index("Beat 1"))
        self.assertLess(text.index("Beat 1"), text.index("Repeat ends"))
        self.assertNotIn("dolce", self._text(score, {"style": "standard", "directions": False, "bars_at_a_time": 2}))

    def test_the_movement_name_is_the_title_when_the_file_gives_no_other(self):
        from music21 import note
        from talkingscoreslib import Music21TalkingScore
        score = self._score_of_bars([[note.Note("C4")]])
        path = self._score_path(score)
        # music21 writes its own name and the file's name into a file it saves.
        self.assertEqual(Music21TalkingScore(path).get_title(), "Untitled work")
        self.assertEqual(Music21TalkingScore(path).get_composer(), "Unknown composer")
        named = Music21TalkingScore(path)
        named.score.metadata.movementName = "Second movement"
        self.assertEqual(named.get_title(), "Second movement")

    def test_a_pickup_bar_is_not_counted_as_a_bar(self):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        fixture = os.path.join(settings.BASE_DIR, "test_scores", "Paganini - Le Streghe mvt 2.xml")
        formatter = HTMLTalkingScoreFormatter(Music21TalkingScore(fixture), options={"style": "standard"})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            formatter.build()
        self.assertEqual(formatter.segments[0].label, "Pickup bar")
        # The page counts the bars the same way the player does.
        self.assertEqual(formatter._get_preamble()["number_of_bars"],
                         formatter._score_data("", False)["totalBars"])

    def test_grace_notes_are_read_before_the_note_they_decorate(self):
        from music21 import note
        grace = note.Note("D5").getGrace()
        score = self._score_of_bars([[grace, note.Note("C5"), note.Note("B4"), note.Note("A4"), note.Note("G4")]])
        text = self._text(score, {"style": "standard"})
        self.assertIn("grace note", text)
        self.assertNotIn("together with", text)
        self.assertLess(text.index("grace note"), text.index("crotchet"))

    def test_beats_follow_a_time_signature_change_inside_a_segment(self):
        from music21 import note
        score = self._score_of_bars(
            [[note.Note("C4") for _ in range(4)], [note.Note("D4", quarterLength=0.5) for _ in range(6)]],
            time_signatures={1: "4/4", 2: "6/8"})
        text = self._text(score, {"style": "standard", "bars_at_a_time": 2})
        bar_two = text.split("Bar 2")[1]
        self.assertIn("Beat 2", bar_two)
        self.assertNotIn("Beat 3", bar_two)

    def test_folded_repeats_are_folded_in_the_text_download_too(self):
        from lib.description import BarDescription, BeatDescription, Fragment
        bar = BarDescription(number=2, label="Bar 2", repeat_note="Same as bar 1", collapsed=True,
                             beats=[BeatDescription(1, "Beat 1", [Fragment("crotchet C")])])
        self.assertEqual(bar.text_lines(), ["Bar 2", "Same as bar 1"])
        bar.collapsed = False
        self.assertEqual(bar.text_lines(), ["Bar 2", "Same as bar 1", "Beat 1 crotchet C"])

    def test_tempo_is_stated_only_when_the_file_gives_one(self):
        from music21 import note, tempo
        from talkingscoreslib import Music21TalkingScore
        from lib.render_settings import RenderSettings
        silent = self._score_of_bars([[note.Note("C4") for _ in range(4)]])
        self.assertEqual(Music21TalkingScore(self._score_path(silent)).get_initial_tempo(), "")
        marked = self._score_of_bars([[tempo.MetronomeMark(number=96)] + [note.Note("C4") for _ in range(4)]])
        score = Music21TalkingScore(self._score_path(marked), settings=RenderSettings.for_style("plain"))
        self.assertEqual(score.get_initial_tempo(), "96 crotchet beats a minute")
        playback_only = tempo.MetronomeMark(numberSounding=72)
        self.assertEqual(score.describe_tempo(playback_only), "72 crotchet beats a minute")

    def test_a_bar_lists_one_tempo_and_prefers_the_written_mark(self):
        from music21 import note, tempo
        score = self._score_of_bars([[note.Note("C4") for _ in range(4)] for _ in range(2)])
        bar_two = score.parts[0].getElementsByClass("Measure")[1]
        bar_two.insert(0, tempo.MetronomeMark(numberSounding=66))
        bar_two.insert(2, tempo.MetronomeMark(text="Lento", number=40))
        bar_two.insert(3, tempo.MetronomeMark(numberSounding=30))
        text = self._text(score, {"style": "standard"})
        changes = [line for line in text.splitlines() if line.startswith("Tempo") and "from bar" in line]
        self.assertEqual(changes, ["Tempo 40 crotchet beats a minute from bar 2"])
        self.assertIn("Time signature: 4/4", text)

    def test_braille_octave_marks_count_letter_steps(self):
        from lib.description import DescriptionBuilder
        from lib.events import TSPitch
        from lib.render_settings import RenderSettings
        builder = DescriptionBuilder(RenderSettings.for_style("braille40"))
        c4 = TSPitch("C", 4, 0, 60)
        self.assertFalse(builder._octave_is_read(TSPitch("E", 4, 0, 64), c4))   # a third
        self.assertFalse(builder._octave_is_read(TSPitch("G", 4, 0, 67), c4))   # a fifth, same octave
        self.assertTrue(builder._octave_is_read(TSPitch("C", 5, 0, 72), TSPitch("G", 4, 0, 67)))  # a fourth, new octave
        self.assertFalse(builder._octave_is_read(TSPitch("B", 3, 0, 59), TSPitch("D", 4, 0, 62)))  # a third, new octave
        self.assertTrue(builder._octave_is_read(TSPitch("A", 4, 0, 69), c4))    # a sixth, same octave
        self.assertTrue(builder._octave_is_read(TSPitch("D", 5, 0, 74), c4))    # a ninth

    def test_braille_keeps_the_letters_of_accented_names(self):
        from lib.braille import text_to_brf
        self.assertTrue(text_to_brf("Fauré").startswith(",faure"))
        self.assertIn("=", text_to_brf("Ø"))

    def test_contrast_colour_reads_short_hex(self):
        from lib.description import contrast_colour
        self.assertEqual(contrast_colour("#ff0"), "black")
        self.assertEqual(contrast_colour("#000"), "white")

    def test_the_tuplet_close_follows_the_last_note(self):
        from lib.description import DescriptionBuilder, PartState
        from lib.events import TSNote, TSPitch
        from lib.render_settings import RenderSettings
        builder = DescriptionBuilder(RenderSettings.for_style("standard"))
        last = TSNote()
        last.pitch = TSPitch("C", 4, 0, 60)
        last.duration_type, last.quarter_length, last.tuplet_stop = "eighth", 1 / 3, True
        text = "".join(fragment.text for fragment in builder.render_event(last, PartState()))
        self.assertEqual(text, "quaver mid C end tuplet")

    def test_a_single_bar_segment_names_the_bar_once(self):
        from lib.description import segments_to_text, SegmentDescription, InstrumentDescription, PartDescription, BarDescription
        bar = BarDescription(number=1, label="Bar 1", whole_bar_rest=True, rest_text="Rests for the whole bar")
        part = PartDescription(part_index=0, name="Flute", bars=[bar])
        segment = SegmentDescription(start_bar=1, end_bar=1, label="Bar 1", anchor="segment-1", is_pickup=False,
                                     instruments=[InstrumentDescription(number=1, name="Flute", parts=[part])])
        self.assertEqual(segments_to_text([segment]), "Bar 1\nRests for the whole bar\n")

    def test_a_missing_export_is_reported_not_opened(self):
        score = TSScore(id=VALID_ID, filename="score.musicxml")
        with patch.object(score, "get_text_cache_file_path", return_value=None), \
                patch.object(score, "get_data_file_path", return_value=None), \
                patch.object(score, "html"):
            with self.assertRaises(FileNotFoundError):
                score.export_text()


class ReaderPageTests(TestCase):
    """The score page is built bar by bar, and the downloaded copy stands on its own."""

    FIXTURE = os.path.join(settings.BASE_DIR, "test_scores", "G1A1-flute-part.xml")

    def _formatter(self, options):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        return HTMLTalkingScoreFormatter(Music21TalkingScore(self.FIXTURE), options=options)

    def _render(self, formatter, **kwargs):
        from talkingscoreslib import HTMLTalkingScoreFormatter
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            return formatter.generateHTML(**kwargs)

    def test_a_segment_is_read_bar_by_bar_with_parts_inside_each_bar(self):
        from lib.description import (SegmentDescription, InstrumentDescription, PartDescription,
                                     BarDescription)
        flute = PartDescription(0, "Flute", bars=[BarDescription(3, "Bar 3"), BarDescription(4, "Bar 4")])
        oboe = PartDescription(1, "Oboe", bars=[BarDescription(3, "Bar 3"), BarDescription(4, "Bar 4")])
        segment = SegmentDescription(3, 4, "Bars 3 to 4", "segment-3", instruments=[
            InstrumentDescription(1, "Flute", parts=[flute]), InstrumentDescription(2, "Oboe", parts=[oboe])])
        bars = segment.bars
        self.assertEqual([bar["number"] for bar in bars], [3, 4])
        self.assertEqual([bar["label"] for bar in bars], ["Bar 3", "Bar 4"])
        self.assertEqual([part["label"] for part in bars[0]["parts"]], ["Flute", "Oboe"])
        self.assertIs(bars[1]["parts"][1]["bar"], oboe.bars[1])

        gap = SegmentDescription(3, 5, "Bars 3 to 5", "segment-3", instruments=[
            InstrumentDescription(1, "Flute", parts=[flute])])
        self.assertEqual([(bar["number"], len(bar["parts"])) for bar in gap.bars], [(3, 1), (4, 1), (5, 0)])

        solo = SegmentDescription(3, 4, "Bars 3 to 4", "segment-3",
                                  instruments=[InstrumentDescription(1, "Flute", parts=[flute])])
        self.assertEqual([part["label"] for part in solo.bars[0]["parts"]], [""])

    def test_the_toolbar_holds_moving_and_listening_and_the_rest_is_folded(self):
        html = self._render(self._formatter({"style": "standard"}),
                            web_path="/midis/x/y.musicxml", options_url="/score_options/x/y.musicxml")
        toolbar = html[html.index('id="toolbar"'):html.index('id="reader-live"')]
        self.assertEqual(re.findall(r'<button[^>]*id="([^"]+)"', toolbar),
                         ["previous-group", "next-group", "play-group", "read-aloud", "play-whole-score"])
        self.assertNotIn("<select", toolbar)
        self.assertNotIn("<input", toolbar)
        # The bar box, the group size and the speed sit behind the folded panels.
        for control in ('id="goto-bar"', 'id="bars-per-group"', 'id="speed"', 'id="setting-speaking-voice"'):
            self.assertIn(control, html)
            self.assertGreater(html.index(control), html.index('id="reader-live"'))
        self.assertEqual(re.findall(r'<details id="([^"]+)" name="reader-panels"', html),
                         ["go-to", "settings", "about", "download"])
        self.assertNotRegex(html, r"<summary>[^<]*(<svg.*?</svg>)?\s*<h2")

    def test_stop_playback_has_a_foot_bar_after_the_score_only_where_music_plays(self):
        html = self._render(self._formatter({"style": "standard"}), web_path="/midis/x/y.musicxml")
        self.assertIn('<div class="stop-bar" id="stop-bar" hidden><button class="btn primary" type="button" id="stop-bar-key">', html)
        self.assertGreater(html.index('id="stop-bar"'), html.index("</main>"))
        self.assertIn("Stop playback</button>", html)

        env = reader_environment(autoescape=False)
        silent = env.get_template("talkingscore.html").render(reader_context(
            score_data={"key": "Score", "firstBar": 1, "firstNumberedBar": 1, "lastBar": 8, "totalBars": 8,
                        "pickupBar": None, "barsPerGroup": 2, "groupSizes": [1, 2, 4, 8], "midi": None}))
        self.assertNotIn('id="stop-bar"', silent)

    def test_the_facts_line_has_no_break_between_items(self):
        html = self._render(self._formatter({"style": "standard"}), web_path="/midis/x/y.musicxml")
        meta = html[html.index('<ul class="meta">'):]
        meta = meta[:meta.index("</ul>")]
        self.assertGreaterEqual(meta.count("<li"), 2)
        self.assertNotRegex(meta, r"</li>\s+<li")

    def test_a_bar_or_catalogue_number_stays_on_the_line_of_its_word(self):
        from lib.talkingscoreslib import keep_number
        self.assertEqual(keep_number("Same rhythm as bar 12"), "Same rhythm as bar 12")
        self.assertEqual(keep_number("Prelude in C major, BWV 846"), "Prelude in C major, BWV 846")
        self.assertEqual(keep_number("Sonata, Op. 27 No. 2"), "Sonata, Op. 27 No. 2")
        self.assertEqual(keep_number("barcarolle 3"), "barcarolle 3")

    @override_settings(NATURAL_VOICES=False)
    def test_the_natural_voices_are_offered_only_when_the_site_turns_them_on(self):
        from talkingscoresapp.views import score as score_view
        request = RequestFactory().get("/score/x/y.musicxml")
        page = '<!DOCTYPE html>\n<html lang="en-GB"><body></body></html>'
        with patch("talkingscoresapp.views.TSScore") as score_class:
            score_class.return_value.state.return_value = None
            score_class.return_value.html.return_value = page
            off = score_view(request, VALID_ID, "y.musicxml")
            self.assertNotIn(b"data-natural-voices", off.content)
            with self.settings(NATURAL_VOICES=True, DEBUG=False):
                on = score_view(request, VALID_ID, "y.musicxml")
        self.assertIn(b'<html data-natural-voices lang="en-GB">', on.content)
        directives = {part.split()[0]: part.split()[1:] for part in on["Content-Security-Policy"].split(";") if part.split()}
        self.assertIn("https://cdn.jsdelivr.net", directives["script-src"])
        self.assertIn("https://huggingface.co", directives["connect-src"])

    def test_the_page_carries_what_the_reader_script_needs(self):
        html = self._render(self._formatter({"style": "standard", "bars_at_a_time": 3}),
                            web_path="/midis/x/y.musicxml", options_url="/score_options/x/y.musicxml")
        data = json.loads(re.search(r'id="score-data">(.*?)</script>', html, re.S).group(1))
        # The fixture prints 24 bar numbers, one of them on two bars, and every bar
        # is read.
        self.assertEqual((data["firstBar"], data["firstNumberedBar"], data["lastBar"], data["totalBars"]),
                         (1, 1, 25, 25))
        self.assertIsNone(data["pickupBar"])
        self.assertEqual(data["barsPerGroup"], 3)
        self.assertEqual(data["groupSizes"], [1, 2, 3, 4, 8])
        self.assertEqual(data["midi"]["base"], "/midis/x/y.musicxml")
        self.assertEqual(data["midi"]["parts"], [{"index": 0, "label": "Instrument 1 (unnamed)", "read": True}])
        self.assertEqual(data["midi"]["voices"], [{"parts": [0], "label": "Instrument 1 (unnamed)"}])
        self.assertEqual(data["midi"]["sounds"], {"processor": "/static/js/vendor/spessasynth_processor.min.js",
                                                  "bank": "/static/sound/GeneralUserGS.sf3"})
        self.assertIn('src="/static/js/vendor/spessasynth.js" defer', html)
        self.assertIn('id="setting-sampled" checked', html)
        self.assertIn('<div class="bar" id="bar-1" data-bar="1"', html)
        self.assertIn("<small>Bar</small> 1</h3>", html)
        self.assertNotIn("group-toggle", html)           # the script builds the group buttons
        # Open all sits above the groups, hidden until the script wires it.
        self.assertIn('id="open-all-groups" aria-controls="score" aria-expanded="false" hidden>Open all</button>', html)
        self.assertLess(html.index('id="open-all-groups"'), html.index('id="score"'))
        # Play this group is the one primary key; no keyboard drawing is left in the header.
        self.assertIn('class="btn primary" type="button" id="play-group"', html)
        self.assertIn('class="btn" type="button" id="read-aloud"', html)
        self.assertNotIn("keystrip", html)
        self.assertNotIn("brand-mark", html)
        self.assertIn('href="/score_options/x/y.musicxml"', html)
        self.assertIn('src="/static/js/player.js" defer', html)
        self.assertIn("Metronome click", html)
        self.assertIn('id="setting-repeat"', html)
        self.assertIn('id="play-whole-score"', html)
        self.assertIn('id="download-midi"', html)
        self.assertIn('id="download-whole-midi" href="/midis/x/y.musicxml?start=1&amp;end=25&amp;repeats=1"', html)
        self.assertNotIn('id="setting-voice"', html)     # one voice needs no choice
        self.assertNotIn('id="setting-forward"', html)   # one part cannot be brought forward
        self.assertNotIn("midijs.net", html)             # the page sounds the MIDI itself
        self.assertIn('<script src="/static/js/speech.js"></script>', html)
        self.assertIn('id="read-aloud"', html)
        self.assertIn('id="setting-reading-speed"', html)
        self.assertIn('id="setting-read-and-play"', html)
        self.assertIn('id="setting-say-bars"', html)
        starts = data["midi"]["barStarts"]
        self.assertEqual(len(starts), 25)
        self.assertEqual(starts["1"], 0.0)
        # Each bar starts after the one before it, measured in crotchets.
        offsets = [starts[str(number)] for number in range(1, 26)]
        self.assertEqual(offsets, sorted(offsets))
        self.assertGreater(offsets[1], 0.0)

    def test_the_page_offers_a_way_to_play_each_group_of_instruments(self):
        formatter = self._formatter({"style": "standard", "play_all": True, "play_selected": True,
                                     "play_unselected": True})
        with patch.object(type(formatter), "_trigger_midi_generation"):
            formatter.build("", "/midis/x/y.musicxml")
        formatter.score.part_instruments = {
            1: ["Flute", 0, 1, "P1"], 2: ["Oboe", 1, 1, "P2"], 3: ["Cello", 2, 1, "P3"]}
        formatter.score.selected_instruments = [1, 2]
        formatter.score.unselected_instruments = [3]
        formatter.settings.play_all = True
        formatter.settings.play_selected = True
        formatter.settings.play_unselected = True
        parts = formatter._playback_parts()
        self.assertEqual([(part["index"], part["label"], part["read"]) for part in parts],
                         [(0, "Flute", True), (1, "Oboe", True), (2, "Cello", False)])
        voices = formatter._playback_voices(parts)
        self.assertEqual([voice["label"] for voice in voices][:3],
                         ["Every part", "The parts being read", "The other parts"])
        self.assertEqual(voices[0]["parts"], [0, 1, 2])
        self.assertEqual(voices[1]["parts"], [0, 1])
        self.assertEqual(voices[2]["parts"], [2])
        self.assertIn(["Flute", [0]], [[voice["label"], voice["parts"]] for voice in voices])

    def test_the_meta_line_names_only_the_instruments_being_read(self):
        formatter = self._formatter({"style": "standard"})
        with patch.object(type(formatter), "_trigger_midi_generation"):
            formatter.build("", "/midis/x/y.musicxml")
        formatter.score.part_instruments = {
            1: ["Flute", 0, 1, "P1"], 2: ["Flute", 1, 1, "P2"], 3: ["Flute", 2, 1, "P3"],
            4: ["Oboe", 3, 1, "P4"], 5: ["Horn", 4, 1, "P5"], 6: ["Cello", 5, 1, "P6"], 7: ["Bass", 6, 1, "P7"],
        }
        formatter.score.selected_instruments = [1, 2, 3, 4, 5, 6, 7]
        line = formatter._meta_line()
        self.assertEqual(line[-6:], ["Flute", "Oboe", "Horn", "Cello", "and 1 more", "25 bars"])
        self.assertIn(formatter.score.get_initial_time_signature_as_written(), line)
        self.assertRegex(formatter.score.get_initial_time_signature_as_written(), r"^\d+/\d+ time$")
        formatter.score.selected_instruments = [4]
        self.assertEqual(formatter._meta_line()[-2:], ["Oboe", "25 bars"])

    def test_the_page_labels_a_shared_bar_number_by_which_bar_it_is(self):
        html = self._render(self._formatter({"style": "standard", "bars_at_a_time": 4}))
        data = json.loads(re.search(r'id="score-data">(.*?)</script>', html, re.S).group(1))
        # The go-to box takes the number printed on the page, which stops one short of
        # the bar count when a repeat ending prints its number twice.
        self.assertEqual((data["firstPrintedBar"], data["lastPrintedBar"]), (1, 24))
        self.assertIn('data-bar="14" data-printed="13, continued"', html)
        self.assertIn("<small>Bar</small> 13, continued</h3>", html)

    def test_a_range_names_a_shared_bar_number_as_a_bar_of_its_own(self):
        from talkingscoreslib import bar_range_label
        self.assertEqual(bar_range_label("3", "4"), "Bars 3 to 4")
        self.assertEqual(bar_range_label("13", "13, continued"), "Bar 13 to bar 13, continued")
        self.assertEqual(bar_range_label("8, continued", "9"), "Bar 8, continued, to bar 9")

    def test_a_key_signature_is_written_in_words_unless_symbols_are_chosen(self):
        from music21 import key
        from talkingscoreslib import Music21TalkingScore
        from lib.render_settings import RenderSettings
        score = Music21TalkingScore(self.FIXTURE)
        self.assertEqual(score.describe_key_signature(key.KeySignature(-2)),
                         "B flat major (2 flats: B flat, E flat)")
        score.use_settings(RenderSettings(accidental_style="symbols"))
        self.assertEqual(score.describe_key_signature(key.KeySignature(3)),
                         "A major (3 sharps: F♯, C♯, G♯)")

    def test_a_pickup_bar_keeps_go_to_bar_on_numbered_bars(self):
        from talkingscoreslib import HTMLTalkingScoreFormatter
        formatter = self._formatter({"style": "standard", "bars_at_a_time": 2})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            formatter.build("", "/midis/x/y.musicxml")
        formatter.segments[0].is_pickup = True
        formatter.segments[0].end_bar = formatter.segments[0].start_bar
        data = formatter._score_data("/midis/x/y.musicxml", export_mode=False)
        self.assertEqual(data["pickupBar"], data["firstBar"])
        self.assertEqual(data["firstNumberedBar"], data["firstBar"] + 1)
        self.assertEqual(data["totalBars"], data["lastBar"] - data["firstNumberedBar"] + 1)

        # A score that is nothing but a pickup bar cannot ask for a bar after it.
        formatter.segments = formatter.segments[:1]
        data = formatter._score_data("/midis/x/y.musicxml", export_mode=False)
        self.assertEqual(data["firstNumberedBar"], data["firstBar"])
        self.assertEqual(data["lastBar"], data["firstBar"])

    def test_a_score_with_no_bars_says_so(self):
        env = reader_environment()
        html = env.get_template("talkingscore.html").render(reader_context())
        self.assertIn("No bars could be read from this file.", html)
        self.assertNotIn('id="toolbar"', html)
        self.assertEqual(html.count('id="score"'), 1)

    def test_the_downloaded_page_needs_no_server(self):
        html = self._render(self._formatter({"style": "standard"}), web_path="/midis/x/y.musicxml",
                            download_html_url="/download/html/x/y", options_url="/score_options/x/y",
                            export_mode=True, export_theme="dark")
        self.assertIn('<html lang="en-GB" data-theme="dark">', html)
        self.assertNotIn("<link ", html)
        self.assertNotIn("<script src=", html)
        self.assertNotIn("/download/", html)
        self.assertNotIn("/score_options/", html)
        self.assertIn('"midi": null', html)
        self.assertIn("talkingscores.reader", html)      # the reader script is inlined
        self.assertIn("TalkingScoresSpeech", html)       # and so is reading aloud
        self.assertIn('id="read-aloud"', html)
        self.assertNotIn('id="setting-read-and-play"', html)  # nothing to play after reading
        self.assertIn("--note: 28px", html)              # so is the stylesheet

class ExportDownloadTests(TestCase):
    """The text and braille downloads serve the cached exports as attachments."""

    def test_text_download_serves_the_cached_text(self):
        with patch.object(TSScore, "state", return_value=score_models.TSScoreState.PROCESSED), \
                patch.object(TSScore, "export_text", return_value="Bar 1\nBeat 1 crotchet C\n") as export:
            response = self.client.get(f"/download/text/{VALID_ID}/score.musicxml")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")
        self.assertIn('filename="score-talking-score.txt"', response["Content-Disposition"])
        self.assertEqual(response.content.decode("utf-8"), "Bar 1\nBeat 1 crotchet C\n")
        export.assert_called_once_with(braille=False)

    def test_braille_download_serves_the_cached_brf(self):
        with patch.object(TSScore, "state", return_value=score_models.TSScoreState.PROCESSED), \
                patch.object(TSScore, "export_text", return_value=",bar #a\r\n") as export:
            response = self.client.get(f"/download/braille/{VALID_ID}/score.musicxml")
        self.assertEqual(response.status_code, 200)
        self.assertIn('filename="score-talking-score.brf"', response["Content-Disposition"])
        self.assertEqual(response.content, b",bar #a\r\n")
        export.assert_called_once_with(braille=True)

    def test_downloads_redirect_home_when_the_score_is_not_ready(self):
        with patch.object(TSScore, "state", return_value=score_models.TSScoreState.FETCHING):
            response = self.client.get(f"/download/text/{VALID_ID}/score.musicxml")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/")

    def test_generating_the_page_writes_the_text_and_braille_caches(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_path = os.path.join(temp_dir, "score.musicxml")
            with open(data_path, "w", encoding="utf-8") as data_file:
                data_file.write("<score-partwise></score-partwise>")
            with open(data_path + ".opts", "w", encoding="utf-8") as opts_file:
                opts_file.write("{}")
            score = TSScore(id=VALID_ID, filename="score.musicxml")
            fake = Mock()
            fake.generateHTML.return_value = "<html>page</html>"
            fake.render_text.return_value = "Bar 1\n"
            fake.render_braille.return_value = ",bar #a\r\n"
            with patch.object(score, "get_data_file_path", return_value=data_path), \
                    patch.object(score_models, "Music21TalkingScore"), \
                    patch.object(score_models, "HTMLTalkingScoreFormatter", return_value=fake):
                score.html(force_refresh=True, raise_errors=True)
                self.assertEqual(score.export_text(), "Bar 1\n")
                self.assertEqual(score.export_text(braille=True), ",bar #a\r\n")
            fake.generateHTML.assert_called_once()


class EdgeInputAndLockTests(TestCase):
    """Bad colours, unknown hosts, unusable names, dead-end pages and lock races."""

    @patch("talkingscoresapp.views.TSScore.info")
    @patch("talkingscoresapp.views.TSScore.get_data_file_path")
    @patch("talkingscoresapp.views.TSScore.clear_generated_html_state")
    @patch("talkingscoresapp.views.logger.info")
    def test_options_post_keeps_only_hex_colours(self, mock_logger_info, mock_clear, mock_data_path, mock_info):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_path = os.path.join(temp_dir, "score.musicxml")
            mock_data_path.return_value = data_path
            mock_info.return_value = {
                "title": "Score", "composer": "Composer", "instruments": ["Piano"],
                "rhythm_range": [], "beat_division_options": [],
            }

            response = self.client.post(
                reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"}),
                {
                    "instruments": ["1"], "bars_at_a_time": "2", "beat_division": "",
                    "colorProfile": "custom",
                    "color_C": "#ff0000", "color_D": "red;}</style><script>alert(1)</script>",
                    "color_rhythm_crotchet": "#abc", "color_rhythm_quaver": "url(x)",
                    "color_octave_4": "#123456", "color_octave_5": "expression(1)",
                },
            )
            self.assertEqual(response.status_code, 302)
            with open(data_path + ".opts", encoding="utf-8") as opts_file:
                options = json.load(opts_file)

        self.assertEqual(options["figureNoteColours"], {"C": "#ff0000"})
        self.assertEqual(options["advanced_rhythm_colours"], {"crotchet": "#abc"})
        self.assertEqual(options["advanced_octave_colours"], {"4": "#123456"})

    def test_homepage_explains_an_unknown_host(self):
        with patch("talkingscoresapp.views.TSScore.from_url", side_effect=score_models.RemoteHostNotFound("no such host")):
            with patch.object(score_settings, "DEBUG", True), patch.object(views_module.logger, "warning"):
                response = self.client.post(reverse("index"), {"url": "http://nowhere.example/score.musicxml"}, follow=True)

        self.assertContains(response, "could not be found")
        self.assertNotContains(response, "private or local network address")

    def test_homepage_explains_a_refused_link(self):
        message = "The file at that link is larger than 10 MB."
        with patch("talkingscoresapp.views.TSScore.from_url", side_effect=score_models.RemoteFetchRefused(message)):
            with patch.object(score_settings, "DEBUG", True), patch.object(views_module.logger, "warning"):
                response = self.client.post(reverse("index"), {"url": "http://big.example/score.musicxml"}, follow=True)

        self.assertContains(response, message)

    def test_homepage_explains_a_failed_download(self):
        with patch("talkingscoresapp.views.TSScore.from_url", side_effect=requests.ConnectionError("reset")):
            with patch.object(score_settings, "DEBUG", True), patch.object(views_module.logger, "warning"):
                response = self.client.post(reverse("index"), {"url": "http://down.example/score.musicxml"}, follow=True)

        self.assertContains(response, "could not be downloaded")

    @patch("talkingscoresapp.models.requests.Session.get")
    def test_from_url_rejects_tunnelled_private_addresses(self, mock_get):
        # 6to4 and Teredo addresses carry an IPv4 address inside them.
        for address in ("2002:c0a8:101::", "2001:0:4136:e378:8000:63bf:3fff:fdd2"):
            addrinfo = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, 80, 0, 0))]
            with patch("talkingscoresapp.models.socket.getaddrinfo", return_value=addrinfo):
                with self.assertRaises(score_models.RemoteAddressNotAllowed, msg=address):
                    TSScore.from_url("http://scores.example/score.musicxml")
        mock_get.assert_not_called()

    @patch("talkingscoresapp.models.requests.Session.get")
    def test_from_url_reports_an_unknown_host(self, mock_get):
        with patch("talkingscoresapp.models.socket.getaddrinfo", side_effect=socket.gaierror):
            with self.assertRaises(score_models.RemoteHostNotFound):
                TSScore.from_url("http://nowhere.example/score.musicxml")
        with self.assertRaises(score_models.RemoteFetchRefused):
            TSScore.from_url("ftp://scores.example/score.musicxml")
        mock_get.assert_not_called()

    def test_state_treats_an_unusable_filename_as_missing(self):
        self.assertEqual(TSScore(id=VALID_ID, filename="..").state(), score_models.TSScoreState.FETCHING)
        self.assertEqual(TSScore(id=VALID_ID, filename=None).state(), score_models.TSScoreState.FETCHING)

    @patch("talkingscoresapp.views.TSScore.start_background_processing")
    @patch("talkingscoresapp.views.TSScore.state", return_value=score_models.TSScoreState.AWAITING_OPTIONS)
    def test_processing_page_sends_the_reader_to_set_up(self, mock_state, mock_start):
        options_url = reverse("options", kwargs={"id": VALID_ID, "filename": "score.musicxml"})

        response = self.client.get(reverse("process", kwargs={"id": VALID_ID, "filename": "score.musicxml"}))
        self.assertRedirects(response, options_url, fetch_redirect_response=False)

        status = self.client.get(reverse("process-status", kwargs={"id": VALID_ID, "filename": "score.musicxml"})).json()
        self.assertEqual(status["status"], "options_required")
        self.assertEqual(status["next_url"], options_url)
        mock_start.assert_not_called()

    def test_mxl_extraction_refuses_a_utf16_manifest_with_entities(self):
        container = (
            '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE c [<!ENTITY a "aaaa">]>'
            '<container><rootfiles><rootfile full-path="real/score.xml"/></rootfiles></container>'
        ).encode("utf-16")
        with tempfile.TemporaryDirectory() as temp_dir:
            mxl_path = os.path.join(temp_dir, "score.mxl")
            with zipfile.ZipFile(mxl_path, "w") as archive:
                archive.writestr("META-INF/container.xml", container)
                archive.writestr("first.xml", "<fallback/>")
                archive.writestr("real/score.xml", "<score-partwise/>")
            output_path = os.path.join(temp_dir, "score.musicxml")

            with patch.object(score_models.logger, "info"):
                score_models.extract_musicxml_from_mxl(mxl_path, output_path)

            with open(output_path, encoding="utf-8") as output:
                self.assertEqual(output.read(), "<fallback/>")

    def _locked_score(self, temp_dir):
        score = TSScore(id=VALID_ID, filename="score.musicxml")
        data_path = os.path.join(temp_dir, VALID_ID, "score.musicxml")
        os.makedirs(os.path.dirname(data_path), exist_ok=True)
        return score, data_path

    def test_refresh_raises_on_a_disk_error_and_keeps_ownership(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._locked_score(temp_dir)
            with patch.object(score, "get_data_file_path", return_value=data_path):
                self.assertTrue(score.acquire_generation_lock())
                with patch("talkingscoresapp.models.os.replace", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        score.refresh_generation_lock()
                self.assertTrue(score.refresh_generation_lock())
                self.assertFalse(glob.glob(data_path + ".lock.*.tmp"))
                score.release_generation_lock()

    def test_heartbeat_keeps_going_after_a_disk_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._locked_score(temp_dir)
            outcomes = iter([OSError("disk full"), True, True, True, True, True])
            second_beat = threading.Event()

            def refresh():
                outcome = next(outcomes, True)
                if mock_refresh.call_count >= 2:
                    second_beat.set()
                return _raise_or_return(outcome)

            with patch.object(score, "get_data_file_path", return_value=data_path), \
                    patch("talkingscoresapp.models.GENERATION_HEARTBEAT_SECONDS", 0.01), \
                    patch.object(score, "refresh_generation_lock", side_effect=refresh) as mock_refresh, \
                    patch.object(score.logger, "warning") as mock_warning:
                with score._generation_heartbeat():
                    self.assertTrue(second_beat.wait(10))
            self.assertGreaterEqual(mock_refresh.call_count, 2)
            mock_warning.assert_called()

    def test_heartbeat_stops_once_the_lock_is_lost(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._locked_score(temp_dir)
            first_beat = threading.Event()

            def refresh():
                first_beat.set()
                return False

            with patch.object(score, "get_data_file_path", return_value=data_path), \
                    patch("talkingscoresapp.models.GENERATION_HEARTBEAT_SECONDS", 0.01), \
                    patch.object(score, "refresh_generation_lock", side_effect=refresh) as mock_refresh:
                with score._generation_heartbeat():
                    self.assertTrue(first_beat.wait(10))
                    # Several more beats would have passed if the heartbeat had kept going.
                    time.sleep(0.05)
            self.assertEqual(mock_refresh.call_count, 1)

    def test_stale_takeover_leaves_one_owner(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            score, data_path = self._locked_score(temp_dir)
            first = TSScore(id=VALID_ID, filename="score.musicxml")
            second = TSScore(id=VALID_ID, filename="score.musicxml")
            with patch.object(score, "get_data_file_path", return_value=data_path), \
                    patch.object(first, "get_data_file_path", return_value=data_path), \
                    patch.object(second, "get_data_file_path", return_value=data_path):
                self.assertTrue(score.acquire_generation_lock())
                stale_time = time.time() + score_models.GENERATION_LOCK_STALE_SECONDS + 1
                with patch("talkingscoresapp.models.time.time", return_value=stale_time), \
                        patch.object(first.logger, "warning"):
                    # Both see a stale lock; the file is renamed into place, never removed and recreated.
                    with patch("talkingscoresapp.models.remove_file_quietly", wraps=score_models.remove_file_quietly) as mock_remove:
                        self.assertTrue(first.acquire_generation_lock())
                    self.assertFalse(any(call.args[0] == data_path + ".lock" for call in mock_remove.call_args_list))
                self.assertFalse(second.acquire_generation_lock())
                self.assertFalse(score.refresh_generation_lock())
                self.assertTrue(first.refresh_generation_lock())
                self.assertFalse(glob.glob(data_path + ".lock.*.tmp"))
                first.release_generation_lock()
                self.assertFalse(os.path.exists(data_path + ".lock"))


class MidiFileTests(TestCase):
    """One MIDI file per range of bars, holding every part at its written speed."""

    TWO_PART_SCORE = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <part-list>
    <score-part id="P1"><part-name>Flute</part-name></score-part>
    <score-part id="P2"><part-name>Cello</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key>
      <time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>90</per-minute></metronome></direction-type></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="3"><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key>
      <time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>G</step><octave>2</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="3"><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>
"""

    def _handler_in(self, temp_dir, query=None):
        from lib.midiHandler import MidiHandler

        folder = os.path.join(temp_dir, VALID_ID)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "score.musicxml"), "w", encoding="utf-8") as score_file:
            score_file.write(self.TWO_PART_SCORE)
        request = Mock()
        request.GET = query if query is not None else {}
        return MidiHandler(request, VALID_ID, "score.musicxml")

    def test_the_file_name_cannot_leave_the_score_folder(self):
        from lib.midiHandler import MidiHandler, safe_media_name

        handler = MidiHandler(Mock(), VALID_ID, "../../../../tmp/evil")
        folder = os.path.join(score_settings.MEDIA_ROOT, VALID_ID)
        self.assertEqual(os.path.dirname(os.path.abspath(handler.midi_path(1, 1))), os.path.abspath(folder))
        with self.assertRaises(ValueError):
            safe_media_name("..")
        with self.assertRaises(ValueError):
            safe_media_name("")

    @staticmethod
    def _tracks_with_notes(path):
        with open(path, "rb") as midi_file:
            data = midi_file.read()
        return data[:4], sum(1 for index in range(len(data) - 3) if data[index:index + 4] == b"MTrk")

    def test_a_range_is_written_once_and_holds_every_part(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                handler = self._handler_in(temp_dir)
                path = handler.make_midi_file(2, 3)
                self.assertTrue(path.endswith("score.musicxmlp3b2e3.mid"))
                header, tracks = self._tracks_with_notes(path)
                self.assertEqual(header, b"MThd")
                self.assertGreaterEqual(tracks, 2)     # one track per part
                self.assertFalse(glob.glob(path + ".*.partial"))

                # A file written again is put in place by a rename, which gives it a new inode.
                written = os.stat(path).st_ino
                self.assertEqual(handler.make_midi_file(2, 3), path)
                self.assertEqual(os.stat(path).st_ino, written)

    def test_the_requested_range_comes_from_the_query(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                handler = self._handler_in(temp_dir, {"start": "1", "end": "2"})
                self.assertEqual(handler.requested_range(), (1, 2))
                self.assertTrue(handler.get_or_make_midi_file().endswith("p3b1e2.mid"))

    def test_the_whole_score_is_written_when_no_range_is_asked_for(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                handler = self._handler_in(temp_dir)
                self.assertTrue(handler.make_midi_file().endswith("p3b1e3.mid"))

    def test_a_written_range_is_served_without_reading_the_score_again(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                self._handler_in(temp_dir).make_midi_file(1, 2)
                second = self._handler_in(temp_dir)
                with patch("lib.midiHandler.parse_score") as mock_parse:
                    self.assertTrue(second.make_midi_file(1, 2).endswith("p3b1e2.mid"))
                mock_parse.assert_not_called()

    def test_a_range_past_the_last_bar_writes_the_range_that_fits(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                handler = self._handler_in(temp_dir)
                self.assertTrue(handler.make_midi_file(2, 900).endswith("p3b2e3.mid"))
                self.assertTrue(handler.make_midi_file(900, 950).endswith("p3b3e3.mid"))
                written = sorted(os.path.basename(path) for path in glob.glob(os.path.join(temp_dir, VALID_ID, "*.mid")))
                self.assertEqual(written, ["score.musicxmlp3b2e3.mid", "score.musicxmlp3b3e3.mid"])

    def test_a_failed_write_leaves_nothing_behind(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                handler = self._handler_in(temp_dir)
                with patch("lib.midiHandler.stream.Score.write", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        handler.make_midi_file(1, 2)
                self.assertEqual(glob.glob(os.path.join(temp_dir, VALID_ID, "*.partial")), [])
                self.assertEqual(glob.glob(os.path.join(temp_dir, VALID_ID, "*.mid")), [])

    def test_writing_an_excerpt_leaves_the_repeats_in_the_score(self):
        """The descriptions are built from the same parsed score the excerpt comes from."""
        from music21 import bar, converter, stream as m21_stream

        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                handler = self._handler_in(temp_dir)
                handler.score = converter.parse(os.path.join(temp_dir, VALID_ID, "score.musicxml"))
                measure = handler.score.parts[0].getElementsByClass(m21_stream.Measure)[1]
                measure.rightBarline = bar.Repeat(direction="end")
                handler.make_midi_file(1, 2)
                self.assertIsInstance(measure.rightBarline, bar.Repeat)


class MidiProgramTests(TestCase):
    """Each part is written with the MIDI program its instrument names."""

    NAMED_PARTS = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <part-list>
    <score-part id="P1"><part-name>Melody</part-name>
      <score-instrument id="P1-I1"><instrument-name>Melody</instrument-name></score-instrument>
      <midi-instrument id="P1-I1"><midi-channel>1</midi-channel><midi-program>57</midi-program></midi-instrument>
    </score-part>
    <score-part id="P2"><part-name>Cello</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions>
      <time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions>1</divisions>
      <time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>
"""

    @staticmethod
    def _programs(path):
        """The first program change in each track that has one, in track order."""
        from music21 import midi

        midi_file = midi.MidiFile()
        midi_file.open(path)
        midi_file.read()
        midi_file.close()
        programs = []
        for track in midi_file.tracks:
            changes = [event.data for event in track.events if event.type == midi.ChannelVoiceMessages.PROGRAM_CHANGE]
            if changes:
                programs.append(changes[0])
        return programs

    def _write(self, temp_dir, source=None, text=None):
        from lib.midiHandler import MidiHandler

        folder = os.path.join(temp_dir, VALID_ID)
        os.makedirs(folder, exist_ok=True)
        target = os.path.join(folder, "score.musicxml")
        if source:
            shutil.copy(source, target)
        else:
            with open(target, "w", encoding="utf-8") as score_file:
                score_file.write(text)
        request = Mock()
        request.GET = {}
        return MidiHandler(request, VALID_ID, "score.musicxml").make_midi_file(1, 2)

    def test_a_part_named_by_its_sound_plays_that_instrument(self):
        fixture = os.path.join(settings.BASE_DIR, "test_scores", "Paganini - Le Streghe mvt 2.xml")
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                programs = self._programs(self._write(temp_dir, source=fixture))
        # General MIDI numbers from 0: 40 is the violin, 0 the piano.
        self.assertEqual(programs[0], 40)
        self.assertTrue(programs[1:])
        self.assertEqual(set(programs[1:]), {0})

    def test_a_written_program_is_kept_and_a_part_name_fills_a_missing_one(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                programs = self._programs(self._write(temp_dir, text=self.NAMED_PARTS))
        # midi-program counts from 1, so 57 is the trumpet, 56 from 0; the cello is 42.
        self.assertEqual(programs, [56, 42])


class StaleMidiCleanupTests(TestCase):
    """Files written for the old way of asking for audio are removed; current ones stay."""

    def test_only_files_that_no_longer_match_a_range_are_removed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = os.path.join(temp_dir, VALID_ID)
            os.makedirs(folder)
            names = [
                "score.musicxml",
                "score.musicxmlp3b1e2.mid",        # a range the page still asks for
                "score.musicxmlp3rb1e9.mid",       # the whole score with its repeats
                "score.musicxmlp2b1e2.mid",        # written before parts named without a MIDI program got one
                "score.musicxmlb1e2.mid",          # written before grace notes and transposing instruments sounded right
                "score.musicxmls1e2.mid",          # bars counted the way they were before
                "score.musicxmls1e2c0t100.mid",    # a speed and a click the browser now applies
                "score.musicxmlsel-1b1e2.mid",     # a selection of instruments
                "s0e0_upfront.generated",          # a flag file nothing reads now
                "tmpabc.partial",                  # a write that was abandoned
                "other.mid",                       # names no score in its folder
            ]
            for name in names:
                with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                    handle.write("x")
            old = time.time() - 7200
            os.utime(os.path.join(folder, "tmpabc.partial"), (old, old))

            output = StringIO()
            with patch("talkingscoresapp.management.commands.cleanup_midi.MEDIA_ROOT", temp_dir):
                call_command("cleanup_midi", stdout=output)

            self.assertEqual(sorted(os.listdir(folder)),
                             ["score.musicxml", "score.musicxmlp3b1e2.mid", "score.musicxmlp3rb1e9.mid"])
            self.assertIn("Removed 8 file(s); kept 2.", output.getvalue())

    def test_a_write_still_in_progress_is_left_alone(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = os.path.join(temp_dir, VALID_ID)
            os.makedirs(folder)
            for name in ("score.musicxml", "tmpnow.partial"):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                    handle.write("x")

            output = StringIO()
            with patch("talkingscoresapp.management.commands.cleanup_midi.MEDIA_ROOT", temp_dir):
                call_command("cleanup_midi", stdout=output)

            self.assertIn("tmpnow.partial", os.listdir(folder))

    def test_a_dry_run_removes_nothing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = os.path.join(temp_dir, VALID_ID)
            os.makedirs(folder)
            for name in ("score.musicxml", "score.musicxmls1e2t50.mid"):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                    handle.write("x")

            output = StringIO()
            with patch("talkingscoresapp.management.commands.cleanup_midi.MEDIA_ROOT", temp_dir):
                call_command("cleanup_midi", "--dry-run", stdout=output)

            self.assertEqual(len(os.listdir(folder)), 2)
            self.assertIn("Would remove", output.getvalue())


class PlayerScriptTests(TestCase):
    """The reading of a MIDI file in the browser, checked with node when it is present."""

    def test_the_player_reads_midi_files_correctly(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        tests_dir = os.path.join(settings.BASE_DIR, "talkingscoresapp", "static", "js", "tests")
        test_files = sorted(glob.glob(os.path.join(tests_dir, "*.test.mjs")))
        self.assertTrue(test_files)
        result = subprocess.run([node, "--test"] + test_files, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_the_player_lines_up_the_parts_of_a_file_music21_wrote(self):
        """A file built by hand cannot stand in for one the score engine produced."""
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                from lib.midiHandler import MidiHandler

                folder = os.path.join(temp_dir, VALID_ID)
                os.makedirs(folder)
                shutil.copy(os.path.join(settings.BASE_DIR, "talkingscoresapp", "fixtures",
                                         "instrument-change.musicxml"),
                            os.path.join(folder, "score.musicxml"))
                request = Mock()
                request.GET = {}
                path = MidiHandler(request, VALID_ID, "score.musicxml").make_midi_file(1, 2)

            from lib.talkingscoreslib import Music21TalkingScore

            score = Music21TalkingScore(os.path.join(folder, "score.musicxml"))
            names = score.get_instruments()
            # The flute takes up the piccolo part way through, which is one part playing
            # two instruments rather than a third part.
            self.assertEqual(len(names), 2)

            reader = os.path.join(settings.BASE_DIR, "talkingscoresapp", "static", "js",
                                  "tests", "read-midi.mjs")
            result = subprocess.run([node, reader, path, str(len(names))],
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            music = json.loads(result.stdout)
            self.assertEqual(len(music["parts"]), 2)
            # The top part plays C then A, the lower one C two octaves down twice.
            self.assertEqual(music["parts"][0], [72, 69])
            self.assertEqual(music["parts"][1], [48, 48])
            # Two bars of four four at the written speed, counted through to the barline.
            self.assertEqual(music["clicks"], 8)
            self.assertAlmostEqual(music["duration"], 4.0, places=3)

    def test_a_range_ending_in_rests_keeps_its_full_length(self):
        """The file stops at the last note, so the bars after it have to be marked."""
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                from lib.midiHandler import MidiHandler

                folder = os.path.join(temp_dir, VALID_ID)
                os.makedirs(folder)
                shutil.copy(os.path.join(settings.BASE_DIR, "talkingscoresapp", "fixtures",
                                         "rest-at-the-end.musicxml"),
                            os.path.join(folder, "score.musicxml"))
                request = Mock()
                request.GET = {}
                path = MidiHandler(request, VALID_ID, "score.musicxml").make_midi_file(1, 2)

            reader = os.path.join(settings.BASE_DIR, "talkingscoresapp", "static", "js",
                                  "tests", "read-midi.mjs")
            result = subprocess.run([node, reader, path, "1"], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            music = json.loads(result.stdout)
            # One note in the first bar, then a bar of rests that is still counted.
            self.assertEqual(music["parts"][0], [72])
            self.assertEqual(music["clicks"], 8)
            self.assertAlmostEqual(music["duration"], 4.0, places=3)



class PlaybackFollowsTheScoreTests(TestCase):
    """What a written MIDI file sounds like, read back the way the browser reads it."""

    @staticmethod
    def _score(parts):
        part_list = "".join(f'<score-part id="P{i}"><part-name>{name}</part-name>{extra}</score-part>'
                            for i, (name, extra, _) in enumerate(parts, 1))
        bodies = "".join(f'<part id="P{i}">{bars}</part>' for i, (_, _, bars) in enumerate(parts, 1))
        return (f'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1">'
                f'<part-list>{part_list}</part-list>{bodies}</score-partwise>')

    @staticmethod
    def _bars(*bars):
        return "".join(f'<measure number="{i}">{bar}</measure>' for i, bar in enumerate(bars, 1))

    ATTRIBUTES = ('<attributes><divisions>1</divisions><key><fifths>0</fifths></key>'
                  '<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>')
    SIXTY = ('<direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>60</per-minute>'
             '</metronome></direction-type><sound tempo="60"/></direction>')

    @staticmethod
    def _whole(step, octave=5):
        return (f'<note><pitch><step>{step}</step><octave>{octave}</octave></pitch>'
                f'<duration>4</duration><type>whole</type></note>')

    @staticmethod
    def _words(text):
        return f'<direction><direction-type><words>{text}</words></direction-type></direction>'

    def _play(self, xml, start=None, end=None, repeats=False):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        from lib.midiHandler import MidiHandler
        from lib.talkingscoreslib import Music21TalkingScore

        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("lib.midiHandler.MEDIA_ROOT", temp_dir):
                folder = os.path.join(temp_dir, VALID_ID)
                os.makedirs(folder)
                score_path = os.path.join(folder, "score.musicxml")
                with open(score_path, "w", encoding="utf-8") as score_file:
                    score_file.write(xml)
                request = Mock()
                request.GET = {}
                path = MidiHandler(request, VALID_ID, "score.musicxml").make_midi_file(start, end, repeats=repeats)
                score = Music21TalkingScore(score_path)
                score.get_instruments()
                part_count = sum(entry[2] for entry in score.part_instruments.values())
                reader = os.path.join(settings.BASE_DIR, "talkingscoresapp", "static", "js",
                                      "tests", "read-midi.mjs")
                result = subprocess.run([node, reader, path, str(part_count)],
                                        capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        music = json.loads(result.stdout)
        self.assertTrue(music["matches"])
        return music

    def _repeated(self):
        forward = '<barline location="left"><repeat direction="forward"/></barline>'
        backward = ('<barline location="right"><bar-style>light-heavy</bar-style>'
                    '<repeat direction="backward"/></barline>')
        return self._score([("Flute", "", self._bars(
            self.ATTRIBUTES + '</attributes>' + self.SIXTY + self._whole("C"),
            forward + self._whole("D"),
            self._whole("E") + backward,
            self._whole("F")))])

    def test_a_transposing_instrument_sounds_at_concert_pitch(self):
        clarinet = ('<score-instrument id="P1-I1"><instrument-name>Clarinet in B flat</instrument-name>'
                    '</score-instrument><midi-instrument id="P1-I1"><midi-channel>1</midi-channel>'
                    '<midi-program>72</midi-program></midi-instrument>')
        transpose = '<transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>'
        music = self._play(self._score([("Clarinet", clarinet, self._bars(
            self.ATTRIBUTES + transpose + self.SIXTY + self._whole("D")))]))
        # Written D5 on a clarinet in B flat sounds C5.
        self.assertEqual(music["parts"][0], [72])

    def test_a_grace_note_is_short_and_the_note_after_it_still_sounds(self):
        grace = '<note><grace/><pitch><step>D</step><octave>5</octave></pitch><type>eighth</type></note>'
        music = self._play(self._score([("Flute", "", self._bars(
            self.ATTRIBUTES + '</attributes>' + self.SIXTY + grace + self._whole("C")))]))
        (grace_note, grace_start, grace_end), (main_note, main_start, main_end) = music["timings"][0]
        self.assertEqual((grace_note, main_note), (74, 72))
        self.assertLessEqual(grace_end - grace_start, 0.125)
        self.assertAlmostEqual(main_start, grace_end, places=2)
        self.assertAlmostEqual(main_end, 4.0, places=2)

    def test_the_whole_score_plays_its_repeats_and_names_each_bar_as_it_comes(self):
        music = self._play(self._repeated(), repeats=True)
        self.assertEqual(music["parts"][0], [72, 74, 76, 74, 76, 77])
        self.assertEqual([bar for bar, _ in music["bars"]], [1, 2, 3, 2, 3, 4])
        self.assertAlmostEqual(music["duration"], 24.0, places=2)

    def test_a_group_plays_as_written_even_when_repeats_are_asked_for(self):
        music = self._play(self._repeated(), 2, 3, repeats=True)
        self.assertEqual(music["parts"][0], [74, 76])

    def test_a_first_and_second_time_ending_play_in_turn(self):
        first = ('<barline location="left"><ending number="1" type="start"/></barline>',
                 '<barline location="right"><ending number="1" type="stop"/><repeat direction="backward"/></barline>')
        second = ('<barline location="left"><ending number="2" type="start"/></barline>',
                  '<barline location="right"><ending number="2" type="discontinue"/></barline>')
        xml = self._score([("Flute", "", self._bars(
            self.ATTRIBUTES + '</attributes>' + self.SIXTY + self._whole("C"),
            first[0] + self._whole("D") + first[1],
            second[0] + self._whole("E") + second[1],
            self._whole("F")))])
        self.assertEqual(self._play(xml, repeats=True)["parts"][0], [72, 74, 72, 76, 77])

    def test_da_capo_al_fine_returns_to_the_first_speed(self):
        faster = ('<direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>120'
                  '</per-minute></metronome></direction-type><sound tempo="120"/></direction>')
        xml = self._score([("Flute", "", self._bars(
            self.ATTRIBUTES + '</attributes>' + self.SIXTY + self._whole("C"),
            self._whole("D") + self._words("Fine"),
            faster + self._whole("E") + self._words("D.C. al Fine")))])
        music = self._play(xml, repeats=True)
        self.assertEqual(music["parts"][0], [72, 74, 76, 72, 74])
        # Four seconds a bar at 60, two at 120, then four again from the top.
        self.assertEqual([start for _, start, _ in music["timings"][0]], [0, 4, 8, 10, 14])

    def test_a_group_holding_a_da_capo_plays_its_own_bars(self):
        xml = self._score([("Flute", "", self._bars(
            self.ATTRIBUTES + '</attributes>' + self.SIXTY + self._whole("C"),
            self._whole("D") + self._words("Fine"),
            self._whole("E") + self._words("D.C. al Fine")))])
        self.assertEqual(self._play(xml, 3, 3)["parts"][0], [76])
        self.assertEqual(self._play(xml, 2, 3)["parts"][0], [74, 76])
        # The whole score asked for as written keeps to the written bars as well.
        self.assertEqual(self._play(xml)["parts"][0], [72, 74, 76])


def _raise_or_return(outcome):
    if isinstance(outcome, BaseException):
        raise outcome
    return outcome


class RepetitionInContextWordingTests(TestCase):
    def _make_part(self, bar_count):
        from lib.musicAnalyser import AnalysePart

        part = AnalysePart()
        for bar in range(1, bar_count + 1):
            part.measure_indexes[bar] = bar
        return part

    def test_full_match_group_uses_plural_verbs_and_last_used_at(self):
        part = self._make_part(12)
        part.measure_groups_list = [[[1, 4], [5, 8], [9, 12]]]
        context = part.describe_repetition_in_context()
        self.assertIn("Bars 1", context[1])
        self.assertIn("are used 2 more times", context[1])
        self.assertIn("were first used at 1", context[5])
        self.assertIn("were first used at 1 and last used at 5", context[9])
        for text in context.values():
            self.assertNotIn(". .", text)
            self.assertNotIn(".  .", text)

    def test_group_used_once_more_says_one_more_time(self):
        part = self._make_part(8)
        part.measure_groups_list = [[[1, 4], [5, 8]]]
        context = part.describe_repetition_in_context()
        self.assertIn("are used 1 more time.", context[1])
        self.assertNotIn("1 more times", context[1])

    def test_single_bar_used_once_more_says_one_more_time(self):
        part = self._make_part(4)
        part.repeated_measures_not_in_groups_dictionary = {2: [4]}
        context = part.describe_repetition_in_context()
        self.assertIn("is used 1 more time.", context[2])
        self.assertNotIn("1 more times", context[2])
        self.assertIn("was first used at 2", context[4])

    def test_rhythm_only_group_keeps_qualifier_and_singular_verbs(self):
        part = self._make_part(16)
        part.measure_rhythm_not_full_match_groups_list = [[[5, 8], [9, 12], [13, 16]]]
        context = part.describe_repetition_in_context()
        self.assertIn("The rhythm in bars 5", context[5])
        self.assertIn("is used 2 more times", context[5])
        self.assertIn("was first used at 5", context[9])
        self.assertIn("was first used at 5 and last used at 9", context[13])
        for text in context.values():
            self.assertNotIn(". .", text)
            self.assertNotIn(".  .", text)

    def test_intervals_only_group_keeps_qualifier_and_plural_verbs(self):
        part = self._make_part(12)
        part.measure_intervals_not_full_match_groups_list = [[[1, 4], [5, 8], [9, 12]]]
        context = part.describe_repetition_in_context()
        self.assertIn("The intervals in bars 1", context[1])
        self.assertIn("are used 2 more times", context[1])
        self.assertIn("were first used at 1", context[5])
        self.assertIn("were first used at 1 and last used at 5", context[9])
        for text in context.values():
            self.assertNotIn(". .", text)
            self.assertNotIn(".  .", text)


class OpenScoreSearchTests(TestCase):
    def test_words_are_matched_across_composer_title_and_set(self):
        from talkingscoresapp import openscore

        matches, total = openscore.search("schubert gute nacht", 50)

        self.assertEqual(total, 1)
        self.assertEqual(matches[0]["title"], "Gute Nacht")
        self.assertEqual(matches[0]["composer"], "Franz Schubert")

    def test_accent_insensitive_search_matches_an_accented_title(self):
        from talkingscoresapp import openscore

        matches, total = openscore.search("erlkonig", 50)

        self.assertGreater(total, 0)
        self.assertTrue(any("Erlkönig" in match["title"] for match in matches))

    def test_a_nonsense_query_matches_nothing(self):
        from talkingscoresapp import openscore

        matches, total = openscore.search("zzznosuchscoreexists", 50)

        self.assertEqual((matches, total), ([], 0))

    def test_results_are_capped_at_the_limit_but_total_counts_them_all(self):
        from talkingscoresapp import openscore

        matches, total = openscore.search("a", 3)

        self.assertLessEqual(len(matches), 3)
        self.assertGreaterEqual(total, len(matches))

    def test_suggestions_are_a_short_fixed_list_that_exist_in_the_index(self):
        from talkingscoresapp import openscore

        suggested = openscore.suggestions()

        self.assertTrue(3 <= len(suggested) <= 6)
        for entry in suggested:
            self.assertIn("title", entry)
            self.assertIn("url", entry)


class FindAScorePageTests(TestCase):
    def test_empty_query_shows_suggestions(self):
        response = self.client.get(reverse("find-a-score"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Scores to try")
        self.assertContains(response, 'href="/library/')

    def test_a_query_returns_the_matching_score(self):
        response = self.client.get(reverse("find-a-score"), {"q": "schubert gute nacht"})

        self.assertContains(response, "Gute Nacht")
        self.assertContains(response, "match")

    def test_accent_insensitive_query_matches_an_accented_title(self):
        response = self.client.get(reverse("find-a-score"), {"q": "erlkonig"})

        self.assertContains(response, "Erlkönig")

    def test_a_search_moves_focus_to_the_count_without_scrolling(self):
        response = self.client.get(reverse("find-a-score"), {"q": "bach"})

        # A scroll to the count would open a narrow window part way down the form.
        self.assertContains(response, 'getElementById("search-status").focus({ preventScroll: true })')

    def test_the_next_page_key_does_not_take_the_next_class(self):
        response = self.client.get(reverse("find-a-score"), {"q": "bach"})

        # pages.css draws .next as a block with a rule above it.
        self.assertContains(response, 'class="btn pager-next"')
        self.assertNotContains(response, 'class="btn next"')

    def test_a_nonsense_query_shows_the_no_match_text(self):
        response = self.client.get(reverse("find-a-score"), {"q": "zzznosuchscoreexists"})

        self.assertContains(response, "No scores match")

    def test_each_result_links_to_its_library_address(self):
        response = self.client.get(reverse("find-a-score"), {"q": "schubert gute nacht"})

        self.assertContains(response, 'href="/library/openscore-lc5015378"')

    def test_a_search_covers_the_built_in_scores_too(self):
        response = self.client.get(reverse("find-a-score"), {"q": "maple leaf"})

        self.assertContains(response, "Maple Leaf Rag")
        self.assertContains(response, 'href="/library/joplin-maple-leaf-rag"')

    def test_a_collection_is_listed_fifty_at_a_time(self):
        first = self.client.get(reverse("find-a-score"), {"collection": "Bach chorales"})
        second = self.client.get(reverse("find-a-score"), {"collection": "Bach chorales", "page": "2"})

        self.assertEqual(len(first.context["results"]), 50)
        total = first.context["total_text"]
        # The pager is the same above and below the list.
        self.assertContains(first, "Scores 1 to 50 of " + total, count=2)
        self.assertContains(first, "Next: scores 51 to 100", count=2)
        self.assertNotContains(first, "Previous: scores")
        self.assertContains(second, "Scores 51 to 100 of " + total, count=2)
        self.assertContains(second, "Previous: scores 1 to 50", count=2)
        self.assertContains(second, "Next: scores 101 to 150", count=2)

    def test_results_are_in_the_order_the_page_states(self):
        from talkingscoresapp.views import by_composer
        response = self.client.get(reverse("find-a-score"), {"collection": "Piano"})

        results = list(response.context["results"])
        self.assertEqual(results, sorted(results, key=by_composer))
        self.assertContains(response, "Sorted by composer's last name, then title")

    def test_a_chorale_names_its_collection_once(self):
        response = self.client.get(reverse("find-a-score"), {"q": "vom Himmel sieh darein"})

        self.assertContains(response, "Ach Gott, vom Himmel sieh’ darein, BWV 2.6")
        self.assertNotContains(response, "AAch")
        # The composer on one line, the collection on the next; a screen reader hears a comma between.
        self.assertContains(response, '<span class="result-about">Johann Sebastian Bach</span><span class="visually-hidden">, </span><span class="result-where">Bach chorales')
        self.assertNotContains(response, "Chorales, Bach chorales")

    def test_the_order_shares_a_line_with_the_count(self):
        response = self.client.get(reverse("find-a-score"), {"collection": "Bach chorales"})

        self.assertContains(response, "Scores 1 to 50 of " + response.context["total_text"] + ". Sorted by composer's last name, then title", count=1)

    def test_an_unknown_collection_shows_the_scores_to_try(self):
        response = self.client.get(reverse("find-a-score"), {"collection": "<script>"})

        self.assertContains(response, "Scores to try")
        self.assertNotContains(response, "<script>:")


class LibraryTests(TestCase):
    def test_openscore_songs_and_built_in_songs_share_one_collection(self):
        from talkingscoresapp import library

        names = dict(library.collections())

        self.assertIn("Songs", names)
        self.assertNotIn("Lieder", names)
        sources = {entry["source"] for entry in library.in_collection("Songs")}
        self.assertEqual(sources, {"built-in", "openscore"})

    def test_every_built_in_entry_points_at_a_file_music21_installed(self):
        from talkingscoresapp import library

        for entry in library._built_in():
            with self.subTest(entry=entry["id"]):
                self.assertTrue(library.built_in_bytes(entry))

    def test_a_built_in_path_cannot_leave_the_corpus_folder(self):
        from talkingscoresapp import library

        with self.assertRaises(FileNotFoundError):
            library.built_in_bytes({"path": "../../../../etc/passwd"})

    def test_each_example_is_in_the_library(self):
        from talkingscoresapp import library

        self.assertEqual(len(library.examples()), len(library.EXAMPLES))

    def test_the_home_page_links_to_each_example(self):
        from talkingscoresapp import library

        response = self.client.get(reverse("index"))

        for example in library.examples():
            self.assertContains(response, f'href="/library/{example["id"]}"')


class LibraryScoreTests(MediaRootMixin, TestCase):
    """Opening a library score goes straight to the talking score, and its short link outlives the stored copy."""

    ENTRY = "bach-bwv269"

    def setUp(self):
        from talkingscoresapp import library
        self.entry = library.get(self.ENTRY)
        self.score = views_module.store_library_entry(self.entry)
        self.folder = os.path.dirname(self.score.get_data_file_path())
        shutil.rmtree(self.folder, ignore_errors=True)
        self.record = os.path.join(score_settings.MEDIA_ROOT, "links", f"{self.score.id[:10]}.json")
        links = os.path.join(score_settings.MEDIA_ROOT, "links")
        remove = lambda: (shutil.rmtree(self.folder, ignore_errors=True), score_models.remove_file_quietly(self.record),
                          score_models.remove_file_quietly(os.path.join(links, f"{self.score.id[:10]}.name")),
                          score_models.remove_file_quietly(os.path.join(links, "names", "aus-meines-herzens-grunde-bwv-269")))
        self.addCleanup(remove)
        score_models.remove_file_quietly(self.record)

    def test_opening_a_library_score_chooses_the_default_options(self):
        response = self.client.get(reverse("library-score", args=[self.ENTRY]))

        self.assertRedirects(response, reverse("process", args=[self.score.id, self.score.filename]), fetch_redirect_response=False)
        with open(self.score.get_data_file_path() + ".opts", encoding="utf-8") as options_file:
            options = json.load(options_file)
        self.assertEqual(options["instruments"], [1, 2, 3, 4])
        self.assertEqual(options["bars_at_a_time"], 2)

    def test_a_library_score_carries_the_library_title_and_composer(self):
        self.client.get(reverse("library-score", args=[self.ENTRY]))

        info = TSScore(id=self.score.id, filename=self.score.filename).info()
        self.assertEqual(info["title"], self.entry["title"])
        self.assertEqual(info["composer"], "Johann Sebastian Bach")

    def test_opening_it_again_keeps_the_stored_file_and_its_options(self):
        self.client.get(reverse("library-score", args=[self.ENTRY]))
        data_path = self.score.get_data_file_path()
        written = (os.path.getmtime(data_path), os.path.getmtime(data_path + ".opts"))

        response = self.client.get(reverse("library-score", args=[self.ENTRY]))

        self.assertRedirects(response, reverse("score", args=[self.score.id, self.score.filename]), fetch_redirect_response=False)
        self.assertEqual((os.path.getmtime(data_path), os.path.getmtime(data_path + ".opts")), written)

    def test_an_unknown_library_id_goes_back_to_the_search(self):
        response = self.client.get(reverse("library-score", args=["no-such-score"]))

        self.assertRedirects(response, reverse("find-a-score"), fetch_redirect_response=False)

    def test_the_title_link_opens_the_stored_score(self):
        self.client.get(reverse("library-score", args=[self.ENTRY]))
        with patch("talkingscoreslib.HTMLTalkingScoreFormatter._trigger_midi_generation"):
            TSScore(id=self.score.id, filename=self.score.filename).html(raise_errors=True)

        response = self.client.get("/s/Aus-Meines-Herzens-Grunde-BWV-269")

        self.assertRedirects(response, reverse("score", args=[self.score.id, self.score.filename]), fetch_redirect_response=False)

    def test_the_old_code_link_opens_the_stored_score(self):
        self.client.get(reverse("library-score", args=[self.ENTRY]))

        response = self.client.get(f"/s/{self.score.id[:10]}")

        self.assertRedirects(response, reverse("score", args=[self.score.id, self.score.filename]), fetch_redirect_response=False)

    def test_the_short_link_restores_a_cleaned_up_score_with_its_options(self):
        self.client.get(reverse("library-score", args=[self.ENTRY]))
        data_path = self.score.get_data_file_path()
        with open(data_path + ".opts", encoding="utf-8") as options_file:
            options = json.load(options_file)
        options["bars_at_a_time"] = 8
        views_module.write_options(self.score, options)
        shutil.rmtree(self.folder)

        response = self.client.get(f"/s/{self.score.id[:10]}")

        self.assertRedirects(response, reverse("process", args=[self.score.id, self.score.filename]), fetch_redirect_response=False)
        with open(data_path + ".opts", encoding="utf-8") as options_file:
            self.assertEqual(json.load(options_file)["bars_at_a_time"], 8)

    def test_a_short_link_to_an_upload_that_was_cleaned_up_says_so(self):
        self.client.get(reverse("library-score", args=[self.ENTRY]))
        with open(self.record, encoding="utf-8") as record_file:
            record = json.load(record_file)
        record["source"] = None
        score_models.write_text_file_atomic(self.record, json.dumps(record))
        shutil.rmtree(self.folder)

        response = self.client.get(f"/s/{self.score.id[:10]}", follow=True)

        self.assertContains(response, views_module.SHARED_SCORE_MISSING_MESSAGE)

    def test_the_short_link_finds_a_stored_score_that_has_no_record(self):
        self.client.get(reverse("library-score", args=[self.ENTRY]))
        os.remove(self.record)

        response = self.client.get(f"/s/{self.score.id[:10]}")

        self.assertRedirects(response, reverse("score", args=[self.score.id, self.score.filename]), fetch_redirect_response=False)

    def test_a_malformed_or_unknown_code_goes_home_with_a_message(self):
        for code in ("0000000000", "NOTHEX0000", "abc"):
            with self.subTest(code=code):
                response = self.client.get(f"/s/{code}", follow=True)
                self.assertContains(response, views_module.SHARED_SCORE_MISSING_MESSAGE)

    def test_the_talking_score_offers_its_short_link_and_the_midi_player(self):
        self.client.get(reverse("library-score", args=[self.ENTRY]))

        with patch("talkingscoreslib.HTMLTalkingScoreFormatter._trigger_midi_generation"):
            html = TSScore(id=self.score.id, filename=self.score.filename).html(raise_errors=True)

        self.assertIn('data-path="/s/aus-meines-herzens-grunde-bwv-269"', html)
        self.assertIn('id="copy-share-link"', html)
        self.assertIn("Opens this talking score with the same wording", html)
        self.assertIn('href="/midi-player"', html)

    def test_a_downloaded_talking_score_has_no_short_link(self):
        self.client.get(reverse("library-score", args=[self.ENTRY]))

        with patch("talkingscoreslib.HTMLTalkingScoreFormatter._trigger_midi_generation"):
            html = TSScore(id=self.score.id, filename=self.score.filename).html(export_mode=True, raise_errors=True)

        self.assertNotIn('id="share-link"', html)


class ShareNameTests(TestCase):
    """Short links read as words: a title for a score anyone can find, three music words and a number for an upload."""

    class Score:
        def __init__(self, id, source=None):
            self.id = id
            self._source = source

        def source(self):
            return self._source

    LIBRARY = {"kind": "library", "value": "bach-bwv269"}

    def setUp(self):
        from talkingscoresapp import sharing
        self.sharing = sharing
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def score(self, digit, source=LIBRARY):
        return self.Score(digit * 64, source)

    def test_a_library_score_is_named_after_its_title(self):
        name = self.sharing.share_name(self.score("a"), "Ode to Joy", self.root)

        self.assertEqual(name, "ode-to-joy")
        self.assertEqual(self.sharing.resolve("ode-to-joy", self.root), "a" * 10)

    def test_a_second_score_with_the_same_title_gets_a_number(self):
        self.sharing.share_name(self.score("a"), "Ode to Joy", self.root)

        self.assertEqual(self.sharing.share_name(self.score("b"), "Ode to Joy", self.root), "ode-to-joy-2")
        self.assertEqual(self.sharing.resolve("ode-to-joy", self.root), "a" * 10)

    def test_a_score_keeps_its_name(self):
        first = self.sharing.share_name(self.score("a", None), "Private", self.root)

        self.assertEqual(self.sharing.share_name(self.score("a", None), "Private", self.root), first)

    def test_an_upload_is_named_with_one_word_from_each_list_and_not_its_title(self):
        from talkingscoresapp import share_words

        name = self.sharing.share_name(self.score("a", None), "My secret song", self.root)

        mood, instrument, form, number = name.split("-")
        self.assertIn(mood, share_words.TEMPOS_AND_MOODS)
        self.assertIn(instrument, share_words.INSTRUMENTS)
        self.assertIn(form, share_words.FORMS)
        self.assertRegex(number, r"^[1-9][0-9]{2}$")

    def test_the_word_lists_hold_about_a_hundred_distinct_words_each_and_no_piano(self):
        from talkingscoresapp import share_words

        lists = (share_words.TEMPOS_AND_MOODS, share_words.INSTRUMENTS, share_words.FORMS)
        every = [word for words in lists for word in words]
        for words in lists:
            self.assertGreaterEqual(len(words), 90)
        self.assertEqual(len(every), len(set(every)))
        self.assertNotIn("piano", every)
        self.assertTrue(all(word.isascii() and word.isalpha() and word.islower() for word in every))

    def test_a_name_is_found_whatever_its_case(self):
        self.sharing.share_name(self.score("a"), "Ode to Joy", self.root)

        self.assertEqual(self.sharing.resolve("Ode-To-JOY", self.root), "a" * 10)
        self.assertEqual(self.sharing.resolve("AAAAAAAAAA", self.root), "a" * 10)

    def test_a_title_that_is_a_site_page_or_untitled_falls_back_to_words(self):
        for title in ("Find a score", "Untitled work", "", "???"):
            with self.subTest(title=title):
                self.assertEqual(self.sharing.title_name(title), "")
        name = self.sharing.share_name(self.score("a"), "Find a score", self.root)
        self.assertEqual(len(name.split("-")), 4)

    def test_a_title_that_looks_like_a_code_is_not_used(self):
        self.assertEqual(self.sharing.title_name("deadbeef12"), "")

    def test_a_long_title_is_cut_at_a_word(self):
        name = self.sharing.title_name("Sonata in A major for violin and piano with a very long subtitle indeed")

        self.assertLessEqual(len(name), self.sharing.MAX_TITLE_NAME_LENGTH)
        self.assertFalse(name.endswith("-"))
        self.assertTrue(name.startswith("sonata-in-a-major"))

    def test_an_upload_takes_over_three_words_whose_score_has_gone(self):
        gone = self.score("a", None)
        with patch.object(self.sharing, "word_name", return_value="presto-cello-fugue"):
            self.sharing.share_name(gone, "", self.root)
            self.assertEqual(self.sharing.share_name(self.score("b", None), "", self.root), "presto-cello-fugue")
        self.assertEqual(self.sharing.resolve("presto-cello-fugue", self.root), "b" * 10)

    def test_three_words_whose_score_is_stored_stay_with_it(self):
        os.makedirs(os.path.join(self.root, "a" * 64))
        open(os.path.join(self.root, "a" * 64, "score.musicxml"), "w").close()
        names = iter(["presto-cello-fugue", "largo-oboe-waltz"])
        with patch.object(self.sharing, "word_name", side_effect=lambda: next(names)):
            self.sharing.share_name(self.score("a", None), "", self.root)
            self.assertEqual(self.sharing.share_name(self.score("b", None), "", self.root), "largo-oboe-waltz")

    def test_an_unknown_name_resolves_to_nothing(self):
        for name in ("no-such-score", "../etc", "", "x" * 200):
            with self.subTest(name=name):
                self.assertIsNone(self.sharing.resolve(name, self.root))


class LibraryDownloadTests(TestCase):
    """Every library score's MusicXML can be downloaded from Find a score."""

    def test_a_built_in_score_downloads_as_an_attachment(self):
        response = self.client.get(reverse("library-musicxml", args=["bach-bwv269"]))

        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment;", response["Content-Disposition"])
        self.assertRegex(response["Content-Disposition"], r'filename="[^"/]+\.(mxl|xml|musicxml)"')
        self.assertTrue(response.content)

    def test_an_openscore_score_sends_the_browser_to_openscore(self):
        from talkingscoresapp import library
        entry = library.get("openscore-lc5015378")

        response = self.client.get(reverse("library-musicxml", args=["openscore-lc5015378"]))

        self.assertRedirects(response, entry["url"], fetch_redirect_response=False)

    def test_an_unknown_score_goes_back_to_the_search(self):
        response = self.client.get(reverse("library-musicxml", args=["no-such-score"]))

        self.assertRedirects(response, reverse("find-a-score"), fetch_redirect_response=False)

    def test_each_library_result_offers_its_download(self):
        response = self.client.get(reverse("find-a-score"), {"q": "maple leaf"})

        self.assertContains(response, 'href="/library/joplin-maple-leaf-rag/musicxml"')
        self.assertContains(response, "Download Maple Leaf Rag as MusicXML")


class ListingRecordTests(TestCase):
    """A score starts private, and saving options again keeps whatever listing was chosen."""

    class Score:
        def __init__(self, id, source=None):
            self.id = id
            self.filename = "score.musicxml"
            self._source = source

        def source(self):
            return self._source

    def setUp(self):
        from talkingscoresapp import sharing
        self.sharing = sharing
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.score = self.Score("c" * 64)
        os.makedirs(os.path.join(self.root, self.score.id))
        with open(os.path.join(self.root, self.score.id, self.score.filename), "w") as score_file:
            score_file.write("<score-partwise/>")

    def test_a_new_record_is_not_listed(self):
        self.sharing.write_record(self.score, {}, self.root)

        self.assertFalse(self.sharing.read_record("c" * 10, self.root).get("listed"))
        self.assertEqual(self.sharing.listed_scores(self.root), [])

    def test_saving_options_keeps_the_listing(self):
        self.sharing.write_record(self.score, {}, self.root)
        self.sharing.set_listed("c" * 10, True, "Night Song", "A. Reader", self.root)

        self.sharing.write_record(self.score, {"bars_at_a_time": 4}, self.root)

        record = self.sharing.read_record("c" * 10, self.root)
        self.assertTrue(record["listed"])
        self.assertEqual(record["title"], "Night Song")
        self.assertEqual(record["options"], {"bars_at_a_time": 4})

    def test_a_listed_upload_drops_out_once_its_file_is_gone(self):
        self.sharing.write_record(self.score, {}, self.root)
        self.sharing.set_listed("c" * 10, True, "Night Song", "", self.root)
        self.assertEqual([code for code, _ in self.sharing.listed_scores(self.root)], ["c" * 10])

        shutil.rmtree(os.path.join(self.root, self.score.id))

        self.assertEqual(self.sharing.listed_scores(self.root), [])

    def test_listing_a_score_with_no_record_fails(self):
        with self.assertRaises(FileNotFoundError):
            self.sharing.set_listed("d" * 10, True, root=self.root)


class ScoreListingTests(MediaRootMixin, TestCase):
    """Only the browser that opened a file can list it, and an upload needs the rights box ticked."""

    ENTRY = "bach-bwv269"

    def setUp(self):
        from talkingscoresapp import library, sharing
        self.sharing = sharing
        entry = library.get(self.ENTRY)
        self.upload = SimpleUploadedFile(os.path.basename(entry["path"]), library.built_in_bytes(entry))
        self.links = os.path.join(score_settings.MEDIA_ROOT, "links")
        self.addCleanup(self.remove_stored)

        response = self.client.post(reverse("index"), {"filename": self.upload})
        match = re.search(r"/score/([0-9a-f]{64})/", response["Location"])
        self.assertIsNotNone(match, response["Location"])
        self.score_id = match.group(1)
        self.code = self.score_id[:10]
        score = next(TSScore(id=self.score_id, filename=name) for name in os.listdir(
            os.path.join(score_settings.MEDIA_ROOT, self.score_id)) if name.endswith(".musicxml"))
        views_module.write_options(score, views_module.default_options(score.info()))
        self.name = sharing.share_name(score, "")

    def remove_stored(self):
        if not getattr(self, "code", None):
            return
        shutil.rmtree(os.path.join(score_settings.MEDIA_ROOT, self.score_id), ignore_errors=True)
        for path in (os.path.join(self.links, f"{self.code}.json"), os.path.join(self.links, f"{self.code}.name"),
                     os.path.join(self.links, "names", getattr(self, "name", "") or "-")):
            score_models.remove_file_quietly(path)

    def listing_url(self):
        return reverse("score-listing", args=[self.name])

    def test_opening_a_file_marks_this_browser_as_its_owner(self):
        self.assertIn(self.code, views_module.owned_codes(self.client.get(self.listing_url()).wsgi_request))

    def test_a_new_upload_is_private(self):
        status = self.client.get(reverse("score-listing-status", args=[self.name])).json()

        self.assertEqual(status, {"known": True, "listed": False, "can_change": True, "from_library": False,
                                  "change_url": self.listing_url(), "can_rewrite": True,
                                  "editors": "owner"})
        self.assertContains(self.client.get(self.listing_url()), 'value="private" checked')

    def test_listing_an_upload_needs_the_rights_box(self):
        response = self.client.post(self.listing_url(), {"listing": "listed"})

        self.assertContains(response, views_module.LISTING_RIGHTS_ERROR, status_code=400)
        self.assertFalse(self.sharing.read_record(self.code).get("listed"))

    def test_a_listed_upload_appears_in_find_a_score(self):
        response = self.client.post(self.listing_url(), {"listing": "listed", "rights": "yes"})

        self.assertRedirects(response, f"/s/{self.name}#listing-saved", fetch_redirect_response=False)
        self.assertTrue(self.sharing.read_record(self.code)["listed"])
        found = self.client.get(reverse("find-a-score"), {"collection": "Shared by readers"})
        self.assertContains(found, f'href="/s/{self.name}"')
        self.assertNotContains(found, f'href="/s/{self.name}/musicxml"')
        self.assertContains(found, "contact@davidbuik.com")

    def test_making_it_private_again_takes_it_out(self):
        self.client.post(self.listing_url(), {"listing": "listed", "rights": "yes"})
        self.client.post(self.listing_url(), {"listing": "private"})

        found = self.client.get(reverse("find-a-score"), {"q": "chorale"})
        self.assertNotContains(found, f'href="/s/{self.name}"')

    def test_another_browser_cannot_change_the_listing(self):
        other = Client()

        response = other.post(self.listing_url(), {"listing": "listed", "rights": "yes"})

        self.assertContains(response, "Only the browser that opened the file can change this")
        self.assertFalse(self.sharing.read_record(self.code).get("listed"))
        self.assertFalse(other.get(reverse("score-listing-status", args=[self.name])).json()["can_change"])

    def test_an_unknown_link_has_no_listing(self):
        self.assertEqual(self.client.get(reverse("score-listing-status", args=["0000000000"])).json(), {"known": False})


class LibraryListingTests(MediaRootMixin, TestCase):
    """A library score is always findable, so its listing cannot be changed."""

    ENTRY = "bach-bwv269"

    def setUp(self):
        from talkingscoresapp import library
        self.score = views_module.store_library_entry(library.get(self.ENTRY))
        self.code = self.score.id[:10]
        links = os.path.join(score_settings.MEDIA_ROOT, "links")
        self.addCleanup(lambda: (
            shutil.rmtree(os.path.dirname(self.score.get_data_file_path()), ignore_errors=True),
            score_models.remove_file_quietly(os.path.join(links, f"{self.code}.json")),
            score_models.remove_file_quietly(os.path.join(links, f"{self.code}.name")),
            score_models.remove_file_quietly(os.path.join(links, "names", "aus-meines-herzens-grunde-bwv-269")),
        ))
        self.client.get(reverse("library-score", args=[self.ENTRY]))

    def test_a_library_score_says_it_is_in_the_library(self):
        response = self.client.post(reverse("score-listing", args=[self.code]), {"listing": "listed"})

        self.assertContains(response, "This score is already in the library")
        self.assertTrue(self.client.get(reverse("score-listing-status", args=[self.code])).json()["from_library"])
        self.assertFalse(self.client.get(reverse("score-listing-status", args=[self.code])).json()["can_change"])

    def test_the_talking_score_has_a_place_for_the_listing(self):
        with patch("talkingscoreslib.HTMLTalkingScoreFormatter._trigger_midi_generation"):
            html = TSScore(id=self.score.id, filename=self.score.filename).html(raise_errors=True)

        self.assertIn('id="listing-status" hidden', html)


class MidiPlayerPageTests(TestCase):
    def test_the_page_offers_a_file_field_and_loads_the_synthesizer(self):
        response = self.client.get(reverse("midi-player"))

        self.assertContains(response, 'id="midi-file"')
        self.assertContains(response, "js/vendor/spessasynth.js")
        self.assertContains(response, "js/midi-player.js")
        self.assertContains(response, "sound/GeneralUserGS.sf3")

    def test_the_site_navigation_links_to_it(self):
        response = self.client.get(reverse("index"))

        self.assertContains(response, f'href="{reverse("midi-player")}"')


class FingeringTests(TestCase):
    """Fingers printed in a score are read on their own line; suggestions fill the rest on keyboard parts."""

    @staticmethod
    def _piano(right_bars, left_bars):
        """A two-stave piano score; each bar is a list of pitch names, a space joining a chord."""
        from music21 import chord, instrument, layout, meter, note, stream
        staves = []
        for bars in (right_bars, left_bars):
            staff = stream.PartStaff()
            staff.insert(0, instrument.Piano())
            for number, items in enumerate(bars, start=1):
                measure = stream.Measure(number=number)
                if number == 1:
                    measure.append(meter.TimeSignature("4/4"))
                length = 4 / len(items)
                for item in items:
                    names = item.split()
                    measure.append(note.Note(names[0], quarterLength=length) if len(names) == 1
                                   else chord.Chord(names, quarterLength=length))
                staff.append(measure)
            staves.append(staff)
        score = stream.Score()
        for staff in staves:
            score.insert(0, staff)
        score.insert(0, layout.StaffGroup(staves, symbol="brace"))
        return score

    def _text(self, score_stream, options):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        temp_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, temp_dir, ignore_errors=True)
        path = os.path.join(temp_dir, "score.musicxml")
        if isinstance(score_stream, str):
            # Raw MusicXML keeps markings music21 would drop when writing a file.
            with open(path, "w") as score_file:
                score_file.write(score_stream)
        else:
            score_stream.write("musicxml", fp=path)
        formatter = HTMLTalkingScoreFormatter(Music21TalkingScore(path), options={"bars_at_a_time": 4, **options})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            return formatter.render_text(), formatter.generateHTML()

    def test_scales_get_the_fingering_pianists_use(self):
        from lib.fingering import plan
        scale = [60, 62, 64, 65, 67, 69, 71, 72]
        fingers = lambda pitches, hand: [f[0] for f in plan([[(p, None)] for p in pitches], hand)]
        self.assertEqual(fingers(scale, "right"), [1, 2, 3, 1, 2, 3, 4, 5])
        self.assertEqual(fingers(scale[::-1], "right"), [5, 4, 3, 2, 1, 3, 2, 1])
        self.assertEqual(fingers([p - 12 for p in scale], "left"), [5, 4, 3, 2, 1, 3, 2, 1])
        self.assertEqual(plan([[(60, None), (64, None), (67, None)]], "right"), [(1, 3, 5)])
        self.assertEqual(plan([[(48, None), (52, None), (55, None)]], "left"), [(5, 3, 1)])

    def test_a_printed_finger_is_kept_and_the_plan_works_around_it(self):
        from lib.fingering import plan
        fingers = [f[0] for f in plan([[(60, 2)], [(62, None)], [(64, None)], [(65, None)]], "right")]
        self.assertEqual(fingers, [2, 3, 4, 5])

    def test_printed_fingers_are_read_on_their_own_line_not_as_articulations(self):
        from music21 import articulations
        score = self._piano([["C4", "D4", "E4", "F4"]], [["C3 E3 G3"]])
        right = score.parts[0].flatten().notes
        for element, finger in zip(right, (1, 2, 3, 1)):
            element.articulations.append(articulations.Fingering(finger))
        text, html = self._text(score, {"fingering": "printed"})
        self.assertIn("Fingering: 1 on C, thumb under on F.", text)
        self.assertIn("Every finger: C 1, D 2, E 3, F 1.", text)
        self.assertNotIn("fingering", text.split(", right hand")[1].split("Fingering:")[0].lower())
        # The left hand prints no fingers, so nothing is said for it.
        self.assertNotIn("Suggested", text)
        self.assertIn('<details class="every-finger">', html)

    def test_suggestions_fill_unfingered_keyboard_parts_and_say_so(self):
        score = self._piano([["C4", "D4", "E4", "F4"], ["G4", "A4", "B4", "C5"]], [["C3 E3 G3"], ["G2 B2 D3"]])
        text, _ = self._text(score, {"fingering": "suggested"})
        self.assertIn("Suggested fingering: 1 on C, thumb under on F.", text)
        self.assertIn("Every finger: C 1, D 2, E 3, F 1.", text)
        self.assertIn("Every finger: G 2, A 3, B 4, C 5.", text)
        self.assertIn("Suggested fingering: 5 3 1 on C E G.", text)
        self.assertIn("Every finger: C 5 with E 3 with G 1.", text)

    def test_fingering_can_be_left_out(self):
        from music21 import articulations
        score = self._piano([["C4", "D4", "E4", "F4"]], [["C3 E3 G3"]])
        score.parts[0].flatten().notes[0].articulations.append(articulations.Fingering(1))
        text, html = self._text(score, {"fingering": "none"})
        self.assertNotIn("inger", text)
        self.assertNotIn("every-finger", html)

    def test_a_change_of_finger_on_a_held_note_is_read_as_both_fingers(self):
        notes = "".join(
            f'<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>1</duration>'
            f'<type>quarter</type>{fingers}</note>'
            for step, fingers in (
                ("C", ""),
                ("D", '<notations><technical><fingering>3</fingering>'
                      '<fingering substitution="yes">1</fingering></technical></notations>'),
                ("E", '<notations><technical><fingering>2</fingering>'
                      '<fingering alternate="yes">4</fingering></technical></notations>'),
                ("F", "")))
        xml = ('<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1"><part-list>'
               '<score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1">'
               '<measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats>'
               '<beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
               f'{notes}</measure></part></score-partwise>')
        text, _ = self._text(xml, {"fingering": "printed"})
        # The alternative fingering printed for E is left out.
        self.assertIn("Every finger: D 3-1, E 2.", text)

    def test_printed_fingers_on_a_violin_are_kept_and_suggestions_fill_the_rest(self):
        from music21 import articulations, instrument, meter, note, stream
        part = stream.Part()
        part.insert(0, instrument.Violin())
        measure = stream.Measure(number=1)
        measure.append(meter.TimeSignature("4/4"))
        for name, finger in (("A4", 0), ("B4", 1), ("C5", 2), ("D5", None)):
            played = note.Note(name, quarterLength=1)
            if finger is not None:
                played.articulations.append(articulations.Fingering(finger))
            measure.append(played)
        part.append(measure)
        score = stream.Score()
        score.append(part)
        text, _ = self._text(score, {"fingering": "printed"})
        self.assertIn("Fingering: A 0, B 1, C 2.", text)
        text, _ = self._text(score, {"fingering": "suggested"})
        self.assertIn("Suggested fingering: first position, on the A string.", text)
        self.assertIn("Every finger: A 0, B 1, C 2, D 3 on A.", text)

    def test_a_part_with_no_fingering_rules_gets_printed_fingers_only(self):
        from music21 import articulations, instrument
        score = self._single_part(instrument.Flute(), ["C5", "D5", "E5", "F5"])
        score.parts[0].flatten().notes[0].articulations.append(articulations.Fingering(1))
        text, html = self._text(score, {"fingering": "suggested"})
        self.assertIn("Fingering: C 1.", text)
        self.assertNotIn("Suggested", text)
        self.assertNotIn("every-finger", html)

    def test_a_key_signature_sharp_is_named_in_the_fingering_line(self):
        from music21 import key
        score = self._piano([["G4", "A4", "B4", "C5"], ["D5", "E5", "F#5", "G5"]], [["G2"], ["G2"]])
        for staff in score.parts:
            staff.getElementsByClass("Measure")[0].insert(0, key.KeySignature(1))
        text, _ = self._text(score, {"fingering": "suggested", "key_signature_accidentals": "printed"})
        self.assertIn("F sharp", text.split("Every finger: D")[1].split("\n")[0])

    @staticmethod
    def _single_part(instrument_object, names):
        from music21 import meter, note, stream
        part = stream.Part()
        part.insert(0, instrument_object)
        measure = stream.Measure(number=1)
        measure.append(meter.TimeSignature("4/4"))
        for name in names:
            measure.append(note.Note(name, quarterLength=4 / len(names)))
        part.append(measure)
        score = stream.Score()
        score.append(part)
        return score

    def test_guitar_parts_get_strings_and_frets(self):
        from music21 import instrument
        score = self._single_part(instrument.AcousticGuitar(), ["C4", "D4", "E4", "F4"])
        text, _ = self._text(score, {"fingering": "suggested"})
        self.assertIn("Suggested fingering: hand at fret 1.", text)
        self.assertIn("Every finger: C string 2 fret 1, D string 2 fret 3, E string 1 open, F string 1 fret 1.", text)

    def test_violin_parts_get_first_position_strings_and_fingers(self):
        from music21 import instrument
        score = self._single_part(instrument.Violin(), ["A4", "B4", "C#5", "E5"])
        text, _ = self._text(score, {"fingering": "suggested"})
        self.assertIn("Suggested fingering: first position, on the A string, to the E string.", text)
        self.assertIn("Every finger: A A string open, B 1 on A, C sharp high 2 on A, E E string open.", text)

    def test_trumpet_parts_get_valves_at_written_pitch(self):
        from music21 import instrument
        # The file holds written pitch for a B flat trumpet, so written C is open.
        score = self._single_part(instrument.Trumpet(), ["C4", "D4", "E4", "F4"])
        text, _ = self._text(score, {"fingering": "suggested"})
        self.assertIn("Suggested fingering: C open, D valves 1 and 3, E valves 1 and 2, F valve 1.", text)

    def test_another_instrument_replaces_printed_fingers_in_every_part(self):
        from music21 import articulations
        score = self._piano([["C4", "D4", "E4", "F4"]], [["C3"]])
        score.parts[0].flatten().notes[0].articulations.append(articulations.Fingering(1))
        text, _ = self._text(score, {"fingering": "printed", "fingering_instrument": "guitar"})
        self.assertIn("Suggested guitar fingering: hand at fret 1.", text)
        self.assertIn("Every finger: C string 2 fret 1,", text)
        self.assertNotIn("Fingering: 1 on C", text)
        self.assertIn("Every finger: C string 5 fret 3.", text.split(", left hand")[1])

    def test_a_part_can_be_fingered_for_the_piano_instead(self):
        from music21 import instrument
        score = self._single_part(instrument.Flute(), ["C5", "D5", "E5", "F5"])
        text, _ = self._text(score, {"fingering": "none"})
        self.assertNotIn("inger", text)
        text, _ = self._text(score, {"fingering": "printed", "fingering_instrument": "piano"})
        self.assertIn("Suggested piano fingering: 1 on C.", text)
        self.assertIn("Every finger: C 1, D 2, E 3, F 4.", text)

    def test_options_store_the_fingering_choice(self):
        self.assertEqual(views_module.clean_fingering("suggested"), "suggested")
        self.assertEqual(views_module.clean_fingering("none"), "none")
        self.assertEqual(views_module.clean_fingering("<script>"), "printed")
        self.assertEqual(views_module.clean_fingering(None), "printed")
        self.assertEqual(views_module.clean_fingering_instrument("violin"), "violin")
        self.assertEqual(views_module.clean_fingering_instrument("tuba"), "score")
        from lib.render_settings import RenderSettings
        # Fingering is read in every style, not only the one the wording options edit.
        self.assertEqual(RenderSettings.from_options({"style": "plain", "fingering": "suggested"}).fingering,
                         "suggested")


class HomepageExampleTests(TestCase):
    """The homepage example reads the opening of Mozart's K. 545 as the engine
    does, names the notes the score holds, and has a short clip to play."""

    def setUp(self):
        from talkingscoresapp import homepage_example
        self.homepage_example = homepage_example
        homepage_example.example.cache_clear()
        self.addCleanup(homepage_example.example.cache_clear)

    def test_the_words_are_what_the_engine_writes_for_those_bars(self):
        from talkingscoreslib import HTMLTalkingScoreFormatter, Music21TalkingScore
        example = self.homepage_example.example()
        score = Music21TalkingScore(self.homepage_example.score_path())
        formatter = HTMLTalkingScoreFormatter(score, options={"style": "standard", "bars_at_a_time": 2})
        formatter.build()
        engine_parts = [part for instrument in formatter.segments[0].instruments for part in instrument.parts]
        self.assertEqual(example["tempo"], "Allegro")
        self.assertEqual([part["name"] for part in example["parts"]], ["Right hand", "Left hand"])
        self.assertEqual(len(example["parts"]), len(engine_parts))
        for shown, written in zip(example["parts"], engine_parts):
            self.assertEqual(shown["name"], score.part_names[written.part_index])
            self.assertEqual([bar["label"] for bar in shown["bars"]], ["Bar 1", "Bar 2"])
            for shown_bar, written_bar in zip(shown["bars"], written.bars):
                lines = written_bar.text_lines()
                self.assertEqual(lines[0], shown_bar["label"])
                expected = ". ".join(line for line in lines[1:] if line and line != "Allegro")
                self.assertEqual(shown_bar["text"], expected)
                self.assertNotIn("Allegro", shown_bar["text"])
        # The tempo word is in the engine's first bar, and shown once above the parts instead.
        self.assertIn("Allegro", engine_parts[0].bars[0].text_lines())
        self.assertTrue(example["parts"][1]["bars"][1]["text"].startswith("Same rhythm as bar 1. Beat 1"))

    def test_the_score_holds_the_notes_the_words_name(self):
        from music21 import converter
        score = converter.parse(self.homepage_example.score_path())

        def bars(part):
            found = []
            for number in (1, 2):
                for element in part.measure(number).flatten().notesAndRests:
                    name = "rest" if element.isRest else element.pitch.nameWithOctave
                    found.append((number, name, float(element.quarterLength)))
            return found

        right, left = score.parts[0], score.parts[1]
        self.assertEqual(bars(right), [
            (1, "C5", 2.0), (1, "E5", 1.0), (1, "G5", 1.0),
            (2, "B4", 1.5), (2, "C5", 0.25), (2, "D5", 0.25), (2, "C5", 1.0), (2, "rest", 1.0),
        ])
        alberti_1 = ["C4", "G4", "E4", "G4"] * 2
        alberti_2 = ["D4", "G4", "F4", "G4", "C4", "G4", "E4", "G4"]
        self.assertEqual(bars(left), [(1, name, 0.5) for name in alberti_1] + [(2, name, 0.5) for name in alberti_2])

    def test_the_notes_are_the_ones_the_words_name(self):
        """Every note in the beat strip and on the keyboard is one the bar's words
        name, with the same octave, length and beat."""
        import re
        example = self.homepage_example.example()
        self.assertEqual(example["tempo_bpm"], 132)
        right, left = example["parts"]
        self.assertEqual(
            [(n["name"], n["midi"], n["onset"], n["duration"], n["rest"]) for n in right["notes"]],
            [("C5", 72, 0.0, 2.0, False), ("E5", 76, 2.0, 1.0, False), ("G5", 79, 3.0, 1.0, False),
             ("B4", 71, 4.0, 1.5, False), ("C5", 72, 5.5, 0.25, False), ("D5", 74, 5.75, 0.25, False),
             ("C5", 72, 6.0, 1.0, False), ("rest", None, 7.0, 1.0, True)])
        self.assertEqual([n["onset"] for n in left["notes"]], [i * 0.5 for i in range(16)])
        self.assertTrue(all(n["duration"] == 0.5 for n in left["notes"]))

        lengths = {"minim": 2.0, "dotted crotchet": 1.5, "crotchet": 1.0, "quaver": 0.5, "semiquaver": 0.25}
        octaves = {"low": 3, "mid": 4, "high": 5}
        token = re.compile(r"Beat (\d)|(dotted crotchet|semiquaver|crotchet|minim|quaver)|\b(low|mid|high)\b|\b(rest)\b|\b([A-G])\b")
        for part in example["parts"]:
            notes = iter(part["notes"])
            beat = length = octave = None
            for bar_number, bar in enumerate(part["bars"], start=1):
                bar_start = (bar_number - 1) * 4
                for match in token.finditer(bar["text"]):
                    if match.group(1):
                        beat = int(match.group(1))
                    elif match.group(2):
                        length = lengths[match.group(2)]
                    elif match.group(3):
                        octave = octaves[match.group(3)]
                    else:
                        note = next(notes)
                        self.assertEqual(note["bar"], bar_number, bar["text"])
                        self.assertEqual(note["duration"], length, bar["text"])
                        self.assertEqual(int(note["onset"] - bar_start) + 1, beat, bar["text"])
                        if match.group(4):
                            self.assertTrue(note["rest"], bar["text"])
                        else:
                            self.assertEqual(note["name"], f"{match.group(5)}{octave}", bar["text"])
            self.assertIsNone(next(notes, None), part["name"])

    def test_the_homepage_example_reads_one_sentence_a_bar(self):
        import re
        content = self.client.get(reverse("index")).content.decode("utf-8")
        example = self.homepage_example.example()
        # Each bar's words are one sentence in one element.
        sentences = [re.sub(r"</?b>", "", found) for found in re.findall(r'<p class="bar-words(?: simile)?">(.*?)</p>', content)]
        self.assertEqual(sentences, [bar["text"] for part in example["parts"] for bar in part["bars"]])
        # Each bar opens on a barline, and each part's last bar ends on a double
        # barline: the excerpt stops before the end of the score, so no final
        # barline. The simile sign is drawn only before a repeated rhythm.
        self.assertEqual(content.count('class="example-bar bar-frame'), 4)
        self.assertEqual(content.count('class="example-bar bar-frame double-end"'), len(example["parts"]))
        self.assertNotIn("bar-frame final", content)
        self.assertEqual(content.count('class="bar-words simile"'),
                         sum("Same rhythm as" in bar["text"] for part in example["parts"] for bar in part["bars"]))
        self.assertIn("Same rhythm as bar 1", content)
        # The rhythm drawings and the keyboard are gone.
        for retired in ('class="beat-strip', 'class="keys-row"', 'class="mk ', 'class="keystrip"'):
            self.assertNotIn(retired, content)
        self.assertIn('data-bpm="132', content)
        # The references open together from one key that script reveals.
        self.assertIn('data-expand-all="#home-references" hidden>Open all</button>', content)
        self.assertIn('id="home-references"', content)
        self.assertIn('js/expand-all.js', content)
        # Without script the clip can still be downloaded.
        self.assertIn('id="example-download"', content)
        # The play key and its status line come before the bars it plays.
        self.assertIn('id="example-status" aria-live="polite"', content)
        self.assertLess(content.index('id="example-status"'), content.index('id="example-play"'))
        self.assertLess(content.index('id="example-play"'), content.index('class="example-parts"'))

    def test_the_clip_is_in_the_tree_and_small(self):
        example = self.homepage_example.example()
        self.assertEqual(example["audio"], "sound/examples/mozart-k545-bars-1-2.mp3")
        path = self.homepage_example.AUDIO_PATH
        self.assertTrue(os.path.isfile(path))
        self.assertLess(os.path.getsize(path), 100 * 1024)

    def test_a_missing_score_leaves_the_example_out(self):
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty, ignore_errors=True)
        with patch("talkingscoresapp.homepage_example.common.getCorpusFilePath", return_value=empty):
            self.assertIsNone(self.homepage_example.example())

    def test_the_homepage_is_given_the_example(self):
        response = self.client.get(reverse("index"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["example"]["entry_id"], "mozart-k545-movement1-exposition")


class UserFacingCopyTests(TestCase):
    """The words a reader sees, and the comments beside them, stay free of the
    tells the copy scanner knows: rationale leaked into the interface, marketing
    register, and comments that cite where an instruction came from."""

    def test_user_facing_copy_and_comments_pass_the_scanner(self):
        scanner = os.path.join(settings.BASE_DIR, "scripts", "check_copy.py")
        result = subprocess.run([sys.executable, scanner], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


CHORD_SYMBOL_SCORE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Melody</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>-4</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <harmony><root><root-step>C</root-step></root><kind text="7">dominant</kind>
        <degree><degree-value>9</degree-value><degree-alter>1</degree-alter><degree-type>alter</degree-type></degree></harmony>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note>
    </measure>
    <measure number="2">
      <harmony><root><root-step>B</root-step><root-alter>-1</root-alter></root><kind>minor-seventh</kind></harmony>
      <note><rest/><duration>2</duration><type>half</type></note>
      <harmony><root><root-step>E</root-step><root-alter>-1</root-alter></root><kind>dominant</kind></harmony>
      <note><rest/><duration>2</duration><type>half</type></note>
    </measure>
  </part>
</score-partwise>
"""


class ChordSymbolTests(TestCase):
    """Lead sheets: chord symbols are read, named with flats and sharps, and never stop a score loading."""

    def _text(self, xml, **options):
        return render_score_text(xml, **options)

    def test_a_ninth_altered_on_a_seventh_chord_loads_as_an_added_ninth(self):
        text = self._text(CHORD_SYMBOL_SCORE, chord_symbol_reading="written", chord_symbols_on_own_line=False)
        self.assertIn("chord symbol C7 add ♯9", text)

    def test_files_music21_reads_as_written_are_not_rewritten(self):
        from talkingscoreslib import parse_score
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "plain.musicxml")
            with open(path, "w", encoding="utf-8") as score_file:
                score_file.write(CHORD_SYMBOL_SCORE.replace("<degree-type>alter</degree-type>", "<degree-type>add</degree-type>"))
            with patch("talkingscoreslib.add_degrees_missing_from_chord") as rewrite:
                parse_score(path)
        rewrite.assert_not_called()

    def test_chord_symbols_are_named_with_flat_and_sharp_signs(self):
        from lib.vocabulary import chord_figure_with_symbols
        self.assertEqual(chord_figure_with_symbols("B-m7"), "B♭m7")
        self.assertEqual(chord_figure_with_symbols("E--7/B-"), "E♭♭7/B♭")
        self.assertEqual(chord_figure_with_symbols("C7 add #9"), "C7 add ♯9")
        self.assertEqual(chord_figure_with_symbols("F#m7b5"), "F♯m7b5")

    def test_a_bar_of_rests_under_chord_symbols_reads_the_chords(self):
        text = self._text(CHORD_SYMBOL_SCORE, chord_symbol_reading="written", chord_symbols_on_own_line=False)
        self.assertIn("Beat 1 chord symbol B♭m7, minim rest, Beat 3 chord symbol E♭7, minim rest", text)
        self.assertNotIn("Rests for the whole bar", text)

    def test_chord_symbols_are_named_in_words_on_a_line_above_the_part(self):
        text = self._text(CHORD_SYMBOL_SCORE)
        self.assertIn("Melody, chord symbols\nBar 1\nBeat 1 C seventh add sharp ninth\n"
                      "Bar 2\nBeat 1 B flat minor seventh, Beat 3 E flat seventh\nMelody\n", text)
        # With the chords on their own line, the melody's bar of rests is read as one.
        self.assertIn("Melody\nBar 1\nBeat 1 semibreve high C\nBar 2\nRests for the whole bar", text)
        # The heading names the line; no chord inside it is announced as a chord symbol.
        readings = text.replace("Melody, chord symbols\n", "")
        self.assertNotIn("chord symbol", readings)

    def test_the_notes_reading_spells_out_each_chord_from_the_bass_up(self):
        text = self._text(PIANO_VOICES_SCORE, chord_symbol_reading="notes")
        self.assertIn("Beat 1 C major, notes C, E and G, "
                      "Beat 3 B flat seventh over D, notes D, F, A flat and B flat", text)

    def test_symbols_on_either_staff_are_read_once_above_both_hands(self):
        text = self._text(PIANO_VOICES_SCORE)
        self.assertIn("Piano, chord symbols\nBar 1\nBeat 1 C major, Beat 3 B flat seventh over D\n"
                      "Piano, right hand\n", text)
        hands = text.split("Piano, right hand", 1)[1]
        self.assertNotIn("C major", hands)
        self.assertNotIn("seventh", hands)
        self.assertEqual(text.count("B flat seventh over D"), 1)

    def test_symbols_can_stay_among_the_notes_of_the_staff_they_are_written_on(self):
        text = self._text(PIANO_VOICES_SCORE, chord_symbols_on_own_line=False)
        self.assertNotIn("Chord symbols", text)
        self.assertIn("Beat 1 chord symbol C major, minim high E", text)
        self.assertIn("Beat 1 chord symbol C major, semibreve low C", text)

    def test_symbols_are_left_out_when_the_reader_turns_them_off(self):
        text = self._text(PIANO_VOICES_SCORE, chord_symbols=False)
        self.assertNotIn("Chord symbols", text)
        self.assertNotIn("B flat seventh", text)

    def test_chord_names_read_slash_basses_and_altered_and_missing_degrees(self):
        from lib.events import TSChordSymbol
        from lib.render_settings import RenderSettings
        from lib.vocabulary import Vocabulary
        words = Vocabulary(RenderSettings())
        half_diminished = TSChordSymbol("Cm7b5", root=("C", 0), chord_kind="minor-seventh",
                                        modifications=[("alter", 5, -1)])
        self.assertEqual(words.chord_name(half_diminished), "C minor seventh flat fifth")
        no_third = TSChordSymbol("F#7omit3/A#", root=("F", 1), bass=("A", 1), chord_kind="dominant-seventh",
                                 modifications=[("subtract", 3, 0)])
        self.assertEqual(words.chord_name(no_third), "F sharp seventh no third over A sharp")
        symbols = Vocabulary(RenderSettings(accidental_style="symbols"))
        self.assertEqual(symbols.chord_name(no_third), "F♯ seventh no third over A♯")
        self.assertEqual(words.chord_symbol(TSChordSymbol("N.C.", no_chord=True), on_own_line=True), "no chord")


class SeparateVoicesTests(TestCase):
    """A stave holding two voices is read one voice at a time, so each line can be followed through the bar."""

    def test_each_voice_is_read_through_the_bar_on_its_own_line(self):
        text = render_score_text(PIANO_VOICES_SCORE)
        self.assertIn("Piano, right hand\nBar 1\n"
                      "Voice 1: Beat 1 minim high E slur starts, Beat 3 D slur ends\n"
                      "Voice 2: Beat 1 crotchet mid G, Beat 2 A, Beat 3 minim F\n", text)
        # A stave with one voice reads without a voice label.
        self.assertIn("Piano, left hand\nBar 1\nBeat 1 semibreve low C", text)

    def test_voices_can_be_read_together_moment_by_moment(self):
        text = render_score_text(PIANO_VOICES_SCORE, separate_voices=False)
        self.assertNotIn("Voice 1", text)
        self.assertIn("Beat 1 minim high E slur starts together with crotchet mid G, Beat 2 A", text)

    def test_hidden_rests_are_skipped_and_stave_marks_go_with_the_first_voice(self):
        text = render_score_text(TWO_VOICES_WITH_HIDDEN_REST_SCORE)
        self.assertIn("Voice 1: Beat 1 forte, semibreve high C\n"
                      "Voice 2: Beat 3 minim mid E\n", text)
        self.assertNotIn("rest", text)

    def test_the_page_labels_each_voice_above_its_beats(self):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "voices.musicxml")
            with open(path, "w", encoding="utf-8") as score_file:
                score_file.write(PIANO_VOICES_SCORE)
            formatter = HTMLTalkingScoreFormatter(Music21TalkingScore(path), options={"style": "standard"})
            with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
                html = formatter.generateHTML(web_path="/midis/x/y")
        self.assertRegex(html, r'<p class="voice">Voice 1</p>\s*<ul class="beats">\s*<li><b>Beat 1</b>')
        self.assertIn('<p class="voice">Voice 2</p>', html)
        self.assertIn('<h4 class="label">Piano, chord symbols</h4>', html)


def render_score_text(xml, **options):
    from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
    with tempfile.TemporaryDirectory() as temp_dir:
        path = os.path.join(temp_dir, "score.musicxml")
        with open(path, "w", encoding="utf-8") as score_file:
            score_file.write(xml)
        formatter = HTMLTalkingScoreFormatter(Music21TalkingScore(path), options={"style": "standard", **options})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            return formatter.render_text()


# Right hand: two voices under C and B flat 7 over D, the upper one slurred. Left hand: one voice,
# under a C major symbol the file repeats on the lower staff.
PIANO_VOICES_SCORE = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
        <staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
      <harmony><root><root-step>C</root-step></root><kind>major</kind><staff>1</staff></harmony>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><staff>1</staff><notations><slur type="start" number="1"/></notations></note>
      <harmony><root><root-step>B</root-step><root-alter>-1</root-alter></root><kind>dominant</kind><bass><bass-step>D</bass-step></bass><staff>1</staff></harmony>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><staff>1</staff><notations><slur type="stop" number="1"/></notations></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>2</voice><type>quarter</type><staff>1</staff></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>1</duration><voice>2</voice><type>quarter</type><staff>1</staff></note>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>2</duration><voice>2</voice><type>half</type><staff>1</staff></note>
      <backup><duration>4</duration></backup>
      <harmony><root><root-step>C</root-step></root><kind>major</kind><staff>2</staff></harmony>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>5</voice><type>whole</type><staff>2</staff></note>
    </measure>
  </part>
</score-partwise>
"""

TWO_VOICES_WITH_HIDDEN_REST_SCORE = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef></attributes>
      <direction placement="below"><direction-type><dynamics><f/></dynamics></direction-type></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
      <backup><duration>4</duration></backup>
      <note print-object="no"><rest/><duration>2</duration><voice>2</voice><type>half</type></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>2</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>
"""


READER_FIXTURE = os.path.join(settings.BASE_DIR, "test_scores", "G1A1-flute-part.xml")
PNG_PAGE = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def stand_in_reader_command(source):
    """A reader command that copies a MusicXML file into its work folder, as a real reader writes its output."""
    script = "import shutil, sys; shutil.copyfile(sys.argv[1], sys.argv[2] + '/read.musicxml')"
    return [sys.executable, "-c", script, source, "{workdir}"]


class ImageReadingTests(TestCase):
    """A PDF or photo of printed music is read into a score by a reader program."""

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        patcher = patch("talkingscoresapp.reading.MEDIA_ROOT", self.media)
        patcher.start()
        self.addCleanup(patcher.stop)
        original = TSScore.get_data_file_path
        media = self.media

        def data_path_in_temp_media(score, root=None):
            return original(score, root=media)

        patcher = patch.object(TSScore, "get_data_file_path", data_path_in_temp_media)
        patcher.start()
        self.addCleanup(patcher.stop)

    def reader_settings(self, command=None, **overrides):
        values = {"SCORE_READER_COMMAND": command or stand_in_reader_command(READER_FIXTURE),
                  "SCORE_READER_OUTPUT": "*.musicxml", "SCORE_READER_TIMEOUT": 60,
                  "SCORE_READER_CONCURRENCY": 1}
        values.update(overrides)
        return override_settings(**values)

    def run_reading(self, page_reading):
        threads = []

        def capture(*args, **kwargs):
            thread = REAL_THREAD(*args, **kwargs)
            threads.append(thread)
            return thread

        with patch("talkingscoresapp.reading.threading.Thread", side_effect=capture):
            started = page_reading.start()
        for thread in threads:
            thread.join(timeout=60)
        return started

    def test_without_a_reader_the_form_takes_musicxml_only(self):
        from talkingscoresapp.views import MusicXMLSubmissionForm
        with override_settings(SCORE_READER_COMMAND=[]):
            form = MusicXMLSubmissionForm(files={"filename": SimpleUploadedFile("page.png", PNG_PAGE)})
            self.assertFalse(form.is_valid())
            self.assertIn("Choose a MusicXML file.", form.errors["filename"][0])
            page = self.client.get(reverse("index")).content.decode()
        self.assertIn('accept=".xml,.musicxml,.mxl"', page)
        self.assertNotIn("a PDF or photo of printed music", page)

    def test_with_a_reader_the_form_takes_pdfs_and_photos(self):
        from talkingscoresapp.views import MusicXMLSubmissionForm
        with self.reader_settings():
            for name, content in (("page.png", PNG_PAGE), ("page.jpg", b"\xff\xd8\xff\xe0rest"),
                                  ("page.pdf", b"%PDF-1.7\nrest")):
                form = MusicXMLSubmissionForm(files={"filename": SimpleUploadedFile(name, content)})
                self.assertTrue(form.is_valid(), (name, form.errors))
            page = self.client.get(reverse("index")).content.decode()
        self.assertIn('accept=".xml,.musicxml,.mxl,.pdf,.png,.jpg,.jpeg"', page)
        self.assertIn("a PDF or photo of printed music", page)

    def test_a_file_whose_bytes_do_not_match_its_name_is_refused(self):
        from talkingscoresapp.views import MusicXMLSubmissionForm
        with self.reader_settings():
            form = MusicXMLSubmissionForm(files={"filename": SimpleUploadedFile("page.pdf", b"<html>")})
            self.assertFalse(form.is_valid())
        self.assertIn("could not be opened as a PDF or photo", form.errors["filename"][0])

    @patch("talkingscoresapp.reading.MAX_UPLOADED_PAGE_BYTES", 10)
    def test_a_page_over_the_size_limit_is_refused(self):
        from talkingscoresapp.views import MusicXMLSubmissionForm
        with self.reader_settings():
            form = MusicXMLSubmissionForm(files={"filename": SimpleUploadedFile("page.png", PNG_PAGE)})
            self.assertFalse(form.is_valid())
        self.assertIn("smaller than 20 MB", form.errors["filename"][0])

    def test_an_uploaded_photo_goes_to_the_reading_page(self):
        with self.reader_settings(), patch("talkingscoresapp.reading.ImageReading.start") as start:
            response = self.client.post(reverse("index"), {"filename": SimpleUploadedFile("Minuet.png", PNG_PAGE)})
        reading_id = response.url.rstrip("/").split("/")[-1]
        self.assertEqual(response.url, reverse("reading", args=[reading_id]))
        start.assert_called_once()
        page = self.client.get(response.url).content.decode()
        self.assertIn("Reading the printed music", page)
        self.assertIn("Minuet", page)
        from talkingscoresapp.reading import READING_MESSAGE
        self.assertIn(f'role="status">{READING_MESSAGE}</p>', page)

    def test_a_read_page_becomes_a_score_marked_as_read_from_an_image(self):
        from talkingscoresapp.reading import ImageReading
        with self.reader_settings():
            page_reading = ImageReading.from_uploaded_file(SimpleUploadedFile("Flute part.png", PNG_PAGE))
            self.assertTrue(self.run_reading(page_reading))
            status = self.client.get(reverse("reading-status", args=[page_reading.id])).json()

        self.assertEqual(status["status"], "complete")
        score = TSScore(id=page_reading.status()["score_id"], filename=page_reading.status()["score_filename"])
        self.assertEqual(score.filename, "Flute part.musicxml")
        self.assertTrue(score.read_from_image())
        self.assertEqual(status["score_url"], reverse("score", args=[score.id, score.filename]))
        self.assertFalse(page_reading.is_running())

    def test_reading_the_same_page_again_does_not_run_the_reader_twice(self):
        from talkingscoresapp.reading import ImageReading
        with self.reader_settings():
            page_reading = ImageReading.from_uploaded_file(SimpleUploadedFile("page.png", PNG_PAGE))
            self.run_reading(page_reading)
            again = ImageReading.from_uploaded_file(SimpleUploadedFile("page.png", PNG_PAGE))
            self.assertEqual(again.id, page_reading.id)
            self.assertFalse(self.run_reading(again))

    def test_a_reader_that_fails_leads_back_to_the_upload_page(self):
        from talkingscoresapp.reading import ImageReading, READ_FAILED_MESSAGE
        with self.reader_settings(command=[sys.executable, "-c", "raise SystemExit(2)"]):
            page_reading = ImageReading.from_uploaded_file(SimpleUploadedFile("page.png", PNG_PAGE))
            self.run_reading(page_reading)
            status = self.client.get(reverse("reading-status", args=[page_reading.id])).json()
        self.assertEqual(status, {"status": "failed", "message": READ_FAILED_MESSAGE, "next_url": reverse("index")})

    def test_a_reader_that_writes_nothing_counts_as_failed(self):
        from talkingscoresapp.reading import ImageReading
        with self.reader_settings(command=[sys.executable, "-c", "pass"]):
            page_reading = ImageReading.from_uploaded_file(SimpleUploadedFile("page.png", PNG_PAGE))
            self.run_reading(page_reading)
        self.assertEqual(page_reading.status()["status"], "failed")

    def test_a_reading_that_died_with_the_server_is_started_again(self):
        from talkingscoresapp.reading import ImageReading
        with self.reader_settings():
            page_reading = ImageReading.from_uploaded_file(SimpleUploadedFile("page.png", PNG_PAGE))
            with patch("talkingscoresapp.reading.ImageReading.start") as start:
                status = self.client.get(reverse("reading-status", args=[page_reading.id])).json()
        self.assertEqual(status["status"], "reading")
        start.assert_called_once()

    def test_an_unknown_reading_is_not_found(self):
        response = self.client.get(reverse("reading-status", args=[VALID_ID]))
        self.assertEqual(response.status_code, 404)

    def test_the_score_page_says_it_was_read_from_an_image(self):
        env = reader_environment(autoescape=False)
        template = env.get_template("talkingscore.html")
        marked = template.render(reader_context(read_from_image=True))
        plain = template.render(reader_context())
        self.assertIn("Read from a picture of the printed music.", marked)
        self.assertNotIn("read-from-image", plain)

    def test_cleanup_removes_old_uploaded_pages(self):
        old_reading = os.path.join(self.media, "readings", VALID_ID)
        os.makedirs(old_reading)
        page = os.path.join(old_reading, "page.png")
        with open(page, "wb") as handle:
            handle.write(PNG_PAGE)
        old_time = time.time() - (40 * 24 * 60 * 60)
        os.utime(page, (old_time, old_time))
        with patch.object(cleanup_media, "MEDIA_ROOT", self.media):
            call_command("cleanup_media", "--older-than-days", "30", stdout=StringIO())
        self.assertFalse(os.path.exists(old_reading))


class ServerLimitsTests(TestCase):
    """Generation is capped per process, downloads are kept, and the disk is pruned on a schedule."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _stored_score(self):
        folder = os.path.join(self.root, VALID_ID)
        os.makedirs(folder)
        with open(os.path.join(folder, "score.musicxml"), "w") as score_file:
            score_file.write("<score-partwise/>")
        score = TSScore(id=VALID_ID, filename="score.musicxml")
        return score, os.path.join(folder, "score.musicxml")

    def test_only_the_set_number_of_scores_are_written_at_once(self):
        score, data_path = self._stored_score()
        running = []
        most = []
        guard = threading.Lock()
        real_slots = score_models.generation_slots
        arrived = []
        all_arrived = threading.Event()
        all_rendering = threading.Event()

        def slots():
            # Every thread reaches the slot before the first render returns, so a
            # cap that let more than one through would show as an overlap.
            with guard:
                arrived.append(1)
                if len(arrived) == 3:
                    all_arrived.set()
            return real_slots()

        def render(*args, **kwargs):
            with guard:
                running.append(1)
                most.append(len(running))
                first = len(most) == 1
                if len(running) == 3:
                    all_rendering.set()
            if first:
                all_arrived.wait(10)
                all_rendering.wait(0.5)
            with guard:
                running.pop()
            return "<html></html>"

        with override_settings(SCORE_GENERATION_CONCURRENCY=1), \
                patch.object(score_models, "_generation_slots", None), \
                patch.object(score_models, "generation_slots", side_effect=slots), \
                patch.object(score_models, "MEDIA_ROOT", self.root), \
                patch.object(TSScore, "get_data_file_path", return_value=data_path), \
                patch.object(TSScore, "_render_html", side_effect=render):
            threads = [threading.Thread(target=score._generate_html, args=(None, False, None)) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(most), 3)
        self.assertEqual(max(most), 1)

    def test_a_second_web_page_download_reuses_the_first(self):
        score, data_path = self._stored_score()
        with patch.object(score_models, "MEDIA_ROOT", self.root), \
                patch.object(TSScore, "get_data_file_path", return_value=data_path), \
                patch.object(score_models, "Music21TalkingScore"), \
                patch.object(score_models, "HTMLTalkingScoreFormatter") as formatter:
            formatter.return_value.generateHTML.return_value = "<html>dark</html>"
            first = score.html(export_theme="dark", export_mode=True, raise_errors=True)
            second = score.html(export_theme="dark", export_mode=True, raise_errors=True)
        self.assertEqual((first, second), ("<html>dark</html>", "<html>dark</html>"))
        self.assertEqual(formatter.return_value.generateHTML.call_count, 1)
        self.assertTrue(os.path.exists(f"{data_path}.p{score_models.PAGE_FORMAT}.export-dark.html"))

    def test_the_least_recently_played_midi_files_go_first(self):
        from lib.midiHandler import prune_midi_files
        for index in range(5):
            path = os.path.join(self.root, f"score.musicxmlp2b{index}e{index}.mid")
            open(path, "w").close()
            os.utime(path, (1000 + index, 1000 + index))
        prune_midi_files(self.root, keep=3)
        self.assertEqual(sorted(os.listdir(self.root)),
                         [f"score.musicxmlp2b{index}e{index}.mid" for index in (2, 3, 4)])

    def test_cleanup_forgets_uploads_that_are_gone_and_keeps_the_rest(self):
        from talkingscoresapp import sharing
        links = os.path.join(self.root, "links")
        os.makedirs(os.path.join(links, "names"))
        stored = "b" * 64
        os.makedirs(os.path.join(self.root, stored))
        for score_id, source in (("a" * 64, None), (stored, None), ("c" * 64, {"url": "https://example.com/s.xml"})):
            code = score_id[:10]
            with open(os.path.join(links, f"{code}.json"), "w") as record:
                json.dump({"id": score_id, "filename": "s.musicxml", "source": source, "options": {}}, record)
            with open(os.path.join(links, f"{code}.name"), "w") as name_file:
                name_file.write(f"name-{score_id[0]}")
            with open(os.path.join(links, "names", f"name-{score_id[0]}"), "w") as name_file:
                name_file.write(code)
        self.assertEqual(sharing.forget_abandoned(self.root), ["a" * 10])
        self.assertEqual(sorted(os.listdir(os.path.join(links, "names"))), ["name-b", "name-c"])
        self.assertFalse(os.path.exists(os.path.join(links, "a" * 10 + ".json")))

    def test_cleanup_removes_old_files_from_the_music21_cache(self):
        cache = os.path.join(self.root, "music21")
        os.makedirs(cache)
        old, new = os.path.join(cache, "old.p.gz"), os.path.join(cache, "new.p.gz")
        for path in (old, new):
            open(path, "w").close()
        stale = time.time() - 40 * 24 * 60 * 60
        os.utime(old, (stale, stale))
        with patch.object(cleanup_media, "MEDIA_ROOT", self.root):
            call_command("cleanup_media", "--older-than-days", "30", stdout=StringIO())
        self.assertEqual(os.listdir(cache), ["new.p.gz"])

    def test_the_schedule_runs_the_cleanup_once_a_day(self):
        from talkingscoresapp import housekeeping
        with override_settings(MEDIA_ROOT=self.root), \
                patch.object(housekeeping, "call_command") as command:
            self.assertTrue(housekeeping.run_if_due(24, now=100000))
            self.assertFalse(housekeeping.run_if_due(24, now=100000 + 3600))
            self.assertTrue(housekeeping.run_if_due(24, now=100000 + 25 * 3600))
        self.assertEqual([call.args[0] for call in command.call_args_list],
                         ["cleanup_media", "cleanup_midi"] * 2)


class TwoHandPianoScoreTests(TestCase):
    """Hairpins, part names and the reader page controls on a two-hand piano score."""

    FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "test_scores", "macdowell-to-a-wild-rose.xml")

    def _formatter(self):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        return HTMLTalkingScoreFormatter(Music21TalkingScore(self.FIXTURE), options={"bars_at_a_time": 2})

    def _text(self):
        from talkingscoreslib import HTMLTalkingScoreFormatter
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            return self._formatter().render_text()

    def test_a_hairpin_across_voices_starts_before_it_ends(self):
        bar_3 = self._text().split("\nBar 3\n", 1)[1].split("\n", 1)[0]
        self.assertLess(bar_3.index("crescendo starts"), bar_3.index("crescendo ends"))
        self.assertTrue(bar_3.startswith("Voice 1: Beat 1 crescendo starts"))
        self.assertTrue(bar_3.endswith("crescendo ends"))

    def test_a_part_named_by_its_id_takes_its_instrument_name(self):
        text = self._text()
        self.assertIn("Instruments: Piano\n", text)
        self.assertIn("\nPiano, right hand\n", text)
        self.assertNotIn("P1", text)

    def test_parts_within_a_bar_are_headings_and_ranges_can_be_played(self):
        from talkingscoreslib import HTMLTalkingScoreFormatter
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            html = self._formatter().generateHTML(web_path="/midis/x/y.musicxml")
        self.assertIn('<h4 class="label">Piano, left hand</h4>', html)
        self.assertIn('<option value="0">The whole score</option>', html)
        self.assertIn('id="range-start"', html)
        self.assertIn('id="play-range"', html)

    def test_a_downloaded_page_offers_no_range_playback(self):
        from talkingscoreslib import HTMLTalkingScoreFormatter
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            html = self._formatter().generateHTML()
        self.assertNotIn('id="play-range"', html)


class BrailleTests(TestCase):
    """Braille text follows Unified English Braille; braille music follows the Music Braille Code."""

    def test_capitals_numbers_and_quotation_marks_follow_ueb(self):
        from lib.braille import encode_word
        self.assertEqual(encode_word("MIDI"), ",,midi")
        self.assertEqual(encode_word("C-D"), ",c-,d")
        self.assertEqual(encode_word("1.5"), "#a4e")
        self.assertEqual(encode_word("1,000"), "#a1jjj")
        self.assertEqual(encode_word("2ch"), "#b;ch")
        self.assertEqual(encode_word("3D"), "#c,d")
        self.assertEqual(encode_word("“hi”"), "8hi0")
        self.assertEqual(encode_word('"hi"'), ",7hi,7")

    def test_braille_display_dots_follow_the_value(self):
        from lib.render_settings import RenderSettings
        from lib.vocabulary import Vocabulary
        vocabulary = Vocabulary(RenderSettings.for_style("braille40"))
        dotted_semiquaver = Mock(duration_type="16th", dots=1)
        demisemiquaver = Mock(duration_type="32nd", dots=0)
        self.assertEqual(vocabulary.duration(dotted_semiquaver), "sqd")
        self.assertEqual(vocabulary.duration(demisemiquaver), "dsq")

    def _braille_music(self, name):
        from lib.braille_music import score_to_braille_music
        from talkingscoreslib import parse_score
        return score_to_braille_music(parse_score(os.path.join(settings.BASE_DIR, "test_scores", name)),
                                      title="Title")

    def test_braille_music_keeps_to_40_cells_and_25_lines(self):
        brf = self._braille_music("macdowell-to-a-wild-rose.xml")
        for page in brf.split("\f"):
            lines = page.split("\r\n")[:-1]
            self.assertLessEqual(len(lines), 25)
            self.assertTrue(all(len(line) <= 40 for line in lines))
        self.assertTrue(all(32 <= ord(c) < 96 or c in "\r\n\f" or c.islower() for c in brf))

    def test_braille_music_reads_notes_repeats_and_the_metronome_mark(self):
        brf = self._braille_music("G1A1-flute-part.xml")
        lines = brf.split("\r\n")
        self.assertEqual(lines[0], ",title")
        # Crotchet = 126 and 3/4 in the heading, as music21 writes a mark at the start.
        self.assertEqual(lines[2].split(), ["?7#abf", "#c4"])
        # Bar 1: mf, G5 minim, then E and C quavers slurred; bar 2: F, D, B crotchets slurred.
        self.assertTrue(lines[3].startswith("#a >allegretto>mf.rfcd ]c:cw"))
        self.assertIn("<7", brf)    # a forward repeat sign, dots 126 2356
        self.assertNotIn(">q>", brf)  # the music-font crotchet is not read as the letter q

    def test_braille_music_sets_keyboard_parts_bar_over_bar(self):
        lines = self._braille_music("macdowell-to-a-wild-rose.xml").split("\r\n")
        right = [line for line in lines if ".>" in line[:6]]
        left = [line for line in lines if "_>" in line[:6]]
        self.assertTrue(right)
        self.assertEqual(len(right), len(left))

    def test_braille_music_names_a_part_it_cannot_write(self):
        brf = self._braille_music("Paganini - Le Streghe mvt 2.xml")
        self.assertIn(",violin", brf)
        self.assertIn(",piano", brf)

    def test_percussion_alone_has_no_braille_music(self):
        from lib.braille_music import BrailleMusicError
        with self.assertRaises(BrailleMusicError):
            self._braille_music("drum-kit.musicxml")

    def test_braille_music_download_serves_brf(self):
        with patch.object(TSScore, "state", return_value=score_models.TSScoreState.PROCESSED), \
                patch.object(TSScore, "export_braille_music", return_value="#a .y\r\n"):
            response = self.client.get(f"/download/braille-music/{VALID_ID}/score.musicxml")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/x-brf")
        self.assertIn('filename="score-braille-music.brf"', response["Content-Disposition"])
        self.assertEqual(response.content, b"#a .y\r\n")

    def test_braille_music_is_written_once_per_score_file(self):
        source = os.path.join(settings.BASE_DIR, "test_scores", "split-bar.musicxml")
        with tempfile.TemporaryDirectory() as temp_dir:
            data_path = os.path.join(temp_dir, "score.musicxml")
            shutil.copy(source, data_path)
            score = TSScore(id=VALID_ID, filename="score.musicxml")
            with patch.object(score, "get_data_file_path", return_value=data_path):
                first = score.export_braille_music()
                with patch.object(score_models, "score_to_braille_music") as transcribe:
                    self.assertEqual(score.export_braille_music(), first)
                transcribe.assert_not_called()
        self.assertIn(",split bar", first)


class ScorePageDeliveryTests(TestCase):
    """The score page is compressed on request and names static files by their hashed URLs."""

    PAGE = ('<!DOCTYPE html>\n<html lang="en-GB"><head>'
            '<link href="/static/css/score.css" rel="stylesheet">'
            '<script src="/static/js/score.js"></script>'
            '<script type="application/json" id="score-data">'
            '{"sounds": {"bank": "/static/sound/GeneralUserGS.sf3"}}</script>'
            '</head><body>' + "<p>Bar 1</p>" * 200 + '<p>"/static/css/score.css"</p></body></html>')

    def setUp(self):
        views_module.hashed_static_urls.cache_clear()
        self.addCleanup(views_module.hashed_static_urls.cache_clear)

    def _serve(self, **headers):
        request = RequestFactory().get("/score/x/y.musicxml", **headers)
        with patch("talkingscoresapp.views.TSScore") as score_class:
            score_class.return_value.state.return_value = None
            score_class.return_value.html.return_value = self.PAGE
            return views_module.score(request, VALID_ID, "y.musicxml")

    def test_the_page_is_compressed_when_the_browser_asks(self):
        import gzip
        compressed = self._serve(HTTP_ACCEPT_ENCODING="gzip, br")
        self.assertEqual(compressed["Content-Encoding"], "gzip")
        self.assertIn("Accept-Encoding", compressed["Vary"])
        self.assertEqual(gzip.decompress(compressed.content).decode(), self.PAGE)
        self.assertLess(len(compressed.content), len(self.PAGE) // 4)
        self.assertFalse(self._serve().has_header("Content-Encoding"))

    def test_static_urls_stay_plain_without_a_manifest(self):
        with tempfile.TemporaryDirectory() as static_root, self.settings(STATIC_ROOT=static_root):
            self.assertEqual(self._serve().content.decode(), self.PAGE)

    def test_static_urls_are_hashed_in_the_head_when_a_manifest_exists(self):
        manifest = {"paths": {"css/score.css": "css/score.0123456789ab.css",
                              "sound/GeneralUserGS.sf3": "sound/GeneralUserGS.0123456789ab.sf3"},
                    "version": "1.1"}
        with tempfile.TemporaryDirectory() as static_root:
            with open(os.path.join(static_root, "staticfiles.json"), "w") as manifest_file:
                json.dump(manifest, manifest_file)
            with self.settings(STATIC_ROOT=static_root):
                html = self._serve().content.decode()
        head, body = html.split("</head>")
        self.assertIn('href="/static/css/score.0123456789ab.css"', head)
        self.assertIn('"bank": "/static/sound/GeneralUserGS.0123456789ab.sf3"', head)
        # A file missing from the manifest keeps its plain URL.
        self.assertIn('src="/static/js/score.js"', head)
        self.assertIn('"/static/css/score.css"', body)

    def test_every_static_file_the_page_names_in_its_head_is_hashed(self):
        import re
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        formatter = HTMLTalkingScoreFormatter(
            Music21TalkingScore(os.path.join(os.getcwd(), "test_scores", "split-bar.musicxml")))
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            head = formatter.generateHTML(web_path="/midis/x/y").split("</head>")[0]
        # A file fetched by its plain URL is fetched again by the hashed one the
        # stylesheet names, and is not kept for a year.
        named = set(re.findall(r'"/static/([^"]+\.[^"]+)"', head))
        self.assertIn("css/site.css", named)
        self.assertEqual(named - set(views_module.SCORE_PAGE_STATIC_FILES), set())

    def test_templates_fall_back_to_plain_urls_without_a_manifest(self):
        from django.templatetags.static import static
        with tempfile.TemporaryDirectory() as static_root, self.settings(STATIC_ROOT=static_root):
            self.assertEqual(static("css/site.css"), "/static/css/site.css")


class HairpinAndSlurPlacementTests(TestCase):
    """Hairpins and slurs are placed from the note's own bar, whichever stream last reached it."""

    def _text(self, name):
        from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter
        formatter = HTMLTalkingScoreFormatter(
            Music21TalkingScore(os.path.join(os.getcwd(), "test_scores", name)), options={"style": "standard"})
        with patch.object(HTMLTalkingScoreFormatter, "_trigger_midi_generation"):
            formatter.generateHTML(web_path="/midis/x/y")
        return formatter.render_text()

    def test_a_hairpin_is_read_at_the_beat_of_its_first_note(self):
        text = self._text("macdowell-to-a-wild-rose.xml")
        self.assertIn("Beat 1 mezzopiano, diminuendo starts, dotted crotchet high E", text)

    def test_no_event_is_read_past_the_last_beat_of_its_bar(self):
        for name in ("macdowell-to-a-wild-rose.xml", "G1A1-flute-part.xml", "Paganini - Le Streghe mvt 2.xml"):
            beats = [int(beat) for beat in re.findall(r"Beat (\d+)", self._text(name))]
            self.assertLessEqual(max(beats), 12, name)

    def test_slurs_are_read_in_every_group_not_only_the_first(self):
        text = self._text("G1A1-flute-part.xml")
        self.assertIn("Beat 1 crotchet high F slur starts, Beat 2 D, Beat 3 mid B slur ends", text)


class SavedPageFreshnessTests(TestCase):
    def test_a_saved_page_older_than_the_page_template_is_made_again(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        data_path = os.path.join(folder, "score.musicxml")
        html_path = os.path.join(folder, "score.html")
        template = os.path.join(folder, "talkingscore.html")
        for path in (data_path, html_path, template):
            with open(path, "w") as handle:
                handle.write("x")
        os.utime(data_path, (100, 100))
        os.utime(html_path, (200, 200))
        score = TSScore.__new__(TSScore)
        with patch.object(score_models, "PAGE_TEMPLATE_PATHS", [template]):
            os.utime(template, (150, 150))
            self.assertTrue(score._is_html_cache_fresh(html_path, data_path))
            os.utime(template, (300, 300))
            self.assertFalse(score._is_html_cache_fresh(html_path, data_path))
