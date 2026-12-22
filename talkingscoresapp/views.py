from django import forms
from django.conf import settings as django_settings
from django.http import Http404, HttpResponse, FileResponse, JsonResponse
from django.template import loader
from django.shortcuts import redirect, render
from django.urls import reverse
from django.contrib import messages
from django.utils.text import slugify
from django.middleware.csrf import get_token
from django.contrib.staticfiles.storage import staticfiles_storage
from django.views.decorators.gzip import gzip_page
from pathvalidate import sanitize_filename
import os
import json
import logging
import re
import secrets
import tempfile
from functools import lru_cache
from urllib.parse import urlparse, unquote
from lib.midiHandler import MidiHandler

import requests
from talkingscoresapp.models import TSScore, TSScoreState, ScoreGenerationInProgress, ScoreHasNoBars
from talkingscoresapp.models import NO_MUSIC_MESSAGE
from talkingscoresapp.models import RemoteAddressNotAllowed, RemoteHostNotFound, RemoteFetchRefused
from talkingscoresapp.models import remove_file_quietly
from talkingscoresapp import homepage_example, library, openscore, reading, sharing
from lib.render_settings import DEFAULT_STYLE, STYLE_IDS, STYLE_NAMES, STYLE_SUMMARIES, RenderSettings
from lib.style_samples import style_samples


def clean_style(value):
    return value if value in STYLE_IDS else DEFAULT_STYLE


def submitted_settings(post):
    """What the options page was showing when it was submitted, so a rejected
    submission comes back with the reader's choices rather than the defaults.
    An unticked box sends nothing, so every checkbox is named explicitly."""
    settings = {
        key: post[key] for key in post
        if key not in ("csrfmiddlewaretoken", "instruments") and not key.startswith("chk_")
    }
    for key in CHECKBOX_FIELDS:
        settings[key] = key in post
    return settings


FINGERING_CHOICES = ("printed", "suggested", "none")


def clean_fingering(value):
    """One of the fingering choices; anything else reads printed fingers only."""
    return value if value in FINGERING_CHOICES else "printed"


FINGERING_INSTRUMENTS = ("score", "piano", "guitar", "violin", "trumpet")


def clean_fingering_instrument(value):
    """One of the instruments fingering can be suggested for; anything else follows each part's own."""
    return value if value in FINGERING_INSTRUMENTS else "score"


CHECKBOX_FIELDS = (
    "chk_playAll", "chk_playSelected", "chk_playUnselected",
    "chk_include_ties", "chk_include_arpeggios", "chk_include_dynamics",
    "chk_include_slurs", "chk_include_articulations", "chk_include_directions",
    "chk_describe_chords", "chk_colourPitch", "chk_separate_voices", "chk_chord_symbol_line",
)

CHORD_SYMBOL_READINGS = ("name", "notes", "written", "none")

# The options page reads this rather than naming the styles itself, so a style
# added to the engine reaches the page with the words that describe it. The
# samples are read out of the engine on first use, not at import, so starting
# the site does not wait on a score being parsed five times. A summary shows
# as the hint on its card, so it loses its full stop.
@lru_cache(maxsize=1)
def style_choices():
    samples = style_samples()
    return [
        {
            "id": style_id,
            "name": STYLE_NAMES[style_id],
            "summary": STYLE_SUMMARIES[style_id].rstrip("."),
            "sample": samples.get(style_id, ""),
            "mono": style_id == "braille40",
        }
        for style_id in STYLE_IDS
    ]


# The options form names some engine values differently; these turn a style's
# own settings into the form's values, so picking a style on the page fills in
# every detail that style sets.
FORM_DURATION_FREQUENCY = {"on_change": "onChange", "every_note": "everyNote"}
FORM_PITCH_NAMES = {"letters": "noteName", "phonetic": "phonetic", "colours": "colourNotes", "none": "none"}
FORM_OCTAVE_NAMING = {"descriptive": "name", "plain": "plain", "numeric": "number",
                      "figurenotes": "figureNotes", "none": "none"}
FORM_OCTAVE_FREQUENCY = {"on_change": "onChange", "every_note": "everyNote",
                         "first_note": "firstNote", "braille_rules": "brailleRules"}
REST_CHOICES = ("all", "structural", "none")
WORD_ORDER_CHOICES = ("rhythm_first", "pitch_first")
BEAT_PREFIX_CHOICES = ("words", "short", "none")


def form_values_for_style(style_id):
    settings = RenderSettings.for_style(style_id)
    return {
        "rhythm_description": settings.duration_names,
        "rhythm_announcement": FORM_DURATION_FREQUENCY.get(settings.duration_frequency, "onChange"),
        "dot_position": settings.dot_position,
        "pitch_description": FORM_PITCH_NAMES.get(settings.pitch_names, "noteName"),
        "octave_description": FORM_OCTAVE_NAMING.get(settings.octave_naming, "name"),
        "octave_announcement": FORM_OCTAVE_FREQUENCY.get(settings.octave_frequency, "onChange"),
        "octave_position": "before" if settings.octave_before_pitch else "after",
        "repetition_mode": settings.repetition_mode,
        "rests": settings.rests,
        "word_order": settings.word_order,
        "beat_prefix": settings.beat_prefix,
        "chk_include_ties": settings.ties,
        "chk_include_slurs": settings.slurs,
        "chk_include_articulations": settings.articulations,
        "chk_include_directions": settings.directions,
        "chk_include_arpeggios": settings.arpeggios,
        "chk_describe_chords": settings.chords,
        "chk_include_dynamics": settings.dynamics,
    }


def style_form_values():
    return {style_id: form_values_for_style(style_id) for style_id in STYLE_IDS}


COLOUR_PROFILES = {
    "default": {"C": "#FF0000", "D": "#A52A2A", "E": "#808080", "F": "#0000FF", "G": "#000000", "A": "#FFFF00", "B": "#008000"},
    "classic": {"C": "#FF0000", "D": "#FFA500", "E": "#FFFF00", "F": "#008000", "G": "#0000FF", "A": "#4B0082", "B": "#EE82EE"},
}

# Stored option -> the options form's checkbox that sets it.
STORED_CHECKBOXES = {
    "include_ties": "chk_include_ties", "slurs": "chk_include_slurs",
    "articulations": "chk_include_articulations", "directions": "chk_include_directions",
    "include_arpeggios": "chk_include_arpeggios", "describe_chords": "chk_describe_chords",
    "include_dynamics": "chk_include_dynamics", "play_all": "chk_playAll",
    "play_selected": "chk_playSelected", "play_unselected": "chk_playUnselected",
    "colour_pitch": "chk_colourPitch", "separate_voices": "chk_separate_voices",
    "chord_symbols_on_own_line": "chk_chord_symbol_line",
}
STORED_CHOICES = (
    "style", "beat_division", "pitch_description", "rhythm_description", "dot_position",
    "rhythm_announcement", "octave_description", "octave_position", "octave_announcement",
    "accidental_style", "repetition_mode", "key_signature_accidentals", "rests", "word_order",
    "beat_prefix", "rhythm_colour_mode", "octave_colour_mode", "fingering", "fingering_instrument",
)


def form_state_from_options(stored):
    """The options form as it stood when these stored options were saved, in the
    shape the page's script restores, so a score's own choices can be edited."""
    state = {key: str(stored[key]) for key in STORED_CHOICES if stored.get(key) is not None}
    if "bars_at_a_time" in stored:
        state["bars_at_a_time"] = str(stored["bars_at_a_time"])
    if "rests" not in stored and "include_rests" in stored:
        state["rests"] = "all" if stored["include_rests"] else "none"
    for key, checkbox in STORED_CHECKBOXES.items():
        if key in stored:
            state[checkbox] = bool(stored[key])
    if "colour_position" in stored:
        state["chk_colourWords"] = stored["colour_position"] != "none"
    if stored.get("chord_symbols") is False:
        state["chord_symbol_reading"] = "none"
    elif stored.get("chord_symbol_reading"):
        state["chord_symbol_reading"] = stored["chord_symbol_reading"]
    state["customised"] = "true" if stored.get("customised") is True else "false"
    if isinstance(stored.get("instruments"), list):
        state["instruments"] = [str(number) for number in stored["instruments"]]

    pitch = stored.get("figureNoteColours") or {}
    profile = next((name for name, colours in COLOUR_PROFILES.items()
                    if {k: v.upper() for k, v in pitch.items()} == colours), None)
    state["colorProfile"] = profile or ("custom" if pitch else "default")
    for note, colour in pitch.items():
        state["color_" + note] = colour
    for key, colour in (stored.get("advanced_rhythm_colours") or {}).items():
        state["color_rhythm_" + key] = colour
    for key, colour in (stored.get("advanced_octave_colours") or {}).items():
        state["color_octave_" + key] = colour
    return state


def stored_options(options_path):
    try:
        with open(options_path) as options_file:
            stored = json.load(options_file)
        return stored if isinstance(stored, dict) else None
    except (OSError, ValueError):
        return None


def restyle(request, score_obj, options_path, id, filename):
    """The score page's Wording tab: a new style over the options the score was
    already made with, every other choice kept."""
    stored = stored_options(options_path)
    if stored is None:
        return redirect('options', id, filename)
    stored["style"] = clean_style(request.POST.get("style"))
    stored["customised"] = False
    if not may_rewrite(request, score_obj):
        return own_copy(request, score_obj, stored)
    write_json_file_atomic(options_path, stored)
    # A link whose stored file has gone is restored from this record, so the
    # record carries the new style too.
    remember_share_link(score_obj, stored)
    score_obj.clear_generated_html_state()
    return redirect('process', id, filename)


def may_rewrite(request, score_obj):
    """Whether options saved from this browser replace the talking score its link opens.

    An uploaded score's talking score is rewritten from the browser that opened
    the file, and from others when its owner allows them (see may_edit). A score from the library or a web address opens the same
    talking score for anyone who opens that entry or address, so it has no owner.
    """
    if score_obj.state() != TSScoreState.PROCESSED or score_obj.source() is not None:
        return True
    code = sharing.short_code(score_obj.id)
    if code in owned_codes(request):
        return True
    return may_edit(request, code, sharing.read_record(code))


def may_edit(request, code, record):
    """Whether a browser that did not open the file may rewrite its talking score:
    the owner chose Anyone with the link, or this browser opened the editing link
    since it was last turned off."""
    if not record:
        return False
    if sharing.editors(record) == sharing.EDITORS_ANYONE:
        return True
    return (sharing.edit_token(record) is not None
            and editor_grants(request).get(code) == sharing.edit_generation(record))


def own_copy(request, score_obj, options_data):
    """A new talking score of the same file, with these options, owned by this browser.

    A score id is the digest of its file, so the copy is the same file with a
    processing instruction after the music, which gives it an id and a link of its own.
    """
    with open(score_obj.get_data_file_path(), "rb") as data_file:
        content = data_file.read()
    marker = f"\n<?talkingscores-copy {secrets.token_hex(8)}?>\n"
    if content.startswith(b"\xff\xfe"):
        marker_bytes = marker.encode("utf-16-le")
    elif content.startswith(b"\xfe\xff"):
        marker_bytes = marker.encode("utf-16-be")
    else:
        marker_bytes = marker.encode("utf-8")
    copy = TSScore.from_bytes(content + marker_bytes, score_obj.filename)
    if score_obj.read_from_image():
        copy.mark_read_from_image()
    write_options(copy, options_data)
    response = redirect('process', copy.id, copy.filename)
    remember_owner(request, response, copy.id)
    return response


def form_token(request):
    """A token for the forms on talking score pages, which are written once and
    served to everyone, so they cannot carry one of their own."""
    return JsonResponse({"token": get_token(request)})


def chosen(post, name, allowed, default):
    value = post.get(name, default)
    return value if value in allowed else default


HEX_COLOUR_PATTERN = re.compile(r"^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$")


def clean_colours(colours):
    """Keep only entries whose value is a hex colour; the options file must never carry markup or CSS."""
    return {key: value for key, value in colours.items() if isinstance(value, str) and HEX_COLOUR_PATTERN.match(value)}

logger = logging.getLogger("TSScore")

ALLOWED_MUSICXML_EXTENSIONS = ('.xml', '.musicxml', '.mxl')

# A file's page on GitHub (blob) and its permalink to the raw bytes (raw) share
# this shape; both are rewritten to the host that actually serves the file.
GITHUB_FILE_PAGE_PATTERN = re.compile(
    r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/(?:blob|raw)/(?P<ref>[^/]+)/(?P<path>[^?#]+)$"
)


def rewrite_github_file_page_url(url):
    """A GitHub page for a file, rewritten to the raw file the page shows; any other URL is returned unchanged."""
    match = GITHUB_FILE_PAGE_PATTERN.match(url)
    if not match:
        return url
    return "https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}".format(**match.groupdict())
MAX_UPLOADED_SCORE_BYTES = 10 * 1024 * 1024

SCORE_MISSING_MESSAGE = "This score is no longer stored here. Open the file again to make a new talking score."
PRIVATE_ADDRESS_MESSAGE = "The link points at a private or local network address. Enter a link to a file on a public website."
HOST_NOT_FOUND_MESSAGE = "That web address could not be found. Check the link and try again."
DOWNLOAD_FAILED_MESSAGE = "The file could not be downloaded from that link. Check the link and try again."
UNREADABLE_SCORE_MESSAGE = "This file could not be read as MusicXML. Export it again from your music program as .musicxml or .mxl, then open it here."

ACCESSIBLE_PALETTE = [
    '#E6194B',  # Red
    '#3CB44B',  # Green
    '#4363D8',  # Blue
    '#F58231',  # Orange
    '#911EB4',  # Purple
    '#46F0F0',  # Cyan
    '#FABEBE',  # Pink
    '#008080',  # Teal
    '#F032E6',  # Magenta
    '#FFE119',  # Yellow
    '#BFEF45',  # Lime
    '#9A6324',  # Brown
]


def safe_export_basename(filename):
    base_name = os.path.splitext(os.path.basename(filename))[0]
    return slugify(sanitize_filename(base_name)) or "talking-score"


def clean_export_theme(theme):
    return theme if theme in ("light", "dark") else None


def add_rhythm_colour_defaults(score_info):
    if not score_info.get('rhythm_range'):
        return score_info

    score_info['rhythm_range'] = [
        {
            'name': rhythm_name,
            'id_name': slugify(rhythm_name),
            'default_color': ACCESSIBLE_PALETTE[index % len(ACCESSIBLE_PALETTE)],
        }
        for index, rhythm_name in enumerate(score_info['rhythm_range'])
    ]
    return score_info


def parse_selected_instruments(post_data, instrument_count):
    selected = post_data.getlist("instruments")
    if not selected:
        raise forms.ValidationError("Choose at least one part.")

    try:
        instrument_ids = [int(instrument_id) for instrument_id in selected]
    except (TypeError, ValueError):
        raise forms.ValidationError("Choose only parts listed for this score.")

    valid_ids = set(range(1, instrument_count + 1))
    if any(instrument_id not in valid_ids for instrument_id in instrument_ids):
        raise forms.ValidationError("Choose only parts listed for this score.")

    return instrument_ids


# A range is cut down to the bars the score holds, so its length costs nothing
# beyond the score itself; only a bar number no score could reach is refused.
MAX_MIDI_BAR_NUMBER = 100000


def validate_midi_query_params(query_params):
    for required_param in ("start", "end"):
        if query_params.get(required_param) is None:
            raise forms.ValidationError("Add a first and last bar to the link, for example ?start=1&end=4.")

    bars = {}
    for param in ("start", "end"):
        try:
            bars[param] = int(query_params[param])
        except (TypeError, ValueError):
            raise forms.ValidationError("Bar numbers in the link have to be whole numbers, for example 4.")
        if not 0 <= bars[param] <= MAX_MIDI_BAR_NUMBER:
            raise forms.ValidationError(f"Bar numbers in the link have to be between 0 and {MAX_MIDI_BAR_NUMBER}.")

    if bars["start"] > bars["end"]:
        raise forms.ValidationError("The first bar has to come before the last bar.")


def write_json_file_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=os.path.dirname(path),
        delete=False,
    ) as options_file:
        json.dump(data, options_file)
        temp_path = options_file.name
    try:
        os.replace(temp_path, path)
    except OSError:
        remove_file_quietly(temp_path)
        raise


def accepted_upload_extensions():
    if reading.reader_is_set_up():
        return ALLOWED_MUSICXML_EXTENSIONS + reading.ALLOWED_PAGE_EXTENSIONS
    return ALLOWED_MUSICXML_EXTENSIONS


class MusicXMLSubmissionForm(forms.Form):
    filename = forms.FileField(label='MusicXML file', widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': '.xml,.musicxml,.mxl'}),
                               required=False)
    url = forms.URLField(label='URL to MusicXML file', widget=forms.URLInput(attrs={'class': 'form-control'}),
                         required=False)

    def clean_filename(self):
        uploaded_file = self.cleaned_data.get('filename')
        if uploaded_file:
            file_extension = os.path.splitext(uploaded_file.name)[1].lower()
            if reading.reader_is_set_up() and reading.is_page_file(uploaded_file.name):
                if uploaded_file.size > reading.MAX_UPLOADED_PAGE_BYTES:
                    raise forms.ValidationError(
                        "The file is too large. Choose a PDF or photo smaller than 20 MB."
                    )
                if not reading.has_page_signature(uploaded_file, file_extension):
                    raise forms.ValidationError(
                        "This file could not be opened as a PDF or photo. Save it again as a PDF, PNG or JPEG, then choose it again."
                    )
                return uploaded_file
            if file_extension not in ALLOWED_MUSICXML_EXTENSIONS:
                if reading.reader_is_set_up():
                    raise forms.ValidationError(
                        "Choose a MusicXML file, a PDF or a photo. The name has to end in .musicxml, .xml, .mxl, .pdf, .png or .jpg."
                    )
                raise forms.ValidationError(
                    "Choose a MusicXML file. The name has to end in .musicxml, .xml or .mxl."
                )
            if uploaded_file.size > MAX_UPLOADED_SCORE_BYTES:
                raise forms.ValidationError(
                    "The file is too large. Choose a MusicXML file smaller than 10 MB."
                )
        return uploaded_file

    def clean_url(self):
        url = self.cleaned_data.get('url')
        if url:
            url = rewrite_github_file_page_url(url)
            parsed_url = urlparse(url)
            # A path segment can carry a percent-encoded character (an accent in a
            # composer's name, say), so the extension is read after decoding it.
            file_extension = os.path.splitext(unquote(parsed_url.path))[1].lower()
            if file_extension not in ALLOWED_MUSICXML_EXTENSIONS:
                raise forms.ValidationError(
                    "The link has to end in .musicxml, .xml or .mxl, or point at that file's page on GitHub."
                )
        return url

    def clean(self):
        cleaned_data = super().clean()
        filename = cleaned_data.get("filename")
        url = cleaned_data.get("url")

        if self.errors:
            # A file or link that was given but rejected is already named in an
            # error of its own; saying nothing was given as well would contradict it.
            return cleaned_data

        if not filename and not url:
            raise forms.ValidationError(
                "Choose a MusicXML file, or paste a link to one.", code='required'
            )

        if filename and url:
            raise forms.ValidationError(
                "Choose a file or paste a link, not both.", code='conflict'
            )

        return cleaned_data


class MusicXMLUploadForm(forms.Form):
    filename = forms.FileField(label='MusicXML file', widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': '.xml,.musicxml,.mxl'}))


class TalkingScoreGenerationOptionsForm(forms.Form):
    chk_playAll = forms.BooleanField(required=False)
    chk_playSelected = forms.BooleanField(required=False)
    chk_playUnselected = forms.BooleanField(required=False)
    chk_include_ties = forms.BooleanField(required=False)
    chk_include_slurs = forms.BooleanField(required=False)
    chk_include_articulations = forms.BooleanField(required=False)
    chk_include_directions = forms.BooleanField(required=False)
    chk_include_arpeggios = forms.BooleanField(required=False)
    chk_describe_chords = forms.BooleanField(required=False)
    

    bars_at_a_time = forms.ChoiceField(
        choices=(('1', 1), ('2', 2), ('4', 4), ('8', 8)), initial=4,
        label="Bars at a time",
        error_messages={
            "required": "Choose how many bars go in each group.",
            "invalid_choice": "Choose how many bars go in each group: 1, 2, 4 or 8.",
        })

    beat_division = forms.CharField(widget=forms.Select, required=False)

    pitch_description = forms.CharField(widget=forms.Select, required=False)
    rhythm_description = forms.CharField(widget=forms.Select, required=False)
    dot_position = forms.CharField(widget=forms.Select, required=False)
    rhythm_announcement = forms.CharField(widget=forms.Select, required=False)
    octave_description = forms.CharField(widget=forms.Select, required=False)
    octave_position = forms.CharField(widget=forms.Select, required=False)
    octave_announcement = forms.CharField(widget=forms.Select, required=False)

    chk_include_dynamics = forms.BooleanField(required=False)
    accidental_style = forms.CharField(widget=forms.Select, required=False)
    key_signature_accidentals = forms.CharField(widget=forms.Select, required=False)

    chk_colourWords = forms.BooleanField(required=False)
    chk_colourPitch = forms.BooleanField(required=False)
    chk_colourRhythm = forms.BooleanField(required=False)
    chk_colourOctave = forms.BooleanField(required=False)


def process(request, id, filename):
    score_obj = TSScore(id=id, filename=filename)
    state = score_obj.state()
    if state == TSScoreState.FETCHING:
        messages.error(request, SCORE_MISSING_MESSAGE)
        return redirect('index')
    if state == TSScoreState.AWAITING_OPTIONS:
        return redirect('options', id, filename)
    score_obj.start_background_processing()
    template = loader.get_template('processing.html')
    context = {'id': id, 'filename': filename}
    return HttpResponse(template.render(context, request))


def process_status(request, id, filename):
    score_obj = TSScore(id=id, filename=filename)
    state = score_obj.state()
    if state == TSScoreState.FETCHING:
        return JsonResponse({"status": "missing", "message": SCORE_MISSING_MESSAGE, "next_url": reverse('index')})
    if state == TSScoreState.AWAITING_OPTIONS:
        return JsonResponse({"status": "options_required", "next_url": reverse('options', args=[id, filename])})
    status = score_obj.processing_status()
    current = status.get("status")
    if current == "complete":
        status["score_url"] = reverse('score', args=[id, filename])
    elif state == TSScoreState.PROCESSED and (
        current in ("pending", "unknown")
        # A run that stopped refreshing its lock has died and is started again.
        or (current == "processing" and not score_obj.generation_is_live())
    ):
        score_obj.start_background_processing()
        status = score_obj.processing_status()
    return JsonResponse(status)


# The files the talking score page names in its head. The page is written once
# and kept across deploys, so it names each file by its plain URL and the
# hashed URL of the current deploy is put in as the page is served.
SCORE_PAGE_STATIC_FILES = (
    "img/icon.svg",
    "css/site.css",
    "css/score.css",
    "js/score.js",
    "js/speech.js",
    "js/player.js",
    "js/vendor/spessasynth.js",
    "js/vendor/spessasynth_processor.min.js",
    "sound/GeneralUserGS.sf3",
)


@lru_cache(maxsize=1)
def hashed_static_urls():
    """Each plain static URL the score page names, mapped to its hashed URL.

    A file missing from the manifest keeps its plain URL. Read once per process,
    since the manifest changes only with a deploy.
    """
    urls = {}
    for path in SCORE_PAGE_STATIC_FILES:
        plain = django_settings.STATIC_URL + path
        try:
            hashed = staticfiles_storage.url(path)
        except ValueError:
            continue
        if hashed != plain:
            urls[plain] = hashed
    return urls


def with_hashed_static_urls(html):
    """The page with its static URLs swapped for hashed ones, which browsers keep for a year.

    Only the head is searched, so the cost does not grow with the score. Each
    URL is matched with its quotes, so one path cannot match inside another.
    """
    urls = hashed_static_urls()
    if not urls:
        return html
    head_end = html.find("</head>")
    if head_end == -1:
        return html
    head = html[:head_end]
    for plain, hashed in urls.items():
        head = head.replace(f'"{plain}"', f'"{hashed}"')
    return head + html[head_end:]


# The page is a stored file with no token or other per-request secret in it, so
# compressing it does not expose one. Pages with a form token are left
# uncompressed.
@gzip_page
def score(request, id, filename):
    score_obj = TSScore(id=id, filename=filename)

    if score_obj.state() == TSScoreState.AWAITING_OPTIONS:
        return redirect('options', id, filename)
    elif score_obj.state() == TSScoreState.FETCHING:
        messages.error(request, SCORE_MISSING_MESSAGE)
        return redirect('index')
    else:
        try:
            html = with_hashed_static_urls(score_obj.html(raise_errors=True))
            if not django_settings.NATURAL_VOICES:
                return HttpResponse(html)
            # The page is written once and served many times, so whether it offers
            # the natural voices is marked as it is served.
            response = HttpResponse(html.replace("<html ", "<html data-natural-voices ", 1))
            if not django_settings.DEBUG:
                response["Content-Security-Policy"] = django_settings.READER_POLICY_WITH_NATURAL_VOICES
            return response
        except ScoreGenerationInProgress:
            return redirect('process', id, filename)
        except Exception:
            logger.exception("Unable to process score: http://%s%s " % (request.get_host(), reverse('score', args=[id, filename])))
            return redirect('error', id, filename)


MIDI_PATH_RANGE = re.compile(r"b(\d+)e(\d+)\.mid$")


def saved_midi_name(filename, midi_file_path, pickup_bar=None, printed=None):
    """The name a reader sees when they keep the audio, rather than the cache name.

    The bars come from the file that was written, not from the request, because a
    range reaching past the score is written as the bars that do exist. pickup_bar
    is the bar the talking score reads as the pickup bar, and printed holds the labels
    of bars it prints another number on, so the two name them alike.
    """
    stem = safe_export_basename(filename)
    written = MIDI_PATH_RANGE.search(os.path.basename(midi_file_path))
    if not written:
        return f"{stem}.mid"
    start, end = int(written.group(1)), int(written.group(2))
    first, last = (slugify((printed or {}).get(bar, bar)) for bar in (start, end))
    if start == end:
        bars = "pickup-bar" if start == pickup_bar else f"bar-{first}"
    elif start == pickup_bar:
        bars = f"pickup-bar-to-bar-{last}"
    else:
        bars = f"bars-{first}-to-{last}"
    return f"{stem}-{bars}.mid"


def midi(request, id, filename):
    try:
        validate_midi_query_params(request.GET)
    except forms.ValidationError as exc:
        return HttpResponse(exc.messages[0], status=400)

    mh = MidiHandler(request, id, filename)

    try:
        midi_file_path = mh.get_or_make_midi_file()
    except (FileNotFoundError, ValueError) as exc:
        # A range or a file name that names nothing is the caller's to correct.
        logger.info("No MIDI for http://%s%s: %s" % (request.get_host(), request.get_full_path(), exc))
        return HttpResponse("There is nothing to play for that range.", status=404)
    except Exception:
        logger.exception("Unable to generate MIDI: http://%s%s" % (request.get_host(), request.get_full_path()))
        return HttpResponse("The playback for those bars could not be made. Try again in a few minutes.", status=500)
    
    if os.path.exists(midi_file_path):
        score_obj = TSScore(id=id, filename=filename)
        fr = FileResponse(
            open(midi_file_path, "rb"),
            content_type="audio/midi",
            as_attachment=False,
            filename=saved_midi_name(filename, midi_file_path, score_obj.pickup_bar(), score_obj.printed_labels()),
        )
        fr['X-Robots-Tag'] = "noindex"
        return fr
    else:
        logger.error(f"MIDI file not found at path: {midi_file_path}")
        return HttpResponse("The audio for those bars was not saved. Try playing them again.", status=404)


def download_html(request, id, filename):
    score_obj = TSScore(id=id, filename=filename)

    state = score_obj.state()
    if state == TSScoreState.AWAITING_OPTIONS:
        messages.error(request, "Create the talking score before downloading it.")
        return redirect('options', id, filename)
    if state != TSScoreState.PROCESSED:
        messages.error(request, SCORE_MISSING_MESSAGE)
        return redirect('index')

    try:
        export_theme = clean_export_theme(request.GET.get("theme"))
        html = score_obj.html(export_theme=export_theme, export_mode=True, raise_errors=True)
        response = HttpResponse(html, content_type="text/html; charset=utf-8")
        response['Content-Disposition'] = (
            f'attachment; filename="{safe_export_basename(filename)}-talking-score.html"'
        )
        response['X-Robots-Tag'] = "noindex"
        return response
    except ScoreGenerationInProgress:
        return redirect('process', id, filename)
    except Exception:
        logger.exception("Unable to generate HTML download: http://%s%s" % (request.get_host(), request.get_full_path()))
        return redirect('error', id, filename)


def _download_export(request, id, filename, braille):
    score_obj = TSScore(id=id, filename=filename)
    state = score_obj.state()
    if state == TSScoreState.AWAITING_OPTIONS:
        messages.error(request, "Create the talking score before downloading it.")
        return redirect('options', id, filename)
    if state != TSScoreState.PROCESSED:
        messages.error(request, SCORE_MISSING_MESSAGE)
        return redirect('index')
    try:
        content = score_obj.export_text(braille=braille)
    except ScoreGenerationInProgress:
        return redirect('process', id, filename)
    except Exception:
        logger.exception("Unable to generate the text download: http://%s%s" % (request.get_host(), request.get_full_path()))
        return redirect('error', id, filename)
    if braille:
        response = HttpResponse(content.encode("ascii", "replace"), content_type="application/x-brf")
        extension = "brf"
    else:
        response = HttpResponse(content, content_type="text/plain; charset=utf-8")
        extension = "txt"
    response['Content-Disposition'] = f'attachment; filename="{safe_export_basename(filename)}-talking-score.{extension}"'
    response['X-Robots-Tag'] = "noindex"
    return response


def download_text(request, id, filename):
    return _download_export(request, id, filename, braille=False)


def download_braille(request, id, filename):
    return _download_export(request, id, filename, braille=True)


def download_braille_music(request, id, filename):
    score_obj = TSScore(id=id, filename=filename)
    if score_obj.state() not in (TSScoreState.PROCESSED, TSScoreState.AWAITING_OPTIONS):
        messages.error(request, SCORE_MISSING_MESSAGE)
        return redirect('index')
    try:
        content = score_obj.export_braille_music()
    except Exception:
        logger.exception("Unable to generate the braille music download: http://%s%s" % (request.get_host(), request.get_full_path()))
        return redirect('error', id, filename)
    response = HttpResponse(content.encode("ascii", "replace"), content_type="application/x-brf")
    response['Content-Disposition'] = f'attachment; filename="{safe_export_basename(filename)}-braille-music.brf"'
    response['X-Robots-Tag'] = "noindex"
    return response


def error(request, id, filename):
    template = loader.get_template('error.html')
    context = {'id': id, 'filename': filename}
    return HttpResponse(template.render(context, request))


def change_log(request):
    template = loader.get_template('change-log.html')
    context = {}
    return HttpResponse(template.render(context, request))


def contact_us(request):
    template = loader.get_template('contact-us.html')
    context = {}
    return HttpResponse(template.render(context, request))


def privacy_policy(request):
    template = loader.get_template('privacy-policy.html')
    context = {'natural_voices': django_settings.NATURAL_VOICES}
    return HttpResponse(template.render(context, request))


def options(request, id, filename):
    try:
        score_obj = TSScore(id=id, filename=filename)
        data_path = score_obj.get_data_file_path()
        options_path = data_path + '.opts'
        logger.info("Reading score %s" % data_path)
        score_info = score_obj.info()
    except Exception:
        logger.exception("Unable to process score before the options screen: http://%s%s " % (request.get_host(), reverse('score', args=[id, filename])))
        return redirect('error', id, filename)

    if request.method == 'POST' and request.POST.get('restyle'):
        return restyle(request, score_obj, options_path, id, filename)

    rewrites = may_rewrite(request, score_obj)
    page = {'id': id, 'filename': filename, 'copy_instead': not rewrites}

    if request.method == 'POST':
        form = TalkingScoreGenerationOptionsForm(request.POST)
        if not form.is_valid():
            add_rhythm_colour_defaults(score_info)
            context = {'form': form, 'score_info': score_info, 'style_choices': style_choices(),
                       'style_values': style_form_values(),
                       'chosen_style': clean_style(request.POST.get('style', '')),
                       'submitted': submitted_settings(request.POST), **page}
            return render(request, 'options.html', context)

        try:
            instruments = parse_selected_instruments(request.POST, len(score_info.get('instruments', [])))
        except forms.ValidationError as exc:
            form.add_error(None, exc)
            add_rhythm_colour_defaults(score_info)
            # The part boxes are what the reader has to change, so they are marked as such.
            context = {'form': form, 'score_info': score_info, 'style_choices': style_choices(),
                       'style_values': style_form_values(),
                       'chosen_style': clean_style(request.POST.get('style', '')),
                       'submitted': submitted_settings(request.POST),
                       'instruments_invalid': True, **page}
            return render(request, 'options.html', context)

        selected_profile = request.POST.get("colorProfile", "default")
        figure_note_colours = {}
        if selected_profile == "custom":
            figure_note_colours = {key.split('_')[1]: val for key, val in request.POST.items() if key.startswith('color_') and not key.startswith('color_rhythm_') and not key.startswith('color_octave_')}
        else:
            figure_note_colours = COLOUR_PROFILES.get(selected_profile, {})

        chord_symbol_reading = request.POST.get("chord_symbol_reading", "name")
        if chord_symbol_reading not in CHORD_SYMBOL_READINGS:
            chord_symbol_reading = "name"
        options_data = {
            "style": clean_style(request.POST.get("style")),
            "bars_at_a_time": int(form.cleaned_data.get("bars_at_a_time", 2)),
            "beat_division": request.POST.get("beat_division"),
            "play_all": "chk_playAll" in request.POST,
            "play_selected": "chk_playSelected" in request.POST,
            "play_unselected": "chk_playUnselected" in request.POST,
            "instruments": instruments,
            "pitch_description": request.POST.get("pitch_description", "noteName"),
            "rhythm_description": request.POST.get("rhythm_description", "british"),
            "dot_position": request.POST.get("dot_position", "before"),
            "rhythm_announcement": request.POST.get("rhythm_announcement", "onChange"),
            "octave_description": request.POST.get("octave_description", "name"),
            "octave_position": request.POST.get("octave_position", "before"),
            "octave_announcement": request.POST.get("octave_announcement", "onChange"),
            "customised": request.POST.get("customised") == "true",
            "rests": chosen(request.POST, "rests", REST_CHOICES, "all"),
            "word_order": chosen(request.POST, "word_order", WORD_ORDER_CHOICES, "rhythm_first"),
            "beat_prefix": chosen(request.POST, "beat_prefix", BEAT_PREFIX_CHOICES, "words"),
            "include_ties": "chk_include_ties" in request.POST,
            "slurs": "chk_include_slurs" in request.POST,
            "articulations": "chk_include_articulations" in request.POST,
            "directions": "chk_include_directions" in request.POST,
            "include_arpeggios": "chk_include_arpeggios" in request.POST,
            "describe_chords": "chk_describe_chords" in request.POST,
            "include_dynamics": "chk_include_dynamics" in request.POST,
            "separate_voices": "chk_separate_voices" in request.POST,
            "chord_symbols_on_own_line": "chk_chord_symbol_line" in request.POST,
            "chord_symbols": chord_symbol_reading != "none",
            "chord_symbol_reading": chord_symbol_reading if chord_symbol_reading != "none" else "name",
            "accidental_style": request.POST.get("accidental_style", "words"),
            "repetition_mode": request.POST.get("repetition_mode", "learning"),
            "fingering": clean_fingering(request.POST.get("fingering")),
            "fingering_instrument": clean_fingering_instrument(request.POST.get("fingering_instrument")),
            "colour_position": "words" if "chk_colourWords" in request.POST else "none",
            "colour_pitch": "chk_colourPitch" in request.POST,
            "rhythm_colour_mode": request.POST.get("rhythm_colour_mode", "none"),
            "octave_colour_mode": request.POST.get("octave_colour_mode", "none"),
            "key_signature_accidentals": request.POST.get("key_signature_accidentals", "sounding"),
            "advanced_rhythm_colours": clean_colours({slugify(key.replace('color_rhythm_', '')): value for key, value in request.POST.items() if key.startswith('color_rhythm_')}),
            "advanced_octave_colours": clean_colours({key.replace('color_octave_', ''): value for key, value in request.POST.items() if key.startswith('color_octave_')}),
            "figureNoteColours": clean_colours(figure_note_colours)
        }

        if not rewrites:
            return own_copy(request, score_obj, options_data)

        write_json_file_atomic(options_path, options_data)
        remember_share_link(score_obj, options_data)

        score_obj.clear_generated_html_state()
        return redirect('process', id, filename)

    else:
        add_rhythm_colour_defaults(score_info)

        form = TalkingScoreGenerationOptionsForm()
        # A score that already has a talking score opens on the choices it was
        # made with, so the reader changes only what they came back to change.
        stored = stored_options(options_path)
        current = form_state_from_options(stored) if stored else None
        context = {'form': form, 'score_info': score_info, 'style_choices': style_choices(),
                   'style_values': style_form_values(), 'current': current,
                   'chosen_style': clean_style(stored.get('style')) if stored else DEFAULT_STYLE, **page}
        return render(request, 'options.html', context)


def index(request):
    if request.method == 'POST':
        form = MusicXMLSubmissionForm(request.POST, request.FILES)
        
        if form.is_valid():
            try:
                score = None
                uploaded_file = form.cleaned_data.get('filename')
                url = form.cleaned_data.get('url')

                if uploaded_file and reading.reader_is_set_up() and reading.is_page_file(uploaded_file.name):
                    page_reading = reading.ImageReading.from_uploaded_file(uploaded_file)
                    page_reading.start()
                    return redirect('reading', id=page_reading.id)
                if uploaded_file:
                    uploaded_file.seek(0)
                    score = TSScore.from_uploaded_file(uploaded_file)
                elif url:
                    score = TSScore.from_url(url)
                
                if score:
                    response = redirect('score', id=score.id, filename=score.filename)
                    remember_owner(request, response, score.id)
                    return response

            except Exception as ex:
                failed_field = 'url' if url and not uploaded_file else 'filename'
                messages.error(request, open_failure_message(ex), extra_tags=failed_field)
                return redirect('index')
        else:
            for field, error_list in form.errors.items():
                # An error about the form as a whole asks for a file, so it is shown at the file field.
                failed_field = 'url' if field == 'url' else 'filename'
                for error in error_list:
                    messages.error(request, error, extra_tags=failed_field)
            return redirect('index')

    else:
        form = MusicXMLSubmissionForm()

    # Errors from this form are shown inside it, next to the field that failed.
    upload_errors = {}
    for message in messages.get_messages(request):
        if message.extra_tags in ('filename', 'url'):
            upload_errors.setdefault(message.extra_tags, str(message))

    context = {
        'form': form,
        'upload_errors': upload_errors,
        'examples': library.examples(),
        'example': homepage_example.example(),
        'reads_images': reading.reader_is_set_up(),
        'accepted_extensions': ",".join(accepted_upload_extensions()),
        'library_size': grouped(library.size()),
    }
    return render(request, 'index.html', context)


def open_failure_message(ex):
    """What the reader is told when a link or a library score could not be opened."""
    if isinstance(ex, ScoreHasNoBars):
        logger.warning(f"Opened a file with no music: {ex}")
        return NO_MUSIC_MESSAGE
    if isinstance(ex, RemoteAddressNotAllowed):
        logger.warning(f"Rejected a link to a non-public address: {ex}")
        return PRIVATE_ADDRESS_MESSAGE
    if isinstance(ex, RemoteHostNotFound):
        logger.warning(f"Link host not found: {ex}")
        return HOST_NOT_FOUND_MESSAGE
    if isinstance(ex, RemoteFetchRefused):
        logger.warning(f"Link refused: {ex}")
        return str(ex)
    if isinstance(ex, requests.RequestException):
        logger.warning(f"Link download failed: {ex}")
        return DOWNLOAD_FAILED_MESSAGE
    logger.error(f"File Processing Error: {ex}", exc_info=True)
    return UNREADABLE_SCORE_MESSAGE


def page_reading_or_404(id):
    page_reading = reading.ImageReading(id)
    if not page_reading.exists():
        raise Http404("No page was uploaded with this id.")
    return page_reading


def reading_page(request, id):
    page_reading = page_reading_or_404(id)
    return render(request, 'reading.html', {'id': id, 'name': page_reading.name()})


def reading_status(request, id):
    page_reading = page_reading_or_404(id)
    status = page_reading.status()
    current = status.get("status")
    if current == "complete":
        score = TSScore(id=status.get("score_id"), filename=status.get("score_filename"))
        if score.state() == TSScoreState.FETCHING:
            # The score made from this page has been cleared away; the page is read again.
            page_reading.clear_status()
            page_reading.start()
            return JsonResponse(page_reading.status())
        response = JsonResponse({"status": "complete", "score_url": reverse('score', args=[score.id, score.filename])})
        # Only the reader who uploaded the page knows its reading id, so they own the score made from it.
        remember_owner(request, response, score.id)
        return response
    if current == "failed":
        return JsonResponse({"status": "failed", "message": status.get("message", ""), "next_url": reverse('index')})
    if not page_reading.is_running():
        # A reading whose thread died with the server is started again.
        page_reading.start()
        status = page_reading.status()
    return JsonResponse({"status": "reading", "message": status.get("message", "")})


SEARCH_PAGE_SIZE = 50


def grouped(number):
    """A count as the page prints it, with a comma between thousands: 2,141."""
    return f"{number:,}"
SEARCH_QUERY_MAX_LENGTH = 100


def by_composer(entry):
    """Sort key: composer's last name, then title, case- and accent-insensitively;
    a score with no composer goes after every named one. The page states this
    order above the results, so the two change together."""
    composer = entry.get("composer") or ""
    surname = composer.split()[-1] if composer else ""
    return (not composer, openscore._fold(surname), openscore._fold(composer), openscore._fold(entry.get("title") or ""))


def find_a_score(request):
    query = request.GET.get('q', '').strip()[:SEARCH_QUERY_MAX_LENGTH]
    collection = request.GET.get('collection', '')
    collections = library.collections()
    if collection not in dict(collections):
        collection = ''
    if query:
        matches = library.search(query)
    elif collection:
        matches = library.in_collection(collection)
    else:
        matches = None
    if matches is not None:
        matches = sorted(matches, key=by_composer)

    try:
        page = max(1, int(request.GET.get('page', '1')))
    except ValueError:
        page = 1
    context = {'shared_collection': library.SHARED_COLLECTION, 'query': query, 'collection': collection,
               'collections': [(name, grouped(count)) for name, count in collections],
               'library_size': grouped(library.size())}
    if matches is None:
        context.update(results=library.suggestions(), total=None)
    else:
        last_page = max(1, -(-len(matches) // SEARCH_PAGE_SIZE))
        page = min(page, last_page)
        first = (page - 1) * SEARCH_PAGE_SIZE
        context.update(
            results=matches[first:first + SEARCH_PAGE_SIZE], total=len(matches), total_text=grouped(len(matches)),
            first=grouped(first + 1), last=grouped(min(first + SEARCH_PAGE_SIZE, len(matches))),
            next_page=page + 1 if page < last_page else None,
            previous_page=page - 1 if page > 1 else None,
            next_first=grouped(first + SEARCH_PAGE_SIZE + 1),
            next_last=grouped(min(first + 2 * SEARCH_PAGE_SIZE, len(matches))),
            previous_first=grouped(max(1, first - SEARCH_PAGE_SIZE + 1)),
            previous_last=grouped(first),
        )
    return render(request, 'find-a-score.html', context)


def default_options(score_info):
    """The options a reader gets by pressing the button on the options page without changing anything."""
    beat_options = score_info.get('beat_division_options') or []
    beat_division = beat_options[1] if len(beat_options) > 1 else (beat_options[0] if beat_options else None)
    return {
        "style": DEFAULT_STYLE,
        "bars_at_a_time": 2,
        "beat_division": beat_division.get("value") if isinstance(beat_division, dict) else beat_division,
        "play_all": True,
        "play_selected": True,
        "play_unselected": True,
        "instruments": list(range(1, len(score_info.get('instruments', [])) + 1)),
        "pitch_description": "noteName",
        "rhythm_description": "british",
        "dot_position": "before",
        "rhythm_announcement": "onChange",
        "octave_description": "name",
        "octave_position": "before",
        "octave_announcement": "onChange",
        "include_rests": True,
        "customised": False,
        "rests": "all",
        "word_order": "rhythm_first",
        "beat_prefix": "words",
        "include_ties": True,
        "slurs": True,
        "articulations": True,
        "directions": True,
        "include_arpeggios": True,
        "describe_chords": True,
        "include_dynamics": True,
        "accidental_style": "words",
        "repetition_mode": "learning",
        "colour_position": "none",
        "colour_pitch": True,
        "rhythm_colour_mode": "none",
        "octave_colour_mode": "none",
        "key_signature_accidentals": "sounding",
        "advanced_rhythm_colours": {},
        "advanced_octave_colours": {},
        "figureNoteColours": {"C": "#FF0000", "D": "#A52A2A", "E": "#808080", "F": "#0000FF", "G": "#000000", "A": "#FFFF00", "B": "#008000"},
    }


def remember_share_link(score_obj, options_data):
    # A short link that cannot be recorded still opens the score while it is stored.
    try:
        sharing.write_record(score_obj, options_data)
    except OSError:
        logger.exception(f"Could not record the short link for {score_obj.id}")


def write_options(score_obj, options_data):
    write_json_file_atomic(score_obj.get_data_file_path() + '.opts', options_data)
    remember_share_link(score_obj, options_data)
    score_obj.clear_generated_html_state()


def store_library_entry(entry):
    if entry["source"] == "built-in":
        return TSScore.from_bytes(
            library.built_in_bytes(entry), os.path.basename(entry["path"]),
            source={"kind": "library", "value": entry["id"]},
            names={"title": entry["title"], "composer": entry["composer"]},
        )
    return TSScore.from_url(entry["url"])


def open_with_defaults(score_obj):
    """Straight to the talking score: a score nobody has chosen options for gets the defaults."""
    if score_obj.state() == TSScoreState.AWAITING_OPTIONS:
        write_options(score_obj, default_options(score_obj.info()))
        return redirect('process', score_obj.id, score_obj.filename)
    return redirect('score', score_obj.id, score_obj.filename)


def library_score(request, entry_id):
    entry = library.get(entry_id)
    if not entry:
        messages.error(request, "That score is not in the library. Search for it by composer or title.")
        return redirect('find-a-score')
    try:
        return open_with_defaults(store_library_entry(entry))
    except Exception as ex:
        messages.error(request, open_failure_message(ex))
        return redirect('find-a-score')


LIBRARY_OPEN_FAILED_MESSAGE = "This score could not be opened. Try again in a few minutes, or choose another score."
SHARED_SCORE_MISSING_MESSAGE = "The score at that link is no longer stored here. Ask whoever shared it for the file, then open it here."
SHARED_SCORE_CHANGED_MESSAGE = "The file at that link has changed since it was shared. Open it again from the library or its web address."


def shared_score(request, name):
    code = sharing.resolve(name)
    if not code:
        messages.error(request, SHARED_SCORE_MISSING_MESSAGE)
        return redirect('index')
    record = sharing.read_record(code)
    if record:
        score_obj = TSScore(id=record["id"], filename=record["filename"])
        if score_obj.state() != TSScoreState.FETCHING:
            return redirect('score', score_obj.id, score_obj.filename)
        source = record.get("source") or {}
        try:
            if source.get("kind") == "library" and library.get(source.get("value")):
                restored = store_library_entry(library.get(source["value"]))
            elif source.get("kind") == "url" and isinstance(source.get("value"), str):
                restored = TSScore.from_url(source["value"])
            else:
                messages.error(request, SHARED_SCORE_MISSING_MESSAGE)
                return redirect('index')
        except Exception as ex:
            library_source = source.get("kind") == "library"
            messages.error(request, LIBRARY_OPEN_FAILED_MESSAGE if library_source else open_failure_message(ex))
            return redirect('index')
        if restored.id != record["id"]:
            messages.error(request, SHARED_SCORE_CHANGED_MESSAGE)
            return redirect('index')
        if isinstance(record.get("options"), dict):
            write_options(restored, record["options"])
        return redirect('process', restored.id, restored.filename)

    stored = sharing.stored_score(code)
    if stored:
        return redirect('score', *stored)
    messages.error(request, SHARED_SCORE_MISSING_MESSAGE)
    return redirect('index')


def library_musicxml(request, entry_id):
    """The score's own file: read from music21's corpus, or fetched by the browser from OpenScore."""
    entry = library.get(entry_id)
    if not entry:
        messages.error(request, "That score is not in the library. Search for it by composer or title.")
        return redirect('find-a-score')
    if entry["source"] != "built-in":
        return redirect(entry["url"])
    extension = os.path.splitext(entry["path"])[1].lower()
    content_type = "application/vnd.recordare.musicxml" if extension == ".mxl" else "application/vnd.recordare.musicxml+xml"
    response = HttpResponse(library.built_in_bytes(entry), content_type=content_type)
    response['Content-Disposition'] = f'attachment; filename="{safe_export_basename(entry["title"])}{extension}"'
    return response


# The browser that opened a file is the one allowed to list it in the library.
# A signed cookie holds the codes of the scores it opened, newest last, so the
# choice survives a restart without a database.
OWNER_COOKIE = "talkingscores_owned"
OWNER_COOKIE_SALT = "talkingscores.owned"
MAX_OWNED_SCORES = 100
OWNER_COOKIE_AGE = 365 * 24 * 60 * 60


def owned_codes(request):
    value = request.get_signed_cookie(OWNER_COOKIE, default="", salt=OWNER_COOKIE_SALT)
    return [code for code in value.split(",") if sharing.SHORT_CODE_PATTERN.match(code)]


def remember_owner(request, response, score_id):
    code = sharing.short_code(score_id)
    codes = [owned for owned in owned_codes(request) if owned != code] + [code]
    response.set_signed_cookie(
        OWNER_COOKIE, ",".join(codes[-MAX_OWNED_SCORES:]), salt=OWNER_COOKIE_SALT,
        max_age=OWNER_COOKIE_AGE, httponly=True, samesite="Lax", secure=not django_settings.DEBUG,
    )


# A browser that opens a score's editing link may rewrite its talking score. A
# signed cookie holds each such score's code with the link's generation at the
# time; turning the link off raises the generation, so those entries stop counting.
EDITOR_COOKIE = "talkingscores_editing"
EDITOR_COOKIE_SALT = "talkingscores.editing"


def editor_grants(request):
    value = request.get_signed_cookie(EDITOR_COOKIE, default="", salt=EDITOR_COOKIE_SALT)
    grants = {}
    for entry in value.split(","):
        code, _, generation = entry.partition(".")
        if sharing.SHORT_CODE_PATTERN.match(code) and generation.isdigit():
            grants[code] = int(generation)
    return grants


def remember_editor(request, response, code, generation):
    grants = {held: number for held, number in editor_grants(request).items() if held != code}
    grants[code] = generation
    entries = [f"{held}.{number}" for held, number in grants.items()]
    response.set_signed_cookie(
        EDITOR_COOKIE, ",".join(entries[-MAX_OWNED_SCORES:]), salt=EDITOR_COOKIE_SALT,
        max_age=OWNER_COOKIE_AGE, httponly=True, samesite="Lax", secure=not django_settings.DEBUG,
    )


EDITING_GRANTED_FRAGMENT = "editing-granted"
EDITING_LINK_OFF_FRAGMENT = "editing-link-off"


def editing_link(request, name, token):
    """Opening a score's editing link lets this browser rewrite its talking score."""
    code = sharing.resolve(name)
    record = sharing.read_record(code) if code else None
    if not record:
        messages.error(request, SHARED_SCORE_MISSING_MESSAGE)
        return redirect('index')
    link = f"/s/{sharing.link_name(code)}"
    if not sharing.edit_token_matches(record, token):
        return redirect(f"{link}#{EDITING_LINK_OFF_FRAGMENT}")
    response = redirect(f"{link}#{EDITING_GRANTED_FRAGMENT}")
    if code not in owned_codes(request):
        remember_editor(request, response, code, sharing.edit_generation(record))
    return response


def editing_link_url(request, code, record):
    token = sharing.edit_token(record)
    if not token:
        return ""
    return request.build_absolute_uri(reverse('editing-link', args=[sharing.link_name(code), token]))


def listing_context(request, name):
    """(code, record, can change, from the library) for a short link name, or None when it opens nothing."""
    code = sharing.resolve(name)
    record = sharing.read_record(code) if code else None
    if not record:
        return None
    from_library = (record.get("source") or {}).get("kind") == "library"
    return code, record, code in owned_codes(request) and not from_library, from_library


def score_listing_status(request, name):
    found = listing_context(request, name)
    if not found:
        return JsonResponse({"known": False})
    code, record, can_change, from_library = found
    status = {
        "known": True, "listed": bool(record.get("listed")), "can_change": can_change,
        "from_library": from_library, "change_url": reverse('score-listing', args=[sharing.link_name(code)]),
        "can_rewrite": may_rewrite(request, TSScore(id=record["id"], filename=record["filename"])),
    }
    if can_change and not record.get("source"):
        status["editors"] = sharing.editors(record)
    return JsonResponse(status)


LISTING_RIGHTS_ERROR = "Tick the box to confirm you can share this score."
LISTING_SAVED_FRAGMENT = "listing-saved"


def score_listing(request, name):
    found = listing_context(request, name)
    if not found:
        messages.error(request, SHARED_SCORE_MISSING_MESSAGE)
        return redirect('index')
    code, record, can_change, from_library = found
    link = f"/s/{sharing.link_name(code)}"
    context = {"record": record, "link": link, "can_change": can_change, "from_library": from_library,
               "uploaded": not record.get("source")}
    if request.method == "POST" and can_change and context["uploaded"] and request.POST.get("editing_link"):
        if request.POST["editing_link"] == "off":
            sharing.turn_off_edit_token(code)
            done = "off"
        else:
            sharing.create_edit_token(code)
            done = "on"
        return redirect(f"{reverse('score-listing', args=[sharing.link_name(code)])}?editing_link={done}#editing-link")
    if request.method == "POST" and can_change:
        listed = request.POST.get("listing") == "listed"
        if listed and context["uploaded"] and request.POST.get("rights") != "yes":
            context.update(error=LISTING_RIGHTS_ERROR, choice="listed",
                           editors=sharing.EDITORS_ANYONE if request.POST.get("editors") == sharing.EDITORS_ANYONE
                           else sharing.EDITORS_OWNER,
                           editing_link=editing_link_url(request, code, record))
            return render(request, "listing.html", context, status=400)
        if context["uploaded"]:
            sharing.set_editors(code, request.POST.get("editors"))
        title, composer = record.get("title", ""), record.get("composer", "")
        if listed:
            # A score fetched from a web address may no longer be stored; it keeps the names it had.
            try:
                info = TSScore(id=record["id"], filename=record["filename"]).info()
                title, composer = info.get("title", "") or title, info.get("composer", "") or composer
            except Exception:
                logger.exception(f"Could not read the title of {record['id']} to list it")
        sharing.set_listed(code, listed, title, composer)
        # The talking score page is the same for every reader, so the fragment
        # is what tells its script to say the listing was saved.
        return redirect(f"{link}#{LISTING_SAVED_FRAGMENT}")
    context["choice"] = "listed" if record.get("listed") else "private"
    if can_change and context["uploaded"]:
        context.update(editors=sharing.editors(record), editing_link=editing_link_url(request, code, record),
                       editing_link_done=request.GET.get("editing_link", ""))
    return render(request, "listing.html", context)


def midi_player(request):
    return render(request, 'midi-player.html', {})
