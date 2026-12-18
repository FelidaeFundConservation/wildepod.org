# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Links into the Dropbox web app for files the site has imported."""

from urllib.parse import quote

from django.conf import settings


def dropbox_file_web_url(file_path):
    """The dropbox.com page that shows one file, for someone signed in to the team account.

    The web app reads every path under DROPBOX_URL_PREFIX as a folder, so pasting a file's path
    on the end -- what the site used to do -- asks it to open a folder named after the file and
    gets nothing. A file opens as its folder with the file named in ?preview=, which is the URL
    Dropbox itself shows when someone clicks the file there.
    """
    folder, _, name = file_path.rpartition("/")
    prefix = settings.DROPBOX_URL_PREFIX.rstrip("/")
    return f"{prefix}{quote(folder)}?preview={quote(name, safe='')}"


def dropbox_folder_web_url(folder_path):
    """The dropbox.com page for a folder, such as an upload's, for someone signed in to the team account."""
    prefix = settings.DROPBOX_URL_PREFIX.rstrip("/")
    return f"{prefix}{quote('/' + folder_path.lstrip('/'))}"
