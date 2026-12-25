"use client"

import { createContext, useContext, useEffect, useState, type ReactNode } from "react"
import { type Capabilities, getAuthToken, getCapabilities } from "@/lib/api"

const initial: Capabilities & { loaded: boolean } = {
    profile: null, version: "", loaded: false,
    features: { team_management: false, semantic_search: false, settings_editable: false, maintenance_actions: false, task_center: false },
}
const CapabilitiesContext = createContext(initial)
export const useCapabilities = () => useContext(CapabilitiesContext)
export const useTeamManagement = () => useCapabilities().features.team_management

export function CapabilitiesProvider({ children }: { children: ReactNode }) {
    const [value, setValue] = useState(initial)
    const [failed, setFailed] = useState(false)
    const [version, setVersion] = useState(0)
    useEffect(() => {
        let active = true
        const refresh = () => {
            setValue(initial)
            setFailed(false)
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
                    if (active && token === getAuthToken()) setValue({
                        ...initial, ...caps, loaded: true, features: { ...initial.features, ...caps.features },
                    })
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
    return <CapabilitiesContext.Provider value={value}>
        {failed && <div role="status" className="fixed bottom-4 left-4 z-50 rounded-lg border bg-background p-3 text-sm shadow">
            暂时无法获取功能列表。<button className="underline" onClick={() => {
                setFailed(false)
                setVersion(n => n + 1)
            }}>重试</button>
        </div>}
        {children}
    </CapabilitiesContext.Provider>
}
