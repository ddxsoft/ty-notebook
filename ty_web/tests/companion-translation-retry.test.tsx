import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { CompanionTermsTab } from "@/components/reader/companion/companion-terms-tab"
import type { ReaderItem, TranslationJobRead } from "@/lib/api"

const getGlossaryTermsMock = vi.fn()
const getTranslationJobsMock = vi.fn()
const createGlossaryTermMock = vi.fn()
const deleteGlossaryTermMock = vi.fn()
const cancelTranslationJobMock = vi.fn()

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
    return {
        ...actual,
        getGlossaryTerms: (...args: unknown[]) => getGlossaryTermsMock(...args),
        getTranslationJobs: (...args: unknown[]) => getTranslationJobsMock(...args),
        createGlossaryTerm: (...args: unknown[]) => createGlossaryTermMock(...args),
        deleteGlossaryTerm: (...args: unknown[]) => deleteGlossaryTermMock(...args),
        cancelTranslationJob: (...args: unknown[]) => cancelTranslationJobMock(...args),
    }
})

const ITEM: ReaderItem = {
    id: 7,
    search_space_id: 3,
    source_type: "uploaded_book",
    source_id: "source-7",
    title: "测试图书",
    kind: "book",
    format: "markdown",
    source_lang: "zh",
    parse_status: "ready",
    total_chapters: 1,
    total_blocks: 1,
}

const JOB: TranslationJobRead = {
    id: 91,
    search_space_id: 3,
    reader_item_id: 7,
    chapter_id: null,
    target_lang: "zh-CN",
    style: "standard",
    status: "pending_reconcile",
    total_blocks: 1,
    completed_blocks: 0,
    skipped_blocks: 0,
    failed_blocks: 0,
    can_retry_paid: true,
}

function renderTerms() {
    return render(
        <CompanionTermsTab
            open
            active
            searchSpaceId={3}
            item={ITEM}
        />,
    )
}

beforeEach(() => {
    vi.clearAllMocks()
    getGlossaryTermsMock.mockResolvedValue([])
})

afterEach(() => {
    vi.restoreAllMocks()
})

describe("translation paid retry", () => {
    it("does not offer a paid retry without server permission", async () => {
        getTranslationJobsMock.mockResolvedValue([
            { ...JOB, can_retry_paid: false },
        ])
        renderTerms()

        expect(await screen.findByText("待核对")).toBeInTheDocument()
        expect(
            screen.queryByRole("button", { name: "确认后重试" }),
        ).toBeNull()
        expect(
            screen.queryByRole("button", { name: "取消任务" }),
        ).toBeNull()
    })

    it("confirms a translation retry and refreshes its job list", async () => {
        getTranslationJobsMock
            .mockResolvedValueOnce([JOB])
            .mockResolvedValue([])
        vi.spyOn(window, "confirm").mockReturnValue(true)
        const fetchSpy = vi
            .spyOn(globalThis, "fetch")
            .mockResolvedValue(new Response(null, { status: 409 }))
        renderTerms()

        fireEvent.click(
            await screen.findByRole("button", { name: "确认后重试" }),
        )

        await waitFor(() =>
            expect(getTranslationJobsMock).toHaveBeenCalledTimes(2),
        )
        expect(fetchSpy).toHaveBeenCalledTimes(1)
        expect(fetchSpy.mock.calls[0][0]).toBe(
            "/api/backend/reader/translate-jobs/91/retry?confirm_duplicate_cost=true",
        )
        expect(
            screen.queryByRole("button", { name: "确认后重试" }),
        ).toBeNull()
    })
})
