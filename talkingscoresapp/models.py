import os
import hashlib
import ipaddress
import re
import requests
import json
import logging
import logging.handlers
import socket
from talkingscores.settings import MEDIA_ROOT
from talkingscoresapp import sharing
from urllib.parse import urlparse, urljoin, quote
import tempfile
from talkingscoreslib import Music21TalkingScore, HTMLTalkingScoreFormatter, ScoreHasNoBars, parse_score
from lib.braille_music import score_to_braille_music
from pathvalidate import sanitize_filename
import xml.etree.ElementTree as ElementTree
import zipfile
import threading
import time
import uuid
from contextlib import contextmanager

REMOTE_FETCH_TIMEOUT = 20
# The socket timeout only limits one read, so a server that dribbles a byte at a
# time can hold a worker for as long as it likes. This is the whole fetch.
REMOTE_FETCH_DEADLINE_SECONDS = 30
MAX_REMOTE_SCORE_BYTES = 10 * 1024 * 1024
MAX_REMOTE_REDIRECTS = 5

# A score id is the SHA-256 of the file content, so it is always 64 lower-case hex digits.
SCORE_ID_PATTERN = re.compile(r"^[0-9a-f]{64}$")

# A generation run refreshes its lock file while it works. A lock that has not
# been refreshed for this long belongs to a dead run and is taken over.
GENERATION_LOCK_STALE_SECONDS = 180
GENERATION_HEARTBEAT_SECONDS = 15

# Sizes for the pieces of a compressed .mxl archive that are read into memory.
MAX_CONTAINER_MANIFEST_BYTES = 64 * 1024
# An archive may not expand to more than a plain file is allowed to be, so a
# small upload cannot become a large parse.
MAX_EXTRACTED_SCORE_BYTES = MAX_REMOTE_SCORE_BYTES

# NAT64 prefixes translate an IPv6 address into an IPv4 one, so a "public"
# IPv6 address in one of these ranges can reach a private IPv4 host.
NAT64_NETWORKS = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))

# The remote fetch never goes through a proxy: the address check applies to
# the host the request actually connects to.
NO_PROXIES = {"http": None, "https": None}

PAGE_TEMPLATE_PATHS = [
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", name)
    for name in ("talkingscore.html", "beats.html")
]
GENERATION_FAILED_MESSAGE = "The talking score could not be made from this file."
NO_MUSIC_MESSAGE = ("This file holds no bars of music. Export the score again from your music "
                    "program with at least one part, then open it.")

# Part of every cached page, text and braille file name. A cache written under an
# older number was made by code that wrote different words or markup, so it is
# never served again and the score is written out afresh. Raise it with any change
# to lib/talkingscore.html or the engine that changes what a written page holds.
PAGE_FORMAT = 3
EXPORT_THEMES = ("light", "dark", None)

_generation_slots = None
_generation_slots_guard = threading.Lock()


def generation_slots():
    global _generation_slots
    from django.conf import settings
    with _generation_slots_guard:
        if _generation_slots is None:
            _generation_slots = threading.BoundedSemaphore(max(1, settings.SCORE_GENERATION_CONCURRENCY))
        return _generation_slots


class ScoreGenerationInProgress(Exception):
    """Another process or thread holds the generation lock for this score."""


def pickup_bar_of(formatter):
    """The bar a written talking score reads as its pickup bar, or None."""
    segments = getattr(formatter, "segments", None)
    if not isinstance(segments, (list, tuple)):
        return None
    pickup = next((segment.start_bar for segment in segments if getattr(segment, "is_pickup", False)), None)
    return pickup if isinstance(pickup, int) else None


def printed_labels_of(formatter):
    """{bar: label} for each bar whose printed label differs from its place in the count."""
    labels = getattr(getattr(formatter, "score", None), "bar_labels", None)
    if not isinstance(labels, dict):
        return {}
    return {number: label for number, label in labels.items() if label != str(number)}


class RemoteAddressNotAllowed(ValueError):
    """The URL points at a host that is not a public internet address."""


class RemoteHostNotFound(ValueError):
    """The URL's host name has no DNS record."""


class RemoteFetchRefused(ValueError):
    """The URL cannot be fetched for a reason the person can act on; the message is shown to them."""


def is_public_ip(address):
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip.sixtofour is not None:
            ip = ip.sixtofour
        elif ip.teredo is not None:
            ip = ip.teredo[1]
        elif any(ip in network for network in NAT64_NETWORKS):
            return False
    # is_global also excludes the shared address space 100.64.0.0/10 and the
    # IETF protocol ranges that is_private alone lets through.
    return ip.is_global and not (
        ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or getattr(ip, "is_site_local", False)
    )


def check_url_targets_public_host(url):
    """Return the parsed URL and one checked address, or raise.

    Every address the host resolves to has to be a public internet address. The
    address returned is the one the request is then pinned to: resolving again
    inside the HTTP client would let a host whose DNS answer changes between the
    two lookups reach a private address after passing this check.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise RemoteFetchRefused("Enter a link that starts with https:// or http://.")
    host = parsed.hostname
    if not host:
        raise RemoteAddressNotAllowed("The URL has no host name.")
    try:
        results = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise RemoteHostNotFound(f"The host {host} could not be found.") from exc
    addresses = {result[4][0] for result in results}
    if not addresses:
        raise RemoteHostNotFound(f"The host {host} could not be found.")
    for address in addresses:
        if not is_public_ip(address):
            raise RemoteAddressNotAllowed(f"The host {host} is not a public internet address.")
    return parsed, sorted(addresses)[0]


class PinnedHostAdapter(requests.adapters.HTTPAdapter):
    """Connects to a checked address while still presenting the real host name.

    The URL handed to requests carries the address, so no second DNS lookup can
    take place; the certificate is still checked against the name the person
    typed, and the Host header still names it.
    """

    def __init__(self, hostname, secure, **kwargs):
        self.hostname = hostname
        self.secure = secure
        super().__init__(**kwargs)

    def init_poolmanager(self, *args, **kwargs):
        # Both settings belong to a TLS connection; a plain one refuses them.
        if self.secure:
            kwargs["server_hostname"] = self.hostname
            kwargs["assert_hostname"] = self.hostname
        return super().init_poolmanager(*args, **kwargs)


def pinned_url(parsed, address):
    """The URL rewritten to connect to one address, keeping everything else."""
    host = f"[{address}]" if ":" in address else address
    netloc = f"{host}:{parsed.port}" if parsed.port else host
    return parsed._replace(netloc=netloc).geturl()


def fetch_remote_score(url):
    """Download a score over HTTP, checking every redirect hop against the public-host rule."""
    current_url = url
    deadline = time.monotonic() + REMOTE_FETCH_DEADLINE_SECONDS
    for _ in range(MAX_REMOTE_REDIRECTS + 1):
        parsed, address = check_url_targets_public_host(current_url)
        session = requests.Session()
        session.trust_env = False
        session.mount(f"{parsed.scheme}://", PinnedHostAdapter(parsed.hostname, parsed.scheme == "https"))
        try:
            response = session.get(
                pinned_url(parsed, address),
                headers={"Host": parsed.netloc},
                timeout=REMOTE_FETCH_TIMEOUT,
                stream=True,
                allow_redirects=False,
                proxies=NO_PROXIES,
            )
            if 300 <= response.status_code < 400:
                location = response.headers.get("Location")
                response.close()
                if not location:
                    raise RemoteFetchRefused("That link does not lead to a file. Paste a link straight to the file.")
                current_url = urljoin(current_url, location)
                continue
            response.raise_for_status()
            declared = response.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > MAX_REMOTE_SCORE_BYTES:
                raise RemoteFetchRefused("The file at that link is larger than 10 MB. Choose a smaller file.")
            return read_within_deadline(response.raw, deadline), current_url
        finally:
            session.close()
    raise RemoteFetchRefused("That link passes through too many pages to reach the file. Paste a link straight to the file.")



def read_within_deadline(raw, deadline):
    """The body of a streamed response, refused once it passes 10 MB or the deadline.

    read1 returns whatever one socket read brings, so a server sending a byte at a
    time still comes back to the deadline check within one read timeout; a
    fixed-size read would wait for the whole chunk however long that takes."""
    file_chunks = []
    total_bytes = 0
    while True:
        if time.monotonic() > deadline:
            raise RemoteFetchRefused("The file at that link took too long to download. Try again, or save the file to your device and open it from there.")
        chunk = raw.read1(65536, decode_content=True)
        if not chunk:
            return b"".join(file_chunks)
        total_bytes += len(chunk)
        if total_bytes > MAX_REMOTE_SCORE_BYTES:
            raise RemoteFetchRefused("The file at that link is larger than 10 MB. Choose a smaller file.")
        file_chunks.append(chunk)

def configure_score_logger():
    score_logger = logging.getLogger("TSScore")
    score_logger.setLevel(logging.DEBUG)

    if getattr(score_logger, "_talkingscores_configured", False):
        return score_logger

    console_handler = logging.StreamHandler()
    os.makedirs(MEDIA_ROOT, exist_ok=True)
    # The log is on the same disk as the scores, so it is capped rather than
    # left to grow until there is no room to write one.
    file_handler = logging.handlers.RotatingFileHandler(
        os.path.join(MEDIA_ROOT, "log1.txt"), maxBytes=5 * 1024 * 1024, backupCount=3)
    console_handler.setLevel(logging.DEBUG)
    file_handler.setLevel(logging.INFO)
    console_format = logging.Formatter("Ln %(lineno)d - %(message)s")
    file_format = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    console_handler.setFormatter(console_format)
    file_handler.setFormatter(file_format)
    score_logger.addHandler(console_handler)
    score_logger.addHandler(file_handler)
    score_logger._talkingscores_configured = True
    return score_logger


logger = configure_score_logger()


def remove_file_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def remove_directory_if_empty(path):
    try:
        os.rmdir(path)
    except OSError:
        pass


def hashfile(afile, hasher, blocksize=65536):
    buf = afile.read(blocksize)
    while len(buf) > 0:
        hasher.update(buf)
        buf = afile.read(blocksize)
    return hasher.hexdigest()


def rootfile_from_container(zip_ref):
    """Return the score path named by META-INF/container.xml, or None when the archive has no usable manifest."""
    try:
        manifest_info = zip_ref.getinfo("META-INF/container.xml")
    except KeyError:
        return None
    if manifest_info.file_size > MAX_CONTAINER_MANIFEST_BYTES:
        return None
    container_xml = zip_ref.read(manifest_info)
    # Entity declarations can expand to far more than the manifest's size.
    # The manifest may be UTF-16, so the markers are checked in that encoding too.
    for marker in ("<!ENTITY", "<!DOCTYPE"):
        for encoding in ("utf-8", "utf-16-le", "utf-16-be"):
            if marker.encode(encoding) in container_xml:
                return None
    try:
        root = ElementTree.fromstring(container_xml)
    except ElementTree.ParseError:
        return None
    for element in root.iter():
        if element.tag.split("}")[-1] == "rootfile":
            full_path = element.get("full-path")
            if full_path and full_path in zip_ref.namelist():
                return full_path
    return None


def extract_musicxml_from_mxl(mxl_path, output_path):
    """
    Extract MusicXML content from a .mxl file (compressed MusicXML).
    Returns the path to the extracted .musicxml file.
    """
    try:
        with zipfile.ZipFile(mxl_path, 'r') as zip_ref:
            file_list = zip_ref.namelist()
            logger.info(f"Files in MXL archive: {file_list}")

            # The manifest names the score; the name-based search is only a fallback for archives without one.
            manifest_rootfile = rootfile_from_container(zip_ref)
            musicxml_candidates = [manifest_rootfile] if manifest_rootfile else []
            
            if not manifest_rootfile:
                for filename in file_list:
                    if filename.startswith('META-INF/') or filename.startswith('__MACOSX/'):
                        continue

                    if filename.lower().endswith(('.xml', '.musicxml')):
                        musicxml_candidates.append(filename)
                        break
            
            if not musicxml_candidates:
                non_meta_files = [f for f in file_list if not f.startswith(('META-INF/', '__MACOSX/'))]
                if non_meta_files:
                    musicxml_candidates = [non_meta_files[0]]

            if not musicxml_candidates:
                raise Exception("No MusicXML content found in the .mxl file.")

            musicxml_file = musicxml_candidates[0]
            logger.info(f"Extracting MusicXML file: {musicxml_file}")

            # The archive header can lie about the uncompressed size, so the
            # cap is applied to the bytes actually read.
            with zip_ref.open(musicxml_file) as source:
                content = source.read(MAX_EXTRACTED_SCORE_BYTES + 1)
            if len(content) > MAX_EXTRACTED_SCORE_BYTES:
                raise Exception("The MusicXML inside the .mxl file is too large.")

            with open(output_path, 'wb') as target:
                target.write(content)
            
            logger.info(f"Successfully extracted MusicXML to: {output_path}")
            return output_path
            
    except zipfile.BadZipFile:
        raise Exception("The .mxl file is not a valid zip archive.")
    except Exception as e:
        logger.error(f"Error extracting MXL file: {e}")
        raise Exception(f"Failed to extract MusicXML from .mxl file: {e}")


def write_text_file_atomic(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Line endings are written as given: braille files need CR LF on every platform.
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        newline="",
        dir=os.path.dirname(path),
        delete=False,
    ) as temp_file:
        temp_file.write(content)
        temp_path = temp_file.name
    try:
        os.replace(temp_path, path)
    except OSError:
        remove_file_quietly(temp_path)
        raise


# The elements that may come before <identification> in a score, in the order MusicXML requires.
SCORE_HEADER_TAGS = ("work", "movement-number", "movement-title")


def write_score_names(path, title, composer):
    """Set a MusicXML file's work title and composer, and drop its movement title.

    Only for files from the library: the file is parsed without the safeguards
    an upload gets.
    """
    tree = ElementTree.parse(path)
    root = tree.getroot()
    if title:
        for element in root.findall("movement-title"):
            root.remove(element)
        work = root.find("work")
        if work is None:
            work = ElementTree.Element("work")
            root.insert(0, work)
        work_title = work.find("work-title")
        if work_title is None:
            work_title = ElementTree.SubElement(work, "work-title")
        work_title.text = title
    if composer:
        identification = root.find("identification")
        if identification is None:
            identification = ElementTree.Element("identification")
            position = sum(1 for child in root if child.tag in SCORE_HEADER_TAGS)
            root.insert(position, identification)
        creators = [element for element in identification.findall("creator") if element.get("type") == "composer"]
        if not creators:
            creator = ElementTree.Element("creator", {"type": "composer"})
            identification.insert(0, creator)
            creators = [creator]
        creators[0].text = composer
    tree.write(path, encoding="utf-8", xml_declaration=True)


class TSScoreState(object):
    IDLE = "idle"
    FETCHING = "fetching"
    AWAITING_OPTIONS = "awaiting options"
    AWAITING_PROCESSING = "awaiting processing"
    PROCESSED = "processed"


class TSScore(object):

    logger = logging.getLogger("TSScore")

    def __init__(self, id=None, initial_state=TSScoreState.IDLE, url=None, filename=None):
        self._state = initial_state
        self.url = url
        self.id = id
        self.filename = filename

    def state(self):
        try:
            data_filepath = self.get_data_file_path()
        except ValueError:
            # A filename that sanitises to nothing can never have a stored file.
            return TSScoreState.FETCHING
        if not data_filepath:
            return TSScoreState.FETCHING
        opts_filepath = data_filepath + '.opts'

        if not os.path.exists(data_filepath):
            return TSScoreState.FETCHING
        elif not os.path.exists(opts_filepath):
            return TSScoreState.AWAITING_OPTIONS
        else:
            return TSScoreState.PROCESSED

    def info(self):
        # A score that was never uploaded has no file. Returning placeholder
        # information for one would let a made-up address write options and
        # create a directory for a score that does not exist.
        data_filepath = self.get_data_file_path()
        if not data_filepath or not os.path.isfile(data_filepath):
            raise FileNotFoundError(data_filepath or "no score path")
        score = Music21TalkingScore(data_filepath)
        return {
            'title': score.get_title(),
            'composer': score.get_composer(),
            'time_signature': score.get_initial_time_signature(),
            'key_signature': score.get_initial_key_signature(),
            'tempo': score.get_initial_tempo(),
            'instruments': score.get_instruments(),
            'number_of_bars': score.get_number_of_bars(),
            'number_of_parts': score.get_number_of_parts(),
            'rhythm_range': score.get_rhythm_range(),
            'octave_range': score.get_octave_range(),
            'beat_division_options': score.get_beat_division_options(),
        }

    def get_data_file_path(self, root=MEDIA_ROOT):
        if not self.id or not self.filename:
            return None
        if not SCORE_ID_PATTERN.match(self.id):
            raise ValueError("Score id must be 64 lower-case hex digits.")

        # The filename is user supplied, so path components are stripped before it is joined.
        safe_filename = os.path.basename(self.filename)
        safe_filename = sanitize_filename(safe_filename)
        if not safe_filename or safe_filename.strip(".") == "":
            raise ValueError("Score filename is empty after sanitising.")

        # Only the code paths that write a file create its directory.
        return os.path.join(root, self.id, safe_filename)

    def _page_cache_path(self, suffix):
        data_path = self.get_data_file_path()
        return f"{data_path}.p{PAGE_FORMAT}.{suffix}" if data_path else None

    def get_html_cache_file_path(self):
        return self._page_cache_path("html")

    def get_export_cache_file_path(self, export_theme):
        return self._page_cache_path(f"export-{export_theme or 'plain'}.html")

    def get_text_cache_file_path(self):
        return self._page_cache_path("txt")

    def get_braille_cache_file_path(self):
        return self._page_cache_path("brf")

    def get_pickup_file_path(self):
        return self._page_cache_path("pickup")

    def pickup_bar(self):
        """The number of the bar the page reads as the pickup bar, or None when it has none or has not been written."""
        number = self._bar_names().get("pickupBar")
        return number if isinstance(number, int) else None

    def printed_labels(self):
        """{bar: label} for each bar the page prints another label on. Empty for a page written without them."""
        labels = self._bar_names().get("printed")
        return {int(number): label for number, label in labels.items()} if isinstance(labels, dict) else {}

    def _bar_names(self):
        try:
            with open(self.get_pickup_file_path(), "r", encoding="utf-8") as names_file:
                names = json.load(names_file)
        except (OSError, TypeError, json.JSONDecodeError):
            return {}
        return names if isinstance(names, dict) else {}

    def _remove_older_format_caches(self):
        """Remove pages, text and braille written under another PAGE_FORMAT, which are never served."""
        data_path = self.get_data_file_path()
        folder, name = os.path.split(data_path)
        current = re.compile(re.escape(name) + r"\.p%d\." % PAGE_FORMAT)
        older = re.compile(re.escape(name) + r"\.(?:p\d+\.)?(?:html|txt|brf|pickup|export-\w+\.html)$")
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for entry in names:
            if older.match(entry) and not current.match(entry):
                remove_file_quietly(os.path.join(folder, entry))

    def get_braille_music_cache_file_path(self):
        data_path = self.get_data_file_path()
        return data_path + ".music.brf" if data_path else None

    def get_processing_status_file_path(self):
        data_path = self.get_data_file_path()
        return data_path + ".status" if data_path else None

    def get_generation_lock_file_path(self):
        data_path = self.get_data_file_path()
        return data_path + ".lock" if data_path else None

    def get_from_image_marker_path(self):
        data_path = self.get_data_file_path()
        return data_path + ".from-image" if data_path else None

    def mark_read_from_image(self):
        """Record that a reader program wrote this score from a PDF or photo, so its page says so."""
        write_text_file_atomic(self.get_from_image_marker_path(), "")
        # A cached page made before the marker existed would not carry the note.
        for path in (self.get_html_cache_file_path(), self.get_processing_status_file_path()):
            if path:
                remove_file_quietly(path)

    def read_from_image(self):
        marker_path = self.get_from_image_marker_path()
        return bool(marker_path) and os.path.exists(marker_path)

    def options_epoch(self):
        """A digest of the current options file, so a run started under older options can tell they changed."""
        data_path = self.get_data_file_path()
        if not data_path:
            return None
        try:
            with open(data_path + ".opts", "rb") as options_file:
                return hashlib.sha256(options_file.read()).hexdigest()
        except OSError:
            return None

    # The lock is a file holding a random token. Only the holder of the token
    # refreshes, releases or reports a result under that lock, so a run that
    # was taken over as stale cannot disturb its successor.
    _lock_token = None

    def _read_generation_lock(self):
        lock_path = self.get_generation_lock_file_path()
        if not lock_path:
            return None
        try:
            with open(lock_path, "r", encoding="utf-8") as lock_file:
                data = json.load(lock_file)
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def _generation_lock_is_stale(self):
        # Every refresh replaces the file, so its modification time is the
        # last heartbeat regardless of what the writer's clock said.
        lock_path = self.get_generation_lock_file_path()
        try:
            last_updated = os.path.getmtime(lock_path)
        except OSError:
            return True
        return time.time() - last_updated > GENERATION_LOCK_STALE_SECONDS

    def generation_is_live(self):
        """True while some run holds a lock that is still being refreshed."""
        lock_path = self.get_generation_lock_file_path()
        if not lock_path or not os.path.exists(lock_path):
            return False
        return not self._generation_lock_is_stale()

    def _write_generation_lock_file(self, lock_path, token):
        fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY | os.O_EXCL)
        with os.fdopen(fd, "w", encoding="utf-8") as lock_file:
            json.dump({"token": token, "pid": os.getpid(), "updated": time.time()}, lock_file)

    def _replace_generation_lock_file(self, lock_path, token):
        """Swap the lock file for one holding token in a single rename, then confirm the token stuck."""
        temp_path = f"{lock_path}.{uuid.uuid4().hex}.tmp"
        try:
            self._write_generation_lock_file(temp_path, token)
            os.replace(temp_path, lock_path)
        finally:
            remove_file_quietly(temp_path)
        lock = self._read_generation_lock()
        return bool(lock) and lock.get("token") == token

    def acquire_generation_lock(self):
        """Take the per-score lock. Returns False when a live run already holds it."""
        lock_path = self.get_generation_lock_file_path()
        if not lock_path:
            return False
        os.makedirs(os.path.dirname(lock_path), exist_ok=True)
        token = uuid.uuid4().hex
        try:
            self._write_generation_lock_file(lock_path, token)
        except FileExistsError:
            if not self._generation_lock_is_stale():
                return False
            self.logger.warning(f"Taking over a stale generation lock for {self.id}/{self.filename}")
            # Two takeovers racing each rename their own file into place; the
            # re-read after the rename tells the loser it did not win.
            if not self._replace_generation_lock_file(lock_path, token):
                return False
        self._lock_token = token
        return True

    def _owns_generation_lock(self):
        if not self._lock_token:
            return False
        lock = self._read_generation_lock()
        return bool(lock) and lock.get("token") == self._lock_token

    def refresh_generation_lock(self):
        """Mark the lock as live. Returns False once another run has taken it over.

        A failure to write the file raises OSError so the caller can tell a
        disk problem from a lost lock.
        """
        if not self._owns_generation_lock():
            return False
        return self._replace_generation_lock_file(self.get_generation_lock_file_path(), self._lock_token)

    def release_generation_lock(self):
        """Remove the lock, but only when this object holds it."""
        if self._owns_generation_lock():
            remove_file_quietly(self.get_generation_lock_file_path())
        self._lock_token = None

    @contextmanager
    def _generation_heartbeat(self, epoch=None, with_status=False):
        """Refresh the lock (and optionally the status file) while a run is in progress."""
        stop = threading.Event()

        def beat():
            while not stop.wait(GENERATION_HEARTBEAT_SECONDS):
                try:
                    if not self.refresh_generation_lock():
                        return
                    if with_status:
                        self._write_processing_status("processing", "Writing out the bars.", epoch=epoch)
                except OSError:
                    # A passing disk error is retried on the next beat; the lock
                    # only goes stale if the errors last the whole stale window.
                    self.logger.warning(f"Could not refresh the generation lock for {self.id}/{self.filename}", exc_info=True)

        thread = threading.Thread(target=beat, daemon=True)
        thread.start()
        try:
            yield
        finally:
            # The thread must be finished before a terminal status is written,
            # or a late heartbeat could overwrite it with "processing".
            stop.set()
            thread.join()

    def _is_html_cache_fresh(self, html_path, data_path):
        if not html_path or not os.path.exists(html_path):
            return False

        html_mtime = os.path.getmtime(html_path)
        # A saved page made before the page template last changed is made again,
        # or it keeps the old markup under the new stylesheets.
        source_paths = [data_path, data_path + ".opts", *PAGE_TEMPLATE_PATHS]
        return all(not os.path.exists(path) or os.path.getmtime(path) <= html_mtime for path in source_paths)

    def _write_processing_status(self, status, message="", epoch=None):
        """Write the status file, unless the options changed since the run identified by epoch began."""
        status_path = self.get_processing_status_file_path()
        if not status_path:
            return
        if epoch is not None and self.options_epoch() != epoch:
            return
        os.makedirs(os.path.dirname(status_path), exist_ok=True)
        status_data = {
            "status": status,
            "message": message,
            "updated": time.time(),
        }
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=os.path.dirname(status_path),
            delete=False,
        ) as status_file:
            json.dump(status_data, status_file)
            temp_status_path = status_file.name
        try:
            os.replace(temp_status_path, status_path)
        except OSError:
            remove_file_quietly(temp_status_path)
            raise

    def processing_status(self):
        status_path = self.get_processing_status_file_path()
        if not status_path or not os.path.exists(status_path):
            return {"status": "pending", "message": ""}
        try:
            with open(status_path, "r", encoding="utf-8") as status_file:
                return json.load(status_file)
        except (OSError, json.JSONDecodeError):
            return {"status": "unknown", "message": "Checking on the talking score"}

    def clear_generated_html_state(self):
        exports = tuple(self.get_export_cache_file_path(theme) for theme in EXPORT_THEMES)
        for path in (self.get_html_cache_file_path(), self.get_text_cache_file_path(),
                     self.get_braille_cache_file_path(), self.get_pickup_file_path(),
                     self.get_processing_status_file_path()) + exports:
            if path and os.path.exists(path):
                os.remove(path)

    def start_background_processing(self):
        """Generate the score on a background thread. Returns False when a run is already under way."""
        if not self.acquire_generation_lock():
            return False

        try:
            epoch = self.options_epoch()
            if self._is_html_cache_fresh(self.get_html_cache_file_path(), self.get_data_file_path()):
                self._write_processing_status("complete", "Talking score ready.", epoch=epoch)
                self.release_generation_lock()
                return True
            self._write_processing_status("processing", "Writing out the bars.", epoch=epoch)

            def generate():
                try:
                    with self._generation_heartbeat(epoch=epoch, with_status=True):
                        self._generate_html(export_theme=None, export_mode=False, epoch=epoch)
                    status, message = "complete", "Talking score ready."
                except Exception:
                    self.logger.exception(f"Background score generation failed for {self.id}/{self.filename}")
                    status, message = "failed", GENERATION_FAILED_MESSAGE
                try:
                    # A run that lost its lock to a takeover must not report over the newer run.
                    if self._owns_generation_lock():
                        self._write_processing_status(status, message, epoch=epoch)
                except Exception:
                    self.logger.exception(f"Could not record the result for {self.id}/{self.filename}")
                finally:
                    self.release_generation_lock()

            threading.Thread(target=generate, daemon=True).start()
        except Exception:
            self.release_generation_lock()
            raise
        return True

    def html(self, export_theme=None, export_mode=False, force_refresh=False, raise_errors=False):
        """Return the score HTML, generating it under the per-score lock when the cache is missing or stale."""
        data_path = self.get_data_file_path()
        if not data_path:
            return "<h1>This score is no longer stored here</h1><p>Open the file again to make a new talking score.</p><p><a href=\"/\">Talking Scores home</a></p>"

        html_cache_path = (self.get_export_cache_file_path(export_theme) if export_mode
                           else self.get_html_cache_file_path())
        if not force_refresh and self._is_html_cache_fresh(html_cache_path, data_path):
            with open(html_cache_path, "r", encoding="utf-8") as html_file:
                return html_file.read()

        if not self.acquire_generation_lock():
            raise ScoreGenerationInProgress(f"Score {self.id} is already being generated.")
        try:
            with self._generation_heartbeat():
                return self._generate_html(export_theme=export_theme, export_mode=export_mode, epoch=self.options_epoch())
        except Exception:
            if raise_errors:
                raise
            return "<h1>The talking score could not be made</h1><p>Talking Scores could not finish writing out this file. Try a different MusicXML file.</p><p><a href=\"/\">Open a different score</a></p>"
        finally:
            self.release_generation_lock()

    def export_text(self, braille=False):
        """The text or braille download. Both are written when the page is generated."""
        cache_path = self.get_braille_cache_file_path() if braille else self.get_text_cache_file_path()
        data_path = self.get_data_file_path()
        if not cache_path or not self._is_html_cache_fresh(cache_path, data_path):
            self.html(force_refresh=True, raise_errors=True)
        if not cache_path or not os.path.exists(cache_path):
            raise FileNotFoundError(f"The {'braille' if braille else 'text'} export for score {self.id} was not written.")
        with open(cache_path, "r", encoding="utf-8", newline="") as cache_file:
            return cache_file.read()

    def export_braille_music(self):
        """The score in braille music notation, written on first request.

        It depends on the score file alone, not on the reading options, so it
        is kept until the file changes. Raises BrailleMusicError when no part
        could be transcribed.
        """
        data_path = self.get_data_file_path()
        cache_path = self.get_braille_music_cache_file_path()
        if not data_path or not os.path.exists(data_path):
            raise FileNotFoundError(f"Score {self.id} has no stored file.")
        if not (os.path.exists(cache_path) and os.path.getmtime(cache_path) >= os.path.getmtime(data_path)):
            with generation_slots():
                facts = Music21TalkingScore(data_path)
                # A fresh copy keeps the bar numbers the file prints; the talking
                # score renumbers its own copy from the first bar.
                content = score_to_braille_music(parse_score(data_path), title=facts.get_title(),
                                                 composer=facts.get_composer())
            write_text_file_atomic(cache_path, content)
            return content
        with open(cache_path, "r", encoding="utf-8", newline="") as cache_file:
            return cache_file.read()

    def _generate_html(self, export_theme, export_mode, epoch):
        """Render the score. The caller holds the generation lock."""
        data_path = self.get_data_file_path()
        html_cache_path = self.get_html_cache_file_path()

        # A name can carry a character a URL reads as punctuation, such as a hash,
        # so the name is escaped before it goes into a link the page follows.
        url_filename = quote(self.filename)
        web_path = f"/midis/{self.id}/{url_filename}"
        download_html_url = f"/download/html/{self.id}/{url_filename}"
        download_text_url = f"/download/text/{self.id}/{url_filename}"
        download_braille_url = f"/download/braille/{self.id}/{url_filename}"
        options_url = f"/score_options/{self.id}/{url_filename}"
        midi_output_path = os.path.join(MEDIA_ROOT, self.id)
        os.makedirs(midi_output_path, exist_ok=True)
        
        self.logger.info(f"Dynamically generating HTML for {data_path}")
        try:
            with generation_slots():
                return self._render_html(data_path, html_cache_path, export_theme, export_mode, epoch,
                                         midi_output_path, web_path, download_html_url, download_text_url,
                                         download_braille_url, options_url)
        except Exception:
            self.logger.exception(f"Failed to generate HTML from score {data_path}")
            raise

    def _render_html(self, data_path, html_cache_path, export_theme, export_mode, epoch, midi_output_path,
                     web_path, download_html_url, download_text_url, download_braille_url, options_url):
        mxmlScore = Music21TalkingScore(data_path)
        tsf = HTMLTalkingScoreFormatter(mxmlScore)
        html_content = tsf.generateHTML(
            output_path=midi_output_path,
            web_path=web_path,
            download_html_url=download_html_url,
            export_theme=export_theme,
            export_mode=export_mode,
            download_text_url=download_text_url,
            download_braille_url=download_braille_url,
            options_url=options_url,
            share_path="" if export_mode else sharing.share_path(self, mxmlScore.get_title()),
            share_kept=self.source() is not None,
            read_from_image=self.read_from_image(),
        )
        # Options that changed during the run belong to a newer run, which writes its own cache.
        if self.options_epoch() == epoch:
            if export_mode:
                write_text_file_atomic(self.get_export_cache_file_path(export_theme), html_content)
            elif html_cache_path:
                self._remove_older_format_caches()
                write_text_file_atomic(html_cache_path, html_content)
                write_text_file_atomic(self.get_text_cache_file_path(), tsf.render_text())
                write_text_file_atomic(self.get_braille_cache_file_path(), tsf.render_braille())
                # A saved MIDI file names its bars the way the page does.
                write_text_file_atomic(self.get_pickup_file_path(), json.dumps(
                    {"pickupBar": pickup_bar_of(tsf), "printed": printed_labels_of(tsf)}))
        return html_content

    @classmethod
    def from_uploaded_file(cls, uploaded_file):
        score = cls()

        uploaded_file.seek(0)
        score.id = hashfile(uploaded_file, hashlib.sha256())
        
        sanitized_name = sanitize_filename(uploaded_file.name.replace("'", "").replace("\"", ""))
        base_name = os.path.splitext(sanitized_name)[0]
        original_extension = os.path.splitext(sanitized_name)[1].lower()
        
        score.filename = f"{base_name}.musicxml"

        destination_path = score.get_data_file_path()
        if not destination_path:
            raise Exception("Could not determine file destination path.")
        os.makedirs(os.path.dirname(destination_path), exist_ok=True)

        # The id is the digest of these bytes, so a stored file under it already
        # holds them. Its options stay, so every link to its talking score still
        # opens it, and the reader who uploaded it again lands on the same page.
        if os.path.isfile(destination_path) and os.path.getsize(destination_path) > 0:
            return score

        uploaded_file.seek(0)
        
        if original_extension == '.mxl':
            score.logger.info(f"Processing .mxl file: {uploaded_file.name}")

            with tempfile.NamedTemporaryFile(suffix='.mxl', delete=False) as temp_mxl:
                for chunk in uploaded_file.chunks():
                    temp_mxl.write(chunk)
                temp_mxl_path = temp_mxl.name

            try:
                extract_musicxml_from_mxl(temp_mxl_path, destination_path)
                score.logger.info(f"Successfully extracted MusicXML from .mxl to {destination_path}")
            finally:
                remove_file_quietly(temp_mxl_path)
        else:
            with open(destination_path, 'wb+') as destination:
                for chunk in uploaded_file.chunks():
                    destination.write(chunk)
        
        # A file that turns out not to be a score is not kept: it would otherwise
        # sit in the media directory for ever, since nothing reaches it again.
        try:
            Music21TalkingScore(destination_path)
        except Exception as e:
            logger.exception(f"Uploaded file failed validation at final destination: {destination_path}")
            remove_file_quietly(destination_path)
            remove_directory_if_empty(os.path.dirname(destination_path))
            raise e

        return score

    @classmethod
    def from_url(cls, url):
        file_content, final_url = fetch_remote_score(url)
        original_filename = os.path.basename(urlparse(final_url).path)
        score = cls.from_bytes(file_content, original_filename, source={"kind": "url", "value": final_url})
        score.url = url
        return score

    @classmethod
    def from_bytes(cls, file_content, original_filename, source=None, names=None):
        """Store a score held in memory: a fetched link or a file from the library.

        source, when given, records where the bytes came from, so a share link can
        fetch them again after the stored copy has been cleaned up. names, a dict
        with "title" and "composer", replaces what the file itself says, for a
        trusted file whose own names are a file name or a scanning error.
        """
        score = cls()
        score.id = hashlib.sha256(file_content).hexdigest()

        sanitized_name = sanitize_filename(original_filename.replace("'", "").replace("\"", ""))
        base_name = os.path.splitext(sanitized_name)[0]
        original_extension = os.path.splitext(sanitized_name)[1].lower()

        score.filename = f"{base_name}.musicxml"

        destination_path = score.get_data_file_path()
        os.makedirs(os.path.dirname(destination_path), exist_ok=True)

        # The id is the digest of these bytes, so a stored file under it already
        # holds them. Writing it again would make the cached talking score look stale.
        if os.path.isfile(destination_path) and os.path.getsize(destination_path) > 0:
            if source:
                write_text_file_atomic(destination_path + ".source", json.dumps(source))
            return score

        if original_extension == '.mxl':
            score.logger.info(f"Processing .mxl file: {original_filename}")

            with tempfile.NamedTemporaryFile(suffix='.mxl', delete=False) as temp_mxl:
                temp_mxl.write(file_content)
                temp_mxl_path = temp_mxl.name

            try:
                extract_musicxml_from_mxl(temp_mxl_path, destination_path)
                score.logger.info(f"Successfully extracted MusicXML from .mxl to {destination_path}")
            finally:
                remove_file_quietly(temp_mxl_path)
        else:
            with open(destination_path, 'wb') as f:
                f.write(file_content)

        if names:
            write_score_names(destination_path, names.get("title"), names.get("composer"))

        # A file that is not a score is not kept, so fetching it again reads it again
        # rather than finding it stored.
        try:
            Music21TalkingScore(destination_path)
        except Exception as e:
            logger.exception(f"Fetched file failed validation at final destination: {destination_path}")
            remove_file_quietly(destination_path)
            remove_directory_if_empty(os.path.dirname(destination_path))
            raise e

        if source:
            write_text_file_atomic(destination_path + ".source", json.dumps(source))

        return score

    def source(self):
        """Where the stored file came from, as from_bytes recorded it, or None for an upload."""
        data_path = self.get_data_file_path()
        try:
            with open(data_path + ".source", "r", encoding="utf-8") as source_file:
                source = json.load(source_file)
        except (OSError, TypeError, json.JSONDecodeError):
            return None
        if isinstance(source, dict) and source.get("kind") in ("url", "library") and isinstance(source.get("value"), str):
            return source
        return None
