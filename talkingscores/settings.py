"""
Django settings for the Talking Scores site.

Every value a deployment changes is read from a DJANGO_* environment variable;
README.md lists them. Debug is off unless DJANGO_DEBUG is set, and without it the
process needs DJANGO_SECRET_KEY to start.

Settings reference: https://docs.djangoproject.com/en/6.1/ref/settings/
"""

import json
import os

import sys
# The repository root. lib/ goes on the import path, so its modules import by
# bare name (talkingscoreslib, midiHandler) from the app.
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.join(BASE_DIR, 'lib'))


# Debug is off unless DJANGO_DEBUG opts in, so a deployment that forgets the
# variable is never left serving tracebacks.
DEBUG = os.environ.get('DJANGO_DEBUG', 'false').lower() in ('1', 'true', 'yes')

# Without a real secret key sessions and CSRF tokens can be forged, so a
# production process refuses to start rather than fall back to a known value.
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '')
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = 'dev-only-talkingscores-secret-key'
    else:
        raise RuntimeError(
            "DJANGO_SECRET_KEY is not set. Set it to a long random value before starting the server."
        )

DEFAULT_ALLOWED_HOSTS = [
    'www.talkingscores.co.uk',
    'www.talkingscores.org',
    '127.0.0.1',
    'localhost',
    'talkingscores.davidbuik.com',
    '.railway.app',
    '.up.railway.app',
]

env_allowed_hosts = [
    host.strip()
    for host in os.environ.get('DJANGO_ALLOWED_HOSTS', '').split(',')
    if host.strip()
]

ALLOWED_HOSTS = list(dict.fromkeys(DEFAULT_ALLOWED_HOSTS + env_allowed_hosts))

DEFAULT_CSRF_TRUSTED_ORIGINS = [
    'https://talkingscores.davidbuik.com',
    'https://talkingscores-production.up.railway.app',
    'https://*.railway.app',
    'https://*.up.railway.app',
]

env_csrf_trusted_origins = [
    origin.strip()
    for origin in os.environ.get('DJANGO_CSRF_TRUSTED_ORIGINS', '').split(',')
    if origin.strip()
]

CSRF_TRUSTED_ORIGINS = list(dict.fromkeys(DEFAULT_CSRF_TRUSTED_ORIGINS + env_csrf_trusted_origins))

# Scripts come from this origin. 'unsafe-inline' is still on script-src because
# several scripts are inline: the settings the site pages read before painting,
# the set-up and processing pages, the reading page's own script, and the
# onsubmit handlers in its forms. A nonce would not cover those handlers, so
# dropping 'unsafe-inline' means moving all of them out first. Styles are inline
# in the same way: the score page's colour palette is written into the page, and
# its typefaces come from Google Fonts. The player fetches its MIDI files and its
# sound bank from this origin and sounds them itself, so no other host is named,
# and it needs neither a worker nor a media element to do it. The sampled
# instruments run in an audio worklet, which script-src governs, and decode the
# sound bank with WebAssembly, which 'wasm-unsafe-eval' allows without allowing
# eval of script.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data:; "
    "media-src 'none'; "
    "connect-src 'self'; "
    "worker-src 'none'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "upgrade-insecure-requests"
)

# The natural voices on the reading page are off unless this is set. When on, the
# reading page alone may load the kokoro-js voice code and its runtime from
# jsDelivr and the voice model from Hugging Face; the words being read stay in
# the browser. The browser keeps the model, so later visits fetch nothing.
NATURAL_VOICES = os.environ.get("DJANGO_NATURAL_VOICES", "false").lower() == "true"
NATURAL_VOICE_HOSTS = (
    "https://cdn.jsdelivr.net https://huggingface.co https://cdn-lfs.huggingface.co "
    "https://cas-bridge.xethub.hf.co"
)
READER_POLICY_WITH_NATURAL_VOICES = (
    CONTENT_SECURITY_POLICY
    .replace("script-src 'self'", "script-src 'self' https://cdn.jsdelivr.net")
    .replace("connect-src 'self'", "connect-src 'self' " + NATURAL_VOICE_HOSTS)
    .replace("worker-src 'none'", "worker-src 'self' blob:")
)

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = int(os.environ.get('DJANGO_SECURE_HSTS_SECONDS', '31536000' if not DEBUG else '0'))
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG


# Application definition

INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'talkingscoresapp',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # Sits above WhiteNoise so static responses carry the policy header too.
    'talkingscores.middleware.ProductionSecurityHeadersMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'talkingscores.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'talkingscores.wsgi.application'


# Database
# https://docs.djangoproject.com/en/6.1/ref/settings/#databases

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': os.path.join(BASE_DIR, 'db.sqlite3'),
    }
}


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Language and time zone
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = '/static/'

# Uploaded scores, talking scores, MIDI files and share links. A container's
# own disk is emptied on every deploy, so production points this at a volume:
# DJANGO_MEDIA_ROOT when set, otherwise the volume Railway mounts, if any.
MEDIA_ROOT = (
    os.environ.get('DJANGO_MEDIA_ROOT')
    or os.environ.get('RAILWAY_VOLUME_MOUNT_PATH')
    or os.path.join(BASE_DIR, 'media')
)
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')

STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage',
    },
}



# Reading scores from images. A reader is a program that takes a PDF or photo
# of printed music and writes MusicXML. It is set as a JSON list, the command
# and its arguments, where {image} is the page and {workdir} an empty folder
# the program runs in. With no reader set, the upload form takes MusicXML only.
# Audiveris, for example:
#   DJANGO_SCORE_READER_COMMAND='["/opt/audiveris/bin/Audiveris", "-batch", "-export", "-output", "{workdir}", "--", "{image}"]'
#   DJANGO_SCORE_READER_OUTPUT='**/*.mxl'
SCORE_READER_COMMAND = json.loads(os.environ.get('DJANGO_SCORE_READER_COMMAND', '[]') or '[]')
SCORE_READER_OUTPUT = os.environ.get('DJANGO_SCORE_READER_OUTPUT', '**/*.mxl')
SCORE_READER_TIMEOUT = int(os.environ.get('DJANGO_SCORE_READER_TIMEOUT', '600'))
# Readers such as Audiveris use a gigabyte or more of memory each, so only
# this many run at once in each server process; the rest wait their turn.
SCORE_READER_CONCURRENCY = int(os.environ.get('DJANGO_SCORE_READER_CONCURRENCY', '1'))
# Writing out a large score takes a few hundred MB, so only this many talking
# scores are written at once in each server process; the rest wait their turn.
SCORE_GENERATION_CONCURRENCY = int(os.environ.get('DJANGO_SCORE_GENERATION_CONCURRENCY', '2'))
# Hours between runs of cleanup_media and cleanup_midi inside the web server; 0
# turns the schedule off. Off by default while developing, so a local run never
# removes files.
CLEANUP_EVERY_HOURS = int(os.environ.get('DJANGO_CLEANUP_EVERY_HOURS', '0' if DEBUG else '24'))
