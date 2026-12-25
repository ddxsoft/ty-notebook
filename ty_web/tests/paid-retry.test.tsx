import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { PaidRetry } from "@/components/paid-retry"

const PROMPT = "上次请求可能已计费。请先核对服务商记录，确认后再重试。"
const ALLOWED = { status: "pending_reconcile", can_retry_paid: true }

afterEach(() => {
    vi.restoreAllMocks()
})

describe("PaidRetry", () => {
    it("requires both the reconcile state and explicit server permission", () => {
        const { rerender } = render(
            <PaidRetry
                task={{ status: "pending_reconcile" }}
                path="/retry"
                refresh={vi.fn()}
            />,
        )
        expect(screen.queryByRole("button", { name: "确认后重试" })).toBeNull()

        rerender(
            <PaidRetry
                task={{ status: "queued", can_retry_paid: true }}
                path="/retry"
                refresh={vi.fn()}
            />,
        )
        expect(screen.queryByRole("button", { name: "确认后重试" })).toBeNull()
    })

    it("sends no request when the user cancels the cost warning", () => {
        const confirm = vi.spyOn(window, "confirm").mockReturnValue(false)
        const fetchSpy = vi.spyOn(globalThis, "fetch")
        render(<PaidRetry task={ALLOWED} path="/retry" refresh={vi.fn()} />)

        fireEvent.click(screen.getByRole("button", { name: "确认后重试" }))

        expect(confirm).toHaveBeenCalledWith(PROMPT)
        expect(fetchSpy).not.toHaveBeenCalled()
    })

    it("disables confirmation while sending and only re-queries after 409", async () => {
        vi.spyOn(window, "confirm").mockReturnValue(true)
        let resolveRequest: (response: Response) => void = () => {}
        const pendingResponse = new Promise<Response>((resolve) => {
            resolveRequest = resolve
        })
        const fetchSpy = vi
            .spyOn(globalThis, "fetch")
            .mockReturnValueOnce(pendingResponse)
        const refresh = vi.fn().mockResolvedValue(undefined)
        render(
            <PaidRetry
                task={ALLOWED}
                path="/books/7/jobs/11/retry"
                refresh={refresh}
            />,
        )

        const button = screen.getByRole("button", { name: "确认后重试" })
        fireEvent.click(button)
        expect(button).toBeDisabled()
        fireEvent.click(button)
        expect(fetchSpy).toHaveBeenCalledTimes(1)
        expect(fetchSpy.mock.calls[0][0]).toBe(
            "/api/backend/books/7/jobs/11/retry?confirm_duplicate_cost=true",
        )
        expect(fetchSpy.mock.calls[0][1]).toMatchObject({ method: "POST" })

        resolveRequest(new Response(null, { status: 409 }))
        await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1))
        expect(refresh).toHaveBeenCalledWith(undefined)
        expect(screen.queryByRole("alert")).toBeNull()
        await waitFor(() => expect(button).not.toBeDisabled())
    })

    it("re-queries instead of resending when the POST times out", async () => {
        vi.spyOn(window, "confirm").mockReturnValue(true)
        const fetchSpy = vi
            .spyOn(globalThis, "fetch")
            .mockRejectedValueOnce(
                new DOMException("The request timed out", "TimeoutError"),
            )
        const refresh = vi.fn().mockResolvedValue(undefined)
        render(<PaidRetry task={ALLOWED} path="/retry" refresh={refresh} />)

        fireEvent.click(screen.getByRole("button", { name: "确认后重试" }))

        expect(await screen.findByRole("alert")).toHaveTextContent(
            "重试结果未知，请核对任务状态。",
        )
        expect(refresh).toHaveBeenCalledTimes(1)
        expect(fetchSpy).toHaveBeenCalledTimes(1)
    })

    it("shows the permission error on 403 without re-querying", async () => {
        vi.spyOn(window, "confirm").mockReturnValue(true)
        vi.spyOn(globalThis, "fetch").mockResolvedValue(
            new Response(null, { status: 403 }),
        )
        const refresh = vi.fn().mockResolvedValue(undefined)
        render(<PaidRetry task={ALLOWED} path="/retry" refresh={refresh} />)

        fireEvent.click(screen.getByRole("button", { name: "确认后重试" }))

        expect(await screen.findByRole("alert")).toHaveTextContent(
            "无权限重试此任务。",
        )
        expect(refresh).not.toHaveBeenCalled()
    })

    it("refreshes with the new task id after a successful retry", async () => {
        vi.spyOn(window, "confirm").mockReturnValue(true)
        const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
            new Response(JSON.stringify({ task_id: "new-task" }), {
                status: 200,
                headers: { "Content-Type": "application/json" },
            }),
        )
        const refresh = vi.fn().mockResolvedValue(undefined)
        render(<PaidRetry task={ALLOWED} path="/retry" refresh={refresh} />)

        fireEvent.click(screen.getByRole("button", { name: "确认后重试" }))

        await waitFor(() => expect(refresh).toHaveBeenCalledWith("new-task"))
        expect(fetchSpy).toHaveBeenCalledTimes(1)
    })
})
