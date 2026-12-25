"use client"

import { PaidRetry } from "@/components/paid-retry"
import * as React from "react"
import {
    AlertTriangle,
    Download,
    Headphones,
    Loader2,
    RefreshCw,
    Trash2,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { useCapabilities } from "@/components/capabilities"
import { cn } from "@/lib/utils"
import { podcastRowRecovery } from "@/lib/task-recovery"
import {
    getSystemRuntime,
    installLocalFfmpeg,
    type OptionalCapabilities,
} from "@/lib/api/settings"
import {
    deletePodcast,
    fetchPodcastAudioBlob,
    getPodcasts,
    getActivePodcastTask,
    type PodcastTask,
    type Podcast,
} from "@/lib/api"

interface PodcastsPanelProps {
    searchSpaceId: number | null
}

function sanitizeFilename(title: string): string {
    const cleaned = title.replace(/[\\/:*?"<>|]+/g, "_").trim()
    return cleaned || "podcast"
}

export function PodcastsPanel({ searchSpaceId }: PodcastsPanelProps) {
    const capabilities = useCapabilities()
    const [task, setTask] = React.useState<PodcastTask | null>(null)
    const requestId = React.useRef(0)
    const [podcasts, setPodcasts] = React.useState<Podcast[]>([])
    const [activePodcastId, setActivePodcastId] = React.useState<number | null>(null)
    const [loading, setLoading] = React.useState(true)
    const [error, setError] = React.useState<string | null>(null)
    const [deletingId, setDeletingId] = React.useState<number | null>(null)
    const [optionalCaps, setOptionalCaps] = React.useState<OptionalCapabilities | null>(null)
    const [installingFfmpeg, setInstallingFfmpeg] = React.useState(false)
    const [ffmpegError, setFfmpegError] = React.useState<string | null>(null)

    React.useEffect(() => {
        if (capabilities.profile !== "local") {
            setOptionalCaps(null)
            return
        }
        let cancelled = false
        void getSystemRuntime()
            .then((runtime) => {
                if (!cancelled) {
                    setOptionalCaps(runtime.optional_capabilities ?? null)
                }
            })
            .catch(() => {
                if (!cancelled) setOptionalCaps(null)
            })
        return () => {
            cancelled = true
        }
    }, [capabilities.profile])

    const handleInstallFfmpeg = async () => {
        if (installingFfmpeg) return
        setInstallingFfmpeg(true)
        setFfmpegError(null)
        try {
            await installLocalFfmpeg()
            const runtime = await getSystemRuntime()
            setOptionalCaps(runtime.optional_capabilities ?? null)
        } catch (err) {
            setFfmpegError(err instanceof Error ? err.message : "下载 FFmpeg 失败，请稍后重试。")
        } finally {
            setInstallingFfmpeg(false)
        }
    }

    const [audioObjectUrl, setAudioObjectUrl] = React.useState<string | null>(null)
    const [audioLoading, setAudioLoading] = React.useState(false)
    const [audioError, setAudioError] = React.useState<string | null>(null)
    const [audioReloadToken, setAudioReloadToken] = React.useState(0)
    const [downloading, setDownloading] = React.useState(false)

    const fetchPodcasts = React.useCallback(
        async (silent = false, newTaskId?: string) => {
            const current = ++requestId.current
            if (!searchSpaceId) return
            if (!silent) {
                setLoading(true)
                setError(null)
            }
            try {
                const [items, next] = await Promise.all([
                    getPodcasts(searchSpaceId),
                    getActivePodcastTask(searchSpaceId, newTaskId).catch(() => {
                        if (current === requestId.current) setError("无法读取播客任务，请刷新核对。")
                        return null
                    }),
                ])
                if (current !== requestId.current) return
                setTask(next)
                setPodcasts(items)
                if (items.length > 0) {
                    setActivePodcastId((prev) =>
                        prev && items.some((item) => item.id === prev)
                            ? prev
                            : items[0].id,
                    )
                } else {
                    setActivePodcastId(null)
                }
            } catch (err) {
                console.error("Failed to fetch podcasts", err)
                if (!silent) {
                    setError("加载播客失败，请稍后重试。")
                }
            } finally {
                if (!silent) {
                    setLoading(false)
                }
            }
        },
        [searchSpaceId],
    )

    React.useEffect(() => {
        if (!searchSpaceId) return
        void fetchPodcasts(false)
    }, [fetchPodcasts, searchSpaceId])

    React.useEffect(() => {
        setTask(null)
        setPodcasts([])
        setActivePodcastId(null)
        setError(null)
    }, [searchSpaceId])

    const activePodcast = React.useMemo(() => {
        if (!activePodcastId) return null
        return podcasts.find((podcast) => podcast.id === activePodcastId) ?? null
    }, [activePodcastId, podcasts])

    const activeAudioReady = Boolean(activePodcast?.file_location)
    const activeAudioId = activePodcast?.id ?? null

    // Fetch authenticated audio binary as a Blob URL because native <audio src>
    // cannot send Authorization: Bearer headers.
    React.useEffect(() => {
        if (!activeAudioId || !activeAudioReady) {
            setAudioObjectUrl(null)
            setAudioLoading(false)
            setAudioError(null)
            return
        }

        const controller = new AbortController()
        let createdUrl: string | null = null
        let cancelled = false

        setAudioLoading(true)
        setAudioError(null)
        setAudioObjectUrl(null)

        void fetchPodcastAudioBlob(activeAudioId, controller.signal)
            .then((blob) => {
                if (cancelled) return
                createdUrl = URL.createObjectURL(blob)
                setAudioObjectUrl(createdUrl)
            })
            .catch((err: unknown) => {
                if (cancelled) return
                if (
                    typeof err === "object" &&
                    err !== null &&
                    "name" in err &&
                    (err as { name?: string }).name === "AbortError"
                ) {
                    return
                }
                setAudioError(
                    err instanceof Error ? err.message : "加载播客音频失败，请重试。",
                )
            })
            .finally(() => {
                if (!cancelled) {
                    setAudioLoading(false)
                }
            })

        return () => {
            cancelled = true
            controller.abort()
            if (createdUrl) {
                URL.revokeObjectURL(createdUrl)
            }
        }
    }, [activeAudioId, activeAudioReady, audioReloadToken])

    const totalCount = podcasts.length
    const readyCount = podcasts.filter((podcast) => podcast.file_location).length
    const processingCount = totalCount - readyCount
    const podcastViews = React.useMemo(
        () =>
            new Map(
                podcasts.map((podcast) => [
                    podcast.id,
                    podcastRowRecovery({
                        hasAudio: Boolean(podcast.file_location),
                        createdAt: podcast.created_at,
                    }),
                ]),
            ),
        [podcasts],
    )
    const activeView = activePodcast
        ? podcastViews.get(activePodcast.id) ?? null
        : null
    const pollingCount = podcasts.filter(
        (podcast) => podcastViews.get(podcast.id)?.shouldPoll,
    ).length

    // Automatically poll while any podcast is still being generated in background.
    React.useEffect(() => {
        if (!searchSpaceId || (pollingCount <= 0 && task?.status !== "processing")) return
        const timer = window.setInterval(() => {
            if (
                typeof document === "undefined" ||
                document.visibilityState === "visible"
            ) {
                void fetchPodcasts(true)
            }
        }, 4000)
        return () => window.clearInterval(timer)
    }, [fetchPodcasts, pollingCount, searchSpaceId, task?.status])

    const handleDelete = async (podcastId: number) => {
        const target = podcasts.find((podcast) => podcast.id === podcastId)
        const confirmed = window.confirm(
            `确定删除“${target?.title ?? "该播客"}”吗？此操作无法撤销。`
        )
        if (!confirmed) return

        try {
            setDeletingId(podcastId)
            await deletePodcast(podcastId)
            setPodcasts((prev) => prev.filter((item) => item.id !== podcastId))
            if (activePodcastId === podcastId) {
                setActivePodcastId(null)
            }
        } catch (err) {
            console.error("Failed to delete podcast", err)
            alert("删除失败")
        } finally {
            setDeletingId(null)
        }
    }

    const handleDownload = async (podcast: Podcast) => {
        if (downloading) return
        let tempUrl: string | null = null
        try {
            setDownloading(true)
            let downloadUrl =
                podcast.id === activeAudioId ? audioObjectUrl : null
            if (!downloadUrl) {
                const blob = await fetchPodcastAudioBlob(podcast.id)
                tempUrl = URL.createObjectURL(blob)
                downloadUrl = tempUrl
            }
            const ext = podcast.file_location?.toLowerCase().endsWith(".wav") ? ".wav" : ".mp3"
            const anchor = document.createElement("a")
            anchor.href = downloadUrl
            anchor.download = `${sanitizeFilename(podcast.title)}${ext}`
            anchor.rel = "noopener noreferrer"
            document.body.appendChild(anchor)
            anchor.click()
            anchor.remove()
        } catch (err) {
            console.error("Failed to download podcast", err)
            alert(err instanceof Error ? err.message : "下载失败")
        } finally {
            setDownloading(false)
            if (tempUrl) {
                window.setTimeout(() => URL.revokeObjectURL(tempUrl!), 1000)
            }
        }
    }

    return (
        <section className="flex h-full min-h-0 w-full min-w-0 flex-1 flex-col gap-4 overflow-y-auto pb-8 pr-1">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                    <p className="text-xs font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                        Podcast Studio
                    </p>
                    <h2 className="font-display text-2xl text-foreground">播客管理</h2>
                    <p className="mt-1 text-sm text-muted-foreground">
                        查看已生成的播客，支持播放、下载与删除。
                    </p>
                </div>
                <Button
                    variant="outline"
                    className="gap-2 rounded-full"
                    onClick={() => void fetchPodcasts(false)}
                    disabled={!searchSpaceId || loading}
                >
                    {loading ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                        <RefreshCw className="h-4 w-4" />
                    )}
                    刷新
                </Button>
            </div>

            {optionalCaps && !optionalCaps.tts.ready && (
                <div
                    role="status"
                    className="rounded-2xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs leading-5 text-amber-900 dark:text-amber-200"
                >
                    当前未配置云端语音合成，请在「设置 → 模型与开关 → 语音与播客」配置{" "}
                    <code className="rounded bg-background/70 px-1 py-0.5 font-mono">openai/tts-1</code>{" "}
                    与 API Key 后即可生成播客。
                </div>
            )}

            {optionalCaps && optionalCaps.tts.ready && !optionalCaps.ffmpeg.available && (
                <div
                    role="status"
                    className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-border/70 bg-card/70 px-4 py-3 text-xs text-muted-foreground"
                >
                    <div>
                        <p className="text-foreground">
                            当前未安装 FFmpeg，云端 TTS 播客将直接无损输出 WAV 音频。
                        </p>
                        {ffmpegError && (
                            <p role="alert" className="mt-1 text-destructive">
                                {ffmpegError}
                            </p>
                        )}
                    </div>
                    {capabilities.features.maintenance_actions && (
                        <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={installingFfmpeg}
                            onClick={() => void handleInstallFfmpeg()}
                            className="h-7 rounded-full text-xs"
                        >
                            {installingFfmpeg ? "正在下载 FFmpeg…" : "下载 FFmpeg（开启 MP3 压缩）"}
                        </Button>
                    )}
                </div>
            )}

            {task?.status === "pending_reconcile" && (
                <div role="status" className="rounded-lg border p-3 text-sm">
                    播客任务待核对。<PaidRetry task={task}
                        path={`/podcasts/task/${encodeURIComponent(task.task_id)}/retry`}
                        refresh={id => fetchPodcasts(false, id)} />
                </div>
            )}
            <div className="grid gap-3 md:grid-cols-3">
                <div className="rounded-3xl border border-border/70 bg-card/70 p-4 shadow-sm">
                    <p className="text-xs text-muted-foreground">总数</p>
                    <p className="font-display text-2xl text-foreground">{totalCount}</p>
                </div>
                <div className="rounded-3xl border border-border/70 bg-card/70 p-4 shadow-sm">
                    <p className="text-xs text-muted-foreground">可播放</p>
                    <p className="font-display text-2xl text-foreground">{readyCount}</p>
                </div>
                <div className="rounded-3xl border border-border/70 bg-card/70 p-4 shadow-sm">
                    <p className="text-xs text-muted-foreground">处理中</p>
                    <p className="font-display text-2xl text-foreground">{processingCount}</p>
                </div>
            </div>

            <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[1.05fr_0.95fr]">
                <div className="flex min-h-[260px] min-w-0 flex-col rounded-3xl border border-border/70 bg-card/60 p-4 shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
                    <div className="mb-3 flex items-center justify-between">
                        <h3 className="font-display text-lg text-foreground">播客列表</h3>
                        {error && (
                            <span className="text-xs text-destructive">{error}</span>
                        )}
                    </div>
                    <div className="flex-1 overflow-y-auto pr-1">
                        {!searchSpaceId ? (
                            <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 p-6 text-sm text-muted-foreground">
                                请选择一个知识库以查看播客。
                            </div>
                        ) : loading ? (
                            <div className="flex items-center justify-center py-12">
                                <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                            </div>
                        ) : podcasts.length === 0 ? (
                            <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 p-6 text-sm text-muted-foreground">
                                暂无播客。生成播客后会出现在这里。
                            </div>
                        ) : (
                            <div className="space-y-3">
                                {podcasts.map((podcast) => {
                                    const isActive = podcast.id === activePodcastId
                                    const view = podcastViews.get(podcast.id)
                                    const isReady = view?.state === "completed"
                                    const needsReconcile =
                                        view?.state === "pending_reconcile"
                                    return (
                                        <button
                                            key={podcast.id}
                                            type="button"
                                            onClick={() => setActivePodcastId(podcast.id)}
                                            className={cn(
                                                "flex w-full items-start gap-3 rounded-2xl border border-transparent bg-background/80 px-4 py-3 text-left transition hover:border-border/70",
                                                isActive && "border-primary/40 bg-primary/10"
                                            )}
                                        >
                                            <span className="flex h-10 w-10 items-center justify-center rounded-2xl border border-border/70 bg-background/80">
                                                {isReady ? (
                                                    <Headphones className="h-4 w-4" />
                                                ) : needsReconcile ? (
                                                    <AlertTriangle className="h-4 w-4 text-destructive" />
                                                ) : (
                                                    <Loader2 className="h-4 w-4 animate-spin text-primary" />
                                                )}
                                            </span>
                                            <div className="min-w-0 flex-1">
                                                <p className="truncate text-sm font-semibold text-foreground">
                                                    {podcast.title}
                                                </p>
                                                <div className="mt-1 flex flex-wrap gap-2 text-xs text-muted-foreground">
                                                    <span className={cn(
                                                        "rounded-full px-2 py-0.5",
                                                        isReady
                                                            ? "bg-primary/10 text-primary"
                                                            : needsReconcile
                                                              ? "bg-destructive/10 text-destructive"
                                                            : "bg-muted/60"
                                                    )}>
                                                        {isReady
                                                            ? "可播放"
                                                            : needsReconcile
                                                              ? "待核对"
                                                              : "处理中"}
                                                    </span>
                                                    <span>
                                                        {new Date(podcast.created_at).toLocaleDateString()}
                                                    </span>
                                                </div>
                                            </div>
                                            <span className="text-xs text-muted-foreground">
                                                #{podcast.id}
                                            </span>
                                        </button>
                                    )
                                })}
                            </div>
                        )}
                    </div>
                </div>

                <div className="flex min-w-0 flex-col rounded-3xl border border-border/70 bg-card/60 p-5 shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
                    <h3 className="font-display text-lg text-foreground">播放与详情</h3>
                    {activePodcast ? (
                        <>
                            <div className="mt-4 space-y-2">
                                <p className="text-sm font-semibold text-foreground">
                                    {activePodcast.title}
                                </p>
                                <p className="text-xs text-muted-foreground">
                                    创建时间 {new Date(activePodcast.created_at).toLocaleString()}
                                </p>
                            </div>
                            {activePodcast.file_location ? (
                                <>
                                    <div className="mt-4 rounded-2xl border border-border/70 bg-background/70 p-4">
                                        {audioLoading ? (
                                            <div className="flex items-center gap-2 py-2 text-xs text-muted-foreground">
                                                <Loader2 className="h-4 w-4 animate-spin text-primary" />
                                                正在加载播客音频…
                                            </div>
                                        ) : audioError ? (
                                            <div className="flex items-start justify-between gap-2 text-xs text-destructive">
                                                <span className="flex items-start gap-1.5">
                                                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                                                    <span>{audioError}</span>
                                                </span>
                                                <button
                                                    type="button"
                                                    onClick={() =>
                                                        setAudioReloadToken((v) => v + 1)
                                                    }
                                                    className="shrink-0 rounded-full border border-destructive/30 px-2.5 py-0.5 font-semibold hover:bg-destructive/10"
                                                >
                                                    重试
                                                </button>
                                            </div>
                                        ) : audioObjectUrl ? (
                                            <audio
                                                controls
                                                className="w-full"
                                                src={audioObjectUrl}
                                            />
                                        ) : null}
                                    </div>
                                    <div className="mt-4 flex flex-wrap gap-2">
                                        <Button
                                            className="gap-2 rounded-full"
                                            onClick={() => void handleDownload(activePodcast)}
                                            disabled={downloading || audioLoading}
                                        >
                                            {downloading ? (
                                                <Loader2 className="h-4 w-4 animate-spin" />
                                            ) : (
                                                <Download className="h-4 w-4" />
                                            )}
                                            下载
                                        </Button>
                                        <Button
                                            variant="destructive"
                                            className="gap-2 rounded-full"
                                            onClick={() => handleDelete(activePodcast.id)}
                                            disabled={deletingId === activePodcast.id}
                                        >
                                            {deletingId === activePodcast.id ? (
                                                <Loader2 className="h-4 w-4 animate-spin" />
                                            ) : (
                                                <Trash2 className="h-4 w-4" />
                                            )}
                                            删除
                                        </Button>
                                    </div>
                                </>
                            ) : (
                                <>
                                    {activeView?.state === "pending_reconcile" ? (
                                        <div className="mt-4 flex items-center gap-2.5 rounded-2xl border border-dashed border-destructive/30 bg-destructive/5 p-4 text-xs text-muted-foreground">
                                            <AlertTriangle className="h-4 w-4 shrink-0 text-destructive" />
                                            <span>生成结果未能确认，可刷新状态或在对话中重新生成。</span>
                                        </div>
                                    ) : (
                                        <div className="mt-4 flex items-center gap-2.5 rounded-2xl border border-dashed border-primary/30 bg-primary/5 p-4 text-xs text-muted-foreground">
                                            <Loader2 className="h-4 w-4 shrink-0 animate-spin text-primary" />
                                            <span>正在后台合成播客音频，页面每 4 秒自动刷新，完成后即可播放。</span>
                                        </div>
                                    )}
                                    <div className="mt-4">
                                        <Button
                                            variant="outline"
                                            className="gap-2 rounded-full"
                                            onClick={() => void fetchPodcasts(false)}
                                        >
                                            <RefreshCw className="h-4 w-4" />
                                            刷新状态
                                        </Button>
                                    </div>
                                </>
                            )}
                        </>
                    ) : (
                        <div className="mt-6 rounded-2xl border border-dashed border-border/70 bg-background/60 p-6 text-sm text-muted-foreground">
                            选择左侧播客以查看详情与播放。
                        </div>
                    )}
                </div>
            </div>
        </section>
    )
}
