"""Test helpers that keep the suite out of the configured media folder.

Several modules copy MEDIA_ROOT when they are imported, as a module constant
or as a default argument, so override_settings alone leaves them writing to
the real folder. isolated_media() points every one of those copies, the
music21 cache and the score log at a new temporary folder, and removes the
folder afterwards.

MediaRootMixin gives each test class a folder of its own, so classes that
store the same score cannot remove each other's files under --parallel.
use_isolated_media(globals()) gives a whole test module one, so a test that
parses a score or writes a log does not add to the real folder either.

Under --parallel, a failure is reported only with tblib installed
(pip install tblib); without it the runner stops on a pickling error.
"""

import contextlib
import inspect
import logging
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from django.test import override_settings

from talkingscores import settings as score_settings

# Importing these binds their MEDIA_ROOT copies before the patch looks for them.
import lib.midiHandler  # noqa: F401
import talkingscoreslib
from talkingscoresapp import models, reading, sharing  # noqa: F401
from talkingscoresapp.management.commands import cleanup_media, cleanup_midi  # noqa: F401

REAL_MEDIA_ROOT = score_settings.MEDIA_ROOT
PROJECT_PREFIXES = ("talkingscores", "talkingscoresapp", "talkingscoreslib", "lib", "midiHandler")


def _project_modules():
    for name, module in list(sys.modules.items()):
        if module is None or name.split(".")[0] not in PROJECT_PREFIXES:
            continue
        yield module


def _functions_in(module):
    """Every function and method defined in the module, including those on its classes."""
    for _name, value in vars(module).items():
        if inspect.isfunction(value) and value.__module__ == module.__name__:
            yield value
        elif inspect.isclass(value) and value.__module__ == module.__name__:
            for member in vars(value).values():
                member = getattr(member, "__func__", member)
                if inspect.isfunction(member):
                    yield member


def _defaults_patches(current, root):
    """Patches for every default argument that holds the current media folder."""
    seen = set()
    for module in _project_modules():
        for function in _functions_in(module):
            if id(function) in seen:
                continue
            seen.add(id(function))
            defaults = function.__defaults__
            if defaults and current in defaults:
                swapped = tuple(root if value == current else value for value in defaults)
                yield patch.object(function, "__defaults__", swapped)
            keyword_defaults = function.__kwdefaults__
            if keyword_defaults and current in keyword_defaults.values():
                swapped = {key: root if value == current else value for key, value in keyword_defaults.items()}
                yield patch.object(function, "__kwdefaults__", swapped)


def _music21_cache_patch(root):
    from music21 import environment

    cache = os.path.join(root, "music21")
    os.makedirs(cache, exist_ok=True)
    core = environment._environStorage["instance"]
    patches = [patch.object(talkingscoreslib, "_scratch", cache)]
    if core is not None:
        patches.append(patch.dict(core._ref, {"directoryScratch": cache}))
    return patches


def _log_patch():
    """Leaves out the score log's file handler while the real folder is hidden."""
    logger = logging.getLogger("TSScore")
    kept = [handler for handler in logger.handlers
            if not str(getattr(handler, "baseFilename", "")).startswith(os.path.abspath(REAL_MEDIA_ROOT))]
    return patch.object(logger, "handlers", kept)


def _listing(root):
    if not os.path.isdir(root):
        return set()
    found = set()
    for folder, folders, files in os.walk(root):
        for name in folders + files:
            found.add(os.path.relpath(os.path.join(folder, name), root))
    return found


@contextlib.contextmanager
def isolated_media(check_real_folder=False):
    """Points every copy of MEDIA_ROOT at a new temporary folder, then removes the folder.

    With check_real_folder, raises AssertionError on exit if anything was added
    to or removed from the configured media folder meanwhile.
    """
    before = _listing(REAL_MEDIA_ROOT) if check_real_folder else None
    # Inside another isolated_media the copies hold that folder, not the real one.
    current = score_settings.MEDIA_ROOT
    root = tempfile.mkdtemp(prefix="talkingscores-media-")
    with contextlib.ExitStack() as stack:
        stack.callback(shutil.rmtree, root, True)
        stack.enter_context(override_settings(MEDIA_ROOT=root))
        stack.enter_context(patch.object(score_settings, "MEDIA_ROOT", root))
        for module in _project_modules():
            if module is not score_settings and getattr(module, "MEDIA_ROOT", None) == current:
                stack.enter_context(patch.object(module, "MEDIA_ROOT", root))
        for defaults in list(_defaults_patches(current, root)):
            stack.enter_context(defaults)
        for cache in _music21_cache_patch(root):
            stack.enter_context(cache)
        stack.enter_context(_log_patch())
        yield root
    if check_real_folder:
        after = _listing(REAL_MEDIA_ROOT)
        changed = sorted(before ^ after)
        if changed:
            raise AssertionError(f"Tests changed the configured media folder {REAL_MEDIA_ROOT}: {changed[:10]}")


class MediaRootMixin:
    """Gives the test class a media folder of its own, set as cls.media_root."""

    @classmethod
    def setUpClass(cls):
        cls.media_root = cls.enterClassContext(isolated_media())
        super().setUpClass()


def use_isolated_media(module_globals):
    """Adds setUpModule to a test module so its tests run against a temporary media folder."""

    def setUpModule():
        unittest.enterModuleContext(isolated_media(check_real_folder=True))

    module_globals["setUpModule"] = setUpModule

