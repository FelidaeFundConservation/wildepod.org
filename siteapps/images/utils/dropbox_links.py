# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Links into the Dropbox web app for files the site has imported."""

from urllib.parse import quote

from django.conf import settings

FOLDER_PAGE = "dropbox.com/work/"
FILE_PAGE = "dropbox.com/preview/"


def dropbox_file_web_url(file_path):
    """The dropbox.com page that shows one file, for someone signed in to the team account.

    DROPBOX_URL_PREFIX is a folder page (dropbox.com/work/...), and the web app opens every path
    under it as a folder. Dropbox's file viewer lives at dropbox.com/preview/ with the same path
    after it, so the file link swaps the one for the other. A folder link with the file named in
    ?preview= used to work too, but Dropbox's current web app ignores it and shows the folder.
    """
    prefix = settings.DROPBOX_URL_PREFIX.rstrip("/").replace(FOLDER_PAGE, FILE_PAGE, 1)
    return f"{prefix}{quote('/' + file_path.lstrip('/'))}?role=work"


def dropbox_folder_web_url(folder_path):
    """The dropbox.com page for a folder, such as an upload's, for someone signed in to the team account."""
    prefix = settings.DROPBOX_URL_PREFIX.rstrip("/")
    return f"{prefix}{quote('/' + folder_path.lstrip('/'))}"
