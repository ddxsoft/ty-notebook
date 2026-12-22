"use client"

import { AppShell } from "@/components/app-shell"
import { PodcastsPanel } from "@/components/podcasts-panel"

export default function PodcastsPage() {
    return (
        <AppShell>
            {({ activeSpaceId }) => (
                <div className="flex min-h-0 flex-1 px-4 pb-4 pt-4">
                    <PodcastsPanel searchSpaceId={activeSpaceId} />
                </div>
            )}
        </AppShell>
    )
}
