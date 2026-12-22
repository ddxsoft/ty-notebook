"use client"

import * as React from "react"
import { useRouter } from "next/navigation"
import { Loader2 } from "lucide-react"
import { AppShell } from "@/components/app-shell"
import { LibraryPanel } from "@/components/reader/library-panel"

export default function ReaderPage() {
    const router = useRouter()
    const [legacyRedirectChecked, setLegacyRedirectChecked] =
        React.useState(false)

    React.useEffect(() => {
        const params = new URLSearchParams(window.location.search)
        const source = params.get("source")
        const docId = params.get("doc_id")
        if (docId && (source === "local" || source === "zenkb")) {
            const target = new URLSearchParams({ source, doc_id: docId })
            for (const key of ["rev", "page", "chunk_id", "chunk"]) {
                const value = params.get(key)
                if (value) target.set(key, value)
            }
            router.replace(`/reader/open?${target.toString()}`)
            return
        }
        setLegacyRedirectChecked(true)
    }, [router])

    return (
        <AppShell>
            {({ activeSpaceId }) =>
                legacyRedirectChecked ? (
                    <div className="flex min-h-0 flex-1 px-4 pb-4 pt-4">
                        <LibraryPanel searchSpaceId={activeSpaceId} />
                    </div>
                ) : (
                    <div className="flex min-h-0 flex-1 items-center justify-center gap-2 text-sm text-muted-foreground">
                        <Loader2 className="h-4 w-4 animate-spin text-primary" />
                        正在前往阅读器…
                    </div>
                )
            }
        </AppShell>
    )
}
