"use client"

import * as React from "react"
import { useParams, useSearchParams } from "next/navigation"
import { Loader2 } from "lucide-react"
import { AppShell } from "@/components/app-shell"
import {
    ReaderShell,
    readerQueryParams,
} from "@/components/reader/reader-shell"

function ReaderItemFallback() {
    return (
        <main className="app-shell flex h-screen w-full items-center justify-center">
            <div className="flex items-center gap-2 rounded-full border border-border/70 bg-card/80 px-5 py-3 text-sm text-muted-foreground shadow-sm">
                <Loader2 className="h-4 w-4 animate-spin text-primary" />
                正在打开阅读器…
            </div>
        </main>
    )
}

export default function ReaderItemPage() {
    return (
        <React.Suspense fallback={<ReaderItemFallback />}>
            <ReaderItemRoute />
        </React.Suspense>
    )
}

function ReaderItemRoute() {
    const routeParams = useParams<{ itemId: string }>()
    const searchParams = useSearchParams()
    const [focusMode, setFocusMode] = React.useState(false)
    const rawItemId = routeParams?.itemId
    const itemIdText = Array.isArray(rawItemId) ? rawItemId[0] : rawItemId
    const itemId =
        itemIdText && /^\d+$/.test(itemIdText) ? Number(itemIdText) : null
    const query = searchParams.toString()
    const { chapterId, blockId } = React.useMemo(
        () => readerQueryParams(query),
        [query],
    )

    return (
        <AppShell hideTopBar={focusMode}>
            {() => (
                <ReaderShell
                    itemId={itemId}
                    initialChapterId={chapterId}
                    initialBlockId={blockId}
                    focusMode={focusMode}
                    onFocusModeChange={setFocusMode}
                />
            )}
        </AppShell>
    )
}
