from jobs.models import Job


def job_payload(job: Job | None) -> dict | None:
    if job is None:
        return None
    return {
        "id": str(job.id),
        "kind": job.kind,
        "status": job.status,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "available_at": job.available_at.isoformat(),
        "last_error_code": job.last_error_code,
        "created_at": job.created_at.isoformat(),
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def commit_dedupe_key(import_id) -> str:
    return f"import-commit:{import_id}"


def screening_dedupe_key(import_id) -> str:
    return f"import-screening:{import_id}"
