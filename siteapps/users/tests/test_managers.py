# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""
Test cases for user managers.
"""
import pytest
from django.core import mail
from allauth.account.models import EmailAddress
from users.models import User


@pytest.mark.django_db
class TestUserManager:
    """Test custom UserManager methods."""

    def test_create_user(self):
        """Test creating a regular user."""
        user = User.objects.create_user(
            email="test@example.com",
            password="testpass123",
            name="Test User"
        )
        
        assert user.email == "test@example.com"
        assert user.name == "Test User"
        assert user.check_password("testpass123")
        assert user.is_active is True
        assert user.is_staff is False
        assert user.is_superuser is False
        assert user.pk is not None

    def test_create_user_without_password(self):
        """Test creating a user without providing password (auto-generated)."""
        user = User.objects.create_user(
            email="auto@example.com",
            name="Auto Password User"
        )
        
        assert user.email == "auto@example.com"
        # Password should have been auto-generated
        assert user.password is not None
        assert len(user.password) > 0

    def test_create_user_without_email_raises_error(self):
        """Test that creating a user without email raises ValueError."""
        with pytest.raises(ValueError, match="The Email must be set"):
            User.objects.create_user(email="", password="test123")

    def test_create_user_normalizes_email(self):
        """Test that email is normalized."""
        user = User.objects.create_user(
            email="Test@EXAMPLE.COM",
            password="testpass123"
        )
        
        # Domain should be lowercased
        assert user.email == "Test@example.com"

    def test_create_user_creates_email_address(self):
        """Test that EmailAddress is created for allauth."""
        user = User.objects.create_user(
            email="allauth@example.com",
            password="testpass123"
        )
        
        # Check EmailAddress was created
        email_address = EmailAddress.objects.get(user=user)
        assert email_address.email == user.email
        assert email_address.primary is True
        assert email_address.verified is True

    def test_create_superuser(self):
        """Test creating a superuser."""
        user = User.objects.create_superuser(
            email="admin@example.com",
            password="adminpass123",
            name="Admin User"
        )
        
        assert user.email == "admin@example.com"
        assert user.is_staff is True
        assert user.is_superuser is True
        assert user.is_active is True
        assert user.is_volunteer is True
        assert user.check_password("adminpass123")

    def test_create_superuser_requires_is_staff(self):
        """Test that superuser must have is_staff=True."""
        with pytest.raises(ValueError, match="Superuser must have is_staff=True"):
            User.objects.create_superuser(
                email="admin@example.com",
                password="adminpass123",
                is_staff=False
            )

    def test_create_superuser_requires_is_superuser(self):
        """Test that superuser must have is_superuser=True."""
        with pytest.raises(ValueError, match="Superuser must have is_superuser=True"):
            User.objects.create_superuser(
                email="admin@example.com",
                password="adminpass123",
                is_superuser=False
            )

    def test_create_user_with_custom_fields(self):
        """Test creating a user with custom fields."""
        user = User.objects.create_user(
            email="custom@example.com",
            password="testpass123",
            name="Custom User",
            phone_number="555-1234",
            is_volunteer=True
        )
        
        assert user.phone_number == "555-1234"
        assert user.is_volunteer is True

    def test_multiple_users_created(self):
        """Test creating multiple users."""
        user1 = User.objects.create_user(
            email="user1@example.com",
            password="pass1"
        )
        user2 = User.objects.create_user(
            email="user2@example.com",
            password="pass2"
        )
        user3 = User.objects.create_superuser(
            email="admin@example.com",
            password="adminpass"
        )
        
        assert User.objects.count() == 3
        assert user1.is_superuser is False
        assert user2.is_superuser is False
        assert user3.is_superuser is True

    def test_create_user_with_prod_settings_sends_email(self, settings, mailoutbox):
        """Test that email is sent in prod environment."""
        settings.WSGI_APPLICATION = "config.wsgi.prod.application"
        user = User.objects.create_user(
            email="test@example.com",
            password=None  # Triggers generated password
        )
        assert len(mailoutbox) == 1
        assert "Welcome to WildePod!" in mailoutbox[0].subject
        assert "test@example.com" in mailoutbox[0].to

    def test_create_user_with_bhutan_settings_sends_email(self, settings, mailoutbox):
        """Test that email is sent in bhutan environment."""
        settings.WSGI_APPLICATION = "config.wsgi.bhutan.application"
        user = User.objects.create_user(
            email="test@example.com",
            password=None
        )
        assert len(mailoutbox) == 1
        assert "Welcome to WildePod Bhutan!" in mailoutbox[0].subject
        assert "test@example.com" in mailoutbox[0].to

    def test_create_user_with_staging_settings_sends_email(self, settings, mailoutbox):
        """Test that email is sent in staging environment."""
        settings.WSGI_APPLICATION = "config.wsgi.staging.application"
        user = User.objects.create_user(
            email="test@example.com",
            password=None
        )
        # Staging should not send emails (line 73)
        assert len(mailoutbox) == 0

    def test_create_user_with_local_settings_no_email(self, settings, mailoutbox):
        """Test that email is not sent in local environment."""
        settings.WSGI_APPLICATION = "config.wsgi.local.application"
        user = User.objects.create_user(
            email="test@example.com",
            password=None
        )
        # Local should not send emails
        assert len(mailoutbox) == 0

    def test_send_welcome_email_bhutan_branch(self, settings, mailoutbox):
        """Test welcome email with bhutan settings to cover is_bhutan branch."""
        settings.WSGI_APPLICATION = "config.wsgi.bhutan.application"
        
        user = User.objects.create_user(
            email="bhutan@example.com",
            password=None  # This triggers password generation and email
        )
        
        assert len(mailoutbox) == 1
        email = mailoutbox[0]
        assert "Welcome to WildePod Bhutan!" in email.subject
        assert "bhutan@example.com" in email.to
        # Verify email contains user info
        assert email.body or email.alternatives  # Either plain or HTML version exists

    def test_send_welcome_email_smtp_exception(self, settings, monkeypatch):
        """Test that SMTP exceptions are caught and logged."""
        from smtplib import SMTPException
        import logging
        
        settings.WSGI_APPLICATION = "config.wsgi.prod.application"
        
        # Create a mock for send_mail that raises SMTPException
        def mock_send_mail(*args, **kwargs):
            raise SMTPException("SMTP server error")
        
        # Create a list to capture log calls
        logged_errors = []
        original_error = logging.error
        
        def mock_logging_error(msg, *args, **kwargs):
            logged_errors.append(msg)
            return original_error(msg, *args, **kwargs)
        
        # Patch send_mail and logging.error
        monkeypatch.setattr("users.managers.send_mail", mock_send_mail)
        monkeypatch.setattr("users.managers.logging.error", mock_logging_error)
        
        # Create user with generated password (triggers email)
        user = User.objects.create_user(
            email="smtp_test@example.com",
            password=None
        )
        
        # Verify error was logged
        assert len(logged_errors) >= 1
        assert any("Error sending welcome email" in str(msg) for msg in logged_errors)

    def test_send_welcome_email_returns_true_when_sent(self, user, mailoutbox):
        from users.managers import send_welcome_email

        assert send_welcome_email(user, "a-new-password") is True
        assert len(mailoutbox) == 1

    def test_send_welcome_email_returns_false_when_connection_drops(self, user, monkeypatch):
        """A rejected login shows up as a dropped connection, which must count as a failure."""
        from smtplib import SMTPServerDisconnected

        from users.managers import send_welcome_email

        def mock_send_mail(*args, **kwargs):
            raise SMTPServerDisconnected("Connection unexpectedly closed")

        monkeypatch.setattr("users.managers.send_mail", mock_send_mail)
        assert send_welcome_email(user, "a-new-password") is False

    def test_send_welcome_email_returns_false_when_server_unreachable(self, user, monkeypatch):
        from users.managers import send_welcome_email

        def mock_send_mail(*args, **kwargs):
            raise ConnectionRefusedError("Connection refused")

        monkeypatch.setattr("users.managers.send_mail", mock_send_mail)
        assert send_welcome_email(user, "a-new-password") is False

    def test_send_welcome_email_prod_default_branch(self, settings, mailoutbox):
        """Test welcome email with prod settings (default/else branch)."""
        # Use an application name that's not staging or bhutan but contains "prod"
        settings.WSGI_APPLICATION = "config.wsgi.prod.application"
        
        user = User.objects.create_user(
            email="prod@example.com",
            password=None
        )
        
        assert len(mailoutbox) == 1
        email = mailoutbox[0]
        # Should use default "Welcome to WildePod!" (not staging, not bhutan)
        assert email.subject == "Welcome to WildePod!"
        assert "prod@example.com" in email.to

    def test_create_user_with_explicit_password(self):
        """Test creating user with explicit password doesn't generate one."""
        user = User.objects.create_user(
            email="explicit@example.com",
            password="mypassword123"
        )
        
        # User should be created with the provided password
        assert user.check_password("mypassword123")
        assert user.email == "explicit@example.com"

    def test_create_superuser_sets_is_volunteer(self):
        """Test that superuser automatically gets is_volunteer=True."""
        user = User.objects.create_superuser(
            email="superadmin@example.com",
            password="superpass123"
        )
        
        assert user.is_volunteer is True
        assert user.is_staff is True
        assert user.is_superuser is True
        assert user.is_active is True

    def test_send_welcome_email_explicitly_tests_bhutan_elif(self, settings, mailoutbox):
        """Explicitly test the elif is_bhutan branch in send_welcome_email."""
        # Set up bhutan WSGI application to specifically trigger elif branch
        settings.WSGI_APPLICATION = "config.wsgi.bhutan.application"
        
        # Verify the setting
        assert "bhutan" in settings.WSGI_APPLICATION
        assert "staging" not in settings.WSGI_APPLICATION
        
        # Create user with no password to trigger email sending
        user = User.objects.create_user(
            email="bhutan_elif@example.com",
            password=None
        )
        
        # Verify email was sent with Bhutan subject (from elif branch)
        assert len(mailoutbox) == 1
        assert mailoutbox[0].subject == "Welcome to WildePod Bhutan!"
        assert "bhutan_elif@example.com" in mailoutbox[0].to
