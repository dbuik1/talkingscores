#!/usr/bin/env python3
"""Render the homepage example's bars to talkingscoresapp/static/sound/examples.

The MIDI comes from the site's own MidiHandler, so the clip has the tempo and
part handling of the talking score page. fluidsynth plays it through the sound
bank the browser player uses, the silence after the last note is cut to
TAIL_SECONDS, and ffmpeg writes a mono MP3.

Usage:
    DJANGO_SECRET_KEY=dev python3 scripts/render_homepage_example.py

Needs fluidsynth and ffmpeg on the PATH. Re-run it after a change to the MIDI
code or the sound bank, and commit the MP3.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import wave

import numpy

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "talkingscores.settings")

import django  # noqa: E402

django.setup()

from lib.midiHandler import MidiHandler  # noqa: E402
from lib.talkingscoreslib import parse_score  # noqa: E402
from talkingscoresapp import homepage_example  # noqa: E402

FIRST_BAR, LAST_BAR = 1, 2
SOUND_BANK = os.path.join(ROOT, "talkingscoresapp", "static", "sound", "GeneralUserGS.sf3")
SAMPLE_RATE = 44100
TAIL_SECONDS = 0.6
FADE_SECONDS = 0.15
# Samples quieter than this, as a share of full scale, count as silence.
SILENCE_LEVEL = 10 ** (-60 / 20)
# The loudest sample is raised to this share of full scale, as fluidsynth's own
# output peaks well below it.
PEAK_LEVEL = 10 ** (-3 / 20)
BITRATE = "64k"


class ExampleMidi(MidiHandler):
    """MidiHandler writing into a scratch folder in place of the media folder."""

    def __init__(self, score, folder):
        super().__init__(None, "", "example.mxl")
        self.score = score
        self.scratch = folder

    def midi_path(self, start, end, repeats=False):
        return os.path.join(self.scratch, f"b{start}e{end}.mid")


def trim_tail(wav_in, wav_out):
    """Cut the silence after the last sound to TAIL_SECONDS, fade out its end and raise it to PEAK_LEVEL."""
    with wave.open(wav_in, "rb") as source:
        channels, width, rate = source.getnchannels(), source.getsampwidth(), source.getframerate()
        frames = numpy.frombuffer(source.readframes(source.getnframes()), dtype=numpy.int16)
    if width != 2:
        raise ValueError("fluidsynth wrote a WAV file that is not 16-bit.")
    frames = frames.reshape(-1, channels)
    loud = numpy.nonzero(numpy.abs(frames).max(axis=1) > SILENCE_LEVEL * 32767)[0]
    if not len(loud):
        raise ValueError("The rendered audio is silent.")
    end = min(len(frames), loud[-1] + int(TAIL_SECONDS * rate))
    frames = frames[:end].astype(numpy.float64)
    fade = min(end, int(FADE_SECONDS * rate))
    frames[end - fade:] *= numpy.linspace(1.0, 0.0, fade)[:, None]
    frames *= PEAK_LEVEL * 32767 / numpy.abs(frames).max()
    with wave.open(wav_out, "wb") as target:
        target.setnchannels(channels)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(frames.astype(numpy.int16).tobytes())


def main():
    for tool in ("fluidsynth", "ffmpeg"):
        if shutil.which(tool) is None:
            sys.exit(f"{tool} is not installed.")
    out_path = homepage_example.AUDIO_PATH
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        handler = ExampleMidi(parse_score(homepage_example.score_path()), scratch)
        midi = handler.make_midi_file(FIRST_BAR, LAST_BAR)
        rendered = os.path.join(scratch, "rendered.wav")
        trimmed = os.path.join(scratch, "trimmed.wav")
        subprocess.run(["fluidsynth", "-ni", "-F", rendered, "-r", str(SAMPLE_RATE), SOUND_BANK, midi],
                       check=True, stdout=subprocess.DEVNULL)
        trim_tail(rendered, trimmed)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", trimmed,
                        "-ac", "1", "-b:a", BITRATE, "-map_metadata", "-1", out_path], check=True)
    print(f"Wrote {out_path} ({os.path.getsize(out_path) // 1024} KB)")


if __name__ == "__main__":
    main()
