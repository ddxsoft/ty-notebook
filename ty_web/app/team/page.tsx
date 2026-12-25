"use client"

import { useTeamManagement } from "@/components/capabilities"
import { AppShell } from "@/components/app-shell"
import { TeamPanel } from "@/components/team-panel"

export default function TeamPage() {
    const team = useTeamManagement()
    return (
        <AppShell>
            {({ activeSpaceId }) => (
                <div className="flex min-h-0 flex-1 px-4 pb-4 pt-4">
                    {team ? <TeamPanel searchSpaceId={activeSpaceId} /> : <p>当前工作空间暂未开放团队管理。</p>}
                </div>
            )}
        </AppShell>
    )
}
