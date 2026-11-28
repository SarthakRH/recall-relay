import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import connection, models
from django.db.models.functions import Lower
from django.utils import timezone

from common.models import ImmutableModel


def normalize_email_address(email: str) -> str:
    """Canonical form used for uniqueness and login: trimmed and lowercased."""
    return email.strip().lower()


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("An email address is required")
        user = self.model(email=normalize_email_address(email), **extra_fields)
        user.set_password(password)  # None stores an unusable password
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if not extra_fields["is_staff"] or not extra_fields["is_superuser"]:
            raise ValueError("A superuser must have is_staff and is_superuser set")
        return self._create_user(email, password, **extra_fields)

    def get_by_natural_key(self, username):
        return self.get(email=normalize_email_address(username))


class User(AbstractBaseUser, PermissionsMixin):
    """Email-identified account. Tenant membership and roles are added in T02."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(max_length=254, unique=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("email"), name="accounts_user_email_ci_unique"),
        ]

    def clean(self):
        super().clean()
        self.email = normalize_email_address(self.email)

    def save(self, *args, **kwargs):
        self.email = normalize_email_address(self.email)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.email


class Tenant(models.Model):
    """A business workspace. Every tenant-owned record references one."""

    class Mode(models.TextChoices):
        DEMO = "demo", "Demo (synthetic data only)"
        LIVE = "live", "Live"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=64, unique=True)
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.DEMO)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class Role(models.TextChoices):
    OPERATOR = "operator", "Operator"
    REVIEWER = "reviewer", "Reviewer"
    OWNER = "owner", "Tenant owner"


class Membership(models.Model):
    """Grants a user roles in one tenant. Revocation is recorded, never deleted.

    Roles are independent: owner status does not imply reviewer authority (master guide §1.2).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="memberships")
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="memberships")
    is_operator = models.BooleanField(default=False)
    is_reviewer = models.BooleanField(default=False)
    is_owner = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "user"], name="accounts_membership_tenant_user_unique"),
            models.CheckConstraint(
                condition=models.Q(is_operator=True) | models.Q(is_reviewer=True) | models.Q(is_owner=True),
                name="accounts_membership_has_role",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "tenant"],
                condition=models.Q(revoked_at__isnull=True),
                name="accounts_membership_active_idx",
            ),
        ]

    def __str__(self):
        return f"{self.user} in {self.tenant} ({', '.join(self.roles)})"

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None

    @property
    def roles(self) -> list[str]:
        flags = {Role.OPERATOR: self.is_operator, Role.REVIEWER: self.is_reviewer, Role.OWNER: self.is_owner}
        return [role.value for role, granted in flags.items() if granted]

    def has_role(self, role: Role) -> bool:
        return role.value in self.roles


class RecoveryCode(models.Model):
    """One single-use MFA recovery code (master guide §7.2; T07).

    Only a keyed hash is stored (`accounts.mfa.hash_recovery_code`); the plaintext is shown once at
    enrollment. Codes belong to the TOTP factor they were issued with and go when it is replaced.
    `used_at` is set exactly once, under a row lock, in the same transaction as the security event.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")
    factor = models.ForeignKey("otp_totp.TOTPDevice", on_delete=models.CASCADE, related_name="+")
    code_hash = models.CharField(max_length=64)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "code_hash"], name="accounts_recovery_user_hash_unique"),
        ]

    def __str__(self):
        return f"recovery code {self.id} ({'used' if self.used_at else 'unused'})"


class SecurityEvent(ImmutableModel):
    """Append-only, user-level security history: MFA enrollment, factor replacement, recovery use.

    Deliberately has no tenant: these events belong to the account, not to a workspace, so they
    never go into the tenant-scoped `audit.AuditEvent`. The application refuses updates and
    deletes, and a database trigger enforces the same (migration 0004). Metadata holds safe
    identifiers and counts only (checked by `accounts.mfa.record_security_event`), never
    passwords, TOTP secrets, recovery codes or submitted tokens.
    """

    class Action(models.TextChoices):
        MFA_ENROLLED = "mfa.enrolled", "MFA enrolled"
        MFA_FACTOR_REPLACED = "mfa.factor_replaced", "MFA factor replaced"
        MFA_RECOVERY_CODE_USED = "mfa.recovery_code_used", "MFA verified with a recovery code"
        PASSWORD_RESET = "password.reset", "Password reset with token"
        INVITATION_ACCEPTED = "invitation.accepted", "Invitation accepted"

    id = models.BigAutoField(primary_key=True)  # Increases in insert order.
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    actor = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    action = models.CharField(max_length=60, choices=Action.choices)
    metadata = models.JSONField(default=dict)
    request_id = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        indexes = [models.Index(fields=["user", "created_at"], name="accounts_secevt_user_time")]

    def __str__(self):
        return f"{self.action} user {self.user_id}"


class Invitation(models.Model):
    """Hashed, expiring, single-use workspace invitation (master guide §7.2, §7.3)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="+")
    email = models.EmailField(max_length=254)
    token_hash = models.CharField(max_length=64, unique=True)
    roles = models.JSONField(default=list)
    invited_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["email", "created_at"], name="accounts_invite_email_idx"),
        ]

    def __str__(self):
        return f"invitation for {self.email} to {self.tenant}"

    @property
    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at


class PasswordResetToken(models.Model):
    """Hashed, expiring, single-use password reset token (master guide §7.2, §7.3)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["user", "created_at"], name="accounts_pwreset_user_idx"),
        ]

    def __str__(self):
        return f"password reset token for {self.user}"

    @property
    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at


class AttemptLimit(models.Model):
    """Login and MFA attempt limit, shared by every worker process through PostgreSQL (T07).

    `attempts` counts attempts *begun* in the current window, not failures recorded afterwards:
    `admit()` reserves a slot before the password or code is checked, in one atomic upsert, so
    concurrent requests cannot all pass a separate check. At most `max_attempts` attempts begin
    per window; later ones are refused until the window, which starts at the first attempt, ends.
    A successful attempt calls `clear()`; attempts already admitted still finish and are not
    refunded. The counter stops at `max_attempts + 1`, which means "refused".
    """

    key = models.CharField(max_length=255, unique=True)
    attempts = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField()

    MAX_ATTEMPTS = 5
    WINDOW_SECONDS = 300

    def __str__(self):
        return f"{self.key}: {self.attempts} until {self.expires_at:%Y-%m-%d %H:%M:%S}"

    @classmethod
    def admit(cls, key: str, max_attempts: int = MAX_ATTEMPTS, window_seconds: int = WINDOW_SECONDS) -> bool:
        """Reserve one attempt. Returns False when `max_attempts` have already begun in the window.

        Call it outside a transaction so the reservation commits even if the attempt then fails.
        A fresh key inserts the row; an existing row is updated under PostgreSQL's row lock
        (INSERT ... ON CONFLICT DO UPDATE), and an expired window restarts at this attempt.
        """
        table = connection.ops.quote_name(cls._meta.db_table)
        sql = f"""
            INSERT INTO {table} (key, attempts, expires_at)
            VALUES (%(key)s, 1, now() + make_interval(secs => %(window)s))
            ON CONFLICT (key) DO UPDATE SET
                attempts = CASE WHEN {table}.expires_at <= now() THEN 1
                                ELSE LEAST({table}.attempts + 1, %(cap)s) END,
                expires_at = CASE WHEN {table}.expires_at <= now() THEN EXCLUDED.expires_at
                                  ELSE {table}.expires_at END
            RETURNING attempts
        """
        with connection.cursor() as cursor:
            cursor.execute(sql, {"key": key, "window": window_seconds, "cap": max_attempts + 1})
            (attempts,) = cursor.fetchone()
        return attempts <= max_attempts

    @classmethod
    def clear(cls, key: str):
        cls.objects.filter(key=key).delete()
