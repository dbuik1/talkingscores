"""Cleanup, the cleanup schedule, the MIDI file limit, who may list a score, and the test media folder."""

import fcntl
import json
import os
import re
import time
from io import StringIO
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from talkingscores import settings as score_settings
from talkingscoresapp import housekeeping, library, sharing
from talkingscoresapp import tests as main_tests
from talkingscoresapp import views as views_module
from talkingscoresapp.testing import REAL_MEDIA_ROOT, MediaRootMixin, isolated_media, use_isolated_media

use_isolated_media(globals())

OLD = time.time() - 40 * 24 * 60 * 60


def write_file(path, text="x", mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def tree(root):
    """Every path under root, with its size and modification time."""
    found = {}
    for folder, _folders, files in os.walk(root):
        for name in files:
            path = os.path.join(folder, name)
            found[os.path.relpath(path, root)] = (os.path.getsize(path), os.path.getmtime(path))
    return found


class CleanupDryRunTests(MediaRootMixin, TestCase):
    """A dry run reports every kind of file cleanup would remove and removes none of them."""

    def setUp(self):
        self.root = self.media_root
        old_score = "a" * 64
        old_reading = "c" * 64
        write_file(os.path.join(self.root, old_score, "score.musicxml"), mtime=OLD)
        write_file(os.path.join(self.root, "readings", old_reading, "page.pdf"), mtime=OLD)
        # An upload whose folder is gone leaves its record, its name and the name's file.
        gone = "d" * 64
        links = os.path.join(self.root, "links")
        write_file(os.path.join(links, f"{gone[:10]}.json"),
                   json.dumps({"id": gone, "filename": "s.musicxml", "source": None, "options": {}}))
        write_file(os.path.join(links, f"{gone[:10]}.name"), "quiet-oboe-minuet-123")
        write_file(os.path.join(links, "names", "quiet-oboe-minuet-123"), gone[:10])
        write_file(os.path.join(self.root, "music21", "m21-old.p.gz"), mtime=OLD)

    def run_cleanup(self, *arguments):
        out = StringIO()
        call_command("cleanup_media", "--older-than-days", "30", *arguments, stdout=out)
        return out.getvalue()

    def test_a_dry_run_removes_nothing(self):
        before = tree(self.root)

        output = self.run_cleanup("--dry-run")

        self.assertEqual(tree(self.root), before)
        self.assertIn("Would remove 2 folder(s)", output)
        self.assertIn("Would remove 1 link record(s)", output)
        self.assertIn("Would remove 1 file(s) from music21's cache", output)

    def test_the_same_files_are_removed_without_a_dry_run(self):
        output = self.run_cleanup()

        self.assertEqual(tree(self.root), {})
        self.assertIn("Removed 2 folder(s)", output)
        self.assertIn("Removed 1 link record(s)", output)
        self.assertIn("Removed 1 file(s) from music21's cache", output)


class CleanupScheduleTests(MediaRootMixin, TestCase):
    """Only one process runs the scheduled cleanup at a time, and 0 turns the schedule off."""

    def test_a_held_lock_stops_a_second_run(self):
        with open(os.path.join(self.media_root, ".cleanup.lock"), "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(housekeeping, "call_command") as command:
                self.assertFalse(housekeeping.run_if_due(24, now=10 ** 9))
            command.assert_not_called()
            fcntl.flock(held, fcntl.LOCK_UN)

        with patch.object(housekeeping, "call_command") as command:
            self.assertTrue(housekeeping.run_if_due(24, now=10 ** 9))
        self.assertEqual(command.call_count, 2)

    def test_zero_hours_starts_no_schedule(self):
        with override_settings(CLEANUP_EVERY_HOURS=0), \
                patch.object(housekeeping, "_started", False), \
                patch.object(housekeeping.threading, "Thread") as thread:
            housekeeping.start()
        thread.assert_not_called()

    def test_a_schedule_starts_once_per_process(self):
        with override_settings(CLEANUP_EVERY_HOURS=24), \
                patch.object(housekeeping, "_started", False), \
                patch.object(housekeeping.threading, "Thread") as thread:
            housekeeping.start()
            housekeeping.start()
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()


class MidiFileLimitTests(MediaRootMixin, TestCase):
    """Writing a range keeps the score folder within its MIDI file limit."""

    def test_writing_past_the_limit_removes_the_least_recently_played(self):
        from lib import midiHandler

        folder = os.path.join(self.media_root, main_tests.VALID_ID)
        write_file(os.path.join(folder, "score.musicxml"), main_tests.MidiFileTests.TWO_PART_SCORE)
        handler = midiHandler.MidiHandler(Mock(GET={}), main_tests.VALID_ID, "score.musicxml")

        with patch.object(midiHandler, "MAX_MIDI_FILES_PER_SCORE", 1):
            first = handler.make_midi_file(1, 2)
            os.utime(first, (1000, 1000))
            second = handler.make_midi_file(2, 3)

        self.assertEqual([name for name in os.listdir(folder) if name.endswith(".mid")], [os.path.basename(second)])


def owner_cookie(codes):
    """The signed owner cookie value Django writes for these codes."""
    response = HttpResponse()
    response.set_signed_cookie(views_module.OWNER_COOKIE, ",".join(codes), salt=views_module.OWNER_COOKIE_SALT)
    return response.cookies[views_module.OWNER_COOKIE].value


class OwnerCookieTests(SimpleTestCase):
    """The owner cookie keeps the newest codes a browser opened."""

    def test_a_full_cookie_drops_the_oldest_code(self):
        codes = [f"{index:010x}" for index in range(views_module.MAX_OWNED_SCORES)]
        request = RequestFactory().get("/")
        request.COOKIES[views_module.OWNER_COOKIE] = owner_cookie(codes)
        response = HttpResponse()

        views_module.remember_owner(request, response, "f" * 64)

        after = RequestFactory().get("/")
        after.COOKIES[views_module.OWNER_COOKIE] = response.cookies[views_module.OWNER_COOKIE].value
        kept = views_module.owned_codes(after)
        self.assertEqual(len(kept), views_module.MAX_OWNED_SCORES)
        self.assertEqual(kept[-1], "f" * 10)
        self.assertNotIn(codes[0], kept)
        self.assertEqual(kept[0], codes[1])

    def test_a_tampered_cookie_owns_nothing(self):
        request = RequestFactory().get("/")
        request.COOKIES[views_module.OWNER_COOKIE] = owner_cookie(["a" * 10]) + "x"
        self.assertEqual(views_module.owned_codes(request), [])


class LibraryListingOwnerTests(MediaRootMixin, TestCase):
    """A browser that opened a library score still cannot change whether it is listed."""

    def setUp(self):
        self.score = views_module.store_library_entry(library.get("bach-bwv269"))
        self.code = sharing.short_code(self.score.id)
        self.client.get(reverse("library-score", args=["bach-bwv269"]))
        self.client.cookies[views_module.OWNER_COOKIE] = owner_cookie([self.code])

    def test_the_owner_of_a_library_score_cannot_change_its_listing(self):
        response = self.client.get(reverse("score-listing-status", args=[self.code]))
        status = response.json()
        self.assertIn(self.code, views_module.owned_codes(response.wsgi_request))
        self.assertTrue(status["from_library"])
        self.assertFalse(status["can_change"])

        self.client.post(reverse("score-listing", args=[self.code]), {"listing": "listed", "rights": "yes"})

        self.assertFalse(sharing.read_record(self.code).get("listed"))


class IsolatedMediaTests(SimpleTestCase):
    """Tests write to a temporary media folder, never the configured one."""

    def test_every_copy_of_the_media_folder_points_at_the_temporary_one(self):
        from lib import midiHandler
        from talkingscoresapp import models, reading
        from talkingscoresapp.management.commands import cleanup_media, cleanup_midi

        with isolated_media() as root:
            self.assertNotEqual(root, REAL_MEDIA_ROOT)
            for module in (score_settings, models, sharing, reading, midiHandler, cleanup_media, cleanup_midi):
                self.assertEqual(module.MEDIA_ROOT, root, module.__name__)
            self.assertEqual(sharing.write_record.__defaults__, (root,))
            self.assertTrue(models.TSScore(id="a" * 64, filename="s.musicxml").get_data_file_path().startswith(root))
            from django.conf import settings
            self.assertEqual(settings.MEDIA_ROOT, root)
        self.assertFalse(os.path.exists(root))

    def test_one_isolated_folder_inside_another_moves_every_copy_again(self):
        with isolated_media() as outer, isolated_media() as inner:
            self.assertNotEqual(outer, inner)
            self.assertEqual(sharing.MEDIA_ROOT, inner)
            self.assertEqual(sharing.read_record.__defaults__, (inner,))

    def test_test_class_names_say_what_they_cover(self):
        folder = os.path.dirname(os.path.abspath(__file__))
        provenance = re.compile(r"^class \w*(Review|Audit|Fix(es)?)\w*Tests\b|raised in revie[w]", re.MULTILINE)
        for name in sorted(os.listdir(folder)):
            if name == "tests.py" or (name.startswith("test_") and name.endswith(".py")):
                with open(os.path.join(folder, name), encoding="utf-8") as module:
                    self.assertIsNone(provenance.search(module.read()), name)
