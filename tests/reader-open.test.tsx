import * as React from "react"
import { render, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
import ReaderOpenPage from "@/app/reader/open/page"

const replaceMock = vi.fn()
const routerStub = { replace: replaceMock }
const searchParamsStub = new URLSearchParams(
    "source=zenkb&doc_id=doc-1&rev=rev-1&page=12&quote=elastic+response",
)
const openReaderItemMock = vi.fn()
const getReaderItemMock = vi.fn()

vi.mock("next/navigation", () => ({
    useRouter: () => routerStub,
    useSearchParams: () => searchParamsStub,
}))

vi.mock("@/components/app-shell", () => ({
    AppShell: ({
        children,
    }: {
        children: (ctx: { activeSpaceId: number | null }) => React.ReactNode
    }) => <>{children({ activeSpaceId: 5 })}</>,
}))

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
    return {
        ...actual,
        openReaderItem: (...args: unknown[]) => openReaderItemMock(...args),
        getReaderItem: (...args: unknown[]) => getReaderItemMock(...args),
    }
})

afterEach(() => {
    vi.useRealTimers()
})

describe("ReaderOpenPage async parse position resolution", () => {
    it("re-resolves citation position hints after async parse finishes", async () => {
        openReaderItemMock
            .mockResolvedValueOnce({
                item_id: 99,
                parse_status: "parsing",
                initial_chapter_id: null,
                initial_block_id: null,
            })
            .mockResolvedValueOnce({
                item_id: 99,
                parse_status: "ready",
                initial_chapter_id: 301,
                initial_block_id: 405,
            })
        getReaderItemMock.mockResolvedValueOnce({
            id: 99,
            parse_status: "ready",
            title: "Large Book",
        })

        render(<ReaderOpenPage />)

        await waitFor(() => {
            expect(replaceMock).toHaveBeenCalledWith(
                "/reader/99?chapter=301&block=405",
            )
        })

        expect(openReaderItemMock).toHaveBeenCalledTimes(2)
        expect(openReaderItemMock).toHaveBeenLastCalledWith(
            expect.objectContaining({
                search_space_id: 5,
                source_type: "zenkb",
                source_id: "doc-1",
                page: 12,
                quote: "elastic response",
            }),
        )
    })
})
