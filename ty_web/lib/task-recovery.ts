export function canRetryPaid(task: {
    status: string
    can_retry_paid?: boolean
}): boolean {
    return task.status === "pending_reconcile" && task.can_retry_paid === true
}

export type TaskRecoveryState =
    | "processing"
    | "pending_reconcile"
    | "retryable"
    | "completed"
    | "failed"
    | "cancelled"

export interface TaskRecoveryInput {
    status?: string | null
    executionId?: string | null
    hasReceipt?: boolean
    createdAt?: string | number | null
    now?: number
    errorMessage?: string | null
    retryable?: boolean
    /** Override the reconcile window for work that legitimately runs for minutes. */
    windowMs?: number
}

export interface TaskRecoveryView {
    state: TaskRecoveryState
    label: string
    terminal: boolean
    shouldPoll: boolean
    retryable: boolean
    visible: boolean
}

export const RECONCILE_WINDOW_MS = 60_000
export const PODCAST_STALE_MS = 30 * 60_000
export const READER_PARSE_STALE_MS = 15 * 60_000

const IN_FLIGHT_STATUSES = [
    "queued",
    "running",
    "processing",
    "pending",
    "started",
    "parsing",
    "dispatched",
    "staged",
]

function ageMs(createdAt: string | number | null | undefined, now: number): number {
    if (createdAt == null) return 0
    const started =
        typeof createdAt === "number" ? createdAt : Date.parse(createdAt)
    if (!Number.isFinite(started)) return 0
    return Math.max(0, now - started)
}

export function classifyTaskRecovery(
    input: TaskRecoveryInput,
): TaskRecoveryView {
    const status = String(input.status ?? "").trim().toLowerCase()
    if (status === "completed" || status === "success") {
        return {
            state: "completed",
            label: "已完成",
            terminal: true,
            shouldPoll: false,
            retryable: false,
            visible: false,
        }
    }
    if (status === "cancelled") {
        return {
            state: "cancelled",
            label: "已取消",
            terminal: true,
            shouldPoll: false,
            retryable: false,
            visible: false,
        }
    }
    if (status === "retryable") {
        return { state: "retryable", label: "可重试", terminal: true,
            shouldPoll: false, retryable: true, visible: true }
    }
    if (status === "failed" || status === "error") {
        const retryable =
            input.retryable === true ||
            /queue|enqueue|unavailable|staged|retry|队列|暂存|重试/i.test(
                input.errorMessage ?? "",
            )
        return {
            state: retryable ? "retryable" : "failed",
            label: retryable ? "可重试" : "执行失败",
            terminal: true,
            shouldPoll: false,
            retryable,
            visible: true,
        }
    }
    if (IN_FLIGHT_STATUSES.includes(status)) {
        const missingReceipt = !input.executionId || input.hasReceipt === false
        const windowMs = input.windowMs ?? RECONCILE_WINDOW_MS
        if (
            missingReceipt &&
            ageMs(input.createdAt, input.now ?? Date.now()) >= windowMs
        ) {
            return {
                state: "pending_reconcile",
                label: "待核对",
                terminal: false,
                shouldPoll: false,
                retryable: false,
                visible: true,
            }
        }
        // A normal queue backlog is never classified as a failure.
        return {
            state: "processing",
            label: status === "queued" ? "排队中" : "处理中",
            terminal: false,
            shouldPoll: true,
            retryable: false,
            visible: true,
        }
    }
    return {
        state: "pending_reconcile",
        label: "待核对",
        terminal: false,
        shouldPoll: false,
        retryable: false,
        visible: true,
    }
}

export function shouldPollTaskRecovery(input: TaskRecoveryInput): boolean {
    return classifyTaskRecovery(input).shouldPoll
}

/**
 * Podcast rows carry no task id: the worker creates a placeholder row and the
 * audio path marks it complete. A placeholder older than the occupancy TTL
 * cannot still be generating, so it is surfaced for reconciliation instead of
 * spinning forever.
 */
export function podcastRowRecovery(input: {
    hasAudio: boolean
    createdAt?: string | number | null
    now?: number
}): TaskRecoveryView {
    if (input.hasAudio) {
        return classifyTaskRecovery({ status: "completed" })
    }
    return classifyTaskRecovery({
        status: "processing",
        executionId: null,
        createdAt: input.createdAt,
        now: input.now,
        windowMs: PODCAST_STALE_MS,
    })
}

/** Reader items poll on parse_status only; a stuck parse needs the same gate. */
export function readerParseRecovery(input: {
    status: string
    createdAt?: string | number | null
    now?: number
}): TaskRecoveryView {
    return classifyTaskRecovery({
        status: input.status,
        executionId: null,
        createdAt: input.createdAt,
        now: input.now,
        windowMs: READER_PARSE_STALE_MS,
    })
}

/** Run only IDs not already completed; callers keep durable completed IDs. */
export async function resumeIncomplete<T>(
    items: readonly T[],
    getKey: (item: T) => string,
    completedKeys: Iterable<string>,
    run: (item: T) => Promise<void>,
): Promise<string[]> {
    const completed = new Set(completedKeys)
    const completedNow: string[] = []
    for (const item of items) {
        const key = getKey(item)
        if (completed.has(key)) continue
        await run(item)
        completed.add(key)
        completedNow.push(key)
    }
    return completedNow
}
