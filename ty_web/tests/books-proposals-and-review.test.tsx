import * as React from "react"
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import * as api from "@/lib/api"
import { BookCompanionDrawer } from "@/components/books/book-companion-drawer"
import { BookProposalsTab } from "@/components/books/book-proposals-tab"
import { BookJobsBadge } from "@/components/books/book-jobs-badge"
import { ConsistencyReportPanel } from "@/components/books/consistency-report-panel"
import { BeatSheetCard } from "@/components/books/beat-sheet-card"
import { BookToolbar } from "@/components/books/book-toolbar"
import type {
    BookJobRead,
    BookRead,
    ChapterRead,
    ConsistencyReportRead,
    ProposalRead,
} from "@/lib/api"

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
    return {
        ...actual,
        getBookProposals: vi.fn(),
        applyBookProposal: vi.fn(),
        rejectBookProposal: vi.fn(),
        getConsistencyReports: vi.fn(),
        updateConsistencyIssue: vi.fn(),
        createBookJob: vi.fn(),
        getBookJobs: vi.fn(),
        cancelBookJob: vi.fn(),
        retryBookJob: vi.fn(),
    }
})

vi.mock("@/lib/use-taiyi-chat", async () => {
    const actual = await vi.importActual<typeof import("@/lib/use-taiyi-chat")>(
        "@/lib/use-taiyi-chat",
    )
    return {
        ...actual,
        useTaiyiChat: () => ({
            messages: [],
            setMessages: vi.fn(),
            input: "",
            setInput: vi.fn(),
            handleInputChange: vi.fn(),
            isLoading: false,
            error: null,
            sendMessage: vi.fn(),
            stop: vi.fn(),
        }),
    }
})

const BOOK: BookRead = {
    id: 1,
    search_space_id: 5,
    title: "研学与著书",
    book_type: "nonfiction",
    language: "zh-CN",
    status: "drafting",
    target_word_count: 60000,
    style_guide: {},
    source_scope: {},
    cover_config: {},
    total_chapters: 2,
    total_word_count: 200,
}

const CHAPTER: ChapterRead = {
    id: 1,
    book_id: 1,
    parent_id: null,
    chapter_key: "ch-01",
    node_kind: "chapter",
    order_index: 0,
    level: 1,
    title: "第一章 研究背景",
    status: "drafting",
    outline_brief: "细纲",
    beat_sheet: [],
    content_md: "旧正文",
    summary: "旧摘要",
    summary_is_manual: false,
    citations_json: {},
    word_count: 20,
    target_word_count: 3000,
    content_hash: "hash",
    version: 3,
}

const PROPOSALS: ProposalRead[] = [
    {
        id: 101,
        book_id: 1,
        chapter_id: 1,
        proposal_type: "chapter_patch",
        target_id: null,
        title: "整章重写提案",
        rationale: "AI 起草完成",
        payload: {
            mode: "replace_all",
            content_md: "新正文",
            original_excerpt: "旧正文",
        },
        status: "pending",
    },
    {
        id: 102,
        book_id: 1,
        chapter_id: 1,
        proposal_type: "entity_create",
        target_id: null,
        title: "新增实体提案",
        rationale: "发现新术语",
        payload: {
            entity_type: "glossary",
            name: "Elasticity",
            summary: "弹性模量",
        },
        status: "pending",
    },
    {
        id: 103,
        book_id: 1,
        chapter_id: 1,
        proposal_type: "summary_update",
        target_id: null,
        title: "更新摘要提案",
        rationale: "正文已改写",
        payload: { summary: "旧摘要" },
        status: "pending",
    },
]

const REPORT: ConsistencyReportRead = {
    id: 77,
    book_id: 1,
    scope: "chapter",
    target_chapter_ids: [1],
    summary: "共发现 3 处问题。",
    error_count: 1,
    warning_count: 1,
    issues: [
        {
            id: "issue-1",
            severity: "error",
            category: "citation",
            chapter_id: 1,
            chapter_title: "第一章 研究背景",
            excerpt: "[citation:999]",
            conflict_with: "999",
            description: "悬空引用：引用 999 不存在",
            suggested_fix: "补充来源",
            resolved: false,
        },
        {
            id: "issue-2",
            severity: "warning",
            category: "forbidden_phrase",
            chapter_id: 1,
            chapter_title: "第一章 研究背景",
            excerpt: "总而言之",
            conflict_with: "总而言之",
            description: "命中文风禁用词",
            suggested_fix: "改写",
            resolved: false,
        },
        {
            id: "issue-3",
            severity: "info",
            category: "logic",
            chapter_id: 1,
            chapter_title: "第一章 研究背景",
            excerpt: "逻辑提示",
            conflict_with: "",
            description: "可以补一段过渡",
            suggested_fix: "",
            resolved: false,
        },
    ],
}

const RUNNING_JOB: BookJobRead = {
    id: 501,
    search_space_id: 5,
    book_id: 1,
    chapter_id: 1,
    job_type: "draft_chapter",
    status: "running",
    params: {},
    progress_current: 1,
    progress_total: 3,
    progress_message: "正在起草第 2 章",
}

beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.getBookProposals).mockResolvedValue({
        items: PROPOSALS,
        pending_count: 3,
    })
    vi.mocked(api.applyBookProposal).mockResolvedValue({
        proposal: { ...PROPOSALS[0], status: "approved" },
        chapter: { ...CHAPTER, version: 4, content_md: "新正文" },
        created_chapter_ids: [],
    })
    vi.mocked(api.rejectBookProposal).mockResolvedValue({
        ...PROPOSALS[1],
        status: "rejected",
    })
    vi.mocked(api.getConsistencyReports).mockResolvedValue([REPORT])
    vi.mocked(api.updateConsistencyIssue).mockResolvedValue({
        ...REPORT,
        issues: REPORT.issues.map((issue) =>
            issue.id === "issue-1" ? { ...issue, resolved: true } : issue,
        ),
    })
    vi.mocked(api.createBookJob).mockResolvedValue({
        ...RUNNING_JOB,
        id: 601,
        status: "queued",
        progress_current: 0,
        progress_total: 0,
    })
    vi.mocked(api.getBookJobs).mockResolvedValue([RUNNING_JOB])
    vi.mocked(api.cancelBookJob).mockResolvedValue({
        ...RUNNING_JOB,
        status: "cancelled",
    })
})

describe("M3 review and background jobs", () => {
    it("shows the pending badge and the three proposal cards", async () => {
        render(
            <BookCompanionDrawer
                book={BOOK}
                chapterId={1}
                chapterTitle="第一章 研究背景"
                aiEnabled
                open
                onClose={vi.fn()}
                onInsertAtCursor={vi.fn()}
                onAppendToChapter={vi.fn()}
                onCitationClick={vi.fn()}
                expectedVersion={3}
            />,
        )

        const reviewTab = await screen.findByRole("tab", {
            name: /审校与提案/,
        })
        await waitFor(() => within(reviewTab).getByText("3"))
        fireEvent.click(reviewTab)

        expect(await screen.findByText("整章重写提案")).toBeInTheDocument()
        expect(screen.getByText("新增实体提案")).toBeInTheDocument()
        expect(screen.getByText("更新摘要提案")).toBeInTheDocument()
    })

    it("applies and rejects proposals, refreshing the chapter and badge", async () => {
        const onChapterUpdated = vi.fn()
        render(
            <BookCompanionDrawer
                book={BOOK}
                chapterId={1}
                chapterTitle="第一章 研究背景"
                aiEnabled
                open
                onClose={vi.fn()}
                onInsertAtCursor={vi.fn()}
                onAppendToChapter={vi.fn()}
                onCitationClick={vi.fn()}
                expectedVersion={3}
                onChapterUpdated={onChapterUpdated}
            />,
        )

        fireEvent.click(await screen.findByRole("tab", { name: /审校与提案/ }))
        fireEvent.click(
            await screen.findByRole("button", {
                name: "采纳提案 整章重写提案",
            }),
        )

        await waitFor(() =>
            expect(api.applyBookProposal).toHaveBeenCalledWith(1, 101, {
                expected_version: 3,
            }),
        )
        expect(onChapterUpdated).toHaveBeenCalledWith(
            expect.objectContaining({ id: 1, version: 4, content_md: "新正文" }),
        )
        await waitFor(() =>
            expect(screen.queryByText("整章重写提案")).not.toBeInTheDocument(),
        )
        const tab = screen.getByRole("tab", { name: /审校与提案/ })
        await waitFor(() => within(tab).getByText("2"))

        fireEvent.click(
            screen.getByRole("button", { name: "拒绝提案 新增实体提案" }),
        )
        await waitFor(() =>
            expect(api.rejectBookProposal).toHaveBeenCalledWith(1, 102),
        )
        await waitFor(() =>
            expect(screen.queryByText("新增实体提案")).not.toBeInTheDocument(),
        )
        await waitFor(() =>
            within(screen.getByRole("tab", { name: /审校与提案/ })).getByText("1"),
        )
    })

    it("starts consistency checks and lets the jobs badge cancel active work", async () => {
        const onRunConsistencyCheck = vi.fn()
        render(
            <BookToolbar
                bookTitle="研学与著书"
                bookType="nonfiction"
                chapterLabel="ch-01 · 草稿"
                viewMode="edit"
                onViewModeChange={vi.fn()}
                saveState="saved"
                version={3}
                wordCount={20}
                bookWordCount={200}
                onBack={vi.fn()}
                onEditBook={vi.fn()}
                onCreateSnapshot={vi.fn()}
                onOpenSnapshots={vi.fn()}
                onToggleZenMode={vi.fn()}
                zenMode={false}
                aiEnabled
                onRunConsistencyCheck={onRunConsistencyCheck}
                onSyncBible={vi.fn()}
                jobsBadge={<span>任务胶囊</span>}
            />,
        )
        fireEvent.click(screen.getByRole("button", { name: "一致性体检" }))
        expect(onRunConsistencyCheck).toHaveBeenCalledTimes(1)
        expect(screen.getByText("任务胶囊")).toBeInTheDocument()

        render(
            <ConsistencyReportPanel
                bookId={1}
                chapterId={1}
                aiEnabled
                onLocateIssue={vi.fn()}
            />,
        )
        fireEvent.click(await screen.findByRole("button", { name: "体检本章" }))
        await waitFor(() =>
            expect(api.createBookJob).toHaveBeenCalledWith(1, {
                job_type: "consistency_check",
                chapter_id: 1,
                params: { scope: "chapter" },
            }),
        )

        vi.mocked(api.getBookJobs)
            .mockResolvedValueOnce([RUNNING_JOB])
            .mockResolvedValue([{ ...RUNNING_JOB, status: "completed" }])
        const onJobsSettled = vi.fn()
        render(
            <BookJobsBadge bookId={1} onJobsSettled={onJobsSettled} />,
        )
        expect(await screen.findByText(/正在起草第 2 章/)).toBeInTheDocument()
        fireEvent.click(screen.getByRole("button", { name: "取消任务" }))
        await waitFor(() => expect(api.cancelBookJob).toHaveBeenCalledWith(1, 501))
        await waitFor(() => expect(onJobsSettled).toHaveBeenCalled())
    })

    it("locates a consistency issue and marks it resolved", async () => {
        const onLocateIssue = vi.fn()
        render(
            <ConsistencyReportPanel
                bookId={1}
                chapterId={1}
                aiEnabled
                onLocateIssue={onLocateIssue}
            />,
        )

        const issueButton = await screen.findByRole("button", {
            name: /悬空引用：引用 999 不存在/,
        })
        fireEvent.click(issueButton)
        expect(onLocateIssue).toHaveBeenCalledWith(1, "[citation:999]")

        fireEvent.click(
            screen.getByRole("button", { name: "标记已解决 issue-1" }),
        )
        await waitFor(() =>
            expect(api.updateConsistencyIssue).toHaveBeenCalledWith(
                1,
                77,
                "issue-1",
                true,
            ),
        )
        expect(await screen.findByText("已解决")).toBeInTheDocument()
    })

    it("starts a chapter draft from the beat sheet", () => {
        const onDraftChapter = vi.fn()
        render(
            <BeatSheetCard
                expanded
                onToggle={vi.fn()}
                status="drafting"
                onStatusChange={vi.fn()}
                targetWordCount={3000}
                onTargetWordCountChange={vi.fn()}
                outlineBrief="细纲"
                onOutlineBriefChange={vi.fn()}
                beats={[
                    {
                        id: "b1",
                        heading: "开场",
                        goal: "提问",
                        done: false,
                    },
                ]}
                onBeatsChange={vi.fn()}
                onDraftChapter={onDraftChapter}
            />,
        )
        fireEvent.click(
            screen.getByRole("button", { name: "按细纲 AI 起草本章" }),
        )
        expect(onDraftChapter).toHaveBeenCalledTimes(1)
    })

    it("degrades AI triggers without blocking manual approvals and reports", async () => {
        render(
            <ConsistencyReportPanel
                bookId={1}
                chapterId={1}
                aiEnabled={false}
                onLocateIssue={vi.fn()}
            />,
        )
        expect(await screen.findByText(/WRITING_AI_ENABLED/)).toBeInTheDocument()
        for (const name of ["体检本章", "体检全书", "同步真相库"]) {
            expect(screen.getByRole("button", { name })).toBeDisabled()
        }
        expect(screen.getByText("悬空引用：引用 999 不存在")).toBeInTheDocument()

        render(
            <BookProposalsTab
                bookId={1}
                chapterId={1}
                expectedVersion={3}
                aiEnabled={false}
            />,
        )
        expect(
            await screen.findByRole("button", {
                name: "采纳提案 整章重写提案",
            }),
        ).not.toBeDisabled()
        expect(
            screen.getByRole("button", { name: "拒绝提案 新增实体提案" }),
        ).not.toBeDisabled()
    })

    it("loads book-wide proposals by default and only sends expected_version for active chapter patches", async () => {
        const mixedProposals: ProposalRead[] = [
            {
                id: 201,
                book_id: 1,
                chapter_id: null,
                proposal_type: "entity_create",
                target_id: null,
                title: "全书设定同步",
                rationale: "全书公共概念",
                payload: { entity_type: "concept", name: "连续介质力学", summary: "核心学科" },
                status: "pending",
            },
            {
                id: 202,
                book_id: 1,
                chapter_id: 2,
                proposal_type: "chapter_patch",
                target_id: null,
                title: "第二章补写提案",
                rationale: "来自第二章任务",
                payload: { mode: "append", content_md: "第二章内容" },
                status: "pending",
            },
        ]
        vi.mocked(api.getBookProposals).mockResolvedValue({
            items: mixedProposals,
            pending_count: 2,
        })
        vi.mocked(api.applyBookProposal).mockResolvedValue({
            proposal: { ...mixedProposals[0], status: "approved" },
            chapter: null,
            created_chapter_ids: [],
        })

        render(
            <BookProposalsTab
                bookId={1}
                chapterId={1}
                expectedVersion={3}
                aiEnabled
            />,
        )

        expect(await screen.findByText("全书设定同步")).toBeInTheDocument()
        expect(screen.getByText("第二章补写提案")).toBeInTheDocument()
        expect(api.getBookProposals).toHaveBeenCalledWith(1, {
            status: "pending",
            chapterId: undefined,
        })

        // Book-wide entity_create should NOT send active chapter's expected_version
        fireEvent.click(
            screen.getByRole("button", { name: "采纳提案 全书设定同步" }),
        )
        await waitFor(() =>
            expect(api.applyBookProposal).toHaveBeenCalledWith(1, 201, {}),
        )

        // Other-chapter chapter_patch should NOT send active chapter's expected_version
        fireEvent.click(
            screen.getByRole("button", { name: "采纳提案 第二章补写提案" }),
        )
        await waitFor(() =>
            expect(api.applyBookProposal).toHaveBeenCalledWith(1, 202, {}),
        )

        // Switching scope to 本章 passes chapterId: 1
        fireEvent.click(screen.getByRole("button", { name: "本章" }))
        await waitFor(() =>
            expect(api.getBookProposals).toHaveBeenLastCalledWith(1, {
                status: "pending",
                chapterId: 1,
            }),
        )
    })

    it("embeds ConsistencyReportPanel inside BookCompanionDrawer review tab", async () => {
        render(
            <BookCompanionDrawer
                book={BOOK}
                chapterId={1}
                chapterTitle="第一章 研究背景"
                aiEnabled
                open
                onClose={vi.fn()}
                onInsertAtCursor={vi.fn()}
                onAppendToChapter={vi.fn()}
                onCitationClick={vi.fn()}
                requestedTab={{
                    tab: "review",
                    reviewSection: "consistency",
                    token: 1,
                }}
            />,
        )

        expect(
            await screen.findByText("悬空引用：引用 999 不存在"),
        ).toBeInTheDocument()
    })
})


it("offers reconciliation instead of replay when delivery is unknown", async () => {
    vi.mocked(api.getBookJobs).mockResolvedValue([{
        ...RUNNING_JOB, status: "queued", celery_task_id: "attempt-1",
        updated_at: new Date(Date.now() - 70_000).toISOString(),
        error_message: "Dispatch confirmation pending",
    }])
    render(<BookJobsBadge bookId={1} />)
    expect(await screen.findByRole("button", { name: "核对" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "重试任务" })).toBeNull()
    expect(screen.queryByRole("button", { name: "确认后重试" })).toBeNull()
})

it("retries only a confirmed dispatch failure and refreshes the persisted job", async () => {
    vi.mocked(api.getBookJobs)
        .mockResolvedValueOnce([{ ...RUNNING_JOB, status: "retryable", error_message: "Failed to enqueue job" }])
        .mockResolvedValue([{ ...RUNNING_JOB, status: "completed" }])
    vi.mocked(api.retryBookJob).mockResolvedValue(RUNNING_JOB)
    render(<BookJobsBadge bookId={1} />)
    fireEvent.click(await screen.findByRole("button", { name: "重试任务" }))
    await waitFor(() => expect(api.retryBookJob).toHaveBeenCalledWith(1, RUNNING_JOB.id))
    await waitFor(() => expect(screen.queryByRole("button", { name: "重试任务" })).toBeNull())
})

it("ignores a retry permission field unless the job is actually reconciling", async () => {
    vi.mocked(api.getBookJobs).mockResolvedValue([
        {
            ...RUNNING_JOB,
            id: 502,
            job_type: "consistency_check",
            status: "running",
            progress_message: "正在体检全书",
        },
        {
            ...RUNNING_JOB,
            id: 503,
            job_type: "export_book",
            status: "queued",
            progress_message: "普通排队任务",
            can_retry_paid: true,
        },
    ])
    render(<BookJobsBadge bookId={1} />)

    expect(await screen.findByText(/一致性体检中/)).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "确认后重试" })).toBeNull()
})

it("confirms a server-authorized paid retry and refreshes the book jobs", async () => {
    const pending = {
        ...RUNNING_JOB,
        status: "pending_reconcile" as const,
        celery_task_id: "writing-attempt-1",
        error_message: "Interrupted task. Verify provider charges before retrying.",
        can_retry_paid: true,
    }
    vi.mocked(api.getBookJobs)
        .mockResolvedValueOnce([pending])
        .mockResolvedValueOnce([])
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true)
    const fetchSpy = vi
        .spyOn(globalThis, "fetch")
        .mockResolvedValue(new Response(null, { status: 409 }))
    try {
        render(<BookJobsBadge bookId={1} />)
        fireEvent.click(
            await screen.findByRole("button", { name: "确认后重试" }),
        )

        await waitFor(() =>
            expect(api.getBookJobs).toHaveBeenCalledTimes(2),
        )
        expect(confirm).toHaveBeenCalledWith(
            "上次请求可能已计费。请先核对服务商记录，确认后再重试。",
        )
        expect(fetchSpy).toHaveBeenCalledTimes(1)
        expect(fetchSpy.mock.calls[0][0]).toBe(
            "/api/backend/books/1/jobs/501/retry?confirm_duplicate_cost=true",
        )
        expect(
            screen.queryByRole("button", { name: "确认后重试" }),
        ).toBeNull()
    } finally {
        confirm.mockRestore()
        fetchSpy.mockRestore()
    }
})
