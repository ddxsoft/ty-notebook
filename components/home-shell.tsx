"use client";

import * as React from "react";
import { AppShell } from "@/components/app-shell";
import { ChatPanel } from "@/components/chat-panel";
import { NotesPanel } from "@/components/notes-panel";
import { SourcePanel } from "@/components/source-panel";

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
    React.useEffect(() => {
        setSelectedDocumentIds([]);
    }, [activeSpaceId, setSelectedDocumentIds]);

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

                <aside className="hidden w-[360px] shrink-0 xl:flex">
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
