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
