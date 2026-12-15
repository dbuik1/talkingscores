import re

from django.test import Client, TestCase
from django.urls import reverse

from talkingscoresapp import sharing
from talkingscoresapp import views as views_module
from talkingscoresapp.test_pages import StoredScoreMixin, score_xml
from talkingscoresapp.testing import use_isolated_media

use_isolated_media(globals())


class SharingTests(StoredScoreMixin, TestCase):
    """The owner of an uploaded score chooses who else may rewrite its talking score."""

    def setUp(self):
        super().setUp()
        self.owner = Client()
        self.score = self.upload(self.owner, score_xml(4))
        self.with_options(self.score, bars_at_a_time=2, style="standard")
        self.code = sharing.short_code(self.score.id)
        self.name = sharing.share_name(self.score, "")
        self.options_url = reverse("options", args=[self.score.id, self.score.filename])
        self.listing_url = reverse("score-listing", args=[self.name])
        self.status_url = reverse("score-listing-status", args=[self.name])
        self.process_url = reverse("process", args=[self.score.id, self.score.filename])

    def record(self):
        return sharing.read_record(self.code)

    def restyle(self, client, style="plain"):
        return client.post(self.options_url, {"restyle": "1", "style": style})

    def assert_rewrites_original(self, response):
        self.assertRedirects(response, self.process_url, fetch_redirect_response=False)

    def assert_makes_copy(self, response):
        self.assertNotEqual(response["Location"], self.process_url)
        self.track(re.search(r"/process/([0-9a-f]{64})/", response["Location"]).group(1))

    def editing_link(self):
        self.owner.post(self.listing_url, {"editing_link": "on"})
        return reverse("editing-link", args=[self.name, self.record()["edit_token"]])

    def test_a_score_starts_with_only_its_owner_changing_it(self):
        self.assertEqual(sharing.editors(self.record()), sharing.EDITORS_OWNER)
        page = self.owner.get(self.listing_url)
        self.assertContains(page, "Who can change this talking score")
        self.assertContains(page, 'name="editors" value="owner" checked')
        self.assertEqual(self.owner.get(self.status_url).json()["editors"], "owner")

    def test_the_owner_toggles_who_can_change_it(self):
        response = self.owner.post(self.listing_url, {"listing": "private", "editors": "anyone"})
        self.assertRedirects(response, f"/s/{self.name}#{views_module.LISTING_SAVED_FRAGMENT}",
                             fetch_redirect_response=False)
        self.assertEqual(sharing.editors(self.record()), sharing.EDITORS_ANYONE)
        self.assertEqual(self.owner.get(self.status_url).json()["editors"], "anyone")
        self.assertContains(self.owner.get(self.listing_url), 'name="editors" value="anyone" checked')

        self.owner.post(self.listing_url, {"listing": "private", "editors": "owner"})
        self.assertEqual(sharing.editors(self.record()), sharing.EDITORS_OWNER)

    def test_saving_options_keeps_the_sharing_choices(self):
        self.owner.post(self.listing_url, {"listing": "private", "editors": "anyone"})
        self.editing_link()
        self.assert_rewrites_original(self.restyle(self.owner))
        record = self.record()
        self.assertEqual(record["editors"], "anyone")
        self.assertTrue(sharing.edit_token(record))

    def test_another_browser_gets_a_copy_while_only_the_owner_can_change_it(self):
        stranger = Client()
        self.assert_makes_copy(self.restyle(stranger))
        self.assertFalse(stranger.get(self.status_url).json()["can_rewrite"])
        self.assertContains(stranger.get(self.options_url), ">Create a copy</button>")
        self.assertEqual(self.stored_options(self.score)["style"], "standard")

    def test_anyone_with_the_link_rewrites_the_original(self):
        self.owner.post(self.listing_url, {"listing": "private", "editors": "anyone"})
        stranger = Client()
        self.assertTrue(stranger.get(self.status_url).json()["can_rewrite"])
        self.assertNotIn("editors", stranger.get(self.status_url).json())
        self.assert_rewrites_original(self.restyle(stranger))
        self.assertEqual(self.stored_options(self.score)["style"], "plain")
        response = stranger.post(self.options_url, {"bars_at_a_time": "8", "instruments": "1", "style": "plain"})
        self.assert_rewrites_original(response)
        self.assertEqual(self.stored_options(self.score)["bars_at_a_time"], 8)

    def test_the_editing_link_lets_a_browser_change_the_talking_score(self):
        self.assertContains(self.owner.get(self.listing_url), "Create an editing link")
        link = self.editing_link()
        page = self.owner.get(self.listing_url + "?editing_link=on")
        self.assertContains(page, link)
        self.assertContains(page, "Copy editing link")
        self.assertContains(page, "Editing link created")

        stranger = Client()
        response = stranger.get(link)
        self.assertRedirects(response, f"/s/{self.name}#{views_module.EDITING_GRANTED_FRAGMENT}",
                             fetch_redirect_response=False)
        self.assertTrue(stranger.get(self.status_url).json()["can_rewrite"])
        self.assert_rewrites_original(self.restyle(stranger))
        self.assertEqual(self.stored_options(self.score)["style"], "plain")
        self.assertNotIn(self.code, views_module.owned_codes(stranger.get(self.status_url).wsgi_request))

    def test_turning_off_the_editing_link_takes_back_what_it_gave(self):
        link = self.editing_link()
        stranger = Client()
        stranger.get(link)

        self.owner.post(self.listing_url, {"editing_link": "off"})
        self.assertIsNone(sharing.edit_token(self.record()))
        self.assertContains(self.owner.get(self.listing_url + "?editing_link=off"), "Editing link turned off")
        self.assertFalse(stranger.get(self.status_url).json()["can_rewrite"])
        self.assert_makes_copy(self.restyle(stranger))

        self.assertRedirects(Client().get(link), f"/s/{self.name}#{views_module.EDITING_LINK_OFF_FRAGMENT}",
                             fetch_redirect_response=False)
        new_link = self.editing_link()
        self.assertNotEqual(new_link, link)
        self.assertFalse(stranger.get(self.status_url).json()["can_rewrite"])
        stranger.get(link)
        self.assertFalse(stranger.get(self.status_url).json()["can_rewrite"])
        stranger.get(new_link)
        self.assertTrue(stranger.get(self.status_url).json()["can_rewrite"])

    def test_a_wrong_token_grants_nothing(self):
        self.editing_link()
        stranger = Client()
        response = stranger.get(reverse("editing-link", args=[self.name, "x" * 43]))
        self.assertRedirects(response, f"/s/{self.name}#{views_module.EDITING_LINK_OFF_FRAGMENT}",
                             fetch_redirect_response=False)
        self.assertFalse(stranger.get(self.status_url).json()["can_rewrite"])

    def test_an_editing_link_for_an_unknown_score_goes_home(self):
        response = Client().get(reverse("editing-link", args=["0000000000", "x" * 43]))
        self.assertRedirects(response, reverse("index"), fetch_redirect_response=False)

    def test_editors_cannot_change_sharing_or_the_listing(self):
        link = self.editing_link()
        token = self.record()["edit_token"]
        editor = Client()
        editor.get(link)

        page = editor.get(self.listing_url)
        self.assertNotContains(page, "Who can change this talking score")
        self.assertNotContains(page, token)
        self.assertNotContains(page, "Turn off the editing link")
        self.assertFalse(editor.get(self.status_url).json()["can_change"])

        editor.post(self.listing_url, {"listing": "listed", "rights": "yes", "editors": "anyone"})
        editor.post(self.listing_url, {"editing_link": "off"})
        record = self.record()
        self.assertEqual(sharing.editors(record), sharing.EDITORS_OWNER)
        self.assertFalse(record.get("listed"))
        self.assertEqual(sharing.edit_token(record), token)

    def test_a_stranger_cannot_create_an_editing_link(self):
        Client().post(self.listing_url, {"editing_link": "on"})
        self.assertIsNone(sharing.edit_token(self.record()))

    def test_sharing_forms_need_the_form_token(self):
        guarded = Client(enforce_csrf_checks=True)
        guarded.cookies = self.owner.cookies
        self.assertEqual(guarded.post(self.listing_url, {"editing_link": "on"}).status_code, 403)
        self.assertEqual(guarded.post(self.listing_url, {"listing": "private", "editors": "anyone"}).status_code, 403)
        self.assertIsNone(sharing.edit_token(self.record()))
        self.assertEqual(sharing.editors(self.record()), sharing.EDITORS_OWNER)

        page = guarded.get(self.listing_url)
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)
        response = guarded.post(self.listing_url, {"editing_link": "on", "csrfmiddlewaretoken": token})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(sharing.edit_token(self.record()))

    def test_a_failed_listing_keeps_the_sharing_choice_on_screen(self):
        response = self.owner.post(self.listing_url, {"listing": "listed", "editors": "anyone"})
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'name="editors" value="anyone" checked', status_code=400)
        self.assertEqual(sharing.editors(self.record()), sharing.EDITORS_OWNER)
