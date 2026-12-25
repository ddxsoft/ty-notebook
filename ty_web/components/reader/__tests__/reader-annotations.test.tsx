import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { BilingualBlockRow } from "@/components/reader/bilingual-block-row";
import { CompanionAnnotationsTab } from "@/components/reader/companion/companion-annotations-tab";
import type {
    ReaderAnnotationRead,
    ReaderBlockRead,
    ReaderItem,
} from "@/lib/api";

const mockCreateItemAnnotation = vi.fn();
const mockUpdateReaderAnnotation = vi.fn();
const mockDeleteReaderAnnotation = vi.fn();

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    return {
        ...actual,
        createItemAnnotation: (...args: unknown[]) =>
            mockCreateItemAnnotation(...args),
        updateReaderAnnotation: (...args: unknown[]) =>
            mockUpdateReaderAnnotation(...args),
        deleteReaderAnnotation: (...args: unknown[]) =>
            mockDeleteReaderAnnotation(...args),
    };
});

const SAMPLE_BLOCK: ReaderBlockRead = {
    id: 101,
    reader_item_id: 7,
    chapter_id: 11,
    order_index: 0,
    block_type: "paragraph",
    source_text: "The principle of least action governs classical trajectories.",
    content_hash: "h-101",
    translatable: true,
    translation: {
        target_lang: "zh-CN",
        style: "standard",
        translated_text: "最小作用量原理支配经典轨迹。",
        provider: "openai_compatible",
        model_name: "test-model",
        is_user_edited: false,
    },
};

const SAMPLE_ITEM: ReaderItem = {
    id: 7,
    search_space_id: 3,
    source_type: "upload",
    source_id: "book-7",
    title: "Mechanics Primer",
    kind: "book",
    format: "epub",
    source_lang: "en",
    parse_status: "ready",
    total_chapters: 1,
    total_blocks: 1,
};

const SAMPLE_ANNOTATIONS: ReaderAnnotationRead[] = [
    {
        id: 501,
        search_space_id: 3,
        reader_item_id: 7,
        chapter_id: 11,
        block_id: 101,
        target_side: "translation",
        target_lang: "zh-CN",
        translation_style: "standard",
        quote_text: "最小作用量原理",
        content_hash: "h-101",
        start_offset: 0,
        end_offset: 7,
        color: "emerald",
        kind: "evidence",
        note_text: "经典力学核心论据",
        tags: ["物理", "核心"],
        is_orphaned: false,
        item_title: "Mechanics Primer",
        chapter_title: "第一章",
    },
    {
        id: 502,
        search_space_id: 3,
        reader_item_id: 7,
        chapter_id: null,
        block_id: null,
        target_side: "source",
        target_lang: null,
        translation_style: null,
        quote_text: "Removed paragraph quote",
        content_hash: "h-old",
        start_offset: null,
        end_offset: null,
        color: "amber",
        kind: "lore",
        note_text: "旧修订孤立批注",
        tags: ["设定"],
        is_orphaned: true,
        item_title: "Mechanics Primer",
        chapter_title: null,
    },
];

describe("Task 1.3: Reader highlight annotations & companion cards", () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it("renders inline highlight only when translation variant matches and degrades safely on style mismatch", () => {
        const { rerender } = render(
            <BilingualBlockRow
                block={SAMPLE_BLOCK}
                mode="side-by-side"
                targetLang="zh-CN"
                style="standard"
                annotations={[SAMPLE_ANNOTATIONS[0]]}
                onRetranslate={vi.fn()}
                onRetry={vi.fn()}
                onEditSaved={vi.fn()}
                onAnnotate={vi.fn()}
            />,
        );

        // Matching variant renders inline <mark> highlight and badge
        const mark = document.querySelector("mark");
        expect(mark).not.toBeNull();
        expect(mark?.textContent).toBe("最小作用量原理");
        expect(screen.getByText("1 条批注")).toBeInTheDocument();

        // Switch style to academic -> inline mark degrades safely to block badge without crashing
        rerender(
            <BilingualBlockRow
                block={{
                    ...SAMPLE_BLOCK,
                    translation: {
                        ...SAMPLE_BLOCK.translation!,
                        style: "academic",
                    },
                }}
                mode="side-by-side"
                targetLang="zh-CN"
                style="academic"
                annotations={[SAMPLE_ANNOTATIONS[0]]}
                onRetranslate={vi.fn()}
                onRetry={vi.fn()}
                onEditSaved={vi.fn()}
                onAnnotate={vi.fn()}
            />,
        );

        expect(document.querySelector("mark")).toBeNull();
        expect(screen.getByText("1 条批注")).toBeInTheDocument();
    });

    it("filters annotations in CompanionAnnotationsTab and sends card to book source", async () => {
        const onJumpToBlock = vi.fn();
        const onSendToBook = vi.fn();

        render(
            <CompanionAnnotationsTab
                item={SAMPLE_ITEM}
                currentChapterId={11}
                annotations={SAMPLE_ANNOTATIONS}
                loading={false}
                onJumpToBlock={onJumpToBlock}
                onAnnotationUpdated={vi.fn()}
                onAnnotationDeleted={vi.fn()}
                onSendToBook={onSendToBook}
            />,
        );

        expect(screen.getByText("经典力学核心论据")).toBeInTheDocument();
        expect(screen.getByText("旧修订孤立批注")).toBeInTheDocument();

        // Filter by kind="evidence"
        fireEvent.change(screen.getByLabelText("按分类筛选"), {
            target: { value: "evidence" },
        });
        await waitFor(() => {
            expect(screen.getByText("经典力学核心论据")).toBeInTheDocument();
            expect(screen.queryByText("旧修订孤立批注")).not.toBeInTheDocument();
        });

        // Send annotation card to book source
        fireEvent.click(screen.getByRole("button", { name: "收入书稿素材" }));
        expect(onSendToBook).toHaveBeenCalledTimes(1);
        expect(onSendToBook).toHaveBeenCalledWith(
            expect.objectContaining({
                source_type: "reader_annotation",
                source_ref_id: "501",
                citation_key: "ra-501",
                excerpt: "最小作用量原理",
                author_note: "经典力学核心论据",
            }),
        );
    });
});
