from django.urls import path, register_converter
from django.views.generic.base import TemplateView
from . import views


class ScoreIdConverter:
    """A score id is the lower-case hex SHA-256 of the uploaded file, so anything else is not a score."""

    regex = "[0-9a-f]{64}"

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


register_converter(ScoreIdConverter, "scoreid")

urlpatterns = [
    path('', views.index, name='index'),
    path('find-a-score', views.find_a_score, name='find-a-score'),
    path('library/<slug:entry_id>', views.library_score, name='library-score'),
    path('library/<slug:entry_id>/musicxml', views.library_musicxml, name='library-musicxml'),
    path('s/<str:name>', views.shared_score, name='shared-score'),
    path('s/<str:name>/listing', views.score_listing, name='score-listing'),
    path('s/<str:name>/edit/<str:token>', views.editing_link, name='editing-link'),
    path('s/<str:name>/listing.json', views.score_listing_status, name='score-listing-status'),
    path('midi-player', views.midi_player, name='midi-player'),
    path('change-log', views.change_log, name='change-log'),
    path('contact-us', views.contact_us, name='contact-us'),
    path('privacy-policy', views.privacy_policy, name='privacy-policy'),
    path('score/<scoreid:id>/<filename>', views.score, name='score'),
    path('score_options/<scoreid:id>/<filename>', views.options, name='options'),
    path('form-token', views.form_token, name='form-token'),
    path('process/<scoreid:id>/<filename>', views.process, name='process'),
    path('process_status/<scoreid:id>/<filename>', views.process_status, name='process-status'),
    path('reading/<scoreid:id>', views.reading_page, name='reading'),
    path('reading_status/<scoreid:id>', views.reading_status, name='reading-status'),
    path('oops/<scoreid:id>/<filename>', views.error, name='error'),
    path('download/html/<scoreid:id>/<filename>', views.download_html, name='download-html'),
    path('download/text/<scoreid:id>/<filename>', views.download_text, name='download-text'),
    path('download/braille/<scoreid:id>/<filename>', views.download_braille, name='download-braille'),
    path('download/braille-music/<scoreid:id>/<filename>', views.download_braille_music, name='download-braille-music'),
    path('midis/<scoreid:id>/<filename>', views.midi, name='midi'),
    path("robots.txt", TemplateView.as_view(template_name="robots.txt", content_type="text/plain"), name="robots"),
    path("sitemap.xml", TemplateView.as_view(template_name="sitemap.xml", content_type="text/xml"), name="sitemap"),
]
