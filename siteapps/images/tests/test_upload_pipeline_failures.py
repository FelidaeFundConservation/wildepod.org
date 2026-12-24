# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Upload processing failures that used to lose images without anyone being told."""

from datetime import datetime
from datetime import timezone as dt_timezone
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from conftest_factories import UploadFactory
from dropbox import exceptions, files
from images.models import Image
from images.processors import upload as upload_processor
from images.processors.upload import check_image_valid, process_dropbox_file, process_upload
from PIL import Image as PILImage


def jpeg_bytes(size=(320, 240)):
    buffer = BytesIO()
    PILImage.new("RGB", size, (120, 90, 60)).save(buffer, format="JPEG")
    return buffer.getvalue()


def half_jpeg():
    """Opens as a JPEG (the header is whole) but fails to load: the rest of the data never arrived."""
    data = jpeg_bytes()
    return data[: len(data) // 2]


def file_entry(name="RCNX0001.JPG", media_info=None):
    path = f"/card/{name}"
    return files.FileMetadata(
        name=name,
        id=f"id:{name}",
        client_modified=datetime(2026, 5, 1, 6, 30),
        server_modified=datetime(2026, 5, 1, 6, 30),
        rev="0123456789",
        size=1024,
        path_lower=path.lower(),
        path_display=path,
        content_hash="a" * 64,
        media_info=media_info,
    )


def photo_info():
    return files.MediaInfo.metadata(
        files.PhotoMetadata(
            dimensions=files.Dimensions(height=1536, width=2048), time_taken=datetime(2026, 5, 1, 6, 30)
        )
    )


# Photos whose media info Dropbox is still extracting
# ------------------------------------------------------------------------------------------------


@pytest.mark.django_db
class TestPendingMediaInfo:
    @pytest.fixture(autouse=True)
    def no_waiting(self, monkeypatch):
        monkeypatch.setattr(upload_processor, "MEDIA_INFO_PENDING_DELAY", 0)

    def test_pending_photo_is_imported_once_dropbox_has_its_media_info(self, upload):
        entry = file_entry()
        dbx = MagicMock()
        dbx.files_get_metadata.return_value = file_entry(media_info=photo_info())
        metadata = {entry.path_lower: file_entry(media_info=files.MediaInfo.pending)}

        with (
            patch.object(upload_processor, "process_image", return_value=True),
            patch.object(upload_processor, "check_image_valid", return_value=True),
        ):
            assert process_dropbox_file(upload, entry, metadata, dbx=dbx) is True

        image = Image.objects.get(upload=upload)
        assert (image.width, image.height) == (2048, 1536)
        dbx.files_get_metadata.assert_called_with(entry.path_lower, include_media_info=True)

    def test_photo_still_pending_is_left_for_a_later_run(self, upload):
        """It used to raise AttributeError, which process_upload swallowed: the photo was never imported."""
        entry = file_entry()
        dbx = MagicMock()
        dbx.files_get_metadata.return_value = file_entry(media_info=files.MediaInfo.pending)
        metadata = {entry.path_lower: file_entry(media_info=files.MediaInfo.pending)}

        assert process_dropbox_file(upload, entry, metadata, dbx=dbx) is False
        assert not Image.objects.filter(upload=upload).exists()
        assert dbx.files_get_metadata.call_count == upload_processor.MEDIA_INFO_PENDING_RETRIES


# Files that fail while an upload is processed
# ------------------------------------------------------------------------------------------------


@pytest.mark.django_db
class TestFailedFilesKeepTheUploadUnprocessed:
    def run(self, outcomes):
        upload = UploadFactory(upload_method="D", upload_complete=True, processed=False)
        entries = [file_entry(f"RCNX{i:04d}.JPG") for i in range(len(outcomes))]
        by_path = dict(zip([e.path_lower for e in entries], outcomes))

        def fake_process(upload, entry, preretrieved_metadata, dbx=None):
            outcome = by_path[entry.path_lower]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        with (
            patch.object(upload_processor, "get_dropbox_file_listing", return_value=entries),
            patch.object(upload_processor, "process_dropbox_file", side_effect=fake_process),
            patch.object(upload_processor, "precompute_context_images"),
            patch.object(upload_processor, "preretrieve_file_metadata"),
        ):
            process_upload(upload.id, dbx=MagicMock())

        upload.refresh_from_db()
        return upload

    def test_all_files_processed_marks_the_upload_processed(self):
        assert self.run([True, True, True]).processed is True

    def test_a_file_that_raises_keeps_the_upload_unprocessed(self):
        """Resume processing skips processed uploads, so a file that raised used to be lost for good."""
        assert self.run([True, RuntimeError("Dropbox timed out"), True]).processed is False

    def test_missing_metadata_is_a_failure_not_a_crash(self, upload):
        entry = file_entry()
        with patch.object(upload_processor, "get_metadata_with_retry", return_value=None):
            assert process_dropbox_file(upload, entry, {}) is False


# Thumbnails cut off part way
# ------------------------------------------------------------------------------------------------


@pytest.mark.django_db
class TestTruncatedThumbnail:
    def test_truncated_thumbnail_from_the_bucket_is_invalid(self, settings, image):
        settings.MEDIA_URL = "https://storage.googleapis.com/bucket/media/"
        with patch.object(upload_processor.requests, "get") as get:
            get.return_value.status_code = 200
            get.return_value.content = half_jpeg()
            assert check_image_valid(image) is False

    def test_truncated_thumbnail_in_local_media_is_invalid(self, settings, tmp_path, image):
        settings.DEFAULT_FILE_STORAGE = "django.core.files.storage.FileSystemStorage"
        settings.MEDIA_ROOT = str(tmp_path)
        settings.MEDIA_URL = "/media/"
        (tmp_path / "thumbnails").mkdir()
        (tmp_path / "thumbnails" / "cut.jpg").write_bytes(half_jpeg())
        image.thumbnail_gcloud_path = "thumbnails/cut.jpg"

        assert check_image_valid(image) is False

    def test_whole_thumbnail_is_still_valid(self, settings, image):
        settings.MEDIA_URL = "https://storage.googleapis.com/bucket/media/"
        with patch.object(upload_processor.requests, "get") as get:
            get.return_value.status_code = 200
            get.return_value.content = jpeg_bytes()
            assert check_image_valid(image) is True


# Photos Dropbox can never make a thumbnail of
# ------------------------------------------------------------------------------------------------


def thumbnail_error(error):
    return exceptions.ApiError("req", error, "thumbnail failed", None)


@pytest.mark.django_db
class TestUnreadablePhoto:
    @pytest.fixture(autouse=True)
    def no_waiting(self, monkeypatch):
        monkeypatch.setattr(upload_processor, "CONVERSION_ERROR_RETRY_DELAYS", (0, 0))

    def process(self, upload, process_image):
        entry = file_entry()
        metadata = {entry.path_lower: file_entry(media_info=photo_info())}
        with (
            patch.object(upload_processor, "process_image", side_effect=process_image) as mock,
            patch.object(upload_processor, "check_image_valid", return_value=True),
        ):
            return process_dropbox_file(upload, entry, metadata), mock

    @pytest.mark.parametrize(
        "error, tries",
        [
            (files.ThumbnailV2Error.conversion_error, 3),  # may be passing: tried again twice
            (files.ThumbnailV2Error.unsupported_image, 1),
            (files.ThumbnailV2Error.unsupported_extension, 1),
        ],
    )
    def test_unreadable_photo_is_kept_unprocessed_without_failing_the_file(self, upload, error, tries):
        processed, process_image = self.process(upload, thumbnail_error(error))

        assert processed is True
        assert process_image.call_count == tries
        image = Image.objects.get(upload=upload)
        assert image.processed is False

    def test_a_conversion_error_that_passes_is_processed(self, upload):
        processed, _ = self.process(upload, [thumbnail_error(files.ThumbnailV2Error.conversion_error), True])

        assert processed is True
        assert Image.objects.filter(upload=upload).exists()

    def test_other_dropbox_errors_still_fail_the_file(self, upload):
        """A file that can't be found right now may be back later, so its upload stays unprocessed."""
        missing = files.ThumbnailV2Error.path(files.LookupError.not_found)
        with pytest.raises(exceptions.ApiError):
            self.process(upload, thumbnail_error(missing))
        assert Image.objects.filter(upload=upload).exists()


# Photos already imported, from this upload or another
# ------------------------------------------------------------------------------------------------


@pytest.mark.django_db
class TestDuplicatePhoto:
    def test_photo_already_imported_elsewhere_is_skipped(self, upload):
        """The unique content hash used to raise IntegrityError: now counted, it stalled the upload for good."""
        entry = file_entry()
        original = UploadFactory()
        Image.objects.create(
            upload=original,
            dropbox_file_name="OLD.JPG",
            dropbox_file_path="/old/old.jpg",
            dropbox_file_path_display="/old/OLD.JPG",
            dropbox_content_hash=entry.content_hash,
            dropbox_file_id="id:old",
            file_size=1024,
        )
        metadata = {entry.path_lower: file_entry(media_info=photo_info())}

        with patch.object(upload_processor, "process_image", side_effect=AssertionError("not processed again")):
            assert process_dropbox_file(upload, entry, metadata) is True

        assert not Image.objects.filter(upload=upload).exists()
        assert Image.objects.filter(dropbox_content_hash=entry.content_hash).count() == 1


# Context images
# ------------------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_context_images_leave_out_images_without_a_thumbnail(upload):
    def make(name, minute, thumbnail):
        return Image.objects.create(
            upload=upload,
            dropbox_file_name=name,
            dropbox_file_path=f"/card/{name.lower()}",
            dropbox_file_path_display=f"/card/{name}",
            dropbox_content_hash=name * 8,
            dropbox_file_id=f"id:{name}",
            file_size=1024,
            trigger_timestamp=datetime(2026, 5, 1, 6, minute, tzinfo=dt_timezone.utc),
            thumbnail_gcloud_path=thumbnail,
        )

    first = make("A.JPG", 30, "thumbnails/a.jpg")
    make("B.JPG", 31, None)  # Dropbox couldn't make a thumbnail of it
    make("C.JPG", 32, "thumbnails/c.jpg")

    upload_processor.precompute_context_images(upload)

    first.refresh_from_db()
    assert "None" not in str(first.context_image_gcloud_paths)
    assert "thumbnails/c.jpg" in str(first.context_image_gcloud_paths)
