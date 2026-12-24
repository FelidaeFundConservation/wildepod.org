# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""UPLOAD_SOURCE "local_folder" and DETECTOR_BACKEND "fake": uploads processed with no cloud at all."""

import hashlib
from concurrent.futures import Future
from datetime import datetime
from unittest.mock import patch

import pytest
from conftest_factories import CameraStationFactory, UploadFactory
from dropbox import exceptions, files
from images.models import Bot, BoundingBox, Image
from images.processors import fake_detector
from images.processors.image import run_model_inference
from images.processors.upload import claim_dropbox_folder, process_upload
from images.utils.dropbox_client import create_dropbox_client
from images.utils.local_folder_client import LocalFolderClient, dropbox_content_hash
from PIL import Image as PILImage


def write_photo(path, size=(2048, 1536), taken="2026:05:01 06:30:00", color=(90, 110, 80), gps=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    img = PILImage.new("RGB", size, color)
    exif = img.getexif()
    if taken:
        exif[0x8769] = {36867: taken}  # Exif IFD: DateTimeOriginal
    if gps:
        exif[0x8825] = gps  # GPS IFD
    img.save(path, format="JPEG", exif=exif)
    return path


@pytest.fixture
def local_everything(settings, tmp_path):
    """Local settings as config.settings.local sets them, with media and uploads under tmp_path."""
    settings.UPLOAD_SOURCE = "local_folder"
    settings.LOCAL_UPLOADS_ROOT = str(tmp_path / "uploads")
    settings.DETECTOR_BACKEND = "fake"
    settings.DEFAULT_FILE_STORAGE = "django.core.files.storage.FileSystemStorage"
    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.MEDIA_URL = "/media/"
    settings.MEGADETECTOR_URL = None
    settings.SPECIES_DETECTOR_URL = None
    return tmp_path


class SyncExecutor:
    """Runs submitted work at once, so process_upload is deterministic on the in-memory test DB."""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def submit(self, fn, *args, **kwargs):
        future = Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except Exception as exc:  # noqa: BLE001 -- handed back through the future, as a pool would
            future.set_exception(exc)
        return future


class SyncThread:
    def __init__(self, target, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


# The local folder client
# ------------------------------------------------------------------------------------------------


class TestLocalFolderClient:
    def test_factory_returns_local_client_without_dropbox_credentials(self, local_everything, settings):
        settings.DROPBOX_APP_KEY = settings.DROPBOX_APP_SECRET = settings.DROPBOX_REFRESH_TOKEN = None
        client = create_dropbox_client()
        assert isinstance(client, LocalFolderClient)
        assert client.root == (local_everything / "uploads").resolve()

    def test_factory_still_returns_none_for_dropbox_without_credentials(self, settings):
        settings.UPLOAD_SOURCE = "dropbox"
        settings.DROPBOX_APP_KEY = None
        assert create_dropbox_client() is None

    def test_existing_folder_is_a_conflict_the_upload_code_understands(self, tmp_path):
        client = LocalFolderClient(tmp_path)
        assert claim_dropbox_folder("/2026-05-01 - site - st1", client) is True
        assert (tmp_path / "2026-05-01 - site - st1").is_dir()
        # The second claim must lose, exactly as Dropbox makes it, so the next name is tried.
        assert claim_dropbox_folder("/2026-05-01 - site - st1", client) is False

    def test_content_hash_is_dropboxs(self, tmp_path):
        data = b"x" * (4 * 1024 * 1024 + 10)  # two blocks
        path = tmp_path / "f.bin"
        path.write_bytes(data)
        blocks = hashlib.sha256(data[: 4 * 1024 * 1024]).digest() + hashlib.sha256(data[4 * 1024 * 1024 :]).digest()
        assert dropbox_content_hash(path) == hashlib.sha256(blocks).hexdigest()

    def test_lists_recursively_and_reads_photo_metadata_by_lowercase_path(self, tmp_path):
        client = LocalFolderClient(tmp_path)
        write_photo(
            tmp_path / "card" / "DCIM" / "RCNX0001.JPG",
            size=(1600, 1200),
            gps={1: "N", 2: (37.0, 30.0, 0.0), 3: "W", 4: (122.0, 15.0, 0.0)},
        )
        (tmp_path / "card" / "notes.txt").write_text("not a photo")

        entries = client.files_list_folder("/card", recursive=True).entries
        file_paths = sorted(e.path_lower for e in entries if isinstance(e, files.FileMetadata))
        assert file_paths == ["/card/dcim/rcnx0001.jpg", "/card/notes.txt"]

        photo = client.files_get_metadata("/card/dcim/rcnx0001.jpg", include_media_info=True)
        assert photo.path_display == "/card/DCIM/RCNX0001.JPG"
        media = photo.media_info.get_metadata()
        assert isinstance(media, files.PhotoMetadata)
        assert (media.dimensions.width, media.dimensions.height) == (1600, 1200)
        assert media.time_taken == datetime(2026, 5, 1, 6, 30)
        assert (media.location.latitude, media.location.longitude) == (37.5, -122.25)

        # Dropbox gives no media info for other files, and neither does this.
        assert client.files_get_metadata("/card/notes.txt", include_media_info=True).media_info is None

    def test_video_is_reported_as_video(self, tmp_path):
        (tmp_path / "card").mkdir()
        (tmp_path / "card" / "clip.mp4").write_bytes(b"\x00" * 64)
        meta = LocalFolderClient(tmp_path).files_get_metadata("/card/clip.mp4", include_media_info=True)
        assert isinstance(meta.media_info.get_metadata(), files.VideoMetadata)

    def test_thumbnail_fits_the_requested_box(self, tmp_path):
        write_photo(tmp_path / "card" / "a.jpg", size=(4000, 3000))
        _, response = LocalFolderClient(tmp_path).files_get_thumbnail_v2(
            files.PathOrLink(tag="path", value="/card/a.jpg"),
            format=files.ThumbnailFormat("jpeg", None),
            size=files.ThumbnailSize("w1024h768", None),
            mode=files.ThumbnailMode("bestfit", None),
        )
        from io import BytesIO

        assert PILImage.open(BytesIO(response.content)).size == (1024, 768)

    def test_unreadable_photo_raises_dropboxs_thumbnail_error(self, tmp_path):
        path = write_photo(tmp_path / "card" / "cut.jpg")
        path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])

        with pytest.raises(exceptions.ApiError) as raised:
            LocalFolderClient(tmp_path).files_get_thumbnail_v2(files.PathOrLink(tag="path", value="/card/cut.jpg"))
        assert raised.value.error.is_conversion_error()

    def test_paths_cannot_leave_the_root(self, tmp_path):
        with pytest.raises(ValueError):
            LocalFolderClient(tmp_path / "root").local_path("/../outside")


# The fake detector
# ------------------------------------------------------------------------------------------------


class FakeImage:
    def __init__(self, content_hash):
        self.dropbox_content_hash = content_hash
        self.id = content_hash


class TestFakeDetector:
    def test_same_image_same_result(self):
        image = FakeImage("abc123")
        assert fake_detector.fake_megadetector_result(image) == fake_detector.fake_megadetector_result(image)
        assert fake_detector.fake_species_classes(image) == fake_detector.fake_species_classes(image)

    def test_results_have_the_real_shapes_and_agree_with_each_other(self):
        scenes = set()
        for i in range(300):
            image = FakeImage(f"hash-{i}")
            detections = fake_detector.fake_megadetector_result(image)["detections"]
            species = fake_detector.fake_species_classes(image)
            categories = {d["category"] for d in detections}
            scenes.add(frozenset(categories))

            for d in detections:
                x, y, w, h = d["bbox"]
                assert 0 <= x and 0 <= y and x + w <= 1 and y + h <= 1
                assert 0 < d["conf"] < 1
            if not detections:
                assert species == []
            elif categories == {fake_detector.PERSON}:
                assert species == ["Human"]
            elif categories == {fake_detector.VEHICLE}:
                assert species == ["Vehicle"]
            else:
                assert len(species) == 1 and species[0] in fake_detector.FAKE_ANIMAL_SPECIES + ["Unknown"]

        # A folder of images gets something of everything to annotate.
        assert {frozenset(), frozenset("1"), frozenset("2"), frozenset("3")} <= scenes

    def test_run_model_inference_saves_fake_boxes_without_calling_anything(self, local_everything, image):
        image.dropbox_content_hash = next(
            f"h{i}" for i in range(100) if fake_detector.fake_megadetector_result(FakeImage(f"h{i}"))["detections"]
        )
        image.save()

        with patch("images.processors.image.http.post", side_effect=AssertionError("no HTTP calls")):
            run_model_inference(image)
            species = run_model_inference(image, species=True)

        boxes = BoundingBox.objects.filter(image=image)
        assert boxes.count() == len(fake_detector.fake_megadetector_result(image)["detections"])
        assert {b.created_by.bot.name for b in boxes} == {"FakeDetector"}
        assert species == fake_detector.fake_species_classes(image)
        assert not Bot.objects.filter(name="MegaDetector").exists()

    def test_cloud_backend_still_calls_the_service(self, settings, image):
        settings.DETECTOR_BACKEND = "cloud"
        settings.DEBUG = True  # takes the ID token from the environment instead of Google
        with patch("images.processors.image.http.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"annotation": {"detections": []}}
            run_model_inference(image)
        post.assert_called_once()


# Both together: an upload from a folder, processed end to end
# ------------------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_upload_from_local_folder_is_processed_end_to_end(local_everything, user):
    station = CameraStationFactory()
    upload = UploadFactory(
        volunteer=user,
        camera_station=station,
        upload_method="E",
        dropbox_folder_name="2026-05-01 - test - st1",
        dropbox_folder_path="/2026-05-01 - test - st1",
        dropbox_request_id="local-1",
        upload_complete=True,
        processed=False,
    )
    folder = local_everything / "uploads" / "2026-05-01 - test - st1"
    for i in range(6):
        write_photo(folder / "DCIM" / f"RCNX{i:04d}.JPG", color=(40 * i, 90, 80), taken=f"2026:05:01 06:3{i}:00")
    (folder / "data_sheet").mkdir()
    (folder / "data_sheet" / "sheet.xlsx").write_bytes(b"PK not really a spreadsheet")

    with (
        patch("images.processors.upload.concurrent.futures.ThreadPoolExecutor", SyncExecutor),
        patch("images.processors.upload.threading.Thread", SyncThread),
        patch("images.processors.image.http.post", side_effect=AssertionError("no HTTP calls")),
        patch("images.processors.upload.requests.get", side_effect=AssertionError("no HTTP calls")),
    ):
        process_upload(upload.id)

    upload.refresh_from_db()
    assert upload.processed is True

    images = Image.objects.filter(upload=upload).order_by("dropbox_file_name")
    assert [i.dropbox_file_name for i in images] == [f"RCNX{i:04d}.JPG" for i in range(6)]
    for i, image in enumerate(images):
        assert image.processed is True
        assert image.trigger_timestamp.minute == 30 + i
        assert (local_everything / "media" / image.thumbnail_gcloud_path).is_file()
        assert image.species_ai_detections is not None
        assert image.context_image_gcloud_paths  # neighbours within ten minutes


@pytest.mark.django_db
def test_truncated_photo_and_a_duplicate_do_not_stall_the_upload(local_everything, user, monkeypatch):
    """A photo that can never be read, or a second copy of one, used to keep its upload unprocessed for good."""
    from images.processors import upload as upload_processor

    monkeypatch.setattr(upload_processor, "CONVERSION_ERROR_RETRY_DELAYS", (0, 0))
    upload = UploadFactory(
        volunteer=user,
        upload_method="D",
        dropbox_folder_path="/2026-05-01 - test - st1",
        upload_complete=True,
        processed=False,
    )
    folder = local_everything / "uploads" / "2026-05-01 - test - st1"
    for i in range(3):
        write_photo(folder / f"RCNX{i:04d}.JPG", color=(40 * i, 90, 80))
    cut = folder / "RCNX0003.JPG"
    write_photo(cut, color=(200, 90, 80))
    cut.write_bytes(cut.read_bytes()[: cut.stat().st_size // 2])
    # A second copy of a photo, as from a card that wasn't wiped: the unique content hash refuses it.
    (folder / "copy").mkdir()
    (folder / "copy" / "RCNX0000.JPG").write_bytes((folder / "RCNX0000.JPG").read_bytes())

    with (
        patch("images.processors.upload.concurrent.futures.ThreadPoolExecutor", SyncExecutor),
        patch("images.processors.upload.threading.Thread", SyncThread),
    ):
        process_upload(upload.id)

    upload.refresh_from_db()
    assert upload.processed is True
    images = Image.objects.filter(upload=upload).order_by("dropbox_file_name")
    assert [(i.dropbox_file_name, i.processed) for i in images] == [
        ("RCNX0000.JPG", True),
        ("RCNX0001.JPG", True),
        ("RCNX0002.JPG", True),
        ("RCNX0003.JPG", False),  # kept, unprocessed: no thumbnail can be made of it
    ]
    assert images.get(dropbox_file_name="RCNX0003.JPG").thumbnail_gcloud_path in (None, "")


# Upload pipeline pieces that only showed locally
# ------------------------------------------------------------------------------------------------


class TestLocalPipelinePieces:
    def test_non_media_file_needs_no_processing(self, local_everything, upload):
        """A data sheet has no media info (from Dropbox or here); it used to raise AttributeError."""
        from images.processors.upload import process_dropbox_file

        root = local_everything / "uploads"
        (root / "card" / "data_sheet").mkdir(parents=True)
        (root / "card" / "data_sheet" / "sheet.xlsx").write_bytes(b"PK")
        client = LocalFolderClient(root)
        entry = client.files_get_metadata("/card/data_sheet/sheet.xlsx")
        metadata = {entry.path_lower: client.files_get_metadata(entry.path_lower, include_media_info=True)}

        assert process_dropbox_file(upload, entry, metadata) is True
        assert not Image.objects.filter(upload=upload).exists()

    def test_thumbnail_check_reads_local_media(self, local_everything, image):
        """With a relative MEDIA_URL the check reads storage; it used to call requests.get("/media/...")."""
        from images.processors.upload import check_image_valid

        media = local_everything / "media" / "thumbnails"
        write_photo(media / "good.jpg", size=(64, 48))
        (media / "bad.jpg").write_bytes(b"not a jpeg")

        with patch("images.processors.upload.requests.get", side_effect=AssertionError("no HTTP calls")):
            image.thumbnail_gcloud_path = "thumbnails/good.jpg"
            assert check_image_valid(image) is True
            image.thumbnail_gcloud_path = "thumbnails/bad.jpg"
            assert check_image_valid(image) is False
            image.thumbnail_gcloud_path = "thumbnails/missing.jpg"
            assert check_image_valid(image) is None

    def test_thumbnail_check_still_fetches_the_public_url_in_the_cloud(self, settings, image):
        from images.processors.upload import check_image_valid

        settings.MEDIA_URL = "https://storage.googleapis.com/bucket/media/"
        with patch("images.processors.upload.requests.get") as get:
            get.return_value.status_code = 404
            assert check_image_valid(image) is None
        get.assert_called_once_with(f"https://storage.googleapis.com/bucket/media/{image.thumbnail_gcloud_path}")

    def test_complete_page_names_the_folder_to_copy_into(self, local_everything, authenticated_client, user):
        from django.urls import reverse

        upload = UploadFactory(volunteer=user, dropbox_folder_path="/2026-05-01 - test - st1")
        response = authenticated_client.get(reverse("images:complete_upload", args=(upload.id,)))

        assert response.status_code == 200
        expected = (local_everything / "uploads").resolve() / "2026-05-01 - test - st1"
        assert str(expected) in response.content.decode()

    def test_complete_page_creates_a_missing_folder(self, local_everything, authenticated_client, user):
        """An upload whose folder is gone (seeded, or local_uploads/ reset) would otherwise get stuck processing."""
        from django.urls import reverse

        upload = UploadFactory(volunteer=user, dropbox_folder_path="/seed/ST-1")
        response = authenticated_client.get(reverse("images:complete_upload", args=(upload.id,)))

        assert response.status_code == 200
        assert (local_everything / "uploads" / "seed" / "ST-1").is_dir()


# The fake bot's annotator, looked up from many threads at once
# ------------------------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_fake_bot_annotator_is_created_once_across_threads():
    """process_upload's worker threads all reach the first lookup together on a fresh database."""
    import threading
    import time

    from django.db import connection
    from images.models import Annotator
    from images.processors.image import get_fake_bot_annotator

    real_create = Annotator.objects.create

    def slow_create(**kwargs):
        time.sleep(0.05)  # widen the window between "none found" and the insert
        return real_create(**kwargs)

    barrier = threading.Barrier(6)
    results, errors = [], []

    def worker():
        try:
            barrier.wait()
            results.append(get_fake_bot_annotator()[1].pk)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    with patch.object(Annotator.objects, "create", side_effect=slow_create):
        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert errors == []
    assert Annotator.objects.filter(bot__name="FakeDetector").count() == 1
    assert len(set(results)) == 1


@pytest.mark.django_db
def test_fake_bot_annotator_tolerates_existing_duplicates():
    """Duplicates made before the lock existed must not stop processing."""
    from images.models import Annotator
    from images.processors.image import get_fake_bot_annotator

    bot = Bot.objects.create(name="FakeDetector", version="local", threshold=0.2)
    first = Annotator.objects.create(type="bot", bot=bot)
    Annotator.objects.create(type="bot", bot=bot)

    assert get_fake_bot_annotator() == (bot, first)
