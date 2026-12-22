"use client"

import * as React from "react"
import {
    AlertTriangle,
    Check,
    Database,
    Loader2,
    X,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import {
    getZenKBStatus,
    updateSearchSpace,
    type ZenKBStatus,
} from "@/lib/api"

interface ZenKBSpaceSettingsProps {
    searchSpaceId: number | null
}

type ScopeMode = "inherit" | "custom" | "disabled"

function initialScope(status: ZenKBStatus | null): {
    mode: ScopeMode
    selected: string[]
} {
    const raw = status?.space_collection_ids
    if (raw === null || raw === undefined) {
        return { mode: "inherit", selected: [] }
    }
    if (raw.length === 0) {
        return { mode: "disabled", selected: [] }
    }
    return { mode: "custom", selected: [...raw] }
}

export function ZenKBSpaceSettings({
    searchSpaceId,
}: ZenKBSpaceSettingsProps) {
    const [status, setStatus] = React.useState<ZenKBStatus | null>(null)
    const [loading, setLoading] = React.useState(false)
    const [error, setError] = React.useState<string | null>(null)
    const [open, setOpen] = React.useState(false)
    const [mode, setMode] = React.useState<ScopeMode>("inherit")
    const [selectedIds, setSelectedIds] = React.useState<string[]>([])
    const [saving, setSaving] = React.useState(false)
    const [saveError, setSaveError] = React.useState<string | null>(null)
    const [reloadToken, setReloadToken] = React.useState(0)

    React.useEffect(() => {
        if (!searchSpaceId) {
            setStatus(null)
            setError(null)
            setLoading(false)
            return
        }
        let cancelled = false
        setLoading(true)
        setError(null)
        void getZenKBStatus(searchSpaceId)
            .then((nextStatus) => {
                if (!cancelled) {
                    setStatus(nextStatus)
                }
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    setStatus(null)
                    setError(
                        err instanceof Error
                            ? err.message
                            : "ZenKB 状态获取失败",
                    )
                }
            })
            .finally(() => {
                if (!cancelled) {
                    setLoading(false)
                }
            })
        return () => {
            cancelled = true
        }
    }, [reloadToken, searchSpaceId])

    const handleOpen = () => {
        if (!searchSpaceId) {
            return
        }
        const scope = initialScope(status)
        setMode(scope.mode)
        setSelectedIds(scope.selected)
        setSaveError(null)
        setSaving(false)
        setOpen(true)
    }

    const handleClose = () => {
        if (!saving) {
            setOpen(false)
        }
    }

    const handleSelectCustom = () => {
        setMode("custom")
        if (selectedIds.length === 0) {
            const defaults = status?.allowed_collection_ids ?? []
            if (defaults.length > 0) {
                setSelectedIds([...defaults])
            }
        }
    }

    const toggleCollection = (collectionId: string) => {
        setSelectedIds((previous) =>
            previous.includes(collectionId)
                ? previous.filter((id) => id !== collectionId)
                : [...previous, collectionId],
        )
    }

    const handleSave = async () => {
        if (!searchSpaceId) {
            return
        }
        if (mode === "custom" && selectedIds.length === 0) {
            setSaveError("请至少选择一个集合，或选择「本空间禁用 ZenKB」。")
            return
        }
        const payload =
            mode === "inherit" ? null : mode === "disabled" ? [] : selectedIds
        setSaving(true)
        setSaveError(null)
        try {
            await updateSearchSpace(searchSpaceId, {
                zenkb_collection_ids: payload,
            })
            const nextStatus = await getZenKBStatus(searchSpaceId)
            setStatus(nextStatus)
            setError(null)
            setOpen(false)
            if (typeof window !== "undefined") {
                window.dispatchEvent(
                    new CustomEvent("ty:zenkb-scope-updated", {
                        detail: { searchSpaceId },
                    }),
                )
            }
        } catch (err) {
            setSaveError(
                err instanceof Error ? err.message : "保存 ZenKB 空间配置失败",
            )
        } finally {
            setSaving(false)
        }
    }

    let label = "ZenKB · 检测中…"
    if (!loading) {
        if (!status) {
            label = "ZenKB · 离线"
        } else if (!status.enabled) {
            label = "ZenKB · 未启用"
        } else if (!status.ready) {
            label = "ZenKB · 离线"
        } else if (!status.space_enabled) {
            label = "ZenKB · 未启用"
        } else {
            label = `ZenKB · ${status.allowed_collection_ids.length} 个集合`
        }
    }

    const active = Boolean(status?.ready && status.space_enabled)
    const badgeTitle =
        error ??
        (status
            ? `全局: ${status.enabled ? "开启" : "关闭"} · 服务: ${
                  status.ready ? "就绪" : "离线"
              } · 作用域: ${status.scope_reason ?? status.reason ?? "未知"}`
            : "查看 ZenKB 状态")

    return (
        <>
            <button
                type="button"
                onClick={handleOpen}
                disabled={!searchSpaceId}
                title={badgeTitle}
                className={cn(
                    "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-60",
                    active
                        ? "border-emerald-500/30 bg-emerald-50 text-emerald-700 hover:bg-emerald-100"
                        : "border-border/70 bg-muted/40 text-muted-foreground hover:bg-muted/70",
                )}
            >
                {loading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                    <Database className="h-3.5 w-3.5" />
                )}
                {label}
            </button>

            {open && (
                <div
                    className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
                    onClick={handleClose}
                >
                    <div
                        role="dialog"
                        aria-modal="true"
                        aria-label="ZenKB 空间集合配置"
                        className="w-full max-w-lg overflow-hidden rounded-3xl border border-border/70 bg-background shadow-2xl"
                        onClick={(event) => event.stopPropagation()}
                    >
                        <div className="flex items-start justify-between gap-3 border-b border-border/70 px-5 py-4">
                            <div>
                                <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                                    知识库范围
                                </p>
                                <h3 className="font-display text-lg text-foreground">
                                    ZenKB 空间集合绑定
                                </h3>
                            </div>
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                onClick={handleClose}
                                disabled={saving}
                                aria-label="关闭 ZenKB 空间配置"
                                title="关闭"
                                className="h-8 w-8 shrink-0 rounded-full"
                            >
                                <X className="h-4 w-4" />
                            </Button>
                        </div>

                        <div className="space-y-4 px-5 py-4 text-sm">
                            <div className="flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                                <span className="rounded-full border border-border/70 bg-muted/40 px-2 py-0.5">
                                    全局开关: {status?.enabled ? "已开启" : "已关闭"}
                                </span>
                                <span className="rounded-full border border-border/70 bg-muted/40 px-2 py-0.5">
                                    服务: {status?.ready ? "在线" : "离线"}
                                </span>
                                <span className="rounded-full border border-border/70 bg-muted/40 px-2 py-0.5">
                                    当前生效:{" "}
                                    {status?.space_enabled
                                        ? `${status.allowed_collection_ids.length} 个集合`
                                        : "未启用"}
                                </span>
                            </div>

                            {(status?.scope_reason || status?.reason) && (
                                <p className="text-[11px] text-muted-foreground">
                                    状态原因:{" "}
                                    {status.scope_reason ?? status.reason}
                                </p>
                            )}

                            {error && (
                                <div className="flex items-start gap-2 rounded-2xl border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive">
                                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                                    <span className="break-words">{error}</span>
                                    <button
                                        type="button"
                                        className="ml-auto shrink-0 underline"
                                        onClick={() =>
                                            setReloadToken((value) => value + 1)
                                        }
                                    >
                                        重试
                                    </button>
                                </div>
                            )}

                            <fieldset className="space-y-2">
                                <legend className="mb-1 text-xs font-semibold text-muted-foreground">
                                    空间作用域策略
                                </legend>

                                <label
                                    className={cn(
                                        "flex cursor-pointer items-start gap-2 rounded-2xl border px-3 py-2",
                                        mode === "inherit"
                                            ? "border-primary/50 bg-primary/5"
                                            : "border-border/70",
                                    )}
                                >
                                    <input
                                        type="radio"
                                        name="zenkb-scope-mode"
                                        value="inherit"
                                        checked={mode === "inherit"}
                                        onChange={() => setMode("inherit")}
                                        className="mt-1 accent-primary"
                                    />
                                    <span>
                                        <span className="block text-xs font-semibold">
                                            继承全局默认 (null)
                                        </span>
                                        <span className="block text-[11px] text-muted-foreground">
                                            沿用全局默认集合；全局未配置时使用全部已授权集合。
                                        </span>
                                    </span>
                                </label>

                                <label
                                    className={cn(
                                        "flex cursor-pointer items-start gap-2 rounded-2xl border px-3 py-2",
                                        mode === "custom"
                                            ? "border-primary/50 bg-primary/5"
                                            : "border-border/70",
                                    )}
                                >
                                    <input
                                        type="radio"
                                        name="zenkb-scope-mode"
                                        value="custom"
                                        checked={mode === "custom"}
                                        onChange={handleSelectCustom}
                                        className="mt-1 accent-primary"
                                    />
                                    <span>
                                        <span className="block text-xs font-semibold">
                                            指定本空间集合（多选）
                                        </span>
                                        <span className="block text-[11px] text-muted-foreground">
                                            仅允许模型检索以下勾选的集合。
                                        </span>
                                    </span>
                                </label>

                                <label
                                    className={cn(
                                        "flex cursor-pointer items-start gap-2 rounded-2xl border px-3 py-2",
                                        mode === "disabled"
                                            ? "border-primary/50 bg-primary/5"
                                            : "border-border/70",
                                    )}
                                >
                                    <input
                                        type="radio"
                                        name="zenkb-scope-mode"
                                        value="disabled"
                                        checked={mode === "disabled"}
                                        onChange={() => setMode("disabled")}
                                        className="mt-1 accent-primary"
                                    />
                                    <span>
                                        <span className="block text-xs font-semibold">
                                            本空间禁用 ZenKB ([])
                                        </span>
                                        <span className="block text-[11px] text-muted-foreground">
                                            不在该空间暴露 ZenKB 工具，仅使用本地资料。
                                        </span>
                                    </span>
                                </label>
                            </fieldset>

                            {mode === "custom" && (
                                <div className="max-h-56 space-y-1 overflow-y-auto rounded-2xl border border-border/70 bg-muted/20 p-2">
                                    {status?.collections &&
                                    status.collections.length > 0 ? (
                                        status.collections.map((collection) => (
                                            <label
                                                key={collection.id}
                                                className="flex cursor-pointer items-start gap-2 rounded-xl px-2 py-1.5 hover:bg-background/70"
                                            >
                                                <input
                                                    type="checkbox"
                                                    checked={selectedIds.includes(
                                                        collection.id,
                                                    )}
                                                    onChange={() =>
                                                        toggleCollection(
                                                            collection.id,
                                                        )
                                                    }
                                                    className="mt-1 accent-primary"
                                                />
                                                <span className="min-w-0">
                                                    <span className="block text-xs font-semibold">
                                                        {collection.title}
                                                    </span>
                                                    <span className="block break-all text-[10px] text-muted-foreground">
                                                        {collection.id}
                                                    </span>
                                                </span>
                                            </label>
                                        ))
                                    ) : (
                                        <p className="px-2 py-3 text-[11px] text-muted-foreground">
                                            暂无可绑定集合。请确认 ZenKB 服务在线。
                                        </p>
                                    )}
                                </div>
                            )}

                            {saveError && (
                                <div className="flex items-start gap-2 rounded-2xl border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive">
                                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                                    <span className="break-words">{saveError}</span>
                                </div>
                            )}
                        </div>

                        <div className="flex items-center justify-end gap-2 border-t border-border/70 px-5 py-3">
                            <Button
                                type="button"
                                variant="outline"
                                className="h-9 rounded-full"
                                onClick={handleClose}
                                disabled={saving}
                            >
                                取消
                            </Button>
                            <Button
                                type="button"
                                className="h-9 rounded-full"
                                onClick={() => void handleSave()}
                                disabled={saving || !searchSpaceId}
                            >
                                {saving ? (
                                    <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
                                ) : (
                                    <Check className="mr-1 h-3.5 w-3.5" />
                                )}
                                保存
                            </Button>
                        </div>
                    </div>
                </div>
            )}
        </>
    )
}
