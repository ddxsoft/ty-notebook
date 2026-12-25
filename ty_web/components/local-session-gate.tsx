"use client"

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react"
import { configureSession, type LocalSession } from "@/lib/api/client"

type State = "loading" | "ready" | "expired" | "confirm"

async function enter(instance: string, ticket: string | null, bearer?: string): Promise<State> {
    const key = "ty:local:" + instance
    configureSession(instance, null)
    if (!instance) return "expired"
    let session: LocalSession | null
    if (ticket) {
        sessionStorage.removeItem(key)
        const response = await fetch("/api/backend/local/session/exchange", {
            method: "POST", cache: "no-store",
            headers: { "Content-Type": "application/json", ...(bearer ? {Authorization:"Bearer " + bearer} : {}) },
            body: JSON.stringify({ticket}),
        })
        if (response.status === 409) return "confirm"
        if (!response.ok) return "expired"
        session = await response.json()
    } else {
        session = JSON.parse(sessionStorage.getItem(key) || "null")
    }
    if (!session?.access_token || !session.user_id || session.instance_id !== instance) return "expired"
    sessionStorage.setItem(key, JSON.stringify(session))
    configureSession(instance, session)
    return "ready"
}

export function LocalSessionGate({instance, children}: {instance:string | null; children:ReactNode}) {
    const [state, setState] = useState<State>(instance === null ? "ready" : "loading")
    const start = useRef<Promise<State> | null>(null)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState(false)
    useEffect(() => {
        if (instance === null) {
            configureSession(null, null)
            return
        }
        const expire = () => setState("expired")
        window.addEventListener("ty:expired", expire)
        if (!start.current) {
            const ticket = new URLSearchParams(location.hash.slice(1)).get("ticket")
            if (ticket !== null) history.replaceState(history.state, "", location.pathname + location.search)
            start.current = enter(instance, ticket)
        }
        start.current.then(setState, expire)
        return () => window.removeEventListener("ty:expired", expire)
    }, [instance])

    async function confirm(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        const form = new FormData(event.currentTarget)
        setBusy(true)
        try {
            const link = new URL(String(form.get("link")))
            const ticket = new URLSearchParams(link.hash.slice(1)).get("ticket")
            if (!ticket || link.origin !== location.origin) throw new Error()
            const login = await fetch("/api/local-login", {
                method:"POST", body:new URLSearchParams({username:String(form.get("username")), password:String(form.get("password"))}),
            })
            if (!login.ok) throw new Error()
            const next = await enter(instance!, ticket, (await login.json()).access_token)
            if (next !== "ready") throw new Error()
            setState(next)
        } catch {
            setError(true)
        } finally {
            setBusy(false)
        }
    }

    if (state === "ready") return children
    return <main className="mx-auto max-w-md space-y-4 px-6 py-20">
        {state === "loading" && <p>正在打开本地工作空间…</p>}
        {state === "expired" && <p role="alert">本地会话不可用，请从启动器重新打开。</p>}
        {state === "confirm" && <form className="grid gap-4" onSubmit={confirm}>
            <h1 className="text-xl font-semibold">确认原工作空间账户</h1>
            <p>请使用原账户并从启动器复制新的启动链接。无法验证时，请恢复配套备份或原认证配置。</p>
            <input required name="username" autoComplete="username" placeholder="原账户邮箱" />
            <input required type="password" name="password" autoComplete="current-password" placeholder="原密码" />
            <input required type="password" name="link" autoComplete="off" placeholder="新的启动链接" />
            {error && <p role="alert">确认失败，请检查账户权限并重新获取启动链接。</p>}
            <button disabled={busy} className="rounded-md bg-primary p-2 text-primary-foreground">确认绑定本人账户</button>
        </form>}
    </main>
}
