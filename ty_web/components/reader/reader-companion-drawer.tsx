"use client"

import * as React from "react"
import { GripVertical, X } from "lucide-react"
import { CitationDrawer } from "@/components/citation-drawer"
import type {
    BookSourceDraftInput,
    ReaderAnnotationRead,
    ReaderItem,
    ZenKBCitationEntry,
} from "@/lib/api"
import { cn } from "@/lib/utils"
import { CompanionAiTab } from "./companion/companion-ai-tab"
import { CompanionAnnotationsTab } from "./companion/companion-annotations-tab"
import { CompanionNotesTab } from "./companion/companion-notes-tab"
import { CompanionTermsTab } from "./companion/companion-terms-tab"
import type {
    CompanionPendingAsk,
    CompanionPendingExcerpt,
    CompanionTab,
} from "./companion/types"

export type {
    CompanionPendingAsk,
    CompanionPendingExcerpt,
    CompanionTab,
    GlossaryScope,
} from "./companion/types"

interface ReaderCompanionDrawerProps {
    open: boolean
    onClose: () => void
    searchSpaceId: number
    item: ReaderItem
    activeTab: CompanionTab
    onTabChange: (tab: CompanionTab) => void
    pendingAsk: CompanionPendingAsk | null
    pendingExcerpt: CompanionPendingExcerpt | null
    onPendingAskConsumed: () => void
    onPendingExcerptConsumed: () => void
    currentChapterId?: number | null
    annotations?: ReaderAnnotationRead[]
    annotationsLoading?: boolean
    onJumpToBlock?: (chapterId: number | null, blockId: number | null) => void
    onAnnotationUpdated?: (updated: ReaderAnnotationRead) => void
    onAnnotationDeleted?: (annotationId: number) => void
    onSendToBook?: (source: BookSourceDraftInput) => void
}

const TABS: Array<{ id: CompanionTab; label: string }> = [
    { id: "ai", label: "AI 伴读" },
    { id: "notes", label: "阅读笔记" },
    { id: "terms", label: "术语与任务" },
]

const WIDTH_STORAGE_KEY = "ty:reader-companion-width"
const DEFAULT_DRAWER_WIDTH = 360
const MIN_DRAWER_WIDTH = 280
const MAX_DRAWER_WIDTH = 760
const KEYBOARD_STEP = 24

function maxAllowedDrawerWidth(): number {
    if (typeof window === "undefined") return MAX_DRAWER_WIDTH
    const viewportCap = Math.floor(window.innerWidth * 0.65)
    return Math.max(MIN_DRAWER_WIDTH, Math.min(MAX_DRAWER_WIDTH, viewportCap))
}

function clampDrawerWidth(width: number): number {
    return Math.round(
        Math.min(maxAllowedDrawerWidth(), Math.max(MIN_DRAWER_WIDTH, width)),
    )
}

export function ReaderCompanionDrawer({
    open,
    onClose,
    searchSpaceId,
    item,
    activeTab,
    onTabChange,
    pendingAsk,
    pendingExcerpt,
    onPendingAskConsumed,
    onPendingExcerptConsumed,
    currentChapterId = null,
    annotations = [],
    annotationsLoading = false,
    onJumpToBlock,
    onAnnotationUpdated,
    onAnnotationDeleted,
    onSendToBook,
}: ReaderCompanionDrawerProps) {
    const [notesSubTab, setNotesSubTab] = React.useState<
        "annotations" | "notes"
    >("annotations")
    const [activeCitationId, setActiveCitationId] = React.useState<
        string | null
    >(null)
    const [activeCitation, setActiveCitation] =
        React.useState<ZenKBCitationEntry | null>(null)
    const [drawerWidth, setDrawerWidth] = React.useState<number>(
        DEFAULT_DRAWER_WIDTH,
    )
    const [resizing, setResizing] = React.useState(false)
    const drawerWidthRef = React.useRef(drawerWidth)

    React.useEffect(() => {
        drawerWidthRef.current = drawerWidth
    }, [drawerWidth])

    React.useEffect(() => {
        if (typeof window === "undefined") return
        const stored = window.localStorage.getItem(WIDTH_STORAGE_KEY)
        if (stored) {
            const parsed = Number(stored)
            if (Number.isFinite(parsed) && parsed > 0) {
                setDrawerWidth(clampDrawerWidth(parsed))
            }
        }
    }, [])

    React.useEffect(() => {
        if (typeof window === "undefined") return
        const handleWindowResize = () => {
            setDrawerWidth((previous) => clampDrawerWidth(previous))
        }
        window.addEventListener("resize", handleWindowResize)
        return () => window.removeEventListener("resize", handleWindowResize)
    }, [])

    const persistWidth = React.useCallback((nextWidth: number) => {
        const clamped = clampDrawerWidth(nextWidth)
        setDrawerWidth(clamped)
        if (typeof window !== "undefined") {
            window.localStorage.setItem(WIDTH_STORAGE_KEY, String(clamped))
        }
    }, [])

    const handleResizeStart = React.useCallback(
        (event: React.PointerEvent<HTMLDivElement>) => {
            if (event.button !== 0) return
            event.preventDefault()
            const startX = event.clientX
            const startWidth = drawerWidthRef.current
            setResizing(true)

            const previousCursor = document.body.style.cursor
            const previousUserSelect = document.body.style.userSelect
            document.body.style.cursor = "col-resize"
            document.body.style.userSelect = "none"

            const handlePointerMove = (moveEvent: PointerEvent) => {
                // Drawer sits on the right: dragging left increases width,
                // dragging right narrows the drawer and expands the reading area.
                const deltaX = startX - moveEvent.clientX
                setDrawerWidth(clampDrawerWidth(startWidth + deltaX))
            }

            const handlePointerUp = () => {
                setResizing(false)
                document.body.style.cursor = previousCursor
                document.body.style.userSelect = previousUserSelect
                window.removeEventListener("pointermove", handlePointerMove)
                window.removeEventListener("pointerup", handlePointerUp)
                window.removeEventListener("pointercancel", handlePointerUp)
                if (typeof window !== "undefined") {
                    window.localStorage.setItem(
                        WIDTH_STORAGE_KEY,
                        String(drawerWidthRef.current),
                    )
                }
            }

            window.addEventListener("pointermove", handlePointerMove)
            window.addEventListener("pointerup", handlePointerUp)
            window.addEventListener("pointercancel", handlePointerUp)
        },
        [],
    )

    const handleResizeKeyDown = React.useCallback(
        (event: React.KeyboardEvent<HTMLDivElement>) => {
            if (event.key === "ArrowLeft") {
                event.preventDefault()
                persistWidth(drawerWidthRef.current + KEYBOARD_STEP)
            } else if (event.key === "ArrowRight") {
                event.preventDefault()
                persistWidth(drawerWidthRef.current - KEYBOARD_STEP)
            } else if (event.key === "Home") {
                event.preventDefault()
                persistWidth(MIN_DRAWER_WIDTH)
            } else if (event.key === "End") {
                event.preventDefault()
                persistWidth(maxAllowedDrawerWidth())
            }
        },
        [persistWidth],
    )

    const selectTab = (tab: CompanionTab) => {
        if (tab !== "ai") {
            setActiveCitationId(null)
            setActiveCitation(null)
        }
        onTabChange(tab)
    }

    const handleSelectCitation = React.useCallback(
        (citationId: string, entry: ZenKBCitationEntry | null) => {
            setActiveCitationId(citationId)
            setActiveCitation(entry)
        },
        [],
    )

    const closeCitation = React.useCallback(() => {
        setActiveCitationId(null)
        setActiveCitation(null)
    }, [])

    return (
        <>
            <button
                type="button"
                aria-label="关闭伴读遮罩"
                className={cn(
                    "fixed inset-0 z-30 bg-black/30 backdrop-blur-[1px] xl:hidden",
                    open ? "block" : "hidden",
                )}
                onClick={onClose}
            />
            <aside
                role="complementary"
                aria-label="阅读伴读"
                style={{ width: `${drawerWidth}px` }}
                className={cn(
                    "fixed inset-y-0 right-0 z-40 max-w-[100vw] shrink-0 flex-col border-l border-border/70 bg-card/95 shadow-2xl backdrop-blur xl:relative xl:inset-auto xl:z-auto xl:h-full xl:shadow-none",
                    open ? "flex" : "hidden",
                )}
            >
                <div
                    role="separator"
                    aria-orientation="vertical"
                    aria-label="调整阅读伴读宽度"
                    aria-valuemin={MIN_DRAWER_WIDTH}
                    aria-valuemax={maxAllowedDrawerWidth()}
                    aria-valuenow={drawerWidth}
                    tabIndex={0}
                    title="拖动调整伴读宽度（双击恢复默认）"
                    onPointerDown={handleResizeStart}
                    onDoubleClick={() => persistWidth(DEFAULT_DRAWER_WIDTH)}
                    onKeyDown={handleResizeKeyDown}
                    className={cn(
                        "group absolute inset-y-0 -left-1.5 z-20 hidden w-3 cursor-col-resize touch-none items-center justify-center focus-visible:outline-none sm:flex",
                        resizing && "bg-primary/15",
                    )}
                >
                    <span
                        className={cn(
                            "h-full w-0.5 transition-colors",
                            resizing
                                ? "bg-primary"
                                : "bg-transparent group-hover:bg-primary/50 group-focus-visible:bg-primary",
                        )}
                    />
                    <span
                        aria-hidden="true"
                        className={cn(
                            "pointer-events-none absolute flex h-8 w-4 items-center justify-center rounded-full border border-border/80 bg-card text-muted-foreground shadow-sm transition",
                            resizing
                                ? "border-primary/60 text-primary opacity-100"
                                : "opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100",
                        )}
                    >
                        <GripVertical className="h-3 w-3" />
                    </span>
                </div>

                <div className="flex items-center justify-between gap-3 border-b border-border/70 px-4 py-3">
                    <div>
                        <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                            Companion
                        </p>
                        <h2 className="font-display text-base text-foreground">
                            阅读伴读
                        </h2>
                    </div>
                    <button
                        type="button"
                        onClick={onClose}
                        aria-label="关闭伴读"
                        title="关闭伴读"
                        className="inline-flex h-8 w-8 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted hover:text-foreground"
                    >
                        <X className="h-4 w-4" />
                    </button>
                </div>

                <div className="px-4 pt-3">
                    <div className="flex rounded-full border border-border/70 bg-background/60 p-1">
                        {TABS.map((tab) => (
                            <button
                                key={tab.id}
                                type="button"
                                onClick={() => selectTab(tab.id)}
                                aria-pressed={activeTab === tab.id}
                                className={cn(
                                    "inline-flex min-w-0 flex-1 items-center justify-center whitespace-nowrap rounded-full px-2 py-1.5 text-[11px] font-semibold transition",
                                    activeTab === tab.id
                                        ? "bg-primary text-primary-foreground shadow-sm"
                                        : "text-muted-foreground hover:text-foreground",
                                )}
                            >
                                {tab.label}
                            </button>
                        ))}
                    </div>
                </div>

                <CompanionAiTab
                    open={open}
                    active={activeTab === "ai"}
                    searchSpaceId={searchSpaceId}
                    item={item}
                    pendingAsk={pendingAsk}
                    onPendingAskConsumed={onPendingAskConsumed}
                    onSelectCitation={handleSelectCitation}
                />

                {activeTab === "notes" && (
                    <div className="flex min-h-0 flex-1 flex-col px-4 py-3">
                        <div className="mb-3 flex rounded-xl border border-border/70 bg-background/60 p-0.5 text-[11px]">
                            <button
                                type="button"
                                onClick={() => setNotesSubTab("annotations")}
                                className={cn(
                                    "flex-1 rounded-lg py-1 font-medium transition",
                                    notesSubTab === "annotations"
                                        ? "bg-card text-foreground shadow-sm"
                                        : "text-muted-foreground hover:text-foreground",
                                )}
                            >
                                批注卡片 ({annotations.length})
                            </button>
                            <button
                                type="button"
                                onClick={() => setNotesSubTab("notes")}
                                className={cn(
                                    "flex-1 rounded-lg py-1 font-medium transition",
                                    notesSubTab === "notes"
                                        ? "bg-card text-foreground shadow-sm"
                                        : "text-muted-foreground hover:text-foreground",
                                )}
                            >
                                空间笔记
                            </button>
                        </div>
                        {notesSubTab === "annotations" ? (
                            <CompanionAnnotationsTab
                                item={item}
                                currentChapterId={currentChapterId}
                                annotations={annotations}
                                loading={annotationsLoading}
                                onJumpToBlock={(chId, blkId) =>
                                    onJumpToBlock?.(chId, blkId)
                                }
                                onAnnotationUpdated={(u) =>
                                    onAnnotationUpdated?.(u)
                                }
                                onAnnotationDeleted={(id) =>
                                    onAnnotationDeleted?.(id)
                                }
                                onSendToBook={onSendToBook}
                            />
                        ) : (
                            <CompanionNotesTab
                                open={open}
                                active={true}
                                searchSpaceId={searchSpaceId}
                                item={item}
                                pendingExcerpt={pendingExcerpt}
                                onPendingExcerptConsumed={
                                    onPendingExcerptConsumed
                                }
                            />
                        )}
                    </div>
                )}

                <CompanionTermsTab
                    open={open}
                    active={activeTab === "terms"}
                    searchSpaceId={searchSpaceId}
                    item={item}
                />
            </aside>

            <CitationDrawer
                citationId={activeCitationId}
                searchSpaceId={searchSpaceId}
                citation={activeCitation}
                onClose={closeCitation}
            />
        </>
    )
}
