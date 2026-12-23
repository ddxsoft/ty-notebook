"use client"

import { AppShell } from "@/components/app-shell"
import { TeamPanel } from "@/components/team-panel"

export default function TeamPage() {
    return (
        <AppShell>
            {({ activeSpaceId }) => (
                <div className="flex min-h-0 flex-1 px-4 pb-4 pt-4">
                    <TeamPanel searchSpaceId={activeSpaceId} />
                </div>
            )}
        </AppShell>
    )
}
