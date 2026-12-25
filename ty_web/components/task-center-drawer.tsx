"use client"

import { useEffect, useRef, useState } from "react"
import { ArrowUpRight, ListChecks, RefreshCw, X } from "lucide-react"
import { CONFIRM_MESSAGE } from "@/components/paid-retry"
import { canRetryPaid } from "@/lib/task-recovery"
import {
    cancelUnifiedTask, dismissUnifiedTask, listTasks, retryPaidUnifiedTask, taskDomains,
    type TaskCenterItem, type TaskCenterResponse, type TaskStatus,
} from "@/lib/api/tasks"

const labels: Record<TaskStatus, string> = {
    queued: "排队中", running: "运行中", cancelling: "正在取消", pending_reconcile: "待核对",
    completed: "已完成", failed: "失败", cancelled: "已取消",
}
const filters = ["全部", "进行中", "待核对", "失败"]
type Props = {
    open: boolean
    onClose: () => void
    activeSpaceId: number | null
    onTasksUpdated: () => void
    snapshot?: TaskCenterResponse | null
    failed?: boolean
}

export function TaskCenterDrawer({ open, onClose, activeSpaceId, onTasksUpdated, snapshot, failed }: Props) {
    const dialog = useRef<HTMLDialogElement>(null)
    const locked = useRef(false)
    const [busy, setBusy] = useState("")
    const [error, setError] = useState("")
    const [status, setStatus] = useState("全部")
    const [domain, setDomain] = useState("")
    const [local, setLocal] = useState<TaskCenterResponse | null>(null)
    const [revision, setRevision] = useState(0)
    const managed = snapshot !== undefined
    const data = managed ? snapshot : local

    useEffect(() => {
        if (!open) return
        const element = dialog.current!
        if (element.showModal) element.showModal()
        else element.setAttribute("open", "")
        return () => element.close?.()
    }, [open])

    useEffect(() => {
        if (!open || managed) return
        let current = true
        setLocal(null)
        listTasks({ search_space_id: activeSpaceId, limit: 100 })
            .then(value => { if (current) setLocal(value) })
            .catch(() => { if (current) setError("无法加载任务，请刷新重试。") })
        return () => { current = false }
    }, [activeSpaceId, open, revision, managed])

    function refresh() {
        setError("")
        setRevision(v => v + 1)
        onTasksUpdated()
    }

    async function act(item: TaskCenterItem, action: "cancel" | "retry" | "dismiss") {
        if (locked.current) return
        if (action === "retry" && !window.confirm(CONFIRM_MESSAGE)) return
        if (action === "dismiss" && !window.confirm("放弃核对后，任务将标记为已取消。此操作不会退回已产生的费用，确定放弃吗？")) return
        locked.current = true
        setBusy(item.id)
        try {
            await ({ cancel: cancelUnifiedTask, retry: retryPaidUnifiedTask, dismiss: dismissUnifiedTask })[action](item)
            refresh()
        } catch {
            setError("操作结果未确认，请刷新并核对任务状态。")
        } finally {
            locked.current = false
            setBusy("")
        }
    }

    if (!open) return null
    const items = data?.items.filter(item => {
        if (domain && item.domain !== domain) return false
        if (status === "进行中") return ["queued", "running", "cancelling"].includes(item.status)
        return status === "全部" || labels[item.status] === status
    })
    return <dialog ref={dialog} aria-label="任务中心" onCancel={onClose}
        className="fixed inset-y-0 right-0 left-auto m-0 h-dvh max-h-dvh w-full max-w-lg border-l bg-background p-0 text-foreground shadow-2xl backdrop:bg-black/30 open:animate-[task-slide_180ms_ease-out] motion-reduce:animate-none">
        <style>{"@keyframes task-slide {from {transform: translateX(100%)} to {transform: translateX(0)}}"}</style>
        <div className="flex h-full flex-col">
            <header className="space-y-4 border-b p-5">
                <div className="flex items-center gap-3">
                    <ListChecks className="text-primary" />
                    <h2 className="flex-1 text-xl font-semibold">任务中心</h2>
                    <button aria-label="刷新任务" className="rounded-full p-2 hover:bg-muted" onClick={refresh}><RefreshCw size={17} /></button>
                    <button aria-label="关闭任务中心" className="rounded-full p-2 hover:bg-muted" onClick={onClose}><X size={19} /></button>
                </div>
                {data?.profile === "local" && <p className="rounded-lg bg-primary/10 px-3 py-2 text-xs text-primary">
                    本地任务按顺序执行 · {data.summary.running} 项进行中，{data.summary.queued} 项排队
                </p>}
                <div className="flex flex-wrap items-center gap-1 text-sm">
                    {filters.map(f => <button key={f} onClick={() => setStatus(f)} aria-pressed={status === f}
                        className="rounded-full px-3 py-1.5 text-muted-foreground hover:bg-muted aria-pressed:bg-primary aria-pressed:text-primary-foreground">{f}</button>)}
                    <select aria-label="业务域" value={domain} onChange={e => setDomain(e.target.value)} className="ml-auto rounded-lg border bg-background p-1.5">
                        <option value="">全部类型</option>
                        {Object.entries(taskDomains).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
                    </select>
                </div>
            </header>
            {(error || failed) && <p role="alert" className="p-4 text-sm text-destructive">{error || "加载失败，请刷新重试。"}</p>}
            <div className="flex-1 space-y-3 overflow-y-auto p-4">
                {!failed && !error && !items?.length && <p className="py-16 text-center text-sm text-muted-foreground">{data ? "没有符合条件的任务" : "正在加载任务…"}</p>}
                {items?.map(item => <article key={item.id} className="space-y-2.5 rounded-2xl border bg-card p-4 shadow-sm">
                    <div className="flex items-center justify-between text-xs text-muted-foreground">
                        <span>{taskDomains[item.domain]}</span>
                        <span className={item.status === "pending_reconcile" ? "rounded-full bg-amber-100 px-2 py-1 text-amber-900" : item.status === "failed" ? "text-destructive" : ""}>
                            {item.queue_position ? `排队第 ${item.queue_position} 位` : labels[item.status]}
                        </span>
                    </div>
                    <h3 className="break-words font-semibold">{item.title}</h3>
                    {item.subtitle && <p className="text-sm text-muted-foreground">{item.subtitle}</p>}
                    {item.progress != null && item.status === "running" && <div className="flex items-center gap-2 text-xs">
                        <progress aria-label="任务进度" className="h-1.5 flex-1 accent-primary" value={item.progress} max={100}/>{item.progress}%
                    </div>}
                    {item.error_message && <p className="break-words text-sm text-destructive">{item.error_message}</p>}
                    <div className="flex flex-wrap items-center gap-3 pt-1 text-sm text-primary">
                        {item.can_cancel && <button disabled={!!busy} onClick={() => act(item,"cancel")}>取消任务</button>}
                        {canRetryPaid(item) && <button disabled={!!busy} onClick={() => act(item,"retry")}>核对后重试</button>}
                        {item.can_dismiss && item.status === "pending_reconcile" && <button disabled={!!busy} onClick={() => act(item,"dismiss")}>放弃核对</button>}
                        <a href={item.target_href} className="ml-auto inline-flex items-center gap-1 hover:underline">前往查看<ArrowUpRight size={14}/></a>
                    </div>
                </article>)}
            </div>
        </div>
    </dialog>
}
