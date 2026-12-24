"""Pure recovery decisions for uncertain task receipts (no broker or DB I/O)."""

from __future__ import annotations

from dataclasses import dataclass

RECONCILE_WINDOW_SECONDS = 60
PODCAST_STALE_SECONDS = 1800


@dataclass(frozen=True)
class TaskRecoveryDecision:
    state: str
    retryable: bool
    terminal: bool
    reconcile_at_seconds: int | None = None


def classify_task_receipt(
    task_status: str | None,
    *,
    execution_id: str | None,
    business_status: str | None = None,
    age_seconds: float = 0,
    retryable_error: bool = False,
) -> TaskRecoveryDecision:
    """Classify a task without ever turning a known-running job into failed.

    Business records and the persisted execution ID are authoritative before
    a broker result is consulted. A normal queued backlog stays ``processing``;
    only a missing receipt older than the bounded window becomes
    ``pending_reconcile`` for manual/controlled reconciliation.
    """
    business = str(business_status or "").strip().lower()
    status = str(task_status or "").strip().lower()
    if business == "cancelled":
        return TaskRecoveryDecision("cancelled", False, True)
    if business == "completed":
        return TaskRecoveryDecision("completed", False, True)
    if business == "running":
        return TaskRecoveryDecision("processing", False, False)
    if status == "cancelled":
        return TaskRecoveryDecision("cancelled", False, True)
    if status in {"failed", "error"}:
        if retryable_error:
            return TaskRecoveryDecision("retryable", True, True)
        return TaskRecoveryDecision("failed", False, True)
    has_receipt = bool(str(execution_id or "").strip())
    if status in {"queued", "running", "processing", "started", "retry", ""}:
        if not has_receipt and age_seconds >= RECONCILE_WINDOW_SECONDS:
            return TaskRecoveryDecision(
                "pending_reconcile",
                False,
                False,
                reconcile_at_seconds=RECONCILE_WINDOW_SECONDS,
            )
        return TaskRecoveryDecision("processing", False, False)
    if status in {"completed", "success"}:
        return TaskRecoveryDecision("completed", False, True)
    return TaskRecoveryDecision("pending_reconcile", False, False)


def classify_podcast_receipt(
    task_status: str | None,
    *,
    has_business_record: bool,
    business_complete: bool,
    age_seconds: float = 0,
) -> TaskRecoveryDecision:
    """Classify a podcast delivery whose receipt is the generated Podcast row.

    Podcast workers create their business row before the slow model call, so a
    row is proof the task started and its absence past the window is the only
    evidence of a lost delivery. A completed row outranks a lost broker result,
    and a known broker failure is never masked by a leftover placeholder.
    """
    status = str(task_status or "").strip().lower()
    if business_complete:
        return TaskRecoveryDecision("completed", False, True)
    if status == "cancelled":
        return TaskRecoveryDecision("cancelled", False, True)
    if status in {"failed", "failure", "error"}:
        return TaskRecoveryDecision("failed", False, True)
    if has_business_record:
        if age_seconds >= PODCAST_STALE_SECONDS and status in {
            "queued",
            "pending",
            "received",
            "retry",
            "",
        }:
            return TaskRecoveryDecision(
                "pending_reconcile",
                True,
                False,
                reconcile_at_seconds=PODCAST_STALE_SECONDS,
            )
        return TaskRecoveryDecision("processing", False, False)
    if status in {"completed", "success"}:
        return TaskRecoveryDecision("completed", False, True)
    if status in {"queued", "pending", "received", "retry", ""}:
        if age_seconds >= RECONCILE_WINDOW_SECONDS:
            return TaskRecoveryDecision(
                "pending_reconcile",
                True,
                False,
                reconcile_at_seconds=RECONCILE_WINDOW_SECONDS,
            )
        return TaskRecoveryDecision("processing", False, False)
    if status in {"running", "started", "processing"}:
        return TaskRecoveryDecision("processing", False, False)
    return TaskRecoveryDecision("pending_reconcile", True, False)


__all__ = [
    "PODCAST_STALE_SECONDS",
    "RECONCILE_WINDOW_SECONDS",
    "TaskRecoveryDecision",
    "classify_podcast_receipt",
    "classify_task_receipt",
]
