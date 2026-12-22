"""Checks on the repository's own configuration: the copy checker's reach,
pinned dependencies, the README's setup steps, the sitemap and robots.txt, and
the built-in library's titles."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import resolve

from talkingscoresapp.testing import use_isolated_media

use_isolated_media(globals())

ROOT = Path(__file__).resolve().parent.parent


class Music21SettingsTests(SimpleTestCase):
    def test_starting_a_worker_writes_no_settings_file(self):
        code = ("import talkingscoreslib; from music21 import environment as e; "
                "print(e.Environment()['warnings'], e.Environment()['directoryScratch'])")
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(
                [sys.executable, "-c", f"import django; django.setup(); {code}"], cwd=ROOT, capture_output=True, text=True,
                env={**os.environ, "HOME": home, "DJANGO_SETTINGS_MODULE": "talkingscores.settings",
                     "DJANGO_DEBUG": "1", "DJANGO_MEDIA_ROOT": os.path.join(home, "media")})
            self.assertEqual(result.stdout.strip(), f"0 {home}/media/music21", result.stderr)
            self.assertFalse(os.path.exists(os.path.join(home, ".music21rc")))


class CopyCheckerReachTests(SimpleTestCase):
    """Every surface that holds reader copy is scanned, and the termbase's
    unambiguous "Never" words are caught there."""

    PLANTED = {
        "talkingscoresapp/templates/page.html": (
            "<p>Bars are written out as words.</p>\n"
            "<p>Play each chunk in turn</p>\n"
            "<script>\n"
            "  status.textContent = \"Playing from the anacrusis\";\n"
            "  // a comment about a chunk is not copy\n"
            "</script>\n"
            "<button aria-label=\"Open preferences\">Options</button>\n"
            "<img alt=\"The click track\" src=\"x.png\">\n"
            "<meta name=\"description\" content=\"Play the whole tune\">\n"
            "<input placeholder=\"Starts on the upbeat\">\n"
            "<style>.chunk { color: red; }</style>\n"
        ),
        "lib/talkingscore.html": "<p>Each bar 0 is read first</p>\n",
        "talkingscoresapp/reading.py": 'MESSAGE = "Reading the full piece"\n',
        "talkingscoresapp/library.py": 'EXAMPLES = [("x", "a score with chord names")]\n',
        "talkingscoresapp/sharing.py": 'NOTE = "We chose this powerful style"\n',
        "talkingscoresapp/openscore.py": 'LABEL = "Sounding out the bars"\n',
    }
    # (file, line) of every planted string a reader would see.
    EXPECTED = {
        ("talkingscoresapp/templates/page.html", 2),
        ("talkingscoresapp/templates/page.html", 4),
        ("talkingscoresapp/templates/page.html", 7),
        ("talkingscoresapp/templates/page.html", 8),
        ("talkingscoresapp/templates/page.html", 9),
        ("talkingscoresapp/templates/page.html", 10),
        ("lib/talkingscore.html", 1),
        ("talkingscoresapp/reading.py", 1),
        ("talkingscoresapp/library.py", 1),
        ("talkingscoresapp/sharing.py", 1),
        ("talkingscoresapp/openscore.py", 1),
    }

    def run_checker(self, files):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "scripts").mkdir()
            for name in ("check_copy.py", "check_user_copy.py"):
                shutil.copy(ROOT / "scripts" / name, root / "scripts" / name)
            for relative, text in files.items():
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(root / "scripts" / "check_copy.py")],
                capture_output=True, text=True, timeout=60,
            )
        return result

    def test_every_planted_string_is_reported_at_its_line(self):
        result = self.run_checker(self.PLANTED)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        reported = {
            (path, int(line))
            for path, line in re.findall(r"^\s+(\S+):(\d+)\s+\[", result.stdout, re.M)
        }
        self.assertEqual(reported, self.EXPECTED, result.stdout)

    def test_ordinary_music_words_pass(self):
        result = self.run_checker({
            "talkingscoresapp/templates/page.html": (
                "<p>Open the full score, then play the pickup bar.</p>\n"
                "<script>status.textContent = \"Playing the whole score\";</script>\n"
                "<button aria-label=\"Play this group\">Play</button>\n"
            ),
        })
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class DependencyPinTests(SimpleTestCase):
    def requirement_lines(self):
        text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]

    def test_every_requirement_is_pinned_or_capped(self):
        for line in self.requirement_lines():
            with self.subTest(line=line):
                self.assertTrue("==" in line or "<" in line, f"{line} has no upper bound")

    def test_django_requirement_admits_the_installed_version(self):
        import django
        django_line = next(line for line in self.requirement_lines() if line.lower().startswith("django"))
        installed = f"{django.VERSION[0]}.{django.VERSION[1]}"
        self.assertIn(f">={installed}", django_line)

    def test_python_version_file_matches_ci(self):
        pinned = (ROOT / ".python-version").read_text(encoding="utf-8").strip()
        workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.assertIn(f'python-version: "{pinned}"', workflow)

    def test_settings_link_the_installed_django_docs(self):
        import django
        text = (ROOT / "talkingscores" / "settings.py").read_text(encoding="utf-8")
        installed = f"{django.VERSION[0]}.{django.VERSION[1]}"
        self.assertNotIn("USE_L10N", text)
        self.assertEqual(set(re.findall(r"docs\.djangoproject\.com/en/([^/]+)/", text)), {installed})

    def test_synth_build_pins_the_versions_in_the_vendored_banner(self):
        script = (ROOT / "scripts" / "build_synth.sh").read_text(encoding="utf-8")
        versions = dict(re.findall(r"^(SPESSASYNTH_LIB|SPESSASYNTH_CORE|STB_VORBIS|ESBUILD)=(\S+)$", script, re.M))
        self.assertEqual(len(versions), 4, script)
        banner = (ROOT / "talkingscoresapp" / "static" / "js" / "vendor" / "spessasynth.js").open(encoding="utf-8").readline()
        for version in versions.values():
            self.assertIn(version, banner)


class ReadmeSetupTests(SimpleTestCase):
    def setUp(self):
        self.readme = (ROOT / "README.md").read_text(encoding="utf-8")

    def test_every_runserver_step_turns_debug_on_first(self):
        lines = self.readme.splitlines()
        starts = [i for i, line in enumerate(lines) if "manage.py runserver" in line]
        self.assertTrue(starts)
        for i in starts:
            with self.subTest(line=i + 1):
                self.assertTrue(any("DJANGO_DEBUG" in line for line in lines[max(0, i - 8):i]))

    def test_procfile_command_is_quoted_verbatim(self):
        command = (ROOT / "Procfile").read_text(encoding="utf-8").strip().split(":", 1)[1].strip()
        self.assertIn(command, self.readme)

    def test_every_setting_read_from_the_environment_is_documented(self):
        text = (ROOT / "talkingscores" / "settings.py").read_text(encoding="utf-8")
        for name in sorted(set(re.findall(r"environ\.get\(\s*['\"](DJANGO_\w+)", text))):
            with self.subTest(name=name):
                documented = name in self.readme or (
                    name.startswith("DJANGO_SCORE_READER_") and "DJANGO_SCORE_READER_*" in self.readme
                    and f"`{name}`" in self.readme
                )
                self.assertTrue(documented, name)


@override_settings(ALLOWED_HOSTS=["example.test"])
class SitemapTests(SimpleTestCase):
    def test_sitemap_names_the_requesting_host_and_live_pages(self):
        response = self.client.get("/sitemap.xml", HTTP_HOST="example.test")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertTrue(body.startswith("<?xml"))
        locations = re.findall(r"<loc>(.*?)</loc>", body)
        self.assertTrue(locations)
        for location in locations:
            with self.subTest(location=location):
                self.assertTrue(location.startswith("http://example.test/"))
                resolve(location[len("http://example.test"):])
        self.assertNotIn("<lastmod>", body)

    def test_robots_names_the_sitemap(self):
        response = self.client.get("/robots.txt", HTTP_HOST="example.test")
        self.assertIn("Sitemap: http://example.test/sitemap.xml", response.content.decode())


class RepositoryFileTests(SimpleTestCase):
    def test_library_titles_have_no_doubled_capitals(self):
        path = Path(settings.BASE_DIR) / "talkingscoresapp" / "data" / "library.json"
        for entry in json.loads(path.read_text(encoding="utf-8")):
            with self.subTest(id=entry["id"]):
                self.assertIsNone(re.search(r"\b[A-Z]{2}[a-z]", entry["title"]), entry["title"])

    def test_library_build_corrects_the_chorale_title_at_its_source(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            import build_library_index
        finally:
            sys.path.remove(str(ROOT / "scripts"))
        self.assertEqual(build_library_index.chorale_title("2.6"), "Ach Gott, vom Himmel sieh’ darein")

    def test_new_fixtures_in_test_scores_are_not_ignored(self):
        if shutil.which("git") is None or not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        result = subprocess.run(
            ["git", "check-ignore", "-q", "test_scores/new-fixture.musicxml"],
            cwd=ROOT, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 1, "test_scores/ is ignored by git")
