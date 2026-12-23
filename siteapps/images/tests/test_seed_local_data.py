# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Tests for the seed_local_data management command."""

import pytest
from allauth.account.models import EmailAddress
from django.core.management import call_command
from django.urls import reverse

SEEDED_EMAILS = {"ana@wildepod.local", "ben@wildepod.local", "chris@wildepod.local", "dana@wildepod.local"}


@pytest.mark.django_db
def test_seeded_accounts_can_sign_in(client, settings, tmp_path):
    """Seeded logins work as the README says, instead of stopping at "Verify your E-mail"."""
    settings.MEDIA_ROOT = str(tmp_path)

    call_command("seed_local_data", "--images", "2", "--stations", "1")

    verified = set(EmailAddress.objects.filter(verified=True, primary=True).values_list("email", flat=True))
    assert SEEDED_EMAILS <= verified

    response = client.post(reverse("account_login"), {"login": "ana@wildepod.local", "password": "wildepod-local-dev"})
    assert response.status_code == 302
    assert response.url != reverse("account_email_verification_sent")


@pytest.mark.django_db
def test_seed_verifies_an_existing_seeded_account(settings, tmp_path, django_user_model):
    """A seeded account that already exists, unverified, gets a verified address."""
    settings.MEDIA_ROOT = str(tmp_path)
    user = django_user_model.objects.create_user(email="ana@wildepod.local", password="x", name="Ana Ramirez")
    EmailAddress.objects.update_or_create(email="ana@wildepod.local", defaults={"user": user, "verified": False})

    call_command("seed_local_data", "--images", "1", "--stations", "1")

    assert EmailAddress.objects.get(email="ana@wildepod.local").verified
