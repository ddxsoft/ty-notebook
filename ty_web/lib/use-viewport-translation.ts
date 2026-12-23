"use client"

import * as React from "react"
import {
    streamChapterTranslation,
    type BlockTranslationRead,
    type ReaderBlockRead,
    type TranslationStyle,
    type TranslateStreamEvent,
} from "@/lib/api"

export type BlockTranslationStatus = "idle" | "streaming" | "done" | "error"

export interface BlockTranslationState {
    status: BlockTranslationStatus
    text?: string
    error?: string
    translation?: BlockTranslationRead
}

export type BlockTranslationStateMap = Record<number, BlockTranslationState>

interface QueueEntry {
    blockId: number
    force: boolean
    style: TranslationStyle
}

export interface UseViewportTranslationOptions<T extends HTMLElement> {
    itemId: number | null
    chapterId: number | null
    blocks: ReaderBlockRead[]
    enabled: boolean
    targetLang: string
    style: TranslationStyle
    scrollContainerRef: React.RefObject<T | null>
    onBlockTranslated?: (
        blockId: number,
        translation: BlockTranslationRead,
    ) => void
}

export interface UseViewportTranslationResult {
    translations: BlockTranslationStateMap
    retranslateBlock: (
        blockId: number,
        overrideStyle?: TranslationStyle,
    ) => void
    retryBlock: (blockId: number) => void
    applyEditedTranslation: (
        blockId: number,
        saved: BlockTranslationRead,
    ) => void
}

const DEBOUNCE_MS = 250
const BATCH_SIZE = 6

function translationMatchesTarget(
    translation: BlockTranslationRead | null | undefined,
    targetLang: string,
    style: TranslationStyle,
): translation is BlockTranslationRead {
    return Boolean(
        translation &&
            translation.target_lang === targetLang &&
            translation.style === style,
    )
}

/**
 * Viewport-first SSE translation orchestrator.
 *
 * Observes visible blocks plus a 300px buffer, debounces into batches of at
 * most six blocks, and aborts the upstream stream whenever the chapter,
 * language, style, enabled state, or component lifetime changes.
 */
export function useViewportTranslation<T extends HTMLElement = HTMLDivElement>({
    itemId,
    chapterId,
    blocks,
    enabled,
    targetLang,
    style,
    scrollContainerRef,
    onBlockTranslated,
}: UseViewportTranslationOptions<T>): UseViewportTranslationResult {
    const [translations, setTranslations] = React.useState<BlockTranslationStateMap>({})
    const statesRef = React.useRef<BlockTranslationStateMap>({})
    const blocksRef = React.useRef(blocks)
    blocksRef.current = blocks

    const optionsRef = React.useRef({
        itemId,
        chapterId,
        enabled,
        targetLang,
        style,
        onBlockTranslated,
    })
    optionsRef.current = {
        itemId,
        chapterId,
        enabled,
        targetLang,
        style,
        onBlockTranslated,
    }

    const queueRef = React.useRef<QueueEntry[]>([])
    const queuedIdsRef = React.useRef<Set<number>>(new Set())
    const inFlightIdsRef = React.useRef<Set<number>>(new Set())
    const lockedIdsRef = React.useRef<Set<number>>(new Set())
    const generationRef = React.useRef(0)
    const controllerRef = React.useRef<AbortController | null>(null)
    const debounceRef = React.useRef<number | null>(null)
    const processingRef = React.useRef(false)

    const updateStates = React.useCallback(
        (
            build: (
                previous: BlockTranslationStateMap,
            ) => BlockTranslationStateMap,
        ) => {
            const next = build(statesRef.current)
            statesRef.current = next
            setTranslations(next)
        },
        [],
    )

    const cancelActive = React.useCallback(
        (clearStates: boolean) => {
            generationRef.current += 1
            controllerRef.current?.abort()
            controllerRef.current = null
            if (debounceRef.current !== null) {
                window.clearTimeout(debounceRef.current)
                debounceRef.current = null
            }
            queueRef.current = []
            queuedIdsRef.current.clear()
            inFlightIdsRef.current.clear()
            lockedIdsRef.current.clear()
            processingRef.current = false
            if (clearStates) updateStates(() => ({}))
        },
        [updateStates],
    )

    const processQueue = React.useCallback(async () => {
        if (processingRef.current) return
        const options = optionsRef.current
        if (
            !options.enabled ||
            options.itemId === null ||
            options.chapterId === null
        ) {
            return
        }
        processingRef.current = true
        const generation = generationRef.current
        try {
            while (
                generationRef.current === generation &&
                queueRef.current.length > 0
            ) {
                const first = queueRef.current[0]
                const batch: QueueEntry[] = []
                while (
                    queueRef.current.length > 0 &&
                    batch.length < BATCH_SIZE
                ) {
                    const candidate = queueRef.current[0]
                    if (
                        candidate.force !== first.force ||
                        candidate.style !== first.style
                    ) {
                        break
                    }
                    queueRef.current.shift()
                    queuedIdsRef.current.delete(candidate.blockId)
                    if (lockedIdsRef.current.has(candidate.blockId)) continue
                    batch.push(candidate)
                    inFlightIdsRef.current.add(candidate.blockId)
                }
                if (batch.length === 0) continue

                updateStates((previous) => {
                    const next = { ...previous }
                    for (const entry of batch) {
                        next[entry.blockId] = { status: "streaming", text: "" }
                    }
                    return next
                })

                const controller = new AbortController()
                controllerRef.current = controller
                const batchIds = batch.map((entry) => entry.blockId)
                const onEvent = (event: TranslateStreamEvent) => {
                    if (generationRef.current !== generation) return
                    const blockId = event.block_id
                    if (
                        typeof blockId !== "number" ||
                        !batchIds.includes(blockId) ||
                        lockedIdsRef.current.has(blockId)
                    ) {
                        return
                    }
                    if (event.event === "block_cached") {
                        const text =
                            event.translated_text ??
                            event.translation?.translated_text
                        if (typeof text !== "string") return
                        const translation = event.translation ?? undefined
                        updateStates((previous) => ({
                            ...previous,
                            [blockId]: { status: "done", text, translation },
                        }))
                        if (translation) {
                            optionsRef.current.onBlockTranslated?.(
                                blockId,
                                translation,
                            )
                        }
                    } else if (event.event === "block_start") {
                        updateStates((previous) => ({
                            ...previous,
                            [blockId]: { status: "streaming", text: "" },
                        }))
                    } else if (event.event === "block_delta") {
                        const delta = event.delta ?? event.text ?? ""
                        if (!delta) return
                        updateStates((previous) => {
                            const current = previous[blockId]
                            const base =
                                current?.status === "streaming"
                                    ? (current.text ?? "")
                                    : ""
                            return {
                                ...previous,
                                [blockId]: {
                                    status: "streaming",
                                    text: base + delta,
                                },
                            }
                        })
                    } else if (event.event === "block_done") {
                        const text =
                            event.translated_text ??
                            event.translation?.translated_text ??
                            ""
                        const translation = event.translation ?? undefined
                        updateStates((previous) => ({
                            ...previous,
                            [blockId]: { status: "done", text, translation },
                        }))
                        if (translation) {
                            optionsRef.current.onBlockTranslated?.(
                                blockId,
                                translation,
                            )
                        }
                    } else if (event.event === "block_error") {
                        const message =
                            typeof event.error === "string" && event.error
                                ? event.error
                                : "翻译失败，请重试。"
                        updateStates((previous) => ({
                            ...previous,
                            [blockId]: {
                                status: "error",
                                error: message,
                                text:
                                    typeof event.fallback_text === "string"
                                        ? event.fallback_text
                                        : previous[blockId]?.text,
                            },
                        }))
                    }
                }

                try {
                    await streamChapterTranslation(
                        options.itemId,
                        options.chapterId,
                        {
                            block_ids: batchIds,
                            target_lang: options.targetLang,
                            style: first.style,
                            force: first.force,
                        },
                        { signal: controller.signal, onEvent },
                    )
                    if (generationRef.current !== generation) break
                    updateStates((previous) => {
                        let next = previous
                        for (const entry of batch) {
                            const current = next[entry.blockId]
                            if (current?.status !== "streaming") continue
                            if (next === previous) next = { ...previous }
                            next[entry.blockId] = {
                                status: "error",
                                error: "翻译流意外中断，请重试。",
                            }
                        }
                        return next
                    })
                } catch (error: unknown) {
                    if (generationRef.current !== generation) break
                    const message =
                        error instanceof Error
                            ? error.message
                            : "翻译请求失败，请重试。"
                    updateStates((previous) => {
                        const next = { ...previous }
                        for (const entry of batch) {
                            if (next[entry.blockId]?.status === "streaming") {
                                next[entry.blockId] = {
                                    status: "error",
                                    error: message,
                                }
                            }
                        }
                        return next
                    })
                } finally {
                    for (const entry of batch) {
                        inFlightIdsRef.current.delete(entry.blockId)
                    }
                    if (
                        generationRef.current === generation &&
                        controllerRef.current === controller
                    ) {
                        controllerRef.current = null
                    }
                }
            }
        } finally {
            if (generationRef.current === generation) {
                processingRef.current = false
            }
        }
    }, [updateStates])

    const scheduleFlush = React.useCallback(() => {
        if (typeof window === "undefined") return
        if (debounceRef.current !== null) {
            window.clearTimeout(debounceRef.current)
        }
        debounceRef.current = window.setTimeout(() => {
            debounceRef.current = null
            void processQueue()
        }, DEBOUNCE_MS)
    }, [processQueue])

    const enqueueBlocks = React.useCallback(
        (
            blockIds: number[],
            queueOptions?: {
                force?: boolean
                style?: TranslationStyle
                immediate?: boolean
            },
        ) => {
            const options = optionsRef.current
            if (
                !options.enabled ||
                options.itemId === null ||
                options.chapterId === null
            ) {
                return
            }
            const force = queueOptions?.force ?? false
            const entryStyle = queueOptions?.style ?? options.style
            let added = false
            for (const blockId of blockIds) {
                const current = statesRef.current[blockId]
                if (!force) {
                    if (
                        current?.status === "done" ||
                        current?.status === "streaming" ||
                        current?.status === "error"
                    ) {
                        continue
                    }
                    if (
                        queuedIdsRef.current.has(blockId) ||
                        inFlightIdsRef.current.has(blockId)
                    ) {
                        continue
                    }
                } else {
                    const existingIndex = queueRef.current.findIndex(
                        (entry) => entry.blockId === blockId,
                    )
                    if (existingIndex >= 0) {
                        queueRef.current.splice(existingIndex, 1)
                    }
                    queuedIdsRef.current.delete(blockId)
                }
                queueRef.current.push({
                    blockId,
                    force,
                    style: entryStyle,
                })
                queuedIdsRef.current.add(blockId)
                added = true
            }
            if (!added) return
            if (queueOptions?.immediate) {
                if (!processingRef.current) void processQueue()
            } else {
                scheduleFlush()
            }
        },
        [processQueue, scheduleFlush],
    )

    // A new chapter/language/style/enabled generation immediately kills any
    // in-flight SSE connection and discards pending viewport work.
    React.useEffect(() => {
        cancelActive(false)
        if (!enabled || itemId === null || chapterId === null) {
            updateStates(() => ({}))
            return
        }
        const initial: BlockTranslationStateMap = {}
        for (const block of blocksRef.current) {
            if (
                !translationMatchesTarget(
                    block.translation,
                    targetLang,
                    style,
                )
            ) {
                continue
            }
            initial[block.id] = {
                status: "done",
                text: block.translation.translated_text,
                translation: block.translation,
            }
        }
        updateStates(() => initial)
    }, [
        cancelActive,
        chapterId,
        enabled,
        itemId,
        style,
        targetLang,
        updateStates,
    ])

    React.useEffect(() => {
        return () => cancelActive(false)
    }, [cancelActive])

    // Hydrate database-cached translations loaded by the parent blocks fetch.
    React.useEffect(() => {
        if (!enabled) return
        updateStates((previous) => {
            let next = previous
            for (const block of blocks) {
                const translation = block.translation
                if (!translationMatchesTarget(translation, targetLang, style)) {
                    continue
                }
                const current = next[block.id]
                if (current?.status === "done" && current.translation) continue
                if (current?.status === "streaming") continue
                if (next === previous) next = { ...previous }
                next[block.id] = {
                    status: "done",
                    text: translation.translated_text,
                    translation,
                }
            }
            return next
        })
    }, [blocks, chapterId, enabled, itemId, style, targetLang, updateStates])

    const eligibleIdsKey = React.useMemo(
        () =>
            blocks
                .filter((block) => block.translatable)
                .map((block) => block.id)
                .join(","),
        [blocks],
    )

    React.useEffect(() => {
        if (!enabled || itemId === null || chapterId === null) return
        const root = scrollContainerRef.current
        if (!root) return
        const eligibleIds = new Set(
            blocksRef.current
                .filter((block) => block.translatable)
                .map((block) => block.id),
        )
        if (eligibleIds.size === 0) return
        if (typeof IntersectionObserver === "undefined") {
            enqueueBlocks(Array.from(eligibleIds))
            return
        }
        const observer = new IntersectionObserver(
            (entries) => {
                const intersectingIds: number[] = []
                for (const entry of entries) {
                    if (!entry.isIntersecting) continue
                    const blockId = Number(
                        (entry.target as HTMLElement).dataset.blockId,
                    )
                    if (blockId && eligibleIds.has(blockId)) {
                        intersectingIds.push(blockId)
                    }
                }
                if (intersectingIds.length > 0) {
                    enqueueBlocks(intersectingIds)
                }
            },
            { root, rootMargin: "300px 0px", threshold: 0.01 },
        )
        root.querySelectorAll<HTMLElement>("[data-block-id]").forEach((node) => {
            const blockId = Number(node.dataset.blockId)
            if (blockId && eligibleIds.has(blockId)) observer.observe(node)
        })
        return () => observer.disconnect()
    }, [
        chapterId,
        eligibleIdsKey,
        enabled,
        enqueueBlocks,
        itemId,
        scrollContainerRef,
        style,
        targetLang,
    ])

    const retryBlock = React.useCallback(
        (blockId: number) => {
            lockedIdsRef.current.delete(blockId)
            updateStates((previous) => {
                if (!(blockId in previous)) return previous
                const next = { ...previous }
                delete next[blockId]
                return next
            })
            enqueueBlocks([blockId], { force: false, immediate: true })
        },
        [enqueueBlocks, updateStates],
    )

    const retranslateBlock = React.useCallback(
        (blockId: number, overrideStyle?: TranslationStyle) => {
            lockedIdsRef.current.delete(blockId)
            updateStates((previous) => ({
                ...previous,
                [blockId]: { status: "streaming", text: "" },
            }))
            enqueueBlocks([blockId], {
                force: true,
                style: overrideStyle ?? optionsRef.current.style,
                immediate: true,
            })
        },
        [enqueueBlocks, updateStates],
    )

    const applyEditedTranslation = React.useCallback(
        (blockId: number, saved: BlockTranslationRead) => {
            lockedIdsRef.current.add(blockId)
            const existingIndex = queueRef.current.findIndex(
                (entry) => entry.blockId === blockId,
            )
            if (existingIndex >= 0) {
                queueRef.current.splice(existingIndex, 1)
            }
            queuedIdsRef.current.delete(blockId)
            updateStates((previous) => ({
                ...previous,
                [blockId]: {
                    status: "done",
                    text: saved.translated_text,
                    translation: saved,
                },
            }))
        },
        [updateStates],
    )

    return {
        translations,
        retranslateBlock,
        retryBlock,
        applyEditedTranslation,
    }
}
