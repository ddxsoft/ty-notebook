"use client"

import * as React from "react"
import {
    Download,
    Headphones,
    Loader2,
    RefreshCw,
    Trash2,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import {
    deletePodcast,
    getPodcastAudioUrl,
    getPodcasts,
    type Podcast,
} from "@/lib/api"

interface PodcastsPanelProps {
    searchSpaceId: number | null
}

export function PodcastsPanel({ searchSpaceId }: PodcastsPanelProps) {
    const [podcasts, setPodcasts] = React.useState<Podcast[]>([])
    const [activePodcastId, setActivePodcastId] = React.useState<number | null>(null)
    const [loading, setLoading] = React.useState(true)
    const [error, setError] = React.useState<string | null>(null)
    const [deletingId, setDeletingId] = React.useState<number | null>(null)

    const fetchPodcasts = React.useCallback(async () => {
        if (!searchSpaceId) return
        setLoading(true)
        setError(null)
        try {
            const items = await getPodcasts(searchSpaceId)
            setPodcasts(items)
            if (items.length > 0) {
                setActivePodcastId((prev) => prev ?? items[0].id)
            } else {
                setActivePodcastId(null)
            }
        } catch (err) {
            console.error("Failed to fetch podcasts", err)
            setError("加载播客失败，请稍后重试。")
        } finally {
            setLoading(false)
        }
    }, [searchSpaceId])

    React.useEffect(() => {
        if (!searchSpaceId) return
        fetchPodcasts()
    }, [fetchPodcasts, searchSpaceId])

    React.useEffect(() => {
        setPodcasts([])
        setActivePodcastId(null)
        setError(null)
    }, [searchSpaceId])

    const activePodcast = React.useMemo(() => {
        if (!activePodcastId) return null
        return podcasts.find((podcast) => podcast.id === activePodcastId) ?? null
    }, [activePodcastId, podcasts])

    const totalCount = podcasts.length
    const readyCount = podcasts.filter((podcast) => podcast.file_location).length
    const processingCount = totalCount - readyCount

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

    const handleDownload = (podcastId: number) => {
        const url = getPodcastAudioUrl(podcastId)
        const anchor = document.createElement("a")
        anchor.href = url
        anchor.download = "podcast.mp3"
        anchor.rel = "noopener noreferrer"
        document.body.appendChild(anchor)
        anchor.click()
        anchor.remove()
    }

    return (
        <section className="flex h-full flex-col gap-4">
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
                    onClick={fetchPodcasts}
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

            <div className="grid flex-1 gap-4 lg:grid-cols-[1.1fr_0.9fr]">
                <div className="flex min-h-0 flex-col rounded-3xl border border-border/70 bg-card/60 p-4 shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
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
                                    const isReady = Boolean(podcast.file_location)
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
                                                <Headphones className="h-4 w-4" />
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
                                                            : "bg-muted/60"
                                                    )}>
                                                        {isReady ? "可播放" : "处理中"}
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

                <div className="flex flex-col rounded-3xl border border-border/70 bg-card/60 p-5 shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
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
                            <div className="mt-4 rounded-2xl border border-border/70 bg-background/70 p-4">
                                <audio
                                    controls
                                    className="w-full"
                                    src={getPodcastAudioUrl(activePodcast.id)}
                                />
                                <p className="mt-2 text-xs text-muted-foreground">
                                    若无法播放，请尝试下载或刷新权限。
                                </p>
                            </div>
                            <div className="mt-4 flex flex-wrap gap-2">
                                <Button
                                    className="gap-2 rounded-full"
                                    onClick={() => handleDownload(activePodcast.id)}
                                >
                                    <Download className="h-4 w-4" />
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
                        <div className="mt-6 rounded-2xl border border-dashed border-border/70 bg-background/60 p-6 text-sm text-muted-foreground">
                            选择左侧播客以查看详情与播放。
                        </div>
                    )}
                </div>
            </div>
        </section>
    )
}
