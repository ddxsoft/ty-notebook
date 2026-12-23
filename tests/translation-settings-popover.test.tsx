import * as React from "react"
import { act, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { TranslationSettingsPopover } from "@/components/reader/translation-settings-popover"

const getTranslationJobsMock = vi.fn()

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
    return {
        ...actual,
        getTranslationJobs: (...args: unknown[]) =>
            getTranslationJobsMock(...args),
    }
})

afterEach(() => {
    vi.useRealTimers()
})

describe("TranslationSettingsPopover", () => {
    it("does not poll /translate-jobs when translation is disabled", async () => {
        vi.useFakeTimers()
        getTranslationJobsMock.mockResolvedValue([])

        render(
            <TranslationSettingsPopover
                itemId={7}
                chapterId={10}
                targetLang="zh-CN"
                style="standard"
                onTargetLangChange={vi.fn()}
                onStyleChange={vi.fn()}
                translationStatus={{
                    enabled: false,
                    ready: false,
                    provider: "openai_compatible",
                    model_name: "",
                    reason: "translation_disabled",
                }}
            />,
        )

        await act(async () => {
            vi.advanceTimersByTime(10000)
        })
        expect(getTranslationJobsMock).not.toHaveBeenCalled()
    })

    it("fetches once when enabled and idle, and only polls while open or active", async () => {
        vi.useFakeTimers()
        getTranslationJobsMock.mockResolvedValue([])

        render(
            <TranslationSettingsPopover
                itemId={7}
                chapterId={10}
                targetLang="zh-CN"
                style="standard"
                onTargetLangChange={vi.fn()}
                onStyleChange={vi.fn()}
                translationStatus={{
                    enabled: true,
                    ready: true,
                    provider: "openai_compatible",
                    model_name: "qwen2.5:14b",
                    reason: "ok",
                }}
            />,
        )

        await act(async () => {
            await Promise.resolve()
        })
        expect(getTranslationJobsMock).toHaveBeenCalledTimes(1)

        await act(async () => {
            vi.advanceTimersByTime(10000)
        })
        // Popover is closed and there are no active jobs -> no extra polling.
        expect(getTranslationJobsMock).toHaveBeenCalledTimes(1)

        // Opening the popover resumes polling.
        await act(async () => {
            screen.getByRole("button", { name: /翻译/ }).click()
            await Promise.resolve()
        })
        expect(getTranslationJobsMock).toHaveBeenCalledTimes(2)
    })
})
