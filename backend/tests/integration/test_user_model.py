import uuid

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction

pytestmark = pytest.mark.django_db


def test_auth_user_model_is_custom():
    assert get_user_model()._meta.label == "accounts.User"


def test_create_user_normalizes_email_and_uses_uuid():
    user = get_user_model().objects.create_user("  Operator@Example.TEST ")

    assert user.email == "operator@example.test"
    assert isinstance(user.pk, uuid.UUID)
    assert not user.has_usable_password()
    assert not user.is_staff


def test_email_uniqueness_ignores_case():
    User = get_user_model()
    User.objects.create_user("reviewer@example.test")

    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create_user("REVIEWER@example.test")


def test_database_rejects_case_variant_even_without_model_normalization():
    User = get_user_model()
    User.objects.create_user("owner@example.test")

    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.bulk_create([User(email="Owner@Example.test")])


def test_natural_key_lookup_is_case_insensitive():
    User = get_user_model()
    created = User.objects.create_user("login@example.test")

    assert User.objects.get_by_natural_key("LOGIN@example.test") == created
