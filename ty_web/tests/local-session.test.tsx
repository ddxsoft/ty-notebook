import { CapabilitiesProvider, useTeamManagement } from "@/components/capabilities"
import { StrictMode } from "react"
import { act, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import { LocalSessionGate } from "@/components/local-session-gate"
import { getAuthToken, getOrCreateSearchSpaceId } from "@/lib/api"
import { apiFetch } from "@/lib/api/client"

afterEach(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
    sessionStorage.clear()
})

it("redeems once before mounting, validates space, restores and expires without replay", async () => {
    localStorage.setItem("auth_token", "server")
    localStorage.setItem("active_search_space_id", "9")
    history.replaceState(null, "", "/#ticket=abc")
    const fetchMock = vi.fn().mockResolvedValueOnce(Response.json({
        instance_id: "a", user_id: "u", access_token: "local",
    })).mockResolvedValueOnce(Response.json([{id: 2}]))
    vi.stubGlobal("fetch", fetchMock)
    const gate = <StrictMode><LocalSessionGate instance="a">工作台</LocalSessionGate></StrictMode>
    const view = render(gate)
    expect(location.hash).toBe("")
    expect(screen.queryByText("工作台")).toBeNull()
    await screen.findByText("工作台")
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(getAuthToken()).toBe("local")
    expect(await getOrCreateSearchSpaceId()).toBe(2)
    expect(fetchMock.mock.calls[1][1].headers.Authorization).toBe("Bearer local")
    view.unmount()
    render(gate)
    await screen.findByText("工作台")
    fetchMock.mockResolvedValueOnce(new Response(null, {status:401}))
    await act(async () => { await apiFetch("/api/backend/books", {method:"POST"}) })
    await waitFor(() => expect(screen.queryByText("工作台")).toBeNull())
    expect(getAuthToken()).toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(3)
})

it("keeps Server login independent", () => {
    localStorage.setItem("auth_token", "server")
    render(<LocalSessionGate instance={null}>Server</LocalSessionGate>)
    expect(screen.getByText("Server")).toBeTruthy()
    expect(getAuthToken()).toBe("server")
})


it("keeps reading available when capabilities fail and enables team only after retry", async () => {
    function Content() {
        return <p>{useTeamManagement() ? "团队" : "阅读"}</p>
    }
    localStorage.setItem("auth_token", "server")
    const request = vi.fn().mockResolvedValueOnce(new Response(null, {status:503}))
        .mockResolvedValueOnce(Response.json({profile:"server",features:{team_management:true}}))
    vi.stubGlobal("fetch", request)
    render(<CapabilitiesProvider><Content /></CapabilitiesProvider>)
    expect(screen.getByText("阅读")).toBeTruthy()
    const retry = await screen.findByText("重试")
    await act(async () => retry.click())
    expect(await screen.findByText("团队")).toBeTruthy()
})
