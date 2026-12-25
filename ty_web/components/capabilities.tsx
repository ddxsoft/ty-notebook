"use client"

import { createContext, useContext, useEffect, useState, type ReactNode } from "react"
import { getAuthToken, getCapabilities } from "@/lib/api"

const TeamManagement = createContext(false)
export const useTeamManagement = () => useContext(TeamManagement)

export function CapabilitiesProvider({ children }: { children: ReactNode }) {
    const [team, setTeam] = useState(false)
    const [failed, setFailed] = useState(false)
    const [version, setVersion] = useState(0)
    useEffect(() => {
        let active = true
        const refresh = () => {
            setTeam(false)
            setVersion(n => n + 1)
        }
        const changed = (event: StorageEvent) => {
            if (!event.key || event.key === "auth_token") refresh()
        }
        window.addEventListener("storage", changed)
        const token = getAuthToken()
        if (token) {
            Promise.resolve().then(async () => {
                if (!active) return
                try {
                    const caps = await getCapabilities()
                    if (active && token === getAuthToken()) setTeam(caps.features.team_management === true)
                } catch {
                    if (active) setFailed(true)
                }
            })
        }
        return () => {
            active = false
            window.removeEventListener("storage", changed)
        }
    }, [version])
    return <TeamManagement.Provider value={team}>
        {failed && <div role="status" className="fixed bottom-4 left-4 z-50 rounded-lg border bg-background p-3 text-sm shadow">
            暂时无法获取功能列表。<button className="underline" onClick={() => {
                setFailed(false)
                setVersion(n => n + 1)
            }}>重试</button>
        </div>}
        {children}
    </TeamManagement.Provider>
}
