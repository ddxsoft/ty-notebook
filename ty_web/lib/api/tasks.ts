import { apiFetch, BACKEND_URL, getAuthHeaders } from "./client"
import { cancelBookJob } from "./books"
import { cancelTranslationJob } from "./reader"
import { canRetryPaid } from "../task-recovery"

export const taskDomains = {
    document_import: "文档导入", document_reindex: "索引重建", reader_parse: "阅读解析",
    translation: "翻译", writing: "写作", podcast: "播客",
}
export type TaskDomain = keyof typeof taskDomains
export type TaskStatus = "queued" | "running" | "cancelling" | "pending_reconcile" | "completed" | "failed" | "cancelled"
export interface TaskCenterItem {
    id: string
    domain: TaskDomain
    title: string
    subtitle: string
    search_space_id: number
    status: TaskStatus
    progress: number | null
    queue_position: number | null
    created_at: string
    updated_at: string
    error_message: string | null
    is_paid: boolean
    can_cancel: boolean
    can_retry_paid: boolean
    can_dismiss: boolean
    target_href: string
    action_ref: { book_id?: number; job_id?: number; item_id?: number; task_id?: string }
}
export interface TaskCenterResponse {
    profile: "local" | "server"
    items: TaskCenterItem[]
    summary: { running: number; queued: number; pending_reconcile: number; failed_recent: number }
}

async function request(path: string, method: "GET" | "POST", body?: object) {
    const response = await apiFetch(BACKEND_URL + path, {
        method, cache: "no-store", signal: AbortSignal.timeout(15000),
        headers: { ...getAuthHeaders(), ...(body ? { "Content-Type": "application/json" } : {}) },
        body: body && JSON.stringify(body),
    })
    if (!response.ok) throw new Error("任务请求失败")
    return response.json()
}

export function listTasks(params: {
    search_space_id?: number | null; domain?: TaskDomain; status?: TaskStatus | "active"; limit?: number
} = {}): Promise<TaskCenterResponse> {
    const query = new URLSearchParams()
    for (const [key, value] of Object.entries(params)) {
        if (value != null) query.set(key, String(value))
    }
    return request("/tasks" + (query.size ? "?" + query : ""), "GET")
}

function actionPath(item: TaskCenterItem) {
    const ref = item.action_ref.job_id ?? item.action_ref.task_id
    if (!ref) throw new Error("缺少任务编号")
    return "/tasks/" + item.domain + "/" + encodeURIComponent(ref)
}

export async function cancelUnifiedTask(item: TaskCenterItem) {
    if (!item.can_cancel) throw new Error("无法取消")
    const { book_id, job_id } = item.action_ref
    if (item.domain === "translation" && job_id) return cancelTranslationJob(job_id)
    if (item.domain === "writing" && book_id && job_id) return cancelBookJob(book_id, job_id)
    return request(actionPath(item) + "/cancel", "POST")
}

export async function retryPaidUnifiedTask(item: TaskCenterItem) {
    if (!canRetryPaid(item)) throw new Error("无法重试")
    const { job_id, book_id, task_id } = item.action_ref
    let path: string
    if (item.domain === "translation" && job_id) path = `/reader/translate-jobs/${job_id}`
    else if (item.domain === "writing" && book_id && job_id) path = `/books/${book_id}/jobs/${job_id}`
    else if (item.domain === "podcast" && task_id) path = "/podcasts/task/" + encodeURIComponent(task_id)
    else throw new Error("任务类型或编号无效")
    return request(path + "/retry?confirm_duplicate_cost=true", "POST")
}

export async function dismissUnifiedTask(item: TaskCenterItem) {
    if (!item.can_dismiss || item.status !== "pending_reconcile") throw new Error("无需核对")
    return request(actionPath(item) + "/dismiss", "POST", { confirm_abandon: true })
}
