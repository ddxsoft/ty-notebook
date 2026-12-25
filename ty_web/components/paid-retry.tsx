"use client"

import { useRef, useState } from "react"
import { apiFetch, BACKEND_URL, getAuthHeaders } from "@/lib/api/client"
import { canRetryPaid } from "@/lib/task-recovery"

export const CONFIRM_MESSAGE =
    "上次请求可能已计费。请先核对服务商记录，确认后再重试。"
const REQUEST_TIMEOUT_MS = 15_000

interface PaidRetryProps {
    task: {status: string; can_retry_paid?: boolean}
    path: string
    refresh: (newTaskId?: string) => Promise<void>
}

export function PaidRetry({ task, path, refresh }: PaidRetryProps) {
    const locked = useRef(false)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState("")
    if (!canRetryPaid(task)) return null

    async function retry() {
        if (locked.current || !window.confirm(CONFIRM_MESSAGE)) return
        locked.current = true
        setBusy(true)
        setError("")
        let id: string | undefined
        try {
            const response = await apiFetch(
                `${BACKEND_URL}${path}?confirm_duplicate_cost=true`,
                {
                    method: "POST",
                    headers: getAuthHeaders(),
                    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
                },
            )
            if (response.ok) {
                const body = (await response.json()) as { task_id?: string }
                id = body.task_id
            } else if (response.status === 403) {
                setError("无权限重试此任务。")
                return
            } else if (response.status !== 409) {
                setError("重试结果未知，请核对任务状态。")
            }
        } catch {
            setError("重试结果未知，请核对任务状态。")
        }
        try {
            await refresh(id)
        } catch {
            setError("请刷新页面核对任务状态。")
        } finally {
            setBusy(false)
            locked.current = false
        }
    }
    return (
        <span className="inline-flex flex-wrap gap-1">
            <button
                type="button"
                className="whitespace-nowrap underline disabled:opacity-50"
                disabled={busy}
                onClick={retry}
            >
                {busy ? "正在核对…" : "确认后重试"}
            </button>
            {error && <span role="alert">{error}</span>}
        </span>
    )
}
