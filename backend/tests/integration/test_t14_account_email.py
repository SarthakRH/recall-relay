"""T14 regressions for the account email worker and reset request boundary."""

import json
from datetime import timedelta
from email import policy
from email.parser import BytesParser

import pytest
from django.core import mail
from django.utils import timezone

from accounts.models import User
from accounts.services import create_invitation, request_password_reset
from common.scoping import TenantContext
from jobs import queue
from jobs.models import Job
from jobs.runner import JobContext, run_next
from notifications import account_email
from notifications.account_email import JOB_KIND, LOCAL_BACKEND
from notifications.models import EmailOutbox

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def local_mail(settings):
    settings.EMAIL_BACKEND = LOCAL_BACKEND
    settings.ACCOUNT_EMAIL_LOCAL_DIRECTORY = ""
    settings.APP_ORIGIN = "http://localhost:5173"
    mail.outbox.clear()


@pytest.fixture
def queued_invitation(tenant_a, owner_a):
    owner, membership = owner_a
    owner.is_verified = lambda: True
    ctx = TenantContext(tenant=tenant_a, user=owner, membership=membership)
    invitation, raw = create_invitation(ctx, "invitee@a.test", ["operator"])
    row = EmailOutbox.objects.get(invitation=invitation)
    return row, raw, Job.objects.get(kind=JOB_KIND)


def run_delivery():
    return run_next("account-email-test", kinds=[JOB_KIND])


def replay(job):
    duplicate, _ = queue.enqueue(job.kind, job.payload, tenant=job.tenant)
    return duplicate


def test_delivers_private_mail_file_once(queued_invitation, tmp_path, settings, caplog, capsys):
    row, raw, job = queued_invitation
    settings.ACCOUNT_EMAIL_LOCAL_DIRECTORY = str(tmp_path)
    assert job.payload == {"outbox_id": str(row.pk)}
    assert list(tmp_path.iterdir()) == []

    assert run_delivery() == (job.pk, "succeeded")
    duplicate = replay(job)
    assert run_delivery() == (duplicate.pk, "succeeded")
    row.refresh_from_db()
    duplicate.refresh_from_db()
    assert row.state == EmailOutbox.State.ACCEPTED
    assert duplicate.result == {"delivery_state": "accepted"}

    (file,) = tmp_path.iterdir()
    assert file.suffix == ".eml"
    message = BytesParser(policy=policy.default).parsebytes(file.read_bytes())
    assert message["To"] == "invitee@a.test"
    assert f"/invitations/accept#token={raw}" in message.get_body().get_content()
    assert raw not in caplog.text + capsys.readouterr().out + json.dumps(job.payload)


def test_uncertain_adapter_error_is_visible_and_never_retried(queued_invitation, monkeypatch, caplog):
    row, raw, job = queued_invitation
    attempts = []

    def send(message):
        attempts.append(message)
        assert EmailOutbox.objects.get(pk=row.pk).state == EmailOutbox.State.UNCERTAIN
        raise TimeoutError(f"sensitive adapter detail: {raw}")

    monkeypatch.setattr(account_email, "_send_local", send)
    assert run_delivery() == (job.pk, "succeeded")
    duplicate = replay(job)
    assert run_delivery() == (duplicate.pk, "succeeded")

    row.refresh_from_db()
    job.refresh_from_db()
    duplicate.refresh_from_db()
    assert len(attempts) == 1
    assert row.state == EmailOutbox.State.UNCERTAIN
    assert job.result == duplicate.result == {"delivery_state": "uncertain"}
    assert raw not in caplog.text + json.dumps(job.result)


@pytest.mark.django_db(transaction=True)
def test_interrupted_send_stays_uncertain_on_reclaim(queued_invitation, monkeypatch):
    row, _, job = queued_invitation

    def send(message):
        # Simulate acceptance followed by worker loss before recording the outcome.
        mail.outbox.append(message)
        raise SystemExit(1)

    monkeypatch.setattr(account_email, "_send_local", send)
    lease = queue.claim("interrupted-worker", kinds=[JOB_KIND])
    with pytest.raises(SystemExit):
        account_email.deliver_account_email(JobContext(lease))
    row.refresh_from_db()
    assert row.state == EmailOutbox.State.UNCERTAIN
    Job.objects.filter(pk=job.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
    assert run_delivery() == (job.pk, "succeeded")
    job.refresh_from_db()
    assert job.result == {"delivery_state": "uncertain"}
    assert len(mail.outbox) == 1


@pytest.mark.parametrize("backend", [
    "django.core.mail.backends.smtp.EmailBackend",
    "django.core.mail.backends.console.EmailBackend",
])
def test_external_and_console_backends_are_blocked(queued_invitation, settings, backend):
    row, _, job = queued_invitation
    settings.EMAIL_BACKEND = backend
    assert run_delivery() == (job.pk, "dead")
    job.refresh_from_db()
    row.refresh_from_db()
    assert job.last_error_code == "account_email_backend_disabled"
    assert row.state == EmailOutbox.State.PENDING
    assert mail.outbox == []


def test_reset_http_response_is_generic_even_when_send_is_uncertain(api_client, monkeypatch):
    user = User.objects.create_user("known@a.test")
    User.objects.create_user("inactive@a.test", is_active=False)

    def send(_message):
        raise TimeoutError

    monkeypatch.setattr(account_email, "_send_local", send)

    def reset(email):
        return api_client.post("/api/v1/auth/password-reset", {"email": email}, format="json")

    known = reset(user.email)
    row = EmailOutbox.objects.get(password_reset__user=user)
    job = Job.objects.get(kind=JOB_KIND)
    assert job.tenant_id is None
    assert job.payload == {"outbox_id": str(row.pk)}
    assert mail.outbox == []
    assert run_delivery() == (job.pk, "succeeded")
    row.refresh_from_db()
    assert row.state == EmailOutbox.State.UNCERTAIN

    for email in ("missing@a.test", "inactive@a.test"):
        response = reset(email)
        assert response.status_code == known.status_code == 200
        assert response.json() == known.json()
    assert EmailOutbox.objects.count() == Job.objects.count() == 1


def test_reset_delivery_is_skipped_after_recipient_changes():
    user = User.objects.create_user("old@a.test")
    request_password_reset(user.email)
    user.email = "new@a.test"
    user.save(update_fields=["email"])
    job = Job.objects.get(kind=JOB_KIND)
    assert run_delivery() == (job.pk, "succeeded")
    assert EmailOutbox.objects.get().state == EmailOutbox.State.SKIPPED
    assert mail.outbox == []
