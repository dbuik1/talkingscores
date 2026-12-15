from django.contrib.staticfiles.storage import HashedFilesMixin
from whitenoise.storage import CompressedManifestStaticFilesStorage


class StaticFilesStorage(CompressedManifestStaticFilesStorage):
    """Hashed, compressed static files, with a plain URL for any file collectstatic has not hashed.

    Hashed names are served with a year-long cache lifetime, so a changed file
    reaches readers under a new name on the next deploy. Without a manifest, as
    in tests and a development server that has not run collectstatic, every URL
    is the plain one and the page still loads. Post-processing during
    collectstatic does not pass through here, so a stylesheet naming a missing
    file still stops the deploy.
    """

    # Scripts are hashed but not rewritten: the vendored sound engine names a
    # source map that is not shipped, and rewriting that line would stop
    # collectstatic. A script's own source map comment then stays unhashed.
    patterns = tuple(pattern for pattern in HashedFilesMixin.patterns if pattern[0] != "*.js")

    def stored_name(self, name):
        try:
            return super().stored_name(name)
        except ValueError:
            return name
