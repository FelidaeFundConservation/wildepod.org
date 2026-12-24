# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Tests for the seed_local_data management command."""

import pytest
from allauth.account.models import EmailAddress
from django.core.management import call_command
from django.urls import reverse

SEEDED_EMAILS = {"puma@wildepod.local", "coyote@wildepod.local", "bobcat@wildepod.local", "fox@wildepod.local"}


@pytest.mark.django_db
def test_seeded_accounts_can_sign_in(client, settings, tmp_path):
    """Seeded logins work as the README says, instead of stopping at "Verify your E-mail"."""
    settings.MEDIA_ROOT = str(tmp_path)

    call_command("seed_local_data", "--images", "2", "--stations", "1")

    verified = set(EmailAddress.objects.filter(verified=True, primary=True).values_list("email", flat=True))
    assert SEEDED_EMAILS <= verified

    response = client.post(reverse("account_login"), {"login": "puma@wildepod.local", "password": "wildepod-local-dev"})
    assert response.status_code == 302
    assert response.url != reverse("account_email_verification_sent")


@pytest.mark.django_db
def test_seed_verifies_an_existing_seeded_account(settings, tmp_path, django_user_model):
    """A seeded account that already exists, unverified, gets a verified address."""
    settings.MEDIA_ROOT = str(tmp_path)
    user = django_user_model.objects.create_user(email="puma@wildepod.local", password="x", name="Puma")
    EmailAddress.objects.update_or_create(email="puma@wildepod.local", defaults={"user": user, "verified": False})

    call_command("seed_local_data", "--images", "1", "--stations", "1")

    assert EmailAddress.objects.get(email="puma@wildepod.local").verified


@pytest.mark.django_db
def test_seeded_pending_uploads_can_be_finalized_locally(settings, tmp_path):
    """Each seeded pending upload has its local folder, so finalizing one is processed instead of stuck."""
    from unittest.mock import patch

    from images.models import Upload
    from images.processors.upload import process_upload

    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.UPLOAD_SOURCE = "local_folder"
    settings.LOCAL_UPLOADS_ROOT = str(tmp_path / "uploads")
    settings.DETECTOR_BACKEND = "fake"

    call_command("seed_local_data", "--images", "2", "--stations", "2")

    pending = list(Upload.objects.filter(upload_complete=False))
    assert len(pending) == 2
    for upload in pending:
        assert (tmp_path / "uploads" / upload.dropbox_folder_path.lstrip("/")).is_dir()

    upload = pending[0]
    Upload.objects.filter(pk=upload.pk).update(upload_complete=True)
    with patch("images.processors.upload.threading.Thread"):
        process_upload(upload.id)

    upload.refresh_from_db()
    assert upload.processed is True


@pytest.mark.django_db
def test_flush_after_seeded_users_have_used_the_site(settings, tmp_path, django_user_model):
    """--flush works once seeded users have queues, annotation counts and snapshots, and spares superusers."""
    from explore.models import Snapshot
    from images.models import Annotator, Image, ImageQueue
    from images.models.annotation import AnnotationCounter

    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.LOCAL_UPLOADS_ROOT = str(tmp_path / "uploads")

    call_command("seed_local_data", "--images", "2", "--stations", "1")

    admin = django_user_model.objects.create_superuser(email="admin@wildepod.local", password="x", name="Admin")
    puma = django_user_model.objects.get(email="puma@wildepod.local")
    for user in (puma, admin):
        annotator = Annotator.objects.create(type="human", human=user)
        ImageQueue.objects.create(assigned_to=annotator).images.set(Image.objects.all())
        AnnotationCounter.objects.create(
            annotator=annotator, annotation_type="species", annotation_count=1, image_count=1
        )
        Snapshot.objects.create(volunteer=user)

    call_command("seed_local_data", "--flush", "--images", "3", "--stations", "1")

    assert Image.objects.count() == 3
    assert not ImageQueue.objects.exists()
    assert not django_user_model.objects.filter(pk=puma.pk).exists()
    assert SEEDED_EMAILS <= set(django_user_model.objects.values_list("email", flat=True))
    assert django_user_model.objects.filter(pk=admin.pk).exists()
    assert AnnotationCounter.objects.get().annotator.human == admin
    assert Snapshot.objects.get().volunteer == admin


@pytest.mark.django_db
def test_failed_flush_keeps_the_old_data(settings, tmp_path):
    """If reseeding fails, the flush is undone rather than leaving an empty database."""
    from unittest.mock import patch

    from images.models import Image

    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.LOCAL_UPLOADS_ROOT = str(tmp_path / "uploads")

    call_command("seed_local_data", "--images", "2", "--stations", "1")

    create_images = "images.management.commands.seed_local_data.Command._create_images"
    with patch(create_images, side_effect=RuntimeError), pytest.raises(RuntimeError):
        call_command("seed_local_data", "--flush")

    assert Image.objects.count() == 2


@pytest.mark.django_db
def test_two_volunteers_can_finish_a_seeded_image(settings, tmp_path, client, django_user_model):
    """Seeded images behave like imported ones: they have suggestions and can be annotated to completion."""
    import json
    from ast import literal_eval

    from images.models import Image, SpeciesName

    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.LOCAL_UPLOADS_ROOT = str(tmp_path / "uploads")

    call_command("seed_local_data", "--images", "1", "--stations", "1")

    image = Image.objects.get()
    (suggestion,) = literal_eval(image.species_ai_detections)
    assert SpeciesName.objects.filter(name=suggestion).exists()

    def percent(box):
        return ",".join(str(side * 100) for side in (box.x, box.y, box.w, box.h))

    boxes = list(image.boundingbox_set.all())
    payload = {
        "image_id": str(image.id),
        "skip": "false",
        "social_media_worthy_vote": "0",
        "initial_bboxes": json.dumps([{"id": str(box.id)} for box in boxes]),
        "annotations": json.dumps(
            [
                {
                    "id": f"#{box.id}",
                    "body": [{"value": suggestion, "confidence": 1}],
                    "target": {"selector": {"value": f"xywh=percent:{percent(box)}"}},
                }
                for box in boxes
            ]
        ),
    }

    for email, finished in (("puma@wildepod.local", False), ("coyote@wildepod.local", True)):
        client.force_login(django_user_model.objects.get(email=email))
        assert client.post(reverse("images:species_annotation_processor"), payload).json()["success"]
        image.refresh_from_db()
        assert image.species_pipeline_complete is finished
