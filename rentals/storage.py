import os

from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import StaticFilesStorage


class DevStaticFilesStorage(StaticFilesStorage):
    """Development only: static URLs end in ?v=<time the file last changed>.

    The dev server doesn't tell browsers how long to keep CSS/JS, so they may reuse an old copy after a code
    change. With the version in the URL, any change means a new URL, and a normal reload gets the new file.
    (Production uses hashed file names from ManifestStaticFilesStorage instead.)
    """

    def url(self, name):
        url = super().url(name)
        path = finders.find(name)
        if path:
            url += f"?v={int(os.path.getmtime(path))}"
        return url
