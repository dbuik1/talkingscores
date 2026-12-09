# Talking Scores

A separate version of
[Talking Scores by Ben Timms](https://github.com/bentimms/talkingscores), which
turns a MusicXML score into a talking score: bars written out as words, with
playback of any range of bars in the browser. The original is still running;
this version carries changes that have not been merged into it, among them the
reader page, styles, downloads, sampled playback and reading aloud listed on
the change log page.

The code is released under the MIT licence in `LICENCE.txt`: the original is
copyright 2019 Ben Timms, and the changes in this version are copyright
2025-2026 David Buik. Both notices stay with every copy of this code.

## Prerequisites

1. Python 3.13, the version named in `.python-version` and the one the tests
   run on in CI. On Windows:
   ```
   py -3.13 --version
   ```

## Installation

1. Create a virtual environment for the python requirements
   ```powershell
   py -3.13 -m venv venv
   ```
1. Install the required python modules
   ```powershell
   .\venv\Scripts\python.exe -m pip install --upgrade pip
   .\venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

## Running a server

1. Ensure the virtual environment is active.
   ```powershell
   .\venv\Scripts\Activate.ps1
   ```
1. Turn debug on for this shell. With it off the server refuses to start
   without `DJANGO_SECRET_KEY`, and once a key is set it redirects every
   request to HTTPS, which `runserver` does not serve.
   ```powershell
   $env:DJANGO_DEBUG = "true"
   ```
1. Run the local Django server.
   ```powershell
   python .\manage.py runserver
   ```

## Maintenance

Remove old generated score files and MIDI caches with:

```powershell
python .\manage.py cleanup_media --older-than-days 30 --dry-run
python .\manage.py cleanup_media --older-than-days 30
```

Use `--dry-run` first to inspect what would be deleted. Scores a reader listed
in Find a score are kept however old they are, since an upload cannot be fetched
again. The same run removes the link records of uploads that are no longer
stored, and files older than the cutoff from music21's cache in
`MEDIA_ROOT/music21`.

With `DJANGO_DEBUG` off, the web server runs `cleanup_media` and `cleanup_midi`
itself once a day. One server process runs them at a time, and a stamp file on
the volume, `MEDIA_ROOT/.cleanup-last-run`, records when they last ran. Set
`DJANGO_CLEANUP_EVERY_HOURS` to change the interval, or to `0` to turn it off.

Each score keeps at most 200 MIDI files, one per range of bars played. Past
that, the ranges played least recently are removed and written again if a
reader asks for them.

The talking score page asks for one MIDI file per range of bars. Files written before
that, whose names carry a selection of instruments, a speed or a click setting,
are no longer asked for. Remove them with:

```powershell
python .\manage.py cleanup_midi --dry-run
python .\manage.py cleanup_midi
```

It is safe to run while the site is up: a half-written file is left alone until
an hour has passed, by which time no request can still be writing it.

## OpenScore catalogue

`talkingscoresapp/data/openscore.json` lists every score the "Find a score"
page can search: one entry per .mxl file in OpenScore's Lieder and String
Quartets repositories on GitHub, with a raw file URL the site fetches when a
reader opens one. Rebuild it after OpenScore adds scores:

```bash
python3 -m pip install pyyaml
git clone --filter=blob:none https://github.com/OpenScore/Lieder.git
git clone --filter=blob:none --no-checkout https://github.com/OpenScore/StringQuartets.git
python3 scripts/build_openscore_index.py --lieder Lieder --string-quartets StringQuartets
```

The script reads OpenScore's YAML metadata, so it needs PyYAML, which the site
itself does not. Commit the resulting `openscore.json`.

## Built-in library

`talkingscoresapp/data/library.json` lists the scores that open without a
download: the MusicXML files music21 installs alongside itself, each named by
hand or from music21's chorale tables. The "Find a score" page searches it
together with the OpenScore catalogue, and each score has a lasting address,
`/library/<id>`, that opens it as a talking score with the default options,
and `/library/<id>/musicxml`, that downloads its MusicXML. A built-in score is
served from music21's corpus; an OpenScore score redirects to OpenScore.
Rebuild the list after upgrading music21:

```bash
python3 scripts/build_library_index.py --check
```

`--check` opens every score the way the site does and leaves out any that fail.
The home page links to three examples from this list. Create their talking
scores ahead of the first visitor with:

```bash
python manage.py generate_examples
```

## Short links

Every talking score has a short link that reads as words. A score from the
library or a web address is named after its title, such as `/s/ode-to-joy`,
with `-2` and so on when titles clash. An uploaded score gets one word from each
of three lists in `talkingscoresapp/share_words.py` (tempo or mood, instrument,
form) and a three-digit number, such as `/s/presto-cello-fugue-482`, so the link
does not give away what was uploaded and cannot be guessed. Three-word links made
before the number was added still work. Names ignore case. The older links, `/s/` and the first ten
characters of the score id, still work.

Names live under `MEDIA_ROOT/links/names`. Saving options also writes a record
of the score, its source and its options under `MEDIA_ROOT/links`.
`cleanup_media` keeps the records of scores from a web address or the library,
so their short links still open after the folder has been removed: the file is
fetched again and the options put back. A short link to an uploaded file works
while the file is stored; after that `cleanup_media` removes its record and its
name, which can then name a new upload.

## Listing a talking score

Every talking score starts private: only people with its short link can open
it. `/s/<name>/listing` lets the browser that opened the file list it in Find a
score, under "Shared by readers", or make it private again. That browser is
known by a signed cookie, `talkingscores_owned`, holding the codes of the last
100 scores it opened. Listing an uploaded file needs a box ticked to confirm
the reader can share it, and a listed upload shares its talking score, never
the file. The choice is kept in the score's record under `MEDIA_ROOT/links`, so
saving options again keeps it, and a listed upload drops out of Find a score
once its file has been removed. Library scores are always findable and cannot
be listed. The talking score page reads `/s/<name>/listing.json` to show the
current listing, since the page itself is cached for every reader.

## MIDI player

`/midi-player` plays a MIDI file the reader chooses, in the browser, with the
same synthesizer and sound bank as the talking score page. The file is not
uploaded.

## Environment settings

`DJANGO_DEBUG` is off unless set, and with debug off the server refuses to start without `DJANGO_SECRET_KEY`. For local development and the test suite, turn debug on:

```powershell
$env:DJANGO_DEBUG = "true"
python .\manage.py test
```

The player that sounds a range of bars, and the voice that reads bars aloud, run in
the browser, so their own tests run under Node rather than Django. The Django suite runs them too when `node` is on
the path; to run them alone:

```
node --test talkingscoresapp/static/js/tests/*.test.mjs
```

The player sounds the notes with sampled instruments: the spessasynth_lib
synthesizer, vendored under `talkingscoresapp/static/js/vendor/`, playing the
GeneralUser GS sound bank in `talkingscoresapp/static/sound/`. Both are served
from this site, and their licences sit beside them. Each run is written as a
MIDI file in the browser and played by the synthesizer's own sequencer, so
Stop, speed, parts, balance and the metronome click act on the notes still to
come. The talking score page fetches only the instruments a score uses, from
one file per General MIDI sound in `talkingscoresapp/static/sound/presets/`;
the MIDI player page loads the whole bank. To take a newer release of the
synthesizer:

```
scripts/build_synth.sh
```

To write the per-instrument files again after changing the bank:

```
scripts/split_sound_bank.sh
```

The words a reader sees, and the code comments, are checked for wording that
belongs in a commit message rather than on the page. The Django suite runs the
check; to run it alone:

```
python3 scripts/check_copy.py
```

In production, set:

```powershell
$env:DJANGO_SECRET_KEY = "replace-this"
$env:DJANGO_DEBUG = "false"
$env:DJANGO_ALLOWED_HOSTS = "www.example.com,127.0.0.1"
```

Every setting the site reads from the environment:

| Setting | What it holds | Default |
| --- | --- | --- |
| `DJANGO_DEBUG` | `1`, `true` or `yes` turns debug on: tracebacks, a built-in secret key, no HTTPS redirect | off |
| `DJANGO_SECRET_KEY` | A long random value; required with debug off | none, so the server refuses to start |
| `DJANGO_ALLOWED_HOSTS` | Host names, comma-separated, added to the built-in list in `settings.py` | none added |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Origins such as `https://www.example.com`, comma-separated, added to the built-in list | none added |
| `DJANGO_SECURE_HSTS_SECONDS` | How long browsers keep to HTTPS for the site after a visit | `31536000` with debug off, `0` with it on |
| `DJANGO_MEDIA_ROOT` | Where uploads, talking scores, MIDI files and short links are kept | `RAILWAY_VOLUME_MOUNT_PATH` if set, otherwise `media/` |
| `DJANGO_NATURAL_VOICES` | `true` offers the natural voices on the reading page, which load their code from jsDelivr and the voice model from Hugging Face | off |
| `DJANGO_SCORE_GENERATION_CONCURRENCY` | Talking scores written at once in each server process | `2` |
| `DJANGO_CLEANUP_EVERY_HOURS` | Hours between runs of `cleanup_media` and `cleanup_midi`; `0` turns them off | `24`, or `0` with debug on |
| `DJANGO_SCORE_READER_*` | The PDF and photo reader, in the next section | off |

### Reading PDFs and photos

The upload form also takes a PDF or photo of printed music when a reader
program is set up. The reader turns the page into MusicXML on a background
thread, and the talking score made from it starts with a note that it was read
from an image. With no reader set, the form takes MusicXML only.

| Setting | What it holds | Default |
| --- | --- | --- |
| `DJANGO_SCORE_READER_COMMAND` | The command as a JSON list; `{image}` is the page, `{workdir}` an empty folder it runs in | none, so the feature is off |
| `DJANGO_SCORE_READER_OUTPUT` | Where in that folder the reader leaves its MusicXML | `**/*.mxl` |
| `DJANGO_SCORE_READER_TIMEOUT` | Seconds before a reading is given up | `600` |
| `DJANGO_SCORE_READER_CONCURRENCY` | Readings at once in each server process | `1` |

For Audiveris installed in `/opt/audiveris`:

```text
DJANGO_SCORE_READER_COMMAND=["/opt/audiveris/bin/Audiveris", "-batch", "-export", "-output", "{workdir}", "--", "{image}"]
```

Uploaded pages are kept in `MEDIA_ROOT/readings/` and removed by
`cleanup_media` on the same schedule as score folders.

## Railway deployment

If you deploy this repo on Railway:

1. Use the `master` branch.
2. Set these environment variables:
   ```powershell
   DJANGO_SECRET_KEY=replace-this
   DJANGO_DEBUG=false
   DJANGO_ALLOWED_HOSTS=your-domain.com,talkingscores.davidbuik.com
   DJANGO_CSRF_TRUSTED_ORIGINS=https://your-domain.com,https://talkingscores.davidbuik.com
   ```
3. Attach a volume to the service, mounted at `/data`. The container's own disk is emptied on every deploy and restart, and with it every uploaded file, talking score, MIDI file and short link. With a volume attached, the app stores them on it: it reads the `RAILWAY_VOLUME_MOUNT_PATH` variable Railway sets, or `DJANGO_MEDIA_ROOT` if you set one. A talking score with its file and MIDI takes 100 to 400 KB, so the Hobby plan's 5 GB volume holds tens of thousands of scores.
4. Let Railway use the `Procfile` in the repo root, which collects static assets, applies migrations, and starts Gunicorn:
   ```text
   python manage.py collectstatic --noinput && python manage.py migrate && gunicorn talkingscores.wsgi:application --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120 --graceful-timeout 30
   ```
5. Static files are served by WhiteNoise, so Railway does not need a separate static-file service.
6. Optional: `DJANGO_SCORE_GENERATION_CONCURRENCY` sets how many talking scores each server process writes at once (default `2`; a large score takes a few hundred MB while it is written). `DJANGO_CLEANUP_EVERY_HOURS` sets how often old files are removed (default `24`).

Without a volume, every short link stops working after a deploy, because the names and records under `MEDIA_ROOT/links` go with the disk. Only `/library/<id>` addresses keep working.

## macOS/Linux notes

If you are not on Windows, create and activate the same `venv` folder with:

```
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
export DJANGO_DEBUG=1
python ./manage.py runserver
```


