"""Pure recovery decisions for uncertain task receipts (no broker or DB I/O)."""

from __future__ import annotations

from dataclasses import dataclass

RECONCILE_WINDOW_SECONDS = 60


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


__all__ = [
    "RECONCILE_WINDOW_SECONDS",
    "TaskRecoveryDecision",
    "classify_task_receipt",
]
