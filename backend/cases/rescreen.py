"""Trusted T10 propagation of one recall publication. Ingestion publishes/enqueues; this matches.

Jobs are keyed by publication (`recalls.publication`), not by revision: a return to earlier
content (A -> B -> A) is a new publication with a higher generation and is screened again. Only
the recall's current publication is processed; an older one is a harmless no-op. Case updates
are ordered by publication generation, never by revision number.

Each fenced transaction visits at most BATCH_SIZE inventory rows. Continuations, candidate
snapshots, case changes, audit, fan-out progress and job success commit together. The fan-out
and each workspace's share are marked complete only by the final batch. No HTTP route dispatches
these global jobs. New candidates still require a human to open a case; existing cases keep
their identity.
"""

from uuid import UUID

from django.db.models import F, Q
from django.utils import timezone

from audit.services import record_system
from cases.models import Candidate, Case, Proposal, RescreenFanout, WorkspaceRescreen
from cases.services import _facts
from inventory.models import InventoryItem
from jobs import queue
from jobs.registry import register
from recalls.matching import RULE_VERSION, evaluate
from recalls.models import Recall, RecallPublication
from recalls.publication import RESCREEN_KIND, batch_dedupe_key, rescreen_payload
from recalls.selectors import notice_facts

KIND = RESCREEN_KIND
BATCH_KIND = "cases.rescreen_recall_revision_batch"
BATCH_SIZE = 50


def _uuid(payload, key):
    try:
        return UUID(str(payload[key]))
    except (KeyError, ValueError, TypeError) as exc:
        raise queue.PermanentJobError("invalid_rescreen_payload") from exc


@register(KIND)
@register(BATCH_KIND)
def rescreen_revision(ctx):
    recall_id = _uuid(ctx.payload, "recall_id")
    revision_id = _uuid(ctx.payload, "revision_id")
    publication_id = _uuid(ctx.payload, "publication_id")
    generation = ctx.payload.get("generation")
    after = _uuid(ctx.payload, "after") if ctx.lease.kind == BATCH_KIND else None
    if not isinstance(generation, int) or isinstance(generation, bool) or generation < 1:
        raise queue.PermanentJobError("invalid_rescreen_payload")
    with ctx.commit() as tx:
        if tx.job.tenant_id is not None or tx.job.created_by_id is not None:
            raise queue.PermanentJobError("rescreen_requires_system_job")
        recall = Recall.objects.select_for_update().filter(pk=recall_id).first()
        publication = (
            RecallPublication.objects.select_related("revision")
            .filter(pk=publication_id, recall_id=recall_id)
            .first()
        )
        if recall is None or publication is None:
            raise queue.PermanentJobError("rescreen_publication_not_found")
        if publication.revision_id != revision_id or publication.generation != generation:
            raise queue.PermanentJobError("rescreen_payload_mismatch")
        revision = publication.revision
        # Only the current publication is screened. An older one (superseded, even if a later
        # publication reused its revision) is an explicit no-op; it never rolls cases back.
        if recall.current_publication_id != publication.id:
            ctx.check()
            queue._locked_current(ctx.lease)
            tx.result = {"outcome": "superseded", "generation": generation, "visited": 0}
            return
        facts = notice_facts(revision)
        items = InventoryItem.objects.filter(current_revision__isnull=False).filter(
            Q(archived_at__isnull=True) | Q(cases__recall_id=recall_id)
        )
        if after:
            items = items.filter(pk__gt=after)
        ids = list(items.order_by("pk").values_list("pk", flat=True).distinct()[:BATCH_SIZE])
        changed = 0
        tenant_of = dict(InventoryItem.objects.filter(pk__in=ids).values_list("pk", "tenant_id"))
        changed_by_tenant: dict = {}
        for item_id in ids:
            ctx.check()
            item = InventoryItem.objects.select_for_update().get(pk=item_id)
            if item.current_revision_id is None:
                continue
            case = (
                Case.objects.select_for_update()
                .filter(tenant_id=item.tenant_id, inventory_item=item, recall=recall)
                .first()
            )
            seen = case.last_screened_publication if case else None
            if (
                seen is not None
                and seen.pk == publication.pk
                and case.last_screened_inventory_revision_id == item.current_revision_id
            ):
                continue  # This publication and stock revision were already screened.
            if seen is not None and seen.generation > publication.generation:
                continue  # Never move a case back to an older publication.
            result = evaluate(_facts(item.current_revision), facts)
            candidate = None
            if result.is_candidate or case:
                reasons = result.reasons()
                if not result.is_candidate:
                    reasons["summary"] = (
                        "Previously investigated notice changed; current identifiers do not retrieve "
                        "this item. Applicability remains unknown; human review required."
                    )
                candidate, _ = Candidate.objects.get_or_create(
                    tenant_id=item.tenant_id,
                    inventory_revision=item.current_revision,
                    recall_revision=revision,
                    rule_version=RULE_VERSION,
                    defaults={
                        "kind": result.kind or Candidate.Kind.MISSING_IDENTIFIERS,
                        "reasons": reasons,
                        "system_job": tx.job,
                    },
                )
            if case is None:
                continue
            previous = case.last_screened_recall_revision
            changed_fields = [
                field
                for field in ("title", "description")
                if getattr(previous, field) != getattr(revision, field)
            ]
            # Dates/URLs alone do not materially change applicability or the required action.
            # Unknown content fields are treated conservatively as material changes.
            publication_fields = {"RecallID", "RecallNumber", "RecallDate", "LastPublishDate", "URL"}
            changed_fields.extend(
                field
                for field in sorted(set(previous.original_record) | set(revision.original_record))
                if field not in publication_fields
                and previous.original_record.get(field) != revision.original_record.get(field)
            )
            # Identifier extraction changes also matter even if the raw notice is identical.
            identifier_fields = ("kind", "value_raw", "value_norm", "qualifier", "range_wording")
            if set(previous.identifiers.values_list(*identifier_fields)) != set(
                revision.identifiers.values_list(*identifier_fields)
            ):
                changed_fields.append("identifiers")
            previous_status = case.status
            previous_kind = case.last_candidate.kind
            previous_candidate_id = case.last_candidate_id
            previous_resolution = {
                "resolution": case.resolution,
                "reason": case.resolution_reason,
                "resolved_by": str(case.resolved_by_id) if case.resolved_by_id else None,
                "resolved_at": case.resolved_at.isoformat() if case.resolved_at else None,
            }
            if case.status == Case.Status.RESOLVED and changed_fields:
                case.status = Case.Status.REOPENED
                case.resolution = ""
                case.resolution_reason = ""
                case.resolved_by = None
                case.resolved_at = None
            case.version += 1
            case.last_candidate = candidate
            case.last_screened_inventory_revision = item.current_revision
            case.last_screened_recall_revision = revision
            case.last_screened_publication = publication
            case.save()
            metadata = {
                "reason": (
                    f"Recall revision {previous.revision} → {revision.revision} "
                    f"(publication {publication.generation}); "
                    f"changed fields: {', '.join(changed_fields) or 'publication metadata only'}. "
                    f"Match: {previous_kind} → {candidate.kind}. "
                    f"{candidate.reasons['summary']} A weaker or missing match does not clear stock."
                ),
                "previous_revision_id": str(previous.id),
                "revision_id": str(revision.id),
                "publication_id": str(publication.id),
                "generation": publication.generation,
                "previous_generation": seen.generation if seen else None,
                "changed_fields": changed_fields,
                "previous_status": previous_status,
                "previous_resolution": previous_resolution,
                "candidate_kind": candidate.kind,
                "previous_candidate_kind": previous_kind,
                "previous_candidate_id": str(previous_candidate_id),
            }
            for proposal in Proposal.objects.select_for_update().filter(
                case=case, status=Proposal.Status.PENDING_REVIEW
            ):
                proposal.status = Proposal.Status.INVALIDATED
                proposal.status_reason = "Published recall revision changed; draft a new proposal."
                proposal.save(update_fields=["status", "status_reason", "updated_at"])
                record_system(tx.job, "proposal.invalidated", proposal, case=case, metadata=metadata)
            record_system(
                tx.job,
                "case.reopened" if case.status != previous_status else "case.rescreened",
                case,
                case=case,
                metadata=metadata,
            )
            changed += 1
            changed_by_tenant[item.tenant_id] = changed_by_tenant.get(item.tenant_id, 0) + 1
        final = len(ids) < BATCH_SIZE
        _record_progress(publication, ids, tenant_of, changed_by_tenant, changed, final)
        if not final:
            queue.enqueue(
                BATCH_KIND,
                {**rescreen_payload(publication), "after": str(ids[-1])},
                dedupe_key=batch_dedupe_key(publication.id, ids[-1]),
            )
        ctx.check()
        # Also reject a lease that expired while this bounded transaction held the job lock.
        queue._locked_current(ctx.lease)
        tx.result = {
            "outcome": "screened",
            "generation": publication.generation,
            "visited": len(ids),
            "changed_cases": changed,
            "fanout_complete": final,
        }


def _record_progress(publication, ids, tenant_of, changed_by_tenant, changed, final) -> None:
    """Fan-out progress in the batch's transaction. Completion only on the final batch."""
    now = timezone.now()
    fanout, _ = RescreenFanout.objects.select_for_update().get_or_create(publication=publication)
    fanout.batches += 1
    fanout.items_visited += len(ids)
    fanout.cases_changed += changed
    fanout.last_item_id = ids[-1] if ids else fanout.last_item_id
    visited_by_tenant: dict = {}
    for item_id in ids:
        visited_by_tenant[tenant_of[item_id]] = visited_by_tenant.get(tenant_of[item_id], 0) + 1
    for tenant_id, visited in visited_by_tenant.items():
        share, _ = WorkspaceRescreen.objects.get_or_create(publication=publication, tenant_id=tenant_id)
        WorkspaceRescreen.objects.filter(pk=share.pk).update(
            items_visited=F("items_visited") + visited,
            cases_changed=F("cases_changed") + changed_by_tenant.get(tenant_id, 0),
        )
    if final:
        fanout.completed_at = now
        WorkspaceRescreen.objects.filter(publication=publication).update(completed_at=now)
    fanout.save()
