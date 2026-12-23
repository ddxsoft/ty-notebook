"use client";

import * as React from "react";
import { GripVertical } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { ChatPanel } from "@/components/chat-panel";
import { NotesPanel } from "@/components/notes-panel";
import { SourcePanel } from "@/components/source-panel";
import { cn } from "@/lib/utils";

const NOTES_WIDTH_STORAGE_KEY = "ty:home-notes-width";
const DEFAULT_NOTES_WIDTH = 360;
const MIN_NOTES_WIDTH = 280;
const MAX_NOTES_WIDTH = 760;
const KEYBOARD_STEP = 24;

function maxAllowedNotesWidth(): number {
    if (typeof window === "undefined") return MAX_NOTES_WIDTH;
    const viewportCap = Math.floor(window.innerWidth * 0.55);
    return Math.max(MIN_NOTES_WIDTH, Math.min(MAX_NOTES_WIDTH, viewportCap));
}

function clampNotesWidth(width: number): number {
    return Math.round(
        Math.min(maxAllowedNotesWidth(), Math.max(MIN_NOTES_WIDTH, width)),
    );
}

export function HomeShell() {
    const [selectedDocumentIds, setSelectedDocumentIds] = React.useState<number[]>([]);
    const [sourcesOpen, setSourcesOpen] = React.useState(false);
    const [notesOpen, setNotesOpen] = React.useState(false);

    return (
        <AppShell
            onToggleSources={() => setSourcesOpen(true)}
            onToggleNotes={() => setNotesOpen(true)}
        >
            {({ activeSpaceId, searchQuery, setSearchQuery }) => (
                <HomeShellContent
                    activeSpaceId={activeSpaceId}
                    searchQuery={searchQuery}
                    setSearchQuery={setSearchQuery}
                    sourcesOpen={sourcesOpen}
                    notesOpen={notesOpen}
                    onCloseSources={() => setSourcesOpen(false)}
                    onCloseNotes={() => setNotesOpen(false)}
                    selectedDocumentIds={selectedDocumentIds}
                    setSelectedDocumentIds={setSelectedDocumentIds}
                />
            )}
        </AppShell>
    );
}

interface HomeShellContentProps {
    activeSpaceId: number | null;
    searchQuery: string;
    setSearchQuery: (value: string) => void;
    sourcesOpen: boolean;
    notesOpen: boolean;
    onCloseSources: () => void;
    onCloseNotes: () => void;
    selectedDocumentIds: number[];
    setSelectedDocumentIds: (ids: number[]) => void;
}

function HomeShellContent({
    activeSpaceId,
    searchQuery,
    setSearchQuery,
    sourcesOpen,
    notesOpen,
    onCloseSources,
    onCloseNotes,
    selectedDocumentIds,
    setSelectedDocumentIds,
}: HomeShellContentProps) {
    const [notesWidth, setNotesWidth] = React.useState<number>(DEFAULT_NOTES_WIDTH);
    const [resizingNotes, setResizingNotes] = React.useState(false);
    const notesWidthRef = React.useRef(notesWidth);

    React.useEffect(() => {
        notesWidthRef.current = notesWidth;
    }, [notesWidth]);

    React.useEffect(() => {
        setSelectedDocumentIds([]);
    }, [activeSpaceId, setSelectedDocumentIds]);

    React.useEffect(() => {
        if (typeof window === "undefined") return;
        const stored = window.localStorage.getItem(NOTES_WIDTH_STORAGE_KEY);
        if (stored) {
            const parsed = Number(stored);
            if (Number.isFinite(parsed) && parsed > 0) {
                setNotesWidth(clampNotesWidth(parsed));
            }
        }
    }, []);

    React.useEffect(() => {
        if (typeof window === "undefined") return;
        const handleWindowResize = () => {
            setNotesWidth((previous) => clampNotesWidth(previous));
        };
        window.addEventListener("resize", handleWindowResize);
        return () => window.removeEventListener("resize", handleWindowResize);
    }, []);

    const persistNotesWidth = React.useCallback((nextWidth: number) => {
        const clamped = clampNotesWidth(nextWidth);
        setNotesWidth(clamped);
        if (typeof window !== "undefined") {
            window.localStorage.setItem(NOTES_WIDTH_STORAGE_KEY, String(clamped));
        }
    }, []);

    const handleNotesResizeStart = React.useCallback(
        (event: React.PointerEvent<HTMLDivElement>) => {
            if (event.button !== 0) return;
            event.preventDefault();
            const startX = event.clientX;
            const startWidth = notesWidthRef.current;
            setResizingNotes(true);

            const previousCursor = document.body.style.cursor;
            const previousUserSelect = document.body.style.userSelect;
            document.body.style.cursor = "col-resize";
            document.body.style.userSelect = "none";

            const handlePointerMove = (moveEvent: PointerEvent) => {
                // Notes panel sits on the right: dragging left increases its width,
                // dragging right narrows it and expands the chat area.
                const deltaX = startX - moveEvent.clientX;
                setNotesWidth(clampNotesWidth(startWidth + deltaX));
            };

            const handlePointerUp = () => {
                setResizingNotes(false);
                document.body.style.cursor = previousCursor;
                document.body.style.userSelect = previousUserSelect;
                window.removeEventListener("pointermove", handlePointerMove);
                window.removeEventListener("pointerup", handlePointerUp);
                window.removeEventListener("pointercancel", handlePointerUp);
                if (typeof window !== "undefined") {
                    window.localStorage.setItem(
                        NOTES_WIDTH_STORAGE_KEY,
                        String(notesWidthRef.current),
                    );
                }
            };

            window.addEventListener("pointermove", handlePointerMove);
            window.addEventListener("pointerup", handlePointerUp);
            window.addEventListener("pointercancel", handlePointerUp);
        },
        [],
    );

    const handleNotesResizeKeyDown = React.useCallback(
        (event: React.KeyboardEvent<HTMLDivElement>) => {
            if (event.key === "ArrowLeft") {
                event.preventDefault();
                persistNotesWidth(notesWidthRef.current + KEYBOARD_STEP);
            } else if (event.key === "ArrowRight") {
                event.preventDefault();
                persistNotesWidth(notesWidthRef.current - KEYBOARD_STEP);
            } else if (event.key === "Home") {
                event.preventDefault();
                persistNotesWidth(MIN_NOTES_WIDTH);
            } else if (event.key === "End") {
                event.preventDefault();
                persistNotesWidth(maxAllowedNotesWidth());
            }
        },
        [persistNotesWidth],
    );

    return (
        <>
            <div className="flex min-h-0 flex-1 gap-4 px-4 pb-4 pt-4">
                <aside className="hidden w-[320px] shrink-0 lg:flex">
                    <SourcePanel
                        searchSpaceId={activeSpaceId}
                        selectedDocumentIds={selectedDocumentIds}
                        onSelectedDocumentIdsChange={setSelectedDocumentIds}
                        query={searchQuery}
                        onQueryChange={setSearchQuery}
                    />
                </aside>

                <section className="min-w-0 flex-1">
                    <ChatPanel
                        searchSpaceId={activeSpaceId}
                        selectedDocumentIds={selectedDocumentIds}
                    />
                </section>

                <aside
                    aria-label="笔记面板"
                    style={{ width: `${notesWidth}px` }}
                    className="relative hidden shrink-0 xl:flex"
                >
                    <div
                        role="separator"
                        aria-orientation="vertical"
                        aria-label="调整笔记面板宽度"
                        aria-valuemin={MIN_NOTES_WIDTH}
                        aria-valuemax={maxAllowedNotesWidth()}
                        aria-valuenow={notesWidth}
                        tabIndex={0}
                        title="拖动调整笔记宽度（双击恢复默认）"
                        onPointerDown={handleNotesResizeStart}
                        onDoubleClick={() => persistNotesWidth(DEFAULT_NOTES_WIDTH)}
                        onKeyDown={handleNotesResizeKeyDown}
                        className={cn(
                            "group absolute inset-y-4 -left-3.5 z-20 flex w-3 cursor-col-resize touch-none items-center justify-center rounded-full focus-visible:outline-none",
                            resizingNotes && "bg-primary/15",
                        )}
                    >
                        <span
                            className={cn(
                                "h-full w-0.5 rounded-full transition-colors",
                                resizingNotes
                                    ? "bg-primary"
                                    : "bg-transparent group-hover:bg-primary/50 group-focus-visible:bg-primary",
                            )}
                        />
                        <span
                            aria-hidden="true"
                            className={cn(
                                "pointer-events-none absolute flex h-8 w-4 items-center justify-center rounded-full border border-border/80 bg-card text-muted-foreground shadow-sm transition",
                                resizingNotes
                                    ? "border-primary/60 text-primary opacity-100"
                                    : "opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100",
                            )}
                        >
                            <GripVertical className="h-3 w-3" />
                        </span>
                    </div>
                    <NotesPanel searchSpaceId={activeSpaceId} />
                </aside>
            </div>

            {sourcesOpen && (
                <div
                    className="fixed inset-0 z-40 bg-black/40 backdrop-blur-sm lg:hidden"
                    onClick={onCloseSources}
                >
                    <div
                        className="absolute left-0 top-0 h-full w-[88vw] max-w-sm p-4"
                        onClick={(event) => event.stopPropagation()}
                    >
                        <SourcePanel
                            searchSpaceId={activeSpaceId}
                            selectedDocumentIds={selectedDocumentIds}
                            onSelectedDocumentIdsChange={setSelectedDocumentIds}
                            query={searchQuery}
                            onQueryChange={setSearchQuery}
                        />
                    </div>
                </div>
            )}

            {notesOpen && (
                <div
                    className="fixed inset-0 z-40 bg-black/40 backdrop-blur-sm lg:hidden"
                    onClick={onCloseNotes}
                >
                    <div
                        className="absolute right-0 top-0 h-full w-[88vw] max-w-sm p-4"
                        onClick={(event) => event.stopPropagation()}
                    >
                        <NotesPanel searchSpaceId={activeSpaceId} />
                    </div>
                </div>
            )}
        </>
    );
}
