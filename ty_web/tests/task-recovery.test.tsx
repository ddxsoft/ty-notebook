import { describe, expect, it, vi } from "vitest"

import {
    PODCAST_STALE_MS,
    READER_PARSE_STALE_MS,
    RECONCILE_WINDOW_MS,
    classifyTaskRecovery,
    canRetryPaid,
    podcastRowRecovery,
    readerParseRecovery,
    resumeIncomplete,
    shouldPollTaskRecovery,
} from "@/lib/task-recovery"

describe("task recovery state", () => {
    it("requires explicit server permission for paid replay", () => {
        expect(canRetryPaid({status:"pending_reconcile"})).toBe(false)
        expect(canRetryPaid({status:"queued",can_retry_paid:true})).toBe(false)
        expect(canRetryPaid({status:"pending_reconcile",can_retry_paid:true})).toBe(true)
    })
    it("separates failed, retryable, reconciling, processing and completed", () => {
        const now = 2_000_000
        expect(
            classifyTaskRecovery({ status: "failed", errorMessage: "model failed", now }),
        ).toMatchObject({ state: "failed", terminal: true, shouldPoll: false })
        expect(
            classifyTaskRecovery({
                status: "failed",
                errorMessage: "队列不可用，暂存已保留，可重试",
                now,
            }),
        ).toMatchObject({ state: "retryable", retryable: true, label: "可重试" })
        expect(
            classifyTaskRecovery({
                status: "queued",
                executionId: null,
                createdAt: now - RECONCILE_WINDOW_MS - 1,
                now,
            }),
        ).toMatchObject({ state: "pending_reconcile", label: "待核对", shouldPoll: false })
        expect(
            classifyTaskRecovery({
                status: "queued",
                executionId: "execution-1",
                createdAt: now - 10 * 60_000,
                now,
            }),
        ).toMatchObject({ state: "processing", shouldPoll: true })
        expect(classifyTaskRecovery({ status: "completed", now })).toMatchObject({
            state: "completed",
            terminal: true,
            shouldPoll: false,
        })
        expect(classifyTaskRecovery({ status: "cancelled", now }).terminal).toBe(true)
        expect(shouldPollTaskRecovery({ status: "completed" })).toBe(false)
    })

    it("resumes only incomplete blocks and never repeats a completed block", async () => {
        const blocks = [{ id: 1 }, { id: 2 }, { id: 3 }]
        const calls: Record<number, number> = { 1: 1, 2: 0, 3: 0 }
        const completed = ["block:1"]
        const run = vi.fn(async (block: { id: number }) => {
            calls[block.id] += 1
        })
        const resumed = await resumeIncomplete(
            blocks,
            (block) => `block:${block.id}`,
            completed,
            run,
        )
        expect(resumed).toEqual(["block:2", "block:3"])
        expect(calls).toEqual({ 1: 1, 2: 1, 3: 1 })
        await resumeIncomplete(
            blocks,
            (block) => `block:${block.id}`,
            [...completed, ...resumed],
            run,
        )
        expect(calls).toEqual({ 1: 1, 2: 1, 3: 1 })
    })

    it("keeps one export file and survives a page refresh state", async () => {
        const files = ["exports/book-1.zip"]
        const completedFiles = ["exports/book-1.zip"]
        let exportFiles = completedFiles.length
        const run = vi.fn(async () => {
            exportFiles += 1
        })
        await resumeIncomplete(files, (item) => item, completedFiles, run)
        expect(run).not.toHaveBeenCalled()
        expect(exportFiles).toBe(1)
        const refreshed = classifyTaskRecovery({
            status: "failed",
            errorMessage: "导出队列不可用，暂存文件保留，可重试",
        })
        expect(refreshed).toMatchObject({ state: "retryable", retryable: true })
    })

    it("honours an explicit stale window for long-running background work", () => {
        const now = 2_000_000
        const tenMinutesAgo = now - 10 * 60_000

        expect(
            classifyTaskRecovery({
                status: "parsing",
                executionId: null,
                createdAt: tenMinutesAgo,
                now,
                windowMs: 30 * 60_000,
            }),
        ).toMatchObject({ state: "processing", shouldPoll: true })
        expect(
            classifyTaskRecovery({
                status: "parsing",
                executionId: null,
                createdAt: tenMinutesAgo,
                now,
            }),
        ).toMatchObject({ state: "pending_reconcile", label: "待核对" })
        expect(
            classifyTaskRecovery({
                status: "parsing",
                executionId: null,
                createdAt: now - 31 * 60_000,
                now,
                windowMs: 30 * 60_000,
            }),
        ).toMatchObject({ state: "pending_reconcile" })
    })

    it("flags a podcast placeholder that outlived the occupancy window", () => {
        const now = 2_000_000

        expect(
            podcastRowRecovery({
                hasAudio: false,
                createdAt: now - 5 * 60_000,
                now,
            }),
        ).toMatchObject({ state: "processing", shouldPoll: true })
        expect(
            podcastRowRecovery({
                hasAudio: false,
                createdAt: now - PODCAST_STALE_MS - 1,
                now,
            }),
        ).toMatchObject({ state: "pending_reconcile", label: "待核对", shouldPoll: false })
        expect(podcastRowRecovery({ hasAudio: true, now })).toMatchObject({
            state: "completed",
        })
    })

    it("keeps a long reader parse polling and reconciles it only after the reader window", () => {
        const now = 2_000_000

        expect(
            readerParseRecovery({ status: "parsing", createdAt: now - 10 * 60_000, now }),
        ).toMatchObject({ state: "processing", shouldPoll: true })
        expect(
            readerParseRecovery({
                status: "parsing",
                createdAt: now - READER_PARSE_STALE_MS - 1,
                now,
            }),
        ).toMatchObject({ state: "pending_reconcile", label: "待核对" })
        expect(
            readerParseRecovery({ status: "failed", createdAt: now, now }),
        ).toMatchObject({ state: "failed", terminal: true })
    })
})
