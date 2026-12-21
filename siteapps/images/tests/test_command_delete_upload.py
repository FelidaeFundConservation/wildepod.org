# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Tests for the delete_upload management command."""

import uuid
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from images.models import BoundingBox, Category, Image, ImageQueue, Upload

from siteapps.conftest_factories import AnnotatorFactory, ImageFactory, UploadFactory


def run(*args):
    out = StringIO()
    call_command("delete_upload", *args, stdout=out)
    return out.getvalue()


@pytest.fixture
def doomed():
    """A soft-deleted upload with two images, one with a box, a category and a queue."""
    upload = UploadFactory()
    images = ImageFactory.create_batch(2, upload=upload)
    annotator = AnnotatorFactory()
    bbox = BoundingBox.objects.create(image=images[0], x=0.1, y=0.1, w=0.2, h=0.2, created_by=annotator)
    Category.objects.create(bounding_box=bbox, name="animal", created_by=annotator)
    queue = ImageQueue.objects.create(assigned_to=annotator)
    queue.images.add(*images)

    upload.deleted = True
    upload.save()
    return upload


@pytest.mark.django_db
class TestDeleteUpload:
    def test_dry_run_reports_and_keeps_everything(self, doomed):
        out = run("--upload_id", str(doomed.id))

        assert "Dry run" in out
        assert "2  images.Image" in out
        assert "1  images.BoundingBox" in out
        assert "1  images.Upload" in out
        assert Upload.objects.filter(id=doomed.id).exists()
        assert Image.objects.filter(upload=doomed).count() == 2
        assert BoundingBox.objects.count() == 1

    def test_confirm_deletes_upload_and_its_tree(self, doomed):
        other = ImageFactory()
        queue = ImageQueue.objects.get()
        queue.images.add(other)

        run("--upload_id", str(doomed.id), "--confirm")

        assert not Upload.objects.filter(id=doomed.id).exists()
        assert not Image.objects.filter(upload_id=doomed.id).exists()
        assert BoundingBox.objects.count() == 0
        assert Category.objects.count() == 0
        # Other uploads, and the queue itself, are untouched.
        assert Image.objects.filter(id=other.id).exists()
        assert list(queue.images.all()) == [other]
        # The audit trail survives, ending in a deletion record.
        assert Upload.history.filter(id=doomed.id).latest().history_type == "-"

    def test_searched_queue_keeps_its_place(self, doomed):
        """Deleted ids leave image_order, and position moves back by those before it."""
        d1, d2 = Image.objects.filter(upload=doomed).order_by("id")
        a, b, c = ImageFactory.create_batch(3)
        queue = ImageQueue.objects.create(assigned_to=AnnotatorFactory())
        queue.add_images([a, d1, b, d2, c])
        queue.position = 3  # a, d1 and b have been worked; d2 is next
        queue.save()

        out = run("--upload_id", str(doomed.id))
        assert "search order lists these images: 1" in out
        queue.refresh_from_db()
        assert len(queue.image_order) == 5  # dry run leaves it alone

        run("--upload_id", str(doomed.id), "--confirm")

        queue.refresh_from_db()
        assert queue.image_order == [str(a.id), str(b.id), str(c.id)]
        assert queue.position == 2
        assert queue.ordered_images()[queue.position :] == [c]

    def test_refuses_an_upload_that_is_not_soft_deleted(self):
        upload = ImageFactory().upload

        with pytest.raises(CommandError, match="not soft deleted"):
            run("--upload_id", str(upload.id), "--confirm")

        assert Upload.objects.filter(id=upload.id).exists()

    @pytest.mark.parametrize("bad_id", ["not-a-uuid", str(uuid.uuid4())], ids=["malformed", "unknown"])
    def test_unknown_upload(self, bad_id):
        with pytest.raises(CommandError, match="No upload"):
            run("--upload_id", bad_id)
