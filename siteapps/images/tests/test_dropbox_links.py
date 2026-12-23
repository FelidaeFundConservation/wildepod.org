# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""The Dropbox buttons must open the image itself, not a folder Dropbox cannot find."""

from html import escape
from unittest.mock import patch

import pytest
from conftest_factories import ImageFactory
from django.core.checks import run_checks
from django.urls import reverse
from images.utils.dropbox_links import dropbox_file_web_url, dropbox_folder_web_url
from PIL import Image as PILImage

PREFIX = "https://www.dropbox.com/work/Bhutan%20Wildepod/Apps/wildepod_bhutan"

# A real Bhutan path: spaces, parentheses and a subfolder from the camera card.
DISPLAY_PATH = (
    "/2025-10-24 - jigme singye wangchuck national park - jswnp-fm-014/" "JSWNP_FM_014 A (Phungzor)/RCNX1953.JPG"
)
FILE_PREFIX = "https://www.dropbox.com/preview/Bhutan%20Wildepod/Apps/wildepod_bhutan"
EXPECTED_URL = (
    FILE_PREFIX + "/2025-10-24%20-%20jigme%20singye%20wangchuck%20national%20park%20-%20jswnp-fm-014/"
    "JSWNP_FM_014%20A%20%28Phungzor%29/RCNX1953.JPG?role=work"
)


class TestDropboxFileWebUrl:
    def test_opens_the_file_viewer_not_the_folder(self, settings):
        settings.DROPBOX_URL_PREFIX = PREFIX
        assert dropbox_file_web_url(DISPLAY_PATH) == EXPECTED_URL

    def test_file_at_the_app_root(self, settings):
        settings.DROPBOX_URL_PREFIX = PREFIX
        assert dropbox_file_web_url("/IMG_0001.JPG") == FILE_PREFIX + "/IMG_0001.JPG?role=work"

    def test_characters_that_would_end_the_url_early_are_escaped(self, settings):
        settings.DROPBOX_URL_PREFIX = PREFIX
        url = dropbox_file_web_url("/card #2/a&b?.jpg")
        assert url == FILE_PREFIX + "/card%20%232/a%26b%3F.jpg?role=work"

    def test_trailing_slash_on_the_prefix_is_not_doubled(self, settings):
        settings.DROPBOX_URL_PREFIX = PREFIX + "/"
        assert dropbox_file_web_url(DISPLAY_PATH) == EXPECTED_URL


class TestDropboxUrlPrefixCheck:
    """A prefix the file links can't use fails migrate and check (so the deploy), not silently every image link."""

    def errors(self):
        return [m for m in run_checks() if m.id == "images.E001"]

    def test_team_folder_prefix_passes(self, settings):
        settings.DROPBOX_URL_PREFIX = PREFIX
        assert self.errors() == []

    def test_personal_folder_prefix_fails(self, settings):
        settings.DROPBOX_URL_PREFIX = "https://www.dropbox.com/home/Apps/wildepod_bhutan"
        assert len(self.errors()) == 1

    def test_no_prefix_is_left_alone(self, settings):
        settings.DROPBOX_URL_PREFIX = ""
        assert self.errors() == []


class TestDropboxFolderWebUrl:
    def test_folder_link_is_encoded_with_one_slash(self, settings):
        settings.DROPBOX_URL_PREFIX = PREFIX + "/"
        url = dropbox_folder_web_url("/2025-10-24 - jswnp (a)")
        assert url == PREFIX + "/2025-10-24%20-%20jswnp%20%28a%29"

    def test_folder_path_without_a_leading_slash(self, settings):
        settings.DROPBOX_URL_PREFIX = PREFIX
        assert dropbox_folder_web_url("seed/CAM001") == PREFIX + "/seed/CAM001"


@pytest.mark.django_db
class TestUploadFolderButtons:
    """A # or ? in a folder name must not cut the link short."""

    FOLDER = "/2026-01-01 - park - cam #3?"
    EXPECTED = PREFIX + "/2026-01-01%20-%20park%20-%20cam%20%233%3F"

    def test_upload_dropbox_web_url(self, settings):
        settings.DROPBOX_URL_PREFIX = PREFIX
        assert ImageFactory(upload__dropbox_folder_path=self.FOLDER).upload.dropbox_web_url == self.EXPECTED

    def html_has_the_encoded_link(self, html):
        return f'href="{escape(self.EXPECTED)}"' in html and 'cam #3?"' not in html

    @pytest.mark.parametrize("processed", [False, True], ids=["processing tab", "complete tab"])
    def test_upload_list_links_the_encoded_folder(self, processed, settings, staff_client):
        settings.DROPBOX_URL_PREFIX = PREFIX
        ImageFactory(upload__dropbox_folder_path=self.FOLDER, upload__upload_complete=True, upload__processed=processed)

        html = staff_client.get(reverse("images:list_uploads")).content.decode()

        assert self.html_has_the_encoded_link(html)

    def test_upload_page_links_the_encoded_folder(self, settings, staff_client):
        settings.DROPBOX_URL_PREFIX = PREFIX
        upload = ImageFactory(upload__dropbox_folder_path=self.FOLDER).upload

        html = staff_client.get(reverse("images:view_upload", args=[upload.id])).content.decode()

        assert self.html_has_the_encoded_link(html)


@pytest.mark.django_db
class TestImageDropboxWebUrl:
    def test_uses_original_casing(self, settings):
        settings.DROPBOX_URL_PREFIX = PREFIX
        image = ImageFactory(dropbox_file_path=DISPLAY_PATH.lower(), dropbox_file_path_display=DISPLAY_PATH)
        assert image.dropbox_web_url == EXPECTED_URL

    def test_falls_back_to_the_lowercase_path(self, settings):
        settings.DROPBOX_URL_PREFIX = PREFIX
        image = ImageFactory(dropbox_file_path="/a/b.jpg", dropbox_file_path_display="")
        assert image.dropbox_web_url == FILE_PREFIX + "/a/b.jpg?role=work"


@pytest.mark.django_db
class TestDropboxButtons:
    @patch("images.views.annotation.get_pil_image")
    def test_annotate_page_button(self, mock_get_pil, settings, authenticated_client):
        mock_get_pil.return_value = PILImage.new("RGB", (100, 100), color=(128, 128, 128))
        settings.DROPBOX_URL_PREFIX = PREFIX
        image = ImageFactory(dropbox_file_path=DISPLAY_PATH.lower(), dropbox_file_path_display=DISPLAY_PATH)

        response = authenticated_client.get(reverse("images:image", args=[image.id]))

        assert response.status_code == 200
        assert f'href="{escape(EXPECTED_URL)}"' in response.content.decode()

    def test_upload_page_view_original_button(self, settings, staff_client):
        settings.DROPBOX_URL_PREFIX = PREFIX
        image = ImageFactory(dropbox_file_path=DISPLAY_PATH.lower(), dropbox_file_path_display=DISPLAY_PATH)

        response = staff_client.get(reverse("images:view_upload", args=[image.upload.id]))

        assert response.status_code == 200
        assert f'href="{escape(EXPECTED_URL)}"' in response.content.decode()
