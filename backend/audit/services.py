"""Write audit events inside the caller's transaction (master guide §6.4 rule 2)."""

from audit.models import AuditEvent
from common.scoping import TenantContext


def record(
    ctx: TenantContext, action: str, obj, *, case=None, metadata=None, request_id: str = ""
) -> AuditEvent:
    return AuditEvent.objects.create(
        tenant_id=ctx.tenant.id,
        actor=ctx.user,
        action=action,
        object_type=type(obj).__name__,
        object_id=obj.pk,
        case=case,
        case_version=case.version if case is not None else None,
        metadata=metadata or {},
        request_id=request_id[:64],
    )


def record_system(job, action: str, obj, *, case, metadata=None) -> AuditEvent:
    """Internal job attribution, never a user authorization context.

    The caller owns the fenced business transaction. Tenant scope comes from the affected
    case; global recall jobs cannot borrow a workspace user's authority.
    """
    if job.tenant_id is not None or job.created_by_id is not None:
        raise ValueError("System audit attribution requires a global system job")
    return AuditEvent.objects.create(
        tenant_id=case.tenant_id,
        system_job=job,
        action=action,
        object_type=type(obj).__name__,
        object_id=obj.pk,
        case=case,
        case_version=case.version,
        metadata=metadata or {},
    )
